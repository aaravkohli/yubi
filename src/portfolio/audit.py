"""Independent fill replay and end-of-session reconciliation."""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from typing import Callable, Mapping

from .execution import SessionLedger
from .model import Asset, BPS, Client, Mandate, MarketRules, Session


class AuditError(RuntimeError):
    """The run must fail if an execution invariant cannot be reproduced."""


@dataclass(slots=True)
class _ReplayAccount:
    cash: int
    mandate: Mandate
    peak: int
    shares: dict[str, int]
    revision: int = 0


@dataclass(frozen=True, slots=True)
class AccountAudit:
    nav_cents: int
    stale: bool
    opening_exceptions: tuple[str, ...]
    closing_exceptions: tuple[str, ...]


class AuditAgent:
    def __init__(self, assets: Mapping[str, Asset], clients: tuple[Client, ...], rules: MarketRules):
        self.assets = assets
        self.rules = rules
        self._positions = {
            c.account_id: _ReplayAccount(c.cash_cents, c.mandate, c.cash_cents, {})
            for c in clients
        }
        self._prices: dict[str, int] = {}
        self.checked_fills = 0

    def _inspect(self, account: _ReplayAccount) -> tuple[int, dict[str, int]]:
        values = {symbol: self._prices[symbol] * units for symbol, units in account.shares.items()}
        nav = account.cash + sum(values.values())
        mandate = account.mandate
        excess = {"cash_floor": mandate.min_cash_bps * nav - BPS * account.cash}
        weighted = 0
        sleeves: Counter[str] = Counter()
        for symbol, value in values.items():
            asset = self.assets[symbol]
            cap = mandate.sleeve_caps_bps.get(asset.sleeve, 0)
            sleeves[asset.sleeve] += value
            weighted += asset.risk_weight_bps * value
            excess[f"position_cap/{symbol}"] = BPS * value - mandate.max_position_bps * nav
            if (
                cap <= 0 or asset.risk_tier > mandate.max_risk_tier
                or symbol in mandate.banned_symbols or asset.tags & mandate.banned_tags
            ):
                excess[f"restricted_holding/{symbol}"] = account.shares[symbol]
        for sleeve, value in sleeves.items():
            excess[f"sleeve_cap/{sleeve}"] = BPS * value - mandate.sleeve_caps_bps.get(sleeve, 0) * nav
        excess["risk_budget"] = weighted - mandate.max_risk_bps * nav
        return nav, {rule: value for rule, value in excess.items() if value > 0}

    def reconcile(
        self, session: Session, ledger: SessionLedger, record: Callable[[dict], None],
    ) -> dict[str, AccountAudit]:
        self._prices.update({symbol: quote.price_cents for symbol, quote in session.quotes.items()})
        for account_id, mandate in session.mandates.items():
            self._positions[account_id].mandate = mandate

        opening = {}
        for account_id, account in self._positions.items():
            nav, exceptions = self._inspect(account)
            stale = not account.shares.keys() <= session.quotes.keys()
            opening[account_id] = (nav, exceptions, stale)
            if not stale and nav > account.peak:
                account.peak = nav

        turnover: Counter[str] = Counter()
        volume: Counter[str] = Counter()
        ids: set[str] = set()
        for fill in ledger.fills:
            order = fill.order

            def require(condition: bool, rule: str) -> None:
                if not condition:
                    raise AuditError(f"{session.day} {order.order_id}: {rule}")

            require(order.day == session.day and order.order_id not in ids, "session/order uniqueness")
            ids.add(order.order_id)
            require(order.account_id in opening, "unknown account")
            require(order.side in ("buy", "sell") and order.quantity > 0, "invalid fill")
            quote = session.quotes.get(order.symbol)
            if quote is None:
                raise AuditError(f"{session.day} {order.order_id}: absent fill quote")
            require(not quote.halted and not opening[order.account_id][2], "stale or halted")
            require(fill.price_cents == quote.price_cents, "incorrect execution price")
            account = self._positions[order.account_id]
            mandate = account.mandate
            require(order.revision == account.revision, "stale account revision")
            notional = fill.price_cents * order.quantity
            fees, remainder = divmod(notional * self.rules.fee_bps, BPS)
            fees += bool(remainder)
            require(fill.fee_cents == fees, "fee mismatch")

            turnover[order.account_id] += notional
            volume[order.symbol] += order.quantity
            require(turnover[order.account_id] * BPS <= opening[order.account_id][0] * mandate.max_turnover_bps,
                    "account turnover limit")
            require(volume[order.symbol] * BPS <= quote.volume * self.rules.participation_bps,
                    "shared venue volume limit")

            nav_before, before = self._inspect(account)
            direction = 1 if order.side == "buy" else -1
            if direction > 0:
                require(not before, "buy with opening exposure exception")
                require(
                    nav_before >= account.peak
                    or BPS * (account.peak - nav_before) < mandate.drawdown_stop_bps * account.peak,
                    "buy during drawdown stop",
                )

            units = account.shares.get(order.symbol, 0) + direction * order.quantity
            account.cash -= direction * notional + fees
            require(account.cash >= 0 and units >= 0, "negative cash or units")
            if units:
                account.shares[order.symbol] = units
            else:
                account.shares.pop(order.symbol, None)
            account.revision += 1
            require(
                (account.cash, units, account.revision) ==
                (fill.cash_after_cents, fill.shares_after, fill.revision_after),
                "fill does not conserve cash, units and revision",
            )

            nav_after, after = self._inspect(account)
            require(nav_after > 0 and nav_before - nav_after == fees, "NAV conservation")
            improvements = 0
            for rule in before.keys() | after.keys():
                old = before.get(rule, 0)
                new = after.get(rule, 0)
                if not rule.startswith("restricted_holding/"):
                    old, new = old * nav_after, new * nav_before
                require(new <= old, f"fill worsened {rule}")
                improvements += new < old
            require(not before or improvements > 0, "fill did not remediate exposure")
            self.checked_fills += 1
            record({
                "kind": "fill", "day": session.day.isoformat(), "order_id": order.order_id,
                "account_id": order.account_id, "symbol": order.symbol, "side": order.side,
                "units": order.quantity, "price_cents": fill.price_cents, "fee_cents": fees,
                "cash_after_cents": account.cash, "units_after": units, "revision": account.revision,
            })

        if turnover != ledger.traded_cents or volume != ledger.used_volume or ledger.accounts.keys() != opening.keys():
            raise AuditError(f"{session.day}: ledger counters or account set mismatch")
        checks = {}
        for account_id, account in self._positions.items():
            current = ledger.accounts[account_id]
            if (current.cash_cents, current.shares, current.revision) != (account.cash, account.shares, account.revision):
                raise AuditError(f"{session.day} {account_id}: closing state mismatch")
            nav, closing = self._inspect(account)
            _, initial, stale = opening[account_id]
            checks[account_id] = AccountAudit(nav, stale, tuple(sorted(initial)), tuple(sorted(closing)))
        return checks

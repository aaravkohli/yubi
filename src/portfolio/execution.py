"""A simulated venue with a single atomic commit point for every order."""

from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import date
from threading import RLock
from types import MappingProxyType
from typing import Iterable, Mapping

from .compliance import ComplianceAgent, exposure
from .model import (
    Account, Asset, BPS, Client, Decision, Fill, MarketRules, Order, Session,
    fee_cents, net_asset_value,
)


@dataclass(frozen=True, slots=True)
class SessionLedger:
    accounts: Mapping[str, Account]
    traded_cents: Mapping[str, int]
    used_volume: Mapping[str, int]
    fills: tuple[Fill, ...]


class ExecutionAgent:
    def __init__(self, assets: Mapping[str, Asset], clients: Iterable[Client], rules: MarketRules):
        self._assets = MappingProxyType(dict(assets))
        self._rules = rules
        self._gate = ComplianceAgent(self._assets, rules.fee_bps)
        self._lock = RLock()
        clients = tuple(clients)
        self._accounts = {c.account_id: Account(c.cash_cents, {}) for c in clients}
        self._mandates = {c.account_id: c.mandate for c in clients}
        self._peaks = {c.account_id: c.cash_cents for c in clients}
        self._marks: dict[str, int] = {}
        self._last_day: date | None = None
        self._session: Session | None = None
        self._opening_equity: dict[str, int] = {}
        self._traded: dict[str, int] = {}
        self._volume: dict[str, int] = {}
        self._receipts: set[str] = set()
        self._fills: list[Fill] = []

    def open(self, session: Session) -> None:
        with self._lock:
            if self._session is not None or (self._last_day is not None and session.day <= self._last_day):
                raise ValueError("sessions must open once in strictly increasing order")
            if session.quotes.keys() - self._assets.keys():
                raise ValueError("session has a quote for an unknown asset")
            if session.mandates.keys() - self._accounts.keys():
                raise ValueError("session amends an unknown account")
            self._session = session
            self._last_day = session.day
            self._marks.update({symbol: quote.price_cents for symbol, quote in session.quotes.items()})
            self._mandates.update(session.mandates)
            self._opening_equity = {
                account_id: net_asset_value(account, self._marks)
                for account_id, account in self._accounts.items()
            }
            for account_id, account in self._accounts.items():
                if account.shares.keys() <= session.quotes.keys():
                    self._peaks[account_id] = max(self._peaks[account_id], self._opening_equity[account_id])
            self._traded.clear()
            self._volume.clear()
            self._receipts.clear()
            self._fills.clear()

    def account(self, account_id: str) -> Account:
        with self._lock:
            return self._accounts[account_id]

    def close(self) -> SessionLedger:
        with self._lock:
            if self._session is None:
                raise ValueError("no open session")
            self._session = None
            return SessionLedger(
                MappingProxyType(self._accounts.copy()), MappingProxyType(self._traded.copy()),
                MappingProxyType(self._volume.copy()), tuple(self._fills),
            )

    def submit(self, order: Order, *, allow_resize: bool = False) -> Decision:
        """Atomically check and fill, or return a rejection with no ledger mutation.

        A strict caller receives exactly its requested quantity or a rejection.
        The simulation scheduler can opt into a smaller, independently checked fill.
        """
        with self._lock:
            session = self._session
            if session is None or order.day != session.day:
                return Decision("inactive_session")
            if (
                type(order.order_id) is not str or not order.order_id.strip()
                or len(order.order_id) > 128 or type(order.account_id) is not str
                or type(order.symbol) is not str or order.side not in ("buy", "sell")
                or type(order.quantity) is not int or order.quantity <= 0
                or type(order.revision) is not int or order.revision < 0
            ):
                return Decision("invalid_order")
            if order.order_id in self._receipts:
                return Decision("duplicate_order")
            self._receipts.add(order.order_id)
            account = self._accounts.get(order.account_id)
            if account is None:
                return Decision("unknown_account")
            if account.revision != order.revision:
                return Decision("stale_revision")
            if order.symbol not in self._assets:
                return Decision("unknown_asset")
            if account.shares.keys() - session.quotes.keys():
                return Decision("stale_valuation")
            quote = session.quotes.get(order.symbol)
            if quote is None:
                return Decision("missing_quote")
            if quote.halted:
                return Decision("halted_asset")

            mandate = self._mandates[order.account_id]
            traded = self._traded.get(order.account_id, 0)
            used = self._volume.get(order.symbol, 0)
            available_shares = quote.volume * self._rules.participation_bps // BPS - used
            budget = self._opening_equity[order.account_id] * mandate.max_turnover_bps // BPS - traded
            quantity = order.quantity
            if quantity > available_shares:
                if not allow_resize or available_shares <= 0:
                    return Decision("venue_liquidity")
                quantity = available_shares
            if quantity * quote.price_cents > budget:
                if not allow_resize or budget < quote.price_cents:
                    return Decision("turnover_limit")
                quantity = budget // quote.price_cents

            peak = self._peaks[order.account_id]
            before = exposure(account, self._marks, self._assets, mandate)

            def review(size: int) -> tuple[str, Account | None]:
                return self._gate.review(
                    account, replace(order, quantity=size), quote.price_cents, self._marks,
                    mandate, peak, before,
                )

            reason, after = review(quantity)
            if after is None and allow_resize:
                if order.side == "buy" and reason in ("would_breach_exposure", "insufficient_cash"):
                    low, high = 1, quantity - 1
                    while low <= high:
                        size = (low + high) // 2
                        _, trial = review(size)
                        if trial is None:
                            high = size - 1
                        else:
                            quantity, after = size, trial
                            low = size + 1
                elif order.side == "sell" and reason in ("would_breach_exposure", "would_worsen_exposure"):
                    size = quantity // 2
                    while size > 0 and after is None:
                        _, after = review(size)
                        if after is not None:
                            quantity = size
                        size //= 2
            if after is None:
                return Decision(reason)

            fill = Fill(
                replace(order, quantity=quantity), quote.price_cents,
                fee_cents(quantity * quote.price_cents, self._rules.fee_bps), after.cash_cents,
                after.shares.get(order.symbol, 0), after.revision,
            )
            self._accounts[order.account_id] = after
            self._traded[order.account_id] = traded + quantity * quote.price_cents
            self._volume[order.symbol] = used + quantity
            self._fills.append(fill)
            return Decision("filled", fill)

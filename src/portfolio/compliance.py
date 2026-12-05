"""Exact pre-trade policy checks. This agent cannot write to the ledger."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Mapping

from .model import Account, Asset, BPS, Mandate, Order, drawdown_stop, fee_cents, net_asset_value


@dataclass(frozen=True, slots=True)
class Exposure:
    nav: int
    excess: dict[tuple[str, str], int]


def exposure(
    account: Account, marks: Mapping[str, int], assets: Mapping[str, Asset], mandate: Mandate
) -> Exposure:
    """Positive residuals. Prohibited positions use shares, weight limits use cents × bps."""

    nav = net_asset_value(account, marks)
    if nav <= 0:
        raise ValueError("an exposure requires positive equity")
    excess: dict[tuple[str, str], int] = {}

    def check(kind: str, key: str, residual: int) -> None:
        if residual > 0:
            excess[kind, key] = residual

    check("cash_floor", "", mandate.min_cash_bps * nav - account.cash_cents * BPS)
    sleeves: dict[str, int] = {}
    risk = 0
    for symbol, units in account.shares.items():
        asset = assets[symbol]
        value = marks[symbol] * units
        sleeves[asset.sleeve] = sleeves.get(asset.sleeve, 0) + value
        risk += value * asset.risk_weight_bps
        check("position_cap", symbol, value * BPS - mandate.max_position_bps * nav)
        if not mandate.permits(asset):
            check("restricted_holding", symbol, units)
    for sleeve, value in sleeves.items():
        check("sleeve_cap", sleeve, value * BPS - mandate.sleeve_caps_bps.get(sleeve, 0) * nav)
    check("risk_budget", "", risk - mandate.max_risk_bps * nav)
    return Exposure(nav, excess)


class ComplianceAgent:
    def __init__(self, assets: Mapping[str, Asset], fee_bps: int):
        self.assets = assets
        self.fee_bps = fee_bps

    def review(
        self, account: Account, order: Order, price: int, marks: Mapping[str, int],
        mandate: Mandate, peak: int, before: Exposure,
    ) -> tuple[str, Account | None]:
        buying = order.side == "buy"
        if buying:
            if not mandate.permits(self.assets[order.symbol]):
                return "unsuitable_asset", None
            if drawdown_stop(before.nav, peak, mandate.drawdown_stop_bps):
                return "drawdown_stop", None
            if before.excess:
                return "existing_exposure_exception", None

        owned = account.shares.get(order.symbol, 0)
        quantity_after = owned + order.quantity if buying else owned - order.quantity
        if quantity_after < 0:
            return "insufficient_units", None
        notional = order.quantity * price
        fees = fee_cents(notional, self.fee_bps)
        cash = account.cash_cents + (-notional if buying else notional) - fees
        if cash < 0:
            return "insufficient_cash", None
        if before.nav <= fees:
            return "nonpositive_equity", None

        shares = dict(account.shares)
        if quantity_after:
            shares[order.symbol] = quantity_after
        else:
            del shares[order.symbol]
        after = Account(cash, shares, account.revision + 1)
        result = exposure(after, marks, self.assets, mandate)
        improved = False
        for key in before.excess.keys() | result.excess.keys():
            new = result.excess.get(key, 0)
            old = before.excess.get(key, 0)
            if key[0] != "restricted_holding":
                # Fees shrink NAV. Compare weight-based limits by their exact resulting ratios.
                new *= before.nav
                old *= result.nav
            if new > old:
                return "would_worsen_exposure" if before.excess else "would_breach_exposure", None
            improved |= new < old
        if before.excess and not improved:
            return "no_remediation", None
        return "filled", after

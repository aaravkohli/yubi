"""Market, client, and order contracts shared by the agents."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from types import MappingProxyType
from typing import Mapping

BPS = 10_000
MAX_AMOUNT = 10**15


def integer(value: object, label: str, low: int = 0, high: int = MAX_AMOUNT) -> None:
    if type(value) is not int or not low <= value <= high:
        raise ValueError(f"{label} must be an integer in [{low}, {high}]")


def identifier(value: object, label: str) -> None:
    if type(value) is not str or not value.strip() or len(value) > 128:
        raise ValueError(f"{label} must contain 1–128 characters")


@dataclass(frozen=True, slots=True)
class Asset:
    symbol: str
    sleeve: str
    risk_tier: int
    risk_weight_bps: int
    tags: frozenset[str] = frozenset()

    def __post_init__(self) -> None:
        identifier(self.symbol, "asset symbol")
        identifier(self.sleeve, "asset sleeve")
        integer(self.risk_tier, "asset risk tier", 1, 5)
        integer(self.risk_weight_bps, "asset risk weight", 0, BPS)
        for tag in self.tags:
            identifier(tag, "asset tag")
        object.__setattr__(self, "tags", frozenset(self.tags))


@dataclass(frozen=True, slots=True)
class Quote:
    price_cents: int
    volume: int
    halted: bool = False

    def __post_init__(self) -> None:
        integer(self.price_cents, "quote price", 1)
        integer(self.volume, "quote volume")
        if type(self.halted) is not bool:
            raise ValueError("quote halted flag must be a boolean")


@dataclass(frozen=True, slots=True)
class Mandate:
    max_risk_tier: int
    max_risk_bps: int
    min_cash_bps: int
    max_position_bps: int
    sleeve_caps_bps: Mapping[str, int]
    max_turnover_bps: int
    drawdown_stop_bps: int
    rebalance_band_bps: int
    banned_tags: frozenset[str] = frozenset()
    banned_symbols: frozenset[str] = frozenset()

    def __post_init__(self) -> None:
        integer(self.max_risk_tier, "mandate max risk tier", 1, 5)
        for field in (
            "max_risk_bps", "min_cash_bps", "max_position_bps", "max_turnover_bps",
            "drawdown_stop_bps", "rebalance_band_bps",
        ):
            integer(getattr(self, field), field, 0, BPS)
        caps = dict(self.sleeve_caps_bps)
        for sleeve, cap in caps.items():
            identifier(sleeve, "mandate sleeve")
            integer(cap, f"{sleeve} cap", 0, BPS)
        object.__setattr__(self, "sleeve_caps_bps", MappingProxyType(caps))
        for field in ("banned_tags", "banned_symbols"):
            values = frozenset(getattr(self, field))
            for value in values:
                identifier(value, field)
            object.__setattr__(self, field, values)

    def permits(self, asset: Asset) -> bool:
        return (
            self.sleeve_caps_bps.get(asset.sleeve, 0) > 0
            and asset.risk_tier <= self.max_risk_tier
            and asset.symbol not in self.banned_symbols
            and self.banned_tags.isdisjoint(asset.tags)
        )


@dataclass(frozen=True, slots=True)
class Client:
    account_id: str
    cash_cents: int
    mandate: Mandate

    def __post_init__(self) -> None:
        identifier(self.account_id, "account ID")
        integer(self.cash_cents, "initial cash", 1)


@dataclass(frozen=True, slots=True)
class MarketRules:
    fee_bps: int = 5
    participation_bps: int = 1_000

    def __post_init__(self) -> None:
        integer(self.fee_bps, "fee_bps", 0, BPS)
        integer(self.participation_bps, "participation_bps", 0, BPS)


@dataclass(frozen=True, slots=True)
class Session:
    day: date
    quotes: Mapping[str, Quote]
    mandates: Mapping[str, Mandate]

    def __post_init__(self) -> None:
        if type(self.day) is not date:
            raise ValueError("session day must be a date")
        object.__setattr__(self, "quotes", MappingProxyType(dict(self.quotes)))
        object.__setattr__(self, "mandates", MappingProxyType(dict(self.mandates)))


@dataclass(frozen=True, slots=True)
class Account:
    """An immutable account view. Only the execution agent replaces these views."""

    cash_cents: int
    shares: Mapping[str, int]
    revision: int = 0

    def __post_init__(self) -> None:
        object.__setattr__(self, "shares", MappingProxyType(dict(self.shares)))


@dataclass(frozen=True, slots=True)
class Order:
    order_id: str
    account_id: str
    day: date
    revision: int
    symbol: str
    side: str
    quantity: int


@dataclass(frozen=True, slots=True)
class Fill:
    order: Order
    price_cents: int
    fee_cents: int
    cash_after_cents: int
    shares_after: int
    revision_after: int


@dataclass(frozen=True, slots=True)
class Decision:
    reason: str
    fill: Fill | None = None


def fee_cents(notional_cents: int, fee_bps: int) -> int:
    return (notional_cents * fee_bps + BPS - 1) // BPS


def net_asset_value(account: Account, marks: Mapping[str, int]) -> int:
    return account.cash_cents + sum(marks[symbol] * units for symbol, units in account.shares.items())


def drawdown_stop(nav: int, peak: int, stop_bps: int) -> bool:
    return nav < peak and (peak - nav) * BPS >= peak * stop_bps

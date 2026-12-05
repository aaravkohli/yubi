"""Strict JSON evaluation input and deterministic synthetic market paths."""

from __future__ import annotations

import json
import math
import random
from dataclasses import dataclass, fields, replace
from datetime import date, timedelta
from pathlib import Path
from types import MappingProxyType
from typing import Any, Mapping

from .model import Asset, Client, Mandate, MarketRules, Quote, Session, integer


@dataclass(frozen=True, slots=True)
class Scenario:
    assets: Mapping[str, Asset]
    clients: tuple[Client, ...]
    sessions: tuple[Session, ...]
    rules: MarketRules

    def __post_init__(self) -> None:
        if not self.assets or not self.clients or not self.sessions:
            raise ValueError("a scenario needs at least one asset, account, and session")
        if any(symbol != asset.symbol for symbol, asset in self.assets.items()):
            raise ValueError("asset mapping keys must match asset symbols")
        clients = tuple(sorted(self.clients, key=lambda client: client.account_id))
        ids = {client.account_id for client in clients}
        if len(ids) != len(clients):
            raise ValueError("duplicate account ID")
        for previous, next_session in zip(self.sessions, self.sessions[1:]):
            if next_session.day <= previous.day:
                raise ValueError("session dates must be strictly increasing")
        for session in self.sessions:
            if session.quotes.keys() - self.assets.keys() or session.mandates.keys() - ids:
                raise ValueError(f"{session.day}: unknown asset or account in session")
        object.__setattr__(self, "assets", MappingProxyType(dict(sorted(self.assets.items()))))
        object.__setattr__(self, "clients", clients)
        object.__setattr__(self, "sessions", tuple(self.sessions))


def _members(value: Any, label: str, required: set[str], optional: set[str] | None = None) -> dict:
    if not isinstance(value, dict):
        raise ValueError(f"{label} must be an object")
    if value.keys() - (required | (optional or set())) or required - value.keys():
        raise ValueError(f"{label} has missing or unknown fields")
    return value


def _array(value: Any, label: str) -> list:
    if not isinstance(value, list):
        raise ValueError(f"{label} must be an array")
    return value


def _object(value: Any, label: str) -> dict:
    if not isinstance(value, dict):
        raise ValueError(f"{label} must be an object")
    return value


def _unique(pairs: list[tuple[str, Any]]) -> dict:
    parsed = {}
    for key, value in pairs:
        if key in parsed:
            raise ValueError(f"duplicate JSON key {key!r}")
        parsed[key] = value
    return parsed


def _names(value: Any, label: str) -> frozenset[str]:
    values = _array(value, label)
    if any(type(item) is not str for item in values) or len(values) != len(set(values)):
        raise ValueError(f"{label} must contain unique strings")
    return frozenset(values)


def _mandate(value: Any) -> Mandate:
    optional = {"banned_tags", "banned_symbols"}
    keys = {field.name for field in fields(Mandate)}
    data = _members(value, "mandate", keys - optional, optional).copy()
    data["sleeve_caps_bps"] = _object(data["sleeve_caps_bps"], "sleeve_caps_bps")
    for key in optional:
        data[key] = _names(data.get(key, []), key)
    return Mandate(**data)


def load(path: Path) -> Scenario:
    document = json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=_unique)
    data = _members(document, "scenario", {"assets", "clients", "sessions"}, {"market"})
    rules = MarketRules(**_members(data.get("market", {}), "market", set(), {"fee_bps", "participation_bps"}))
    assets = {}
    for item in _array(data["assets"], "assets"):
        asset_data = _members(item, "asset", {"symbol", "sleeve", "risk_tier", "risk_weight_bps"}, {"tags"}).copy()
        asset_data["tags"] = _names(asset_data.get("tags", []), "tags")
        asset = Asset(**asset_data)
        if asset.symbol in assets:
            raise ValueError(f"duplicate symbol {asset.symbol!r}")
        assets[asset.symbol] = asset
    clients = []
    for item in _array(data["clients"], "clients"):
        row = _members(item, "client", {"account_id", "cash_cents", "mandate"})
        clients.append(Client(row["account_id"], row["cash_cents"], _mandate(row["mandate"])))
    sessions = []
    for item in _array(data["sessions"], "sessions"):
        row = _members(item, "session", {"day", "quotes"}, {"mandates"})
        day = date.fromisoformat(row["day"])
        if day.isoformat() != row["day"]:
            raise ValueError("session day must use YYYY-MM-DD")
        quotes = {
            symbol: Quote(**_members(quote, "quote", {"price_cents", "volume"}, {"halted"}))
            for symbol, quote in _object(row["quotes"], "quotes").items()
        }
        mandates = {
            account_id: _mandate(mandate)
            for account_id, mandate in _object(row.get("mandates", {}), "mandates").items()
        }
        sessions.append(Session(day, quotes, mandates))
    return Scenario(assets, tuple(clients), tuple(sessions), rules)


def _fields(value: Any) -> dict:
    result = {}
    for field in fields(value):
        item = getattr(value, field.name)
        if isinstance(item, frozenset):
            item = sorted(item)
        elif isinstance(item, Mapping):
            item = dict(item)
        result[field.name] = item
    return result


def encode(scenario: Scenario) -> dict:
    return {
        "market": _fields(scenario.rules),
        "assets": [_fields(asset) for asset in scenario.assets.values()],
        "clients": [
            {"account_id": c.account_id, "cash_cents": c.cash_cents, "mandate": _fields(c.mandate)}
            for c in scenario.clients
        ],
        "sessions": [
            {
                "day": s.day.isoformat(),
                "quotes": {symbol: _fields(quote) for symbol, quote in s.quotes.items()},
                "mandates": {key: _fields(mandate) for key, mandate in s.mandates.items()},
            }
            for s in scenario.sessions
        ],
    }


def synthetic(seed: int, count: int, days: int, stress: bool) -> Scenario:
    integer(count, "accounts", 1, 10_000)
    integer(days, "sessions", 1, 10_000)
    profile_rng = random.Random(seed)
    market_rng = random.Random(seed ^ 0x9E3779B9)
    universe = (
        ("BILL", "government", 1, 200, 10500, 0.0008, ()),
        ("GOVT", "government", 1, 750, 9800, 0.0026, ()),
        ("ILB", "government", 2, 1200, 11300, 0.004, ()),
        ("IG", "credit", 2, 2000, 10250, 0.0048, ()),
        ("MUNI", "credit", 2, 1750, 9350, 0.004, ()),
        ("HY", "credit", 3, 4600, 8650, 0.009, ()),
        ("CORE", "equity", 3, 6000, 16800, 0.013, ()),
        ("SMALL", "equity", 4, 7800, 11900, 0.018, ()),
        ("VALUE", "equity", 3, 5600, 12450, 0.011, ()),
        ("ENERGY", "equity", 4, 7800, 10250, 0.019, ("fossil",)),
        ("REIT", "real_assets", 3, 6100, 7850, 0.014, ("property",)),
        ("METAL", "real_assets", 5, 8900, 15700, 0.024, ("commodity",)),
    )
    assets = {s: Asset(s, sleeve, tier, risk, frozenset(tags)) for s, sleeve, tier, risk, _, _, tags in universe}
    previous = {s: price for s, _, _, _, price, _, _ in universe}
    clients = []
    for index in range(count):
        tier = 1 + index % 5
        caps = {
            "government": profile_rng.randint(5_500, 8_500),
            "credit": profile_rng.randint(2_800, 5_000) if tier >= 2 else 0,
            "equity": profile_rng.randint(3_000, 6_500) if tier >= 3 else 0,
            "real_assets": profile_rng.randint(1_000, 2_500) if tier >= 3 else 0,
        }
        mandate = Mandate(
            max_risk_tier=tier, max_risk_bps=600 + 1_100 * (tier - 1) + profile_rng.randint(0, 600),
            min_cash_bps=profile_rng.randint(450, 1_600), max_position_bps=profile_rng.randint(2_500, 4_000),
            sleeve_caps_bps=caps, max_turnover_bps=profile_rng.randint(1_100, 2_300),
            drawdown_stop_bps=800 + 350 * tier, rebalance_band_bps=profile_rng.randint(55, 120),
            banned_tags=frozenset(tag for tag in ("fossil", "property", "commodity") if profile_rng.random() < 0.19),
            banned_symbols=frozenset({profile_rng.choice(list(assets))}) if index % 7 == 0 else frozenset(),
        )
        clients.append(Client(f"client-{index + 1:05d}", profile_rng.randint(2_500_000, 25_000_000), mandate))

    sessions = []
    day = date(2024, 1, 2)
    for index in range(days):
        while day.weekday() >= 5:
            day += timedelta(days=1)
        phase = index % 113
        shock = stress and phase in (36, 37, 38, 39, 81)
        common = market_rng.gauss(0, 0.006)
        if shock:
            common += 0.115 if phase == 81 else -0.07
        quotes = {}
        for symbol, _, tier, _, _, volatility, _ in universe:
            daily_return = 0.00012 + 0.00004 * tier + common * (tier - 0.4) / 3
            daily_return += market_rng.gauss(0, volatility * (2.0 if shock else 1.0))
            price = max(1, round(previous[symbol] * math.exp(daily_return)))
            previous[symbol] = price
            volume = market_rng.randint(75_000, 350_000)
            halted = stress and (market_rng.random() < 0.012 or (shock and tier >= 3 and market_rng.random() < 0.18))
            if stress and (shock or phase in (40, 41, 42)):
                volume //= 25
            if not stress or market_rng.random() >= 0.014:
                quotes[symbol] = Quote(price, volume, halted)
        amendments = {}
        if stress and phase in (45, 88):
            for client in clients:
                if client.mandate.max_risk_tier >= 3:
                    amendments[client.account_id] = replace(
                        client.mandate, max_risk_tier=max(1, client.mandate.max_risk_tier - 1),
                        banned_symbols=client.mandate.banned_symbols | {"CORE"},
                    ) if phase == 45 else client.mandate
        sessions.append(Session(day, quotes, amendments))
        day += timedelta(days=1)
    return Scenario(assets, tuple(clients), tuple(sessions), MarketRules())

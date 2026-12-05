"""Causal market signals and cash-buffered client allocation agents."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Mapping

from .compliance import exposure
from .model import Account, Asset, BPS, Mandate, Session, drawdown_stop


@dataclass(slots=True)
class _Signal:
    day_index: int
    price: int
    mean: float = 0.0
    magnitude: float = 0.0


class MarketAgent:
    def __init__(self):
        self._signals: dict[str, _Signal] = {}
        self._day_index = 0
        self.marks: dict[str, int] = {}

    def prices(self, session: Session) -> None:
        self.marks.update({symbol: quote.price_cents for symbol, quote in session.quotes.items()})

    def scores(self) -> dict[str, float]:
        return {
            symbol: max(-0.7, min(0.7, 0.4 * signal.mean / max(0.0025, signal.magnitude)))
            for symbol, signal in self._signals.items()
        }

    def observe(self, session: Session) -> None:
        for symbol, quote in session.quotes.items():
            old = self._signals.get(symbol)
            if old is None:
                self._signals[symbol] = _Signal(self._day_index, quote.price_cents)
                continue
            if self._day_index == old.day_index + 1:
                change = max(-0.35, min(0.35, quote.price_cents / old.price - 1))
                old.mean = 0.88 * old.mean + 0.12 * change
                old.magnitude = 0.88 * old.magnitude + 0.12 * abs(change)
            else:
                old.mean *= 0.5
                old.magnitude *= 0.5
            old.price, old.day_index = quote.price_cents, self._day_index
        self._day_index += 1


class AllocationAgent:
    def __init__(self, assets: Mapping[str, Asset]):
        self.assets = assets

    def _weights(self, mandate: Mandate, scores: Mapping[str, float], session: Session) -> dict[str, int]:
        candidates = {
            symbol: (1 + scores.get(symbol, 0)) / (1 + self.assets[symbol].risk_weight_bps / BPS)
            for symbol, quote in session.quotes.items()
            if not quote.halted and quote.volume > 0 and mandate.permits(self.assets[symbol])
        }
        weights = dict.fromkeys(candidates, 0)
        # Leave headroom for price moves, round-lot sizing, and transaction fees.
        cash_buffer = min(500, 100 + 2 * mandate.rebalance_band_bps)
        remaining = max(0, BPS - mandate.min_cash_bps - cash_buffer)
        sleeve_remaining = {sleeve: cap * 90 // 100 for sleeve, cap in mandate.sleeve_caps_bps.items()}
        max_position = mandate.max_position_bps * 90 // 100
        risk_remaining = mandate.max_risk_bps * BPS * 90 // 100
        ranked = sorted(candidates, key=lambda symbol: (-candidates[symbol], symbol))
        while remaining and ranked:
            total_score = sum(candidates[symbol] for symbol in ranked)
            unallocated = remaining
            active = []
            for symbol in ranked:
                asset = self.assets[symbol]
                risk_cap = risk_remaining // asset.risk_weight_bps if asset.risk_weight_bps else BPS
                room = min(max_position - weights[symbol], sleeve_remaining[asset.sleeve], risk_cap)
                if room <= 0:
                    continue
                allocation = min(remaining, room, max(1, int(unallocated * candidates[symbol] / total_score)))
                weights[symbol] += allocation
                sleeve_remaining[asset.sleeve] -= allocation
                risk_remaining -= allocation * asset.risk_weight_bps
                remaining -= allocation
                if allocation < room:
                    active.append(symbol)
                if not remaining:
                    break
            ranked = active
        return weights

    def intents(
        self, account: Account, mandate: Mandate, peak: int, marks: Mapping[str, int],
        scores: Mapping[str, float], session: Session,
    ) -> list[tuple[str, str, int]]:
        if account.shares.keys() - session.quotes.keys():
            return []
        opening = exposure(account, marks, self.assets, mandate)
        nav = opening.nav
        sell_only = drawdown_stop(nav, peak, mandate.drawdown_stop_bps)
        weights = {} if sell_only else self._weights(mandate, scores, session)
        changes = []
        for symbol in sorted(weights.keys() | account.shares.keys()):
            quote = session.quotes[symbol]
            if quote.halted or quote.volume == 0:
                continue
            have = account.shares.get(symbol, 0)
            target = nav * weights.get(symbol, 0) // (BPS * quote.price_cents)
            delta = target - have
            asset = self.assets[symbol]
            remediating = (
                ("cash_floor", "") in opening.excess
                or ("position_cap", symbol) in opening.excess
                or ("sleeve_cap", asset.sleeve) in opening.excess
                or ("risk_budget", "") in opening.excess and asset.risk_weight_bps > 0
            )
            if opening.excess:
                if remediating and have:
                    delta = min(delta, -max(1, have // 10))
                if delta > 0:
                    continue
            forced_exit = sell_only or remediating or not mandate.permits(asset)
            if not delta or (not forced_exit and abs(delta) * quote.price_cents * BPS <= nav * mandate.rebalance_band_bps):
                continue
            changes.append((symbol, "buy" if delta > 0 else "sell", abs(delta)))
        # Sell restricted holdings first, then trade larger orders ahead of smaller ones.
        return sorted(changes, key=lambda item: (
            item[1] == "buy", mandate.permits(self.assets[item[0]]),
            -item[2] * marks[item[0]], item[0],
        ))

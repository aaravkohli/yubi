"""Deterministic agent scheduling, audit journal, and evaluation metrics."""

from __future__ import annotations

import hashlib
import json
import math
from collections import Counter
from dataclasses import dataclass
from statistics import mean, stdev
from time import perf_counter
from typing import Callable

from .audit import AuditAgent
from .execution import ExecutionAgent
from .model import Order, net_asset_value
from .scenario import Scenario, encode
from .strategy import AllocationAgent, MarketAgent


def json_line(value: dict) -> str:
    return json.dumps(value, ensure_ascii=True, sort_keys=True, separators=(",", ":"), allow_nan=False) + "\n"


@dataclass(slots=True)
class _Progress:
    initial: int
    previous: int
    peak: int
    drawdown: float = 0.0
    fills: int = 0
    fees: int = 0
    stale_sessions: int = 0
    exception_sessions: int = 0

    def close(self, nav: int) -> None:
        self.peak = max(self.peak, nav)
        self.previous = nav
        self.drawdown = max(self.drawdown, (self.peak - nav) / self.peak)


def simulate(
    scenario: Scenario, journal: Callable[[str], None] | None = None, *, per_account: bool = False,
) -> dict:
    started = perf_counter()
    venue = ExecutionAgent(scenario.assets, scenario.clients, scenario.rules)
    market = MarketAgent()
    allocator = AllocationAgent(scenario.assets)
    auditor = AuditAgent(scenario.assets, scenario.clients, scenario.rules)
    progress = {c.account_id: _Progress(c.cash_cents, c.cash_cents, c.cash_cents) for c in scenario.clients}
    ids = tuple(progress)
    mandates = {c.account_id: c.mandate for c in scenario.clients}
    marked_peaks = {c.account_id: c.cash_cents for c in scenario.clients}
    initial = sum(p.initial for p in progress.values())
    aggregate = _Progress(initial, initial, initial)
    rejections: Counter[str] = Counter()
    closing_reasons: Counter[str] = Counter()
    fees = traded = ending_exception_days = opening_exception_days = stale_days = 0
    returns: list[float] = []
    timings: list[float] = []
    fingerprint = hashlib.sha256()
    digest = hashlib.sha256(json_line(encode(scenario)).encode("utf-8")).hexdigest()

    def record(event: dict) -> None:
        line = json_line(event)
        fingerprint.update(line.encode("utf-8"))
        if journal is not None:
            journal(line)

    record({"kind": "run", "schema": 1, "scenario_sha256": digest, "accounts": len(ids),
            "sessions": len(scenario.sessions)})
    for index, session in enumerate(scenario.sessions):
        tick = perf_counter()
        market.prices(session)
        scores = market.scores()
        mandates.update(session.mandates)
        venue.open(session)
        offset = index % len(ids)
        for position in range(len(ids)):
            account_number = (position + offset) % len(ids)
            account_id = ids[account_number]
            account = venue.account(account_id)
            if account.shares.keys() - session.quotes.keys():
                continue
            nav = net_asset_value(account, market.marks)
            marked_peaks[account_id] = max(marked_peaks[account_id], nav)
            intents = allocator.intents(
                account, mandates[account_id], marked_peaks[account_id], market.marks, scores, session,
            )
            revision = account.revision
            for sequence, (symbol, side, units) in enumerate(intents, start=1):
                order = Order(
                    f"{account_number}:{sequence}", account_id, session.day, revision, symbol, side, units,
                )
                decision = venue.submit(order, allow_resize=True)
                if decision.fill is None:
                    rejections[decision.reason] += 1
                else:
                    revision = decision.fill.revision_after

        ledger = venue.close()
        accounts = auditor.reconcile(session, ledger, record)
        day_nav = 0
        stale_accounts = []
        exceptions = {}
        for account_id, audit in accounts.items():
            day_nav += audit.nav_cents
            status = progress[account_id]
            status.close(audit.nav_cents)
            if audit.stale:
                status.stale_sessions += 1
                stale_accounts.append(account_id)
            if audit.opening_exceptions:
                opening_exception_days += 1
            if audit.closing_exceptions:
                status.exception_sessions += 1
                ending_exception_days += 1
                closing_reasons.update(rule.split("/", 1)[0] for rule in audit.closing_exceptions)
            if audit.opening_exceptions or audit.closing_exceptions:
                exceptions[account_id] = {"open": audit.opening_exceptions, "close": audit.closing_exceptions}
        for fill in ledger.fills:
            status = progress[fill.order.account_id]
            status.fills += 1
            status.fees += fill.fee_cents
            fees += fill.fee_cents
        traded += sum(ledger.traded_cents.values())
        stale_days += len(stale_accounts)
        returns.append((day_nav - aggregate.previous) / aggregate.previous)
        aggregate.close(day_nav)
        record({"kind": "close", "day": session.day.isoformat(), "nav_cents": day_nav,
                "stale_accounts": stale_accounts, "exposure_exceptions": exceptions, "fills": len(ledger.fills)})
        market.observe(session)
        timings.append((perf_counter() - tick) * 1_000)

    count = len(scenario.sessions)
    std = stdev(returns) if count > 1 else 0
    duration = perf_counter() - started
    timings.sort()
    summary = {
        "accounts": len(ids),
        "sessions": count,
        "account_sessions": len(ids) * count,
        "first_session": scenario.sessions[0].day.isoformat(),
        "last_session": scenario.sessions[-1].day.isoformat(),
        "scenario_sha256": digest,
        "audit_sha256": fingerprint.hexdigest(),
        "compliance_breaches_from_fills": 0,
        "executed_unsuitable_trades": 0,
        "fills": auditor.checked_fills,
        "rejected_orders": sum(rejections.values()),
        "rejections_by_reason": dict(rejections),
        "opening_exposure_exception_account_sessions": opening_exception_days,
        "closing_exposure_exception_account_sessions": ending_exception_days,
        "closing_exceptions_by_rule": dict(closing_reasons),
        "stale_valuation_account_sessions": stale_days,
        "initial_nav_cents": initial,
        "ending_nav_cents": aggregate.previous,
        "total_return_pct": round(100 * (aggregate.previous - initial) / initial, 4),
        "cash_baseline_return_pct": 0.0,
        "annualized_sharpe_zero_rate": round(math.sqrt(252) * mean(returns) / std, 4) if std else None,
        "aggregate_max_drawdown_pct": round(100 * aggregate.drawdown, 4),
        "worst_account_drawdown_pct": round(100 * max(p.drawdown for p in progress.values()), 4),
        "traded_notional_cents": traded,
        "fees_cents": fees,
        "elapsed_seconds": round(duration, 5),
        "account_sessions_per_second": round(len(ids) * count / duration, 1),
        "session_latency_ms": {
            "p50": round(timings[math.ceil(count * 0.50) - 1], 3),
            "p95": round(timings[math.ceil(count * 0.95) - 1], 3),
            "p99": round(timings[math.ceil(count * 0.99) - 1], 3),
        },
    }
    if per_account:
        summary["account_results"] = {
            account_id: {
                "ending_nav_cents": p.previous,
                "ending_cash_cents": ledger.accounts[account_id].cash_cents,
                "ending_shares": dict(ledger.accounts[account_id].shares),
                "return_pct": round(100 * (p.previous - p.initial) / p.initial, 4),
                "max_drawdown_pct": round(100 * p.drawdown, 4),
                "fills": p.fills,
                "fees_cents": p.fees,
                "stale_sessions": p.stale_sessions,
                "exposure_exception_sessions": p.exception_sessions,
            }
            for account_id, p in progress.items()
        }
    return summary

"""Reproducible baseline, stress and ten-times account-scale experiments."""

from __future__ import annotations

import argparse
import json
import platform
from statistics import median
from time import perf_counter

from .engine import simulate
from .scenario import synthetic


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seeds", type=int, nargs="+", default=[7, 19, 43])
    parser.add_argument("--sessions", type=int, default=504)
    parser.add_argument("--scale", action="store_true", help="also run seed 7 with 500 accounts")
    args = parser.parse_args()
    experiments = [("baseline", 50, False), ("stress", 50, True)]
    if args.scale:
        experiments.append(("scale", 500, False))
    rows = {}
    for name, account_count, stress in experiments:
        runs = []
        for seed in args.seeds if name != "scale" else [7]:
            start = perf_counter()
            result = simulate(synthetic(seed, account_count, args.sessions, stress))
            runs.append({
                "seed": seed,
                "end_to_end_seconds": round(perf_counter() - start, 4),
                "account_sessions_per_second": result["account_sessions_per_second"],
                "session_p95_ms": result["session_latency_ms"]["p95"],
                "fills": result["fills"],
                "compliance_breaches_from_fills": result["compliance_breaches_from_fills"],
                "executed_unsuitable_trades": result["executed_unsuitable_trades"],
                "opening_exception_account_sessions": result["opening_exposure_exception_account_sessions"],
                "closing_exception_account_sessions": result["closing_exposure_exception_account_sessions"],
                "stale_account_sessions": result["stale_valuation_account_sessions"],
                "return_pct": result["total_return_pct"],
                "max_drawdown_pct": result["aggregate_max_drawdown_pct"],
                "annualized_sharpe": result["annualized_sharpe_zero_rate"],
                "audit_sha256": result["audit_sha256"],
            })
        rows[name] = {
            "accounts": account_count,
            "sessions": args.sessions,
            "runs": runs,
            "median_end_to_end_seconds": median(r["end_to_end_seconds"] for r in runs),
            "median_session_p95_ms": median(r["session_p95_ms"] for r in runs),
        }
    print(json.dumps({
        "platform": platform.platform(),
        "python": platform.python_version(),
        "cash_benchmark_return_pct": 0.0,
        "experiments": rows,
    }, indent=2, allow_nan=False))


if __name__ == "__main__":
    main()

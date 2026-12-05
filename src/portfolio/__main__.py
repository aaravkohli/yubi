"""Command line entry point for simulation and scenario generation."""

from __future__ import annotations

import argparse
import json
import sys
from contextlib import ExitStack
from pathlib import Path

from .audit import AuditError
from .dashboard import run_book, write_dashboard
from .engine import simulate
from .scenario import encode, load, synthetic


def _generation_arguments(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--seed", type=int, default=7)
    parser.add_argument("--accounts", type=int, default=50)
    parser.add_argument("--sessions", type=int, default=504)
    parser.add_argument("--stress", action="store_true", help="enable shocks, halts, and mandate changes")


def _write(value: dict, path: Path | None) -> None:
    output = json.dumps(value, indent=2, sort_keys=True, allow_nan=False) + "\n"
    if path is None:
        sys.stdout.write(output)
    else:
        path.write_text(output, encoding="utf-8")


def main() -> int:
    parser = argparse.ArgumentParser(prog="python -m portfolio", description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    run = commands.add_parser("run", help="run the simulated portfolio agents and reconcile their fills")
    _generation_arguments(run)
    run.add_argument("--dashboard", type=Path, help="write an offline interactive HTML report")
    run.add_argument("--input", type=Path, help="read an evaluation scenario from JSON")
    logs = run.add_mutually_exclusive_group()
    logs.add_argument("--audit", type=Path, help="write canonical audit JSON Lines")
    logs.add_argument("--verify-audit", type=Path, help="check an audit JSONL file against deterministic replay")
    run.add_argument("--output", type=Path, help="write the summary JSON instead of stdout")
    run.add_argument("--per-account", action="store_true", help="add individual account results to the summary")
    generate = commands.add_parser("generate", help="emit synthetic evaluation input as JSON")
    _generation_arguments(generate)
    generate.add_argument("--output", type=Path, help="write the scenario JSON instead of stdout")
    args = parser.parse_args()

    try:
        if args.command == "generate":
            _write(encode(synthetic(args.seed, args.accounts, args.sessions, args.stress)), args.output)
            return 0
        if args.input and (args.stress or args.seed != 7 or args.accounts != 50 or args.sessions != 504):
            parser.error("--input cannot be combined with synthetic scenario settings")
        paths = [p.resolve() for p in (args.input, args.audit, args.verify_audit, args.output, args.dashboard) if p is not None]
        if len(paths) != len(set(paths)):
            parser.error("scenario, audit, dashboard, and summary paths must be distinct")

        scenario = load(args.input) if args.input else synthetic(args.seed, args.accounts, args.sessions, args.stress)
        with ExitStack() as stack:
            record = None
            replay = None
            if args.audit:
                record = stack.enter_context(args.audit.open("w", encoding="utf-8", newline="\n")).write
            if args.verify_audit:
                replay = stack.enter_context(args.verify_audit.open(encoding="utf-8", newline=""))
                line_number = 0

                def record(line: str) -> None:
                    nonlocal line_number
                    line_number += 1
                    if replay.readline() != line:
                        raise AuditError(f"audit mismatch on line {line_number}")

            if args.dashboard:
                primary = run_book(scenario, record)
                result = primary["summary"].copy()
                if not args.per_account:
                    result.pop("account_results")
            else:
                result = simulate(scenario, record, per_account=args.per_account)
            if replay is not None and replay.readline():
                raise AuditError("audit has extra records after the final session")
        if args.dashboard:
            if args.input:
                runs = {"Evaluation input": primary}
            else:
                name, other = ("Stress", "Baseline") if args.stress else ("Baseline", "Stress")
                comparison = synthetic(args.seed, args.accounts, args.sessions, not args.stress)
                runs = {name: primary, other: run_book(comparison)}
            write_dashboard(args.dashboard, None if args.input else args.seed, runs)
        _write(result, args.output)
        return 0
    except (AuditError, TypeError, ValueError, OSError) as error:
        print(f"portfolio: {error}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())

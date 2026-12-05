"""Build an offline dashboard from two independently audited simulations."""

import json
from collections.abc import Callable
from pathlib import Path

from .engine import simulate
from .scenario import Scenario


def run_book(scenario: Scenario, journal: Callable[[str], None] | None = None) -> dict:
    closes = []

    def collect(line: str) -> None:
        if journal is not None:
            journal(line)
        event = json.loads(line)
        if event["kind"] == "close":
            closes.append(event)

    summary = simulate(scenario, collect, per_account=True)
    return {"summary": summary, "closes": closes}


def write_dashboard(path: Path, seed: int | None, runs: dict) -> None:
    payload = json.dumps({"seed": seed, "runs": runs}, separators=(",", ":"), allow_nan=False)
    assets = Path(__file__).with_name("ui")
    page = (assets / "dashboard.html").read_text(encoding="utf-8")
    page = page.replace("/* STYLES */", (assets / "dashboard.css").read_text(encoding="utf-8"))
    page = page.replace("/* SCRIPT */", (assets / "dashboard.js").read_text(encoding="utf-8"))
    path.write_text(page.replace("/* DATA */", payload.replace("<", r"\u003c")), encoding="utf-8")

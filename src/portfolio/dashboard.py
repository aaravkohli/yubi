"""Build an offline dashboard from two independently audited simulations."""

import json
from collections.abc import Callable
from pathlib import Path

from .engine import simulate
from .scenario import Scenario


def run_book(scenario: Scenario, journal: Callable[[str], None] | None = None) -> dict:
    closes = []
    fills = []

    def collect(line: str) -> None:
        if journal is not None:
            journal(line)
        event = json.loads(line)
        if event["kind"] == "close":
            closes.append(event)
        elif event["kind"] == "fill":
            fills.append(event)

    summary = simulate(scenario, collect, per_account=True)
    last_quotes = {}
    for session in scenario.sessions:
        for symbol, quote in session.quotes.items():
            last_quotes[symbol] = {"price_cents": quote.price_cents, "day": session.day.isoformat()}
    instruments = {
        symbol: {"sleeve": asset.sleeve, "risk_tier": asset.risk_tier, "mark": last_quotes.get(symbol)}
        for symbol, asset in scenario.assets.items()
    }
    return {"summary": summary, "closes": closes, "fills": fills, "instruments": instruments}


def write_dashboard(path: Path, seed: int | None, runs: dict) -> None:
    payload = json.dumps({"seed": seed, "runs": runs}, separators=(",", ":"), allow_nan=False)
    assets = Path(__file__).with_name("ui")
    page = (assets / "dashboard.html").read_text(encoding="utf-8")
    page = page.replace("/* STYLES */", (assets / "dashboard.css").read_text(encoding="utf-8"))
    page = page.replace("/* SCRIPT */", (assets / "dashboard.js").read_text(encoding="utf-8"))
    path.write_text(page.replace("/* DATA */", payload.replace("<", r"\u003c")), encoding="utf-8")

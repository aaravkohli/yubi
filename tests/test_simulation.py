from dataclasses import replace
from datetime import date, timedelta
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

from portfolio.engine import simulate
from portfolio.model import Asset, Client, Mandate, MarketRules, Quote, Session
from portfolio.scenario import Scenario, encode, load, synthetic
from portfolio.strategy import MarketAgent


class SimulationTests(unittest.TestCase):
    def test_two_year_fifty_account_full_run(self):
        result = simulate(synthetic(7, 50, 504, False), per_account=True)
        self.assertEqual(result["account_sessions"], 25_200)
        self.assertEqual(result["compliance_breaches_from_fills"], 0)
        self.assertEqual(result["executed_unsuitable_trades"], 0)
        self.assertEqual(result["closing_exposure_exception_account_sessions"], 0)
        accounts = result["account_results"]
        self.assertEqual(len(accounts), 50)
        self.assertTrue(all(p["fills"] > 0 and p["ending_cash_cents"] >= 0 for p in accounts.values()))
        self.assertEqual(sum(p["fills"] for p in accounts.values()), result["fills"])
        self.assertEqual(sum(p["fees_cents"] for p in accounts.values()), result["fees_cents"])
        self.assertEqual(sum(p["ending_nav_cents"] for p in accounts.values()), result["ending_nav_cents"])

    def test_stress_regimes_remain_auditable_and_reproducible(self):
        scenario = synthetic(19, 50, 120, True)
        first = simulate(scenario)
        second = simulate(scenario)
        self.assertEqual(first["audit_sha256"], second["audit_sha256"])
        self.assertGreater(first["fills"], 100)
        self.assertGreater(first["stale_valuation_account_sessions"], 0)
        self.assertGreater(first["opening_exposure_exception_account_sessions"], 0)
        self.assertEqual(first["compliance_breaches_from_fills"], 0)
        self.assertEqual(first["executed_unsuitable_trades"], 0)

    def test_unseen_symbol_and_policy_change_without_sample_names(self):
        day = date(2025, 6, 1)
        asset = Asset("custom", "arbitrary-sleeve", 1, 100, frozenset({"policy-tag"}))
        mandate = Mandate(1, 500, 500, 6_000, {asset.sleeve: 7_000}, 10_000, 10_000, 0)
        blocked = replace(mandate, banned_tags={"policy-tag"})
        sessions = (
            Session(day, {asset.symbol: Quote(100, 1_000)}, {}),
            Session(day + timedelta(days=1), {asset.symbol: Quote(100, 1_000, halted=True)}, {"outside-sample": blocked}),
            Session(day + timedelta(days=2), {asset.symbol: Quote(100, 1_000)}, {}),
        )
        scenario = Scenario({asset.symbol: asset}, (Client("outside-sample", 10_000, mandate),), sessions, MarketRules())
        result = simulate(scenario, per_account=True)
        self.assertEqual(result["fills"], 2)
        self.assertEqual(result["opening_exposure_exception_account_sessions"], 2)
        self.assertEqual(result["closing_exposure_exception_account_sessions"], 1)
        self.assertEqual(result["account_results"]["outside-sample"]["ending_shares"], {})
        self.assertEqual(result["executed_unsuitable_trades"], 0)

    def test_current_quote_cannot_change_same_session_signal(self):
        market = MarketAgent()
        day = date(2025, 1, 1)
        first = Session(day, {"alpha": Quote(100, 100)}, {})
        next_day = Session(day + timedelta(days=1), {"alpha": Quote(250, 100)}, {})
        market.prices(first)
        self.assertEqual(market.scores(), {})
        market.observe(first)
        market.prices(next_day)
        self.assertEqual(market.scores()["alpha"], 0)
        market.observe(next_day)
        self.assertGreater(market.scores()["alpha"], 0)

    def test_serialization_and_strict_input_validation(self):
        original = synthetic(22, 4, 6, True)
        with TemporaryDirectory() as directory:
            path = Path(directory) / "input.json"
            data = encode(original)
            path.write_text(json.dumps(data), encoding="utf-8")
            loaded = load(path)
            self.assertEqual(loaded, original)
            self.assertEqual(simulate(loaded)["audit_sha256"], simulate(original)["audit_sha256"])

            data["sessions"][0]["quotes"]["BILL"]["price_cents"] = False
            path.write_text(json.dumps(data), encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "quote price"):
                load(path)
            path.write_text('{"assets": [], "assets": []}', encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "duplicate JSON key"):
                load(path)

    def test_cli_verifies_journal_and_rejects_altered_record(self):
        with TemporaryDirectory() as directory:
            audit = Path(directory) / "audit.jsonl"
            args = [sys.executable, "-m", "portfolio", "run", "--accounts", "2", "--sessions", "3"]
            run = subprocess.run([*args, "--audit", str(audit)], capture_output=True, text=True, check=True)
            verified = subprocess.run([*args, "--verify-audit", str(audit)], capture_output=True, text=True, check=True)
            self.assertEqual(json.loads(run.stdout)["audit_sha256"], json.loads(verified.stdout)["audit_sha256"])
            audit.write_text(audit.read_text(encoding="utf-8") + '{"kind":"extra"}\n', encoding="utf-8")
            invalid = subprocess.run([*args, "--verify-audit", str(audit)], capture_output=True, text=True)
            self.assertEqual(invalid.returncode, 2)
            self.assertIn("extra records", invalid.stderr)


if __name__ == "__main__":
    unittest.main()

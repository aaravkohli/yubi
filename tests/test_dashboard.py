import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

from portfolio.scenario import encode, synthetic


def dashboard_payload(path):
    page = path.read_text(encoding="utf-8")
    start = '<script id="data" type="application/json">'
    return json.loads(page.split(start, 1)[1].split("</script>", 1)[0])


class DashboardTests(unittest.TestCase):
    def test_primary_run_matches_cli_and_audit(self):
        with TemporaryDirectory() as directory:
            report = Path(directory) / "report.html"
            journal = Path(directory) / "audit.jsonl"
            args = [sys.executable, "-m", "portfolio", "run", "--stress", "--sessions", "3",
                    "--accounts", "4", "--per-account"]
            output = subprocess.check_output([*args, "--audit", str(journal), "--dashboard", str(report)])
            runs = dashboard_payload(report)["runs"]
            self.assertEqual(list(runs), ["Stress", "Baseline"])
            self.assertEqual(runs["Stress"]["summary"], json.loads(output))
            events = list(map(json.loads, journal.read_text().splitlines()))
            book = runs["Stress"]
            self.assertEqual(book["fills"], [event for event in events if event["kind"] == "fill"])
            self.assertEqual(sum(fill["fee_cents"] for fill in book["fills"]), book["summary"]["fees_cents"])
            positions = book["instruments"]
            accounts = book["summary"]["account_results"].values()
            marked_value = sum(a["ending_cash_cents"] + sum(
                units * positions[symbol]["mark"]["price_cents"] for symbol, units in a["ending_shares"].items()
            ) for a in accounts)
            self.assertEqual(marked_value, book["summary"]["ending_nav_cents"])
            self.assertEqual(runs["Stress"]["closes"], [event for event in events if event["kind"] == "close"])
            replay = subprocess.check_output([*args, "--verify-audit", str(journal)])
            self.assertEqual(json.loads(replay)["audit_sha256"], runs["Stress"]["summary"]["audit_sha256"])

    def test_custom_single_session_and_output_collision(self):
        with TemporaryDirectory() as directory:
            source = Path(directory) / "scenario.json"
            report = Path(directory) / "report.html"
            scenario = encode(synthetic(47, 1, 1, False))
            scenario["clients"][0]["account_id"] = "Account <A>"
            original = json.dumps(scenario)
            source.write_text(original)
            args = [sys.executable, "-m", "portfolio", "run", "--input", str(source)]
            summary = json.loads(subprocess.check_output([*args, "--dashboard", str(report)]))
            data = dashboard_payload(report)
            self.assertIsNone(data["seed"])
            self.assertEqual(list(data["runs"]), ["Evaluation input"])
            book = data["runs"]["Evaluation input"]
            self.assertEqual(book["closes"][0]["nav_cents"], summary["ending_nav_cents"])
            self.assertIn("Account <A>", book["summary"]["account_results"])
            self.assertNotIn("account_results", summary)
            result = subprocess.run([*args, "--dashboard", str(source)], capture_output=True)
            self.assertEqual(result.returncode, 2)
            self.assertEqual(source.read_text(), original)

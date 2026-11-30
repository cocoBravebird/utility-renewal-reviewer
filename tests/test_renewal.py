import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest


ROOT = Path(__file__).resolve().parents[1]


class RenewalTests(unittest.TestCase):
    def run_tool(self, offer="examples/offer.json", env=None):
        return subprocess.run(
            [sys.executable, "renewal.py", "examples/baseline.json", offer, "--no-model"],
            text=True, capture_output=True, env=env, cwd=ROOT, check=False,
        )

    def test_exact_comparison_and_missing_fee(self):
        result = self.run_tool()
        self.assertEqual(result.returncode, 0)
        report = json.loads(result.stdout)
        self.assertEqual(report["current_annual_gbp"], "1173.45")
        cheap, flexible = report["offers_by_energy_cost"]
        self.assertEqual(cheap["estimated_annual_gbp"], "1102.15")
        self.assertEqual(cheap["first_year_if_switching_now_gbp"], "1142.15")
        self.assertEqual(cheap["difference_before_exit_fees_gbp"], "71.30")
        self.assertIsNone(flexible["new_plan_exit_fee_gbp"])
        self.assertEqual(report["external_actions"], 0)

    def test_css_property_whitespace_does_not_include_hidden_offer(self):
        for style in ("display:none", "display : none", "visibility : hidden"):
            with self.subTest(style=style), TemporaryDirectory() as directory:
                offer = Path(directory) / "offer.html"
                offer.write_text(
                    "<table><tr><th>Plan</th><th>Unit rate</th><th>Standing charge</th>"
                    "<th>Estimated year</th></tr>"
                    f'<tr style="{style}"><td>Hidden</td><td>1p/kWh</td><td>1p/day</td><td>£10</td></tr>'
                    "<tr><td>Visible</td><td>22.9p/kWh</td><td>51p/day</td><td>£1,228</td></tr></table>",
                    encoding="utf-8",
                )
                result = self.run_tool(str(offer))
                self.assertEqual(result.returncode, 0, result.stderr)
                report = json.loads(result.stdout)
                self.assertEqual([plan["name"] for plan in report["offers_by_energy_cost"]], ["Visible"])
                self.assertEqual(report["ignored_html_regions"], 1)

    def test_halt_precedes_data_read(self):
        result = self.run_tool("missing.json", dict(os.environ, RENEWAL_STOP="1"))
        self.assertEqual(result.returncode, 130)
        self.assertEqual(result.stdout, "")
        self.assertEqual(json.loads(result.stderr)["stage"], "before_input")

    def test_missing_input_produces_no_comparison(self):
        result = self.run_tool("missing.json")
        self.assertEqual(result.returncode, 2)
        self.assertEqual(result.stdout, "")
        self.assertEqual(json.loads(result.stderr)["event"], "input_rejected")


if __name__ == "__main__":
    unittest.main()

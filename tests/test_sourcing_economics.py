import copy
from decimal import Decimal
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from scripts import sourcing_economics as se

ROOT = Path(__file__).resolve().parents[1]


def fixture(currency="RUB"):
    return {
        "id": "fixture",
        "as_of": "2026-12-19",
        "quantity": 10,
        "quote": {
            "currency": currency, "unit_price": "100", "moq": 10,
            "quantity_min": 10, "quantity_max": 15, "observed_at": "2026-12-18",
            "source_url": "https://example.com/supplier", "match_status": "exact_verified",
            "price_basis": "published_tier",
        },
        "sale": {"price_rub": 500, "source_url": "https://example.com/sale",
                 "price_basis": "observed_unconditional", "observed_at": "2026-12-19"},
        "import_lot_rub": {
            "international_freight": 200, "insurance": 10, "customs_duty": 50,
            "nonrecoverable_import_taxes": 20, "recoverable_import_taxes_cash": 100,
            "brokerage": 20, "certification": 50, "domestic_inbound": 50, "other": 0,
        },
        "selling_per_unit_rub": {"fulfillment": 20, "advertising": 10, "returns": 10, "taxes": 5, "other": 5},
        "selling_percent": {"commission": 10, "taxes": 5},
        "fixed_launch_rub": 250,
        "operating_reserve_rub": 200,
        "returns_basis": "Synthetic net allowance for lost return handling and damaged goods.",
    }


class EconomicsTests(unittest.TestCase):
    def test_exact_hand_calculation(self):
        # Lot goods 1000, landed expense 1400, separately refundable cash 100.
        # Sales expense = 125, contribution = 235, fixed = 250, profit = 2100.
        m = se.calculate(fixture())["metrics"]
        self.assertEqual(m["goods_lot_rub"], "1000.00")
        self.assertEqual(m["landed_lot_rub"], "1400.00")
        self.assertEqual(m["landed_unit_rub"], "140.00")
        self.assertEqual(m["sales_variable_unit_rub"], "125.00")
        self.assertEqual(m["unit_contribution_rub"], "235.00")
        self.assertEqual(m["full_lot_profit_rub"], "2100.00")
        self.assertEqual(m["fully_loaded_profit_unit_rub"], "210.00")
        self.assertEqual(m["full_lot_margin_pct"], "42.00")
        self.assertEqual(m["startup_capital_rub"], "1950.00")
        self.assertEqual(m["break_even_units"], 2)
        self.assertEqual(m["cash_payback_units_before_tax_refund"], 5)
        self.assertEqual(m["break_even_price_rub"], "252.95")  # Price must be rounded up.

    def test_cny_uses_repo_rate(self):
        p = fixture("CNY")
        p["quote"]["unit_price"] = "8"
        fx = se.read(ROOT / "data/market/cny_rub.json")
        p["as_of"] = fx["effective_date"]
        p["quote"]["observed_at"] = p["sale"]["observed_at"] = p["as_of"]
        result = se.calculate(p, fx)
        self.assertEqual(result["fx"]["source_url"], fx["source"])
        self.assertEqual(result["fx"]["effective_date"], fx["effective_date"])
        self.assertEqual(result["metrics"]["supplier_unit_rub"], se.money(8 * Decimal(fx["rate_rub_per_cny"])))

    def test_usd_missing_and_currency_mismatch(self):
        p = fixture("USD")
        result = se.calculate(p, se.read(ROOT / "data/market/cny_rub.json"))
        self.assertEqual(result["status"], "needs_inputs")
        self.assertIn("quote.fx.rate_rub_per_unit", result["missing"])
        p["quote"]["fx"] = {"currency": "CNY", "base_currency": "RUB", "effective_date": "2026-12-19",
                           "rate_rub_per_unit": 100, "source_url": "https://example.com/fx"}
        with self.assertRaisesRegex(ValueError, "match the quote"):
            se.calculate(p)
        p["quote"]["fx"]["currency"] = "USD"
        p["quote"]["unit_price"] = "1.25"
        self.assertEqual(se.calculate(p)["metrics"]["supplier_unit_rub"], "125.00")

    def test_no_default_costs(self):
        p = fixture()
        del p["import_lot_rub"]["certification"]
        p["selling_per_unit_rub"]["returns"] = None
        result = se.calculate(p)
        self.assertEqual(result["missing"], ["import_lot_rub.certification", "selling_per_unit_rub.returns"])
        self.assertIsNone(result["metrics"])
        p = fixture()
        p["selling_per_unit_rub"]["returns"] = 0
        self.assertEqual(se.calculate(p)["status"], "scenario_only")
        del p["returns_basis"]
        self.assertEqual(se.calculate(p)["status"], "needs_inputs")

    def test_moq_tier_and_future_rates(self):
        p = fixture()
        for qty in 9, 16, 10.1:
            p["quantity"] = qty
            with self.assertRaises(ValueError):
                se.calculate(p)
        p["quantity"] = 10
        p["sale"]["observed_at"] = "2026-12-20"
        with self.assertRaisesRegex(ValueError, "later"):
            se.calculate(p)
        p = fixture("CNY")
        fx = se.read(ROOT / "data/market/cny_rub.json")
        fx["effective_date"] = "2026-12-25"
        with self.assertRaisesRegex(ValueError, "FX date"):
            se.calculate(p, fx)

    def test_negative_or_over_lot_break_even(self):
        p = fixture()
        p["sale"]["price_rub"] = 50
        out = se.calculate(p)["metrics"]
        self.assertIsNone(out["break_even_units"])
        self.assertIsNone(out["cash_payback_units_before_tax_refund"])
        self.assertEqual(out["break_even_status"], "no_positive_unit_contribution")
        p["sale"]["price_rub"] = 500
        p["fixed_launch_rub"] = 5000
        self.assertEqual(se.calculate(p)["metrics"]["break_even_status"], "beyond_lot")

    def test_budget_and_evidence_split(self):
        best = fixture()
        best["id"] = "best"
        best["sale"]["price_rub"] = 750
        normal = fixture()
        approx = copy.deepcopy(best)
        approx["id"] = "approx"
        approx["quote"]["match_status"] = "close_analogue"
        stale = copy.deepcopy(best)
        stale["id"] = "stale"
        stale["sale"]["observed_at"] = "2026-12-01"
        expensive = copy.deepcopy(best)
        expensive["id"] = "expensive"
        expensive["operating_reserve_rub"] = 4000
        incomplete = {"id": "incomplete"}
        out = se.rank({"budget_rub": 2000, "scenarios": [approx, normal, expensive, best, incomplete, stale]})
        self.assertEqual([x["id"] for x in out["screening"]], ["best", "fixture"])
        self.assertEqual([x["id"] for x in out["watchlist"]], ["approx", "stale"])
        self.assertEqual([x["id"] for x in out["over_budget"]], ["expensive"])
        self.assertEqual([x["id"] for x in out["needs_inputs"]], ["incomplete"])

    def test_cli(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "scenario.json"
            path.write_text(json.dumps(fixture()), encoding="utf-8")
            a = subprocess.run([sys.executable, "scripts/sourcing_economics.py", "calculate", str(path)],
                               cwd=ROOT, capture_output=True, check=True)
            self.assertEqual(json.loads(a.stdout)["metrics"]["startup_capital_rub"], "1950.00")


if __name__ == "__main__":
    unittest.main()

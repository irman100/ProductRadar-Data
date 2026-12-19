from copy import deepcopy
from decimal import Decimal
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from scripts import profit_radar as pr
from scripts import profit_radar_core as core

ROOT=Path(__file__).resolve().parents[1]
FX=ROOT/"tests/fixtures/profit-radar/cny-rub-2026-12-19.json"
EXAMPLE=ROOT/"data/profit-radar/example-input.json"


def confirmed(v):
    return {"value":v,"kind":"confirmed","source_ref":"QA fixture (not a real purchase)","observed_at":"2026-12-19"}


def base_case():
    costs=dict.fromkeys(core.REQUIRED_COSTS,0)
    # Lot charges excluding recoverable tax: 200. Gross sales cost per unit:
    # 45 plus 10% of 500. Fixed launch 250. Reserve 200, tax float 150.
    costs.update(china_delivery=40,international_delivery=80,customs_duty=30,
                 import_taxes_nonrecoverable=10,certification=15,labeling=10,packaging=15,
                 import_taxes_recoverable_cash=150,storage=10,domestic_logistics=15,
                 advertising=10,taxes_fixed=5,returns_net=5,commission_pct=8,tax_pct=2,fixed_launch=250,reserve=200)
    return dict(id="fixture",marketplace="wildberries",as_of="2026-12-19",quantity=10,
                purchase_cny=confirmed(10),sale_rub=confirmed(500),
                costs={k:confirmed(v) for k,v in costs.items()})


class ProfitTests(unittest.TestCase):
    def setUp(self):
        self.fx=pr.load(FX)

    def test_numeric_hand_calculation_and_target_ceiling(self):
        r=core.calculate(base_case(),self.fx,target_margin_pct=20)
        m=r["metrics"]
        for key,want in {
            "goods_lot_rub":"1237.02","landed_lot_rub":"1437.02","sale_variable_per_unit_rub":"95.00",
            "committed_cash_rub":"1837.02","startup_capital_rub":"2037.02","profit_lot_rub":"2362.98",
            "profit_per_unit_rub":"236.30","margin_pct":"47.26","roi_pct":"116.00",
            "break_even_price_rub":"237.45","max_purchase_cny_for_target_margin":"21.01"
        }.items():
            self.assertEqual(m[key],want,key)
        self.assertEqual(m["break_even_units"],1)
        self.assertEqual(m["cash_payback_units_before_tax_refund"],5)
        self.assertEqual(r["basis"]["fx"]["rate_rub_per_cny"],"12.3702")

    def test_maximum_is_conservative_at_next_cent(self):
        row=base_case()
        out=core.calculate(row,self.fx,20)["metrics"]
        cap=Decimal(out["max_purchase_cny_for_target_margin"])
        row["purchase_cny"]=confirmed(str(cap))
        self.assertTrue(core.calculate(row,self.fx,20)["metrics"]["target_margin_met"])
        row["purchase_cny"]=confirmed(str(cap+Decimal("0.01")))
        self.assertFalse(core.calculate(row,self.fx,20)["metrics"]["target_margin_met"])

    def test_incomplete_costs_never_calculate_and_zero_requires_evidence(self):
        row=base_case()
        row["costs"]["returns_net"]=None
        row["costs"]["storage"]={"kind":"assumption","value":0}
        row["costs"]["commission_pct"]={"kind":"confirmed","value":0,"observed_at":"2026-12-19"}
        r=core.calculate(row,self.fx)
        self.assertEqual(r["status"],"needs_inputs")
        self.assertIsNone(r["metrics"])
        self.assertIn("costs.returns_net",r["missing"])
        self.assertIn("costs.storage.note",r["missing"])
        self.assertIn("costs.commission_pct.source_url_or_ref",r["missing"])
        row["costs"]["returns_net"]=confirmed(0)
        row["costs"]["storage"]={"kind":"assumption","value":0,"note":"Only for this fixture"}
        row["costs"]["commission_pct"]=confirmed(0)
        r=core.calculate(row,self.fx)
        self.assertIn("costs.returns_net",r["basis"]["confirmed"])
        self.assertIn("costs.storage",r["basis"]["assumptions"])
        self.assertEqual(r["status"],"scenario")

    def test_validation_fx_dates_fees_and_marketplace(self):
        row=base_case()
        self.assertEqual(core.calculate(row,None)["status"],"needs_inputs")
        with self.assertRaisesRegex(ValueError,"Bank of Russia"):
            core.calculate(row,{**self.fx,"source":"https://example.org"})
        with self.assertRaisesRegex(ValueError,"later"):
            core.calculate(row,{**self.fx,"effective_date":"2026-12-20"})
        row["as_of"]="2027-01-19"
        self.assertIn("cny_fx_older_than_7_days",core.calculate(row,self.fx)["basis"]["warnings"])
        row["costs"]["commission_pct"]=confirmed(98)
        with self.assertRaisesRegex(ValueError,"below 100"):
            core.calculate(row,self.fx)
        with self.assertRaisesRegex(ValueError,"marketplace"):
            core.calculate({**row,"marketplace":"other"},self.fx)

    def test_five_budget_thresholds_and_loss(self):
        out=pr.evaluate(pr.load(EXAMPLE),self.fx)
        self.assertEqual(out["dataset_kind"],"synthetic_test")
        self.assertEqual([x["budget_rub"] for x in out["budgets"]],list(pr.BUDGETS))
        buckets=out["budgets"]
        self.assertEqual([x["id"] for x in buckets[0]["over_budget"]],["fixture-wb-24","fixture-ozon-70"])
        self.assertEqual(buckets[1]["watchlist"][0]["id"],"fixture-wb-24")
        self.assertEqual(buckets[2]["negative_or_zero_profit"][0]["id"],"fixture-ozon-70")
        self.assertTrue(all(not b["screening"] for b in buckets))
        self.assertEqual(out["results"][0]["max_startup_capital_rub"],"5135.74")

    def test_screening_uses_all_scenarios_exact_boundaries_and_budget_cap(self):
        case=base_case()
        body={k:case[k] for k in ("purchase_cny","sale_rub","costs")}
        inp={"schema_version":1,"as_of":"2026-12-19","target_margin_pct":20,"items":[
            {"id":"lot","name":"Fixture","marketplace":"ozon","quantity":10,
             "scenarios":{k:deepcopy(body) for k in pr.NAMES}}]}
        inp["items"][0]["scenarios"]["pessimistic"]["costs"]["reserve"]=confirmed("3162.98")
        out=pr.evaluate(inp,self.fx)
        best=out["budgets"][0]["screening"][0]
        self.assertEqual(best["headroom_rub"],"0.00")
        self.assertEqual(best["max_purchase_cny_budget_and_margin"],"10.00")
        inp["items"][0]["scenarios"]["pessimistic"]["costs"]["reserve"]=confirmed("3162.99")
        self.assertEqual(pr.evaluate(inp,self.fx)["budgets"][0]["over_budget"][0]["headroom_rub"],"-0.01")
        inp["items"][0]["scenarios"]["pessimistic"]=None
        self.assertEqual(pr.evaluate(inp,self.fx)["budgets"][4]["needs_inputs"][0]["id"],"lot")

    def test_scenario_names_no_autofill_stale_or_cross_sku(self):
        d=pr.load(EXAMPLE)
        del d["items"][0]["scenarios"]["pessimistic"]
        with self.assertRaisesRegex(ValueError,"scenarios"):
            pr.evaluate(d,self.fx)
        d=pr.load(EXAMPLE);d["items"].append(deepcopy(d["items"][0]))
        with self.assertRaisesRegex(ValueError,"duplicate"):
            pr.evaluate(d,self.fx)

    def test_cli_writes_utf8_and_refuses_to_replace_results(self):
        with tempfile.TemporaryDirectory() as d:
            output=Path(d)/"result.json"
            cmd=[sys.executable,str(ROOT/"scripts/profit_radar.py"),str(EXAMPLE),"--fx",str(FX),"--out",str(output)]
            p=subprocess.run(cmd,capture_output=True)
            self.assertEqual(p.returncode,0,p.stderr)
            original=output.read_bytes()
            self.assertEqual(json.loads(original)["schema_version"],1)
            p=subprocess.run(cmd,capture_output=True)
            self.assertEqual(p.returncode,2)
            self.assertEqual(output.read_bytes(),original)


if __name__=="__main__":
    unittest.main()

import copy
from pathlib import Path
import tempfile
import unittest

from scripts import radar

BASE = next(Path("data/research/observations").glob("2026-12-19-wildberries-*.json"))


class RadarTests(unittest.TestCase):
    def setUp(self):
        self.base = radar.load(BASE)

    def test_baseline_and_distinct_skus(self):
        rows = radar.validate(self.base)["observations"]
        self.assertEqual(len(rows),20)
        self.assertEqual(len({x["sku"] for x in rows}),20)
        self.assertEqual([x["position"] for x in rows],list(range(1,21)))
        self.assertEqual(rows[0]["price_minor"],57900)
        self.assertEqual(rows[0]["rating_count"],34975)

    def test_append_idempotence_and_conflict(self):
        with tempfile.TemporaryDirectory() as history:
            first = radar.ingest(self.base,history)
            path = Path(first["path"])
            original = path.read_bytes()
            self.assertEqual(first["status"],"inserted")
            self.assertEqual(radar.ingest(self.base,history)["status"],"unchanged")
            changed = copy.deepcopy(self.base)
            changed["observations"][0]["price_minor"] += 100
            with self.assertRaisesRegex(ValueError,"conflicting observation"):
                radar.ingest(changed,history)
            self.assertEqual(path.read_bytes(),original)
            changed["researched_at"] = "2026-12-26"
            self.assertEqual(radar.ingest(changed,history)["status"],"inserted")
            self.assertEqual(len(list(Path(history).glob("*.json"))),2)

    def test_bad_inputs_do_not_write_history(self):
        with tempfile.TemporaryDirectory() as history:
            for field,value in (("status","blocked"),("collector","private_api"),("researched_at","2026-12-19T12:00:00")):
                changed = dict(self.base, **{field:value})
                with self.assertRaises(ValueError):
                    radar.ingest(changed,history)
            for field,value in (("source_url","https://example.com/product/1"),("position",2),("rating",7),("rating_count",True)):
                changed = copy.deepcopy(self.base)
                changed["observations"][0][field] = value
                with self.assertRaises(ValueError):
                    radar.ingest(changed,history)
            self.assertEqual(list(Path(history).iterdir()),[])

    def test_compare_handles_unknowns_price_classes_and_counter_decline(self):
        new = copy.deepcopy(self.base)
        new["researched_at"] = "2026-12-26"
        rows = new["observations"]
        rows[0]["price_minor"] -= 1000
        rows[0]["rating_count"] += 10
        rows[1]["price_type"] = "standard"
        rows[1]["rating_count"] -= 1
        rows[2]["price_minor"] = rows[2]["price_type"] = rows[2]["rating_count"] = None
        rows.pop(3)
        new_product = copy.deepcopy(rows[0])
        new_product.update(sku="999",source_url="https://www.wildberries.ru/catalog/999/detail.aspx",position=21)
        rows.append(new_product)
        out = radar.compare(self.base,new)
        self.assertEqual(out["days"],7)
        self.assertEqual(out["matched"][0]["price_delta_minor"],-1000)
        self.assertEqual(out["matched"][0]["rating_count_delta"],10)
        self.assertIsNone(out["matched"][1]["price_delta_minor"])
        self.assertTrue(out["matched"][1]["counter_decreased"])
        self.assertIsNone(out["matched"][2]["rating_count_delta"])
        self.assertEqual(out["absent"],["343487878"])
        self.assertEqual(out["added"],["999"])
        with self.assertRaisesRegex(ValueError,"differ"):
            radar.compare(self.base,dict(new,region="Тула"))
        with self.assertRaisesRegex(ValueError,"distinct"):
            radar.compare(self.base,dict(new,researched_at="2026-12-19T20:00:00+03:00"))

    def test_baseline_score_and_synthetic_comparison(self):
        self.assertIsNone(radar.score(self.base)["score"])
        new = copy.deepcopy(self.base)
        new["researched_at"] = "2026-12-26"
        for row in new["observations"]:
            row["rating_count"] += 3
        scored = radar.score(new,self.base)
        self.assertEqual(scored["status"],"experimental")
        self.assertEqual(scored["summary"]["median_rating_count_gain_per_7_days"],3)
        self.assertAlmostEqual(scored["score"],27.7)
        for row in new["observations"][4:]:
            row["rating_count"] = None
        self.assertIsNone(radar.score(new,self.base)["score"])

    def test_reviews_are_aggregated_and_positive_excluded(self):
        out = radar.reviews(dict(sku="40827252",researched_at="2026-12-19",
            source_url="https://www.wildberries.ru/catalog/40827252/feedbacks",
            sample=[dict(stars=2,text="Крепление отвалилось, полка погнулась"),dict(stars=5,text="Лучший размер"),
                    dict(stars=1,text=None),dict(stars=3,text="Без подробностей")]))
        self.assertEqual(out["negative_with_text"],2)
        self.assertEqual(out["classified"],1)
        self.assertEqual(out["top_themes"],{"durability":1,"attachment":1})
        self.assertNotIn("sample",out)


if __name__ == "__main__":
    unittest.main()

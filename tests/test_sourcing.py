from copy import deepcopy
from unittest import TestCase

from scripts import sourcing


class SourcingTests(TestCase):
    def setUp(self):
        self.wb=sourcing.load(sourcing.WB_DEFAULT)
        self.data=sourcing.load(sourcing.ITEM_DEFAULT)

    def test_all_twenty_skus_present_and_1688_has_no_guessed_offer(self):
        out=sourcing.summarize(self.data,self.wb)
        self.assertEqual(out["wb_skus"],20)
        self.assertEqual(out["1688"]["offer_count"],0)
        self.assertEqual(out["1688"]["access_unavailable"],20)
        self.assertEqual(out["alibaba"]["exact_matches"],0)
        self.assertGreater(out["alibaba"]["direct_pages"],0)

    def test_forward_and_reverse_use_real_seeds(self):
        known=next(x for x in self.data["items"] if x["platforms"]["alibaba"]["offers"])
        source=known["platforms"]["alibaba"]["offers"][0]["source_url"]
        fwd=sourcing.plan(self.data,self.wb,"ru-cn",known["wb_sku"])[0]
        self.assertEqual({x["platform"] for x in fwd["searches"]},{"1688","alibaba"})
        rev=sourcing.plan(self.data,self.wb,"cn-ru",source+"?a=b")
        self.assertIn(known["wb_sku"],{x["wb_sku"] for x in rev})
        for result in rev:
            self.assertIn("search.aspx?search=",result["searches"][0]["search_url"])

    def test_refuse_marketplace_directory_as_supplier(self):
        data=deepcopy(self.data)
        offer=next(x["platforms"]["alibaba"]["offers"][0] for x in data["items"] if x["platforms"]["alibaba"]["offers"])
        offer["source_url"]="https://www.alibaba.com/wholesale/kitchen.html"
        with self.assertRaisesRegex(ValueError,"direct Alibaba offer"):
            sourcing.validate(data,self.wb)

    def test_refuse_exact_match_claim_without_proof(self):
        data=deepcopy(self.data)
        offer=next(x["platforms"]["alibaba"]["offers"][0] for x in data["items"] if x["platforms"]["alibaba"]["offers"])
        offer["match_status"]="exact_variant_evidenced"
        with self.assertRaisesRegex(ValueError,"exact variant requires"):
            sourcing.validate(data,self.wb)

    def test_real_draft_declines_missing_costs_and_catalogue_price(self):
        from scripts import sourcing_economics as se
        draft=sourcing.draft(self.data,self.wb,"431991869",2,1,200)
        self.assertEqual(draft["quote"]["unit_price"],3.70)
        self.assertEqual(draft["quote"]["quantity_max"],499)
        self.assertEqual(draft["sale"]["price_basis"],"observed_conditional")
        self.assertEqual(se.calculate(draft)["status"],"needs_inputs")
        self.assertIsNone(sourcing.draft(self.data,self.wb,"431991869",1,1,100)["quote"]["unit_price"])
        self.assertIsNone(sourcing.draft(self.data,self.wb,"1210316045",1,1,5)["quote"]["unit_price"])

    def test_conflicting_product_and_pack_size_do_not_preload_price(self):
        for sku in ("2235937152","1011819323"):
            offer=sourcing.draft(self.data,self.wb,sku,1,1)
            self.assertIsNone(offer["quote"]["unit_price"])
            self.assertEqual(offer["quote"]["match_status"],"unverified")

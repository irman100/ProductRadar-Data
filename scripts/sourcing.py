#!/usr/bin/env python3
"""Offline index for observed WB -> China and China -> Russia research leads."""
import argparse
from datetime import date
import json
from pathlib import Path
import re
import sys
from urllib.parse import urlencode, urlsplit

try:
    from . import sourcing_economics as economics
except ImportError:
    import sourcing_economics as economics

ROOT = Path(__file__).resolve().parents[1]
ITEM_DEFAULT = ROOT / "data/research/china/kitchen-organizers-2026-12-19.json"
WB_DEFAULT = ROOT / "data/research/observations/2026-12-19-wildberries-f6d1bf7f812a6de0.json"
PLATFORMS = {"alibaba", "1688"}
MATCH = {"same_model_unconfirmed", "similar_configuration", "functional_analog", "materially_different", "contradictory_listing", "exact_variant_evidenced"}
STATUS = {"listing_observed", "search_lead", "not_found", "access_unavailable"}


def need(condition, message):
    if not condition:
        raise ValueError(message)


def load(path):
    return json.loads(Path(path).read_text(encoding="utf-8-sig"))


def https(url):
    need(isinstance(url,str), "source URL missing")
    u = urlsplit(url)
    need(u.scheme == "https" and u.hostname and not u.username and not u.password, f"invalid public URL: {url}")
    return u


def alibaba_host(host):
    return host in {"alibaba.com","alibaba.co.uk"} or host.endswith((".alibaba.com",".alibaba.co.uk"))


def listing_url(platform, url):
    u = https(url)
    if platform == "alibaba":
        need(alibaba_host(u.hostname) and "/product-detail/" in u.path, "not a direct Alibaba offer")
    else:
        need(u.hostname == "detail.1688.com" and re.fullmatch(r"/offer/\d+\.html", u.path), "not a direct 1688 offer")
    return u


def text(value):
    return isinstance(value,str) and bool(value.strip())


def numeric(value):
    return type(value) in (float,int) and 0 < value < 1e12


def optional_number(record,key):
    v=record[key]
    need(v is None or numeric(v),f"invalid {key}")


def validate(research, wb):
    need(research["schema_version"] == 1, "unsupported sourcing schema")
    day = date.fromisoformat(research["researched_at"])
    ids = {x["sku"]: x for x in wb["observations"]}
    need(wb["marketplace"]=="wildberries" and text(research["wb_observation"]), "wrong WB observation")
    seen=set()
    for entry in research["items"]:
        sku=entry["wb_sku"]
        need(sku in ids and sku not in seen, "unknown or duplicate WB SKU")
        seen.add(sku)
        need(text(entry["query_zh"]) and re.search(r"[\u3400-\u9fff]",entry["query_zh"]) and text(entry["query_ru"]),
             f"{sku}: need bilingual terms")
        need(set(entry["platforms"])==PLATFORMS, f"{sku}: both platforms required")
        for platform, result in entry["platforms"].items():
            need(result["status"] in STATUS and text(result["note"]), f"{sku}: invalid platform status")
            offers=result["offers"]
            need(isinstance(offers,list) and bool(offers)==(result["status"]=="listing_observed"), f"{sku}: status disagrees with offers")
            for offer in offers:
                listing_url(platform,offer["source_url"])
                origin=https(offer["evidence_url"])
                need(offer["evidence_kind"] in {"direct_public_page","marketplace_catalog_card"}, "invalid listing evidence kind")
                need((platform=="alibaba" and alibaba_host(origin.hostname))
                     or (platform=="1688" and origin.hostname.endswith(".1688.com")), "evidence not on marketplace")
                if offer["evidence_kind"]=="direct_public_page":
                    need(origin.path==https(offer["source_url"]).path, "direct evidence does not match product")
                need(offer["match_status"] in MATCH and text(offer["match_note"]), f"{sku}: match must be qualified")
                if offer["match_status"]=="exact_variant_evidenced":
                    need(text(offer.get("manufacturer_model")) and bool(offer.get("ru_match_evidence_url")),
                         "exact variant requires a manufacturer model and RU evidence")
                    https(offer["ru_match_evidence_url"])
                need(offer["title"] is None or text(offer["title"]), f"{sku}: invalid listing title")
                need(offer["purchase_quote_confirmed"] is False, "research snapshot must not claim a supplier-confirmed quote")
                if offer["supplier_url"] is not None:
                    https(offer["supplier_url"])
                need(offer["supplier_name"] is None or text(offer["supplier_name"]), f"{sku}: invalid supplier name")
                need(date.fromisoformat(offer["observed_at"])==day, f"{sku}: mismatched observation date")
                need(offer["price_evidence"] in {"public_listing","marketplace_catalog_card","not_observed"}, f"{sku}: invalid price evidence")
                tiers=offer["price_tiers"]
                need(isinstance(tiers,list) and bool(tiers)==(offer["price_evidence"]!="not_observed"),f"{sku}: price evidence disagrees")
                if offer["price_evidence"]!="not_observed":
                    need((offer["price_evidence"]=="public_listing")==(offer["evidence_kind"]=="direct_public_page"),
                         "price provenance disagrees with offer evidence")
                for tier in tiers:
                    need(tier["currency"] in {"USD","CNY","EUR"}, "currency unknown")
                    for k in ("price_min","price_max","quantity_min","quantity_max"):
                        optional_number(tier,k)
                    need(numeric(tier["price_min"]), "no number for observed price")
                    if tier["price_max"] is not None:
                        need(tier["price_max"]>=tier["price_min"],"price max below min")
                    for k in ("quantity_min","quantity_max"):
                        need(tier[k] is None or type(tier[k]) is int,"tier quantities are counts")
                    if tier["quantity_min"] is not None and tier["quantity_max"] is not None:
                        need(tier["quantity_max"]>=tier["quantity_min"],"quantity max below min")
                    need(tier["unit"] is None or text(tier["unit"]), "invalid price unit")
                need(offer["moq"] is None or type(offer["moq"]) is int and offer["moq"] > 0,"invalid MOQ")
                need(offer["moq_unit"] is None or text(offer["moq_unit"]),"invalid MOQ unit")
                need(offer["moq"] is not None or offer["moq_unit"] is None,"MOQ unit without a count")
                need(isinstance(offer["specifications"],list) and all(text(x) for x in offer["specifications"]),"invalid specs")
                package=offer["package"]
                for k in ("gross_kg","length_cm","width_cm","height_cm"):
                    optional_number(package,k)
                if any(v is not None for k,v in package.items() if k != "basis"):
                    need(text(package["basis"]),"packaging numbers require package basis")
    need(seen==set(ids),f"Coverage incomplete: {len(seen)}/{len(ids)}")
    return research


def plan(research, wb, direction, key):
    validate(research,wb)
    if direction=="ru-cn":
        match=[x for x in research["items"] if x["wb_sku"]==key]
    else:
        u=https(key)
        match=[x for x in research["items"] if any(
            (https(o["source_url"]).hostname,https(o["source_url"]).path)==(u.hostname,u.path)
            for record in x["platforms"].values() for o in record["offers"])]
    need(match,"No indexed seed for this direction; use plan-query for a new product.")
    wbs={x["sku"]:x for x in wb["observations"]}
    return [dict(wb_sku=x["wb_sku"], known_wb_source=wbs[x["wb_sku"]]["source_url"],
                 searches=plan_query(direction,x["query_zh" if direction=="ru-cn" else "query_ru"]),
                 note="Research link, not proof of SKU equivalence or availability.")
            for x in match]


def plan_query(direction, keyword):
    need(text(keyword) and len(keyword) <= 180, "search term required")
    if direction=="ru-cn":
        need(re.search(r"[\u3400-\u9fff]",keyword),"use Chinese product name or add it to the model number")
        # These are human search instructions, not traffic to a restricted site.
        return [{"platform":"1688","homepage":"https://www.1688.com/","query":keyword},
                {"platform":"alibaba","homepage":"https://www.alibaba.com/","query":keyword}]
    return [{"platform":"wildberries","query":keyword,
             "search_url":"https://www.wildberries.ru/catalog/0/search.aspx?"+urlencode({"search":keyword})}]


def summarize(research,wb):
    validate(research,wb)
    out={"wb_skus":len(research["items"])}
    for platform in sorted(PLATFORMS):
        stats={k:0 for k in sorted(STATUS)}
        stats.update(offer_count=0,with_public_price=0,with_moq=0,with_complete_package=0,flagged_unusable_package=0,direct_pages=0,catalogue_cards=0,exact_matches=0)
        for x in research["items"]:
            p=x["platforms"][platform]
            stats[p["status"]]+=1
            for offer in p["offers"]:
                stats["offer_count"]+=1
                stats["direct_pages"]+=offer["evidence_kind"]=="direct_public_page"
                stats["catalogue_cards"]+=offer["evidence_kind"]=="marketplace_catalog_card"
                stats["exact_matches"]+=offer["match_status"]=="exact_variant_evidenced"
                stats["with_public_price"]+=bool(offer["price_tiers"])
                stats["with_moq"]+=offer["moq"] is not None
                stats["flagged_unusable_package"]+=offer["package"].get("not_usable",False)
                stats["with_complete_package"]+=all(offer["package"][k] is not None for k in ("gross_kg","length_cm","width_cm","height_cm"))
        out[platform]=stats
    return out


def draft(research, wb, sku, offer_index, tier_index, quantity=None):
    """Prepare a calculator input without filling evidence or cost gaps."""
    validate(research, wb)
    selected = next((x for x in research["items"] if x["wb_sku"] == sku), None)
    need(selected is not None, "unknown WB SKU")
    offers = selected["platforms"]["alibaba"]["offers"]
    need(1 <= offer_index <= len(offers), "no such Alibaba offer (use 1-based position in dataset)")
    offer = offers[offer_index-1]
    need(1 <= tier_index <= len(offer["price_tiers"]), "no such published price entry")
    need(quantity is None or type(quantity) is int and quantity > 0, "quantity must be a positive whole number")
    t = offer["price_tiers"][tier_index-1]
    row = next(r for r in wb["observations"] if r["sku"] == sku)
    # Product cards/ads may contain useful leads. Do not feed catalogue-only,
    # promotional, range, or no-unit prices into the exact-tier input.
    unambiguous = (offer["price_evidence"] == "public_listing" and offer["price_kind"] == "listed_tiers"
                   and t["price_min"] == t["price_max"] and t["quantity_min"] is not None
                   and t["unit"] is not None and t["unit"] == offer["moq_unit"]
                   and offer["match_status"] not in {"contradictory_listing", "materially_different"})
    quote = dict(
        currency=t["currency"], unit_price=t["price_min"] if unambiguous else None,
        moq=offer["moq"] if offer["moq_unit"] is not None else None,
        quantity_min=t["quantity_min"] if unambiguous else None,
        observed_at=offer["observed_at"], source_url=offer["source_url"],
        match_status="exact_verified" if offer["match_status"]=="exact_variant_evidenced" else "unverified" if offer["match_status"] in {"contradictory_listing", "materially_different"} else "close_analogue",
        price_basis="published_tier" if unambiguous else None)
    if unambiguous:
        quote["quantity_max"] = t["quantity_max"]
    rates = research.get("reference_fx",{})
    if t["currency"] in {"USD","EUR"} and t["currency"] in rates:
        quote["fx"]=dict(rates[t["currency"]],currency=t["currency"],base_currency="RUB")
    sale=dict(price_rub=str(row["price_minor"] // 100)+f'.{row["price_minor"] % 100:02d}' if row["currency"]=="RUB" and row["price_minor"] is not None else None,
              price_basis="observed_unconditional" if row["price_type"]=="standard" else
                          "observed_conditional" if row["price_type"] is not None else None,
              observed_at=wb["researched_at"][:10],source_url=row["source_url"])
    return dict(id=f'wb-{sku}-alibaba-{offer_index}-tier-{tier_index}',as_of=research["researched_at"],quantity=quantity,
                quote=quote,sale=sale, import_lot_rub=dict.fromkeys(economics.IMPORT_KEYS),
                selling_per_unit_rub=dict.fromkeys(economics.SELL_KEYS),selling_percent=dict.fromkeys(economics.RATE_KEYS),
                fixed_launch_rub=None,operating_reserve_rub=None,returns_basis=None)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--wb",type=Path,default=WB_DEFAULT)
    parser.add_argument("--data",type=Path,default=ITEM_DEFAULT)
    subs=parser.add_subparsers(dest="cmd",required=True)
    subs.add_parser("validate")
    d=subs.add_parser("draft")
    d.add_argument("sku")
    d.add_argument("offer",type=int)
    d.add_argument("tier",type=int)
    d.add_argument("--quantity",type=int)
    d.add_argument("--output",type=Path)
    for action in ("plan","plan-query"):
        p=subs.add_parser(action)
        p.add_argument("direction",choices=["ru-cn","cn-ru"])
        p.add_argument("seed")
    args=parser.parse_args()
    try:
        if args.cmd=="plan-query":
            out=plan_query(args.direction,args.seed)
        else:
            research,wb=load(args.data),load(args.wb)
            need(research["wb_observation"]==args.wb.name,"wrong WB source file")
            if args.cmd=="validate":
                out=summarize(research,wb)
            elif args.cmd=="draft":
                out=draft(research,wb,args.sku,args.offer,args.tier,args.quantity)
            else:
                out=plan(research,wb,args.direction,args.seed)
        payload=json.dumps(out,ensure_ascii=False,indent=2,allow_nan=False)+"\n"
        if args.cmd=="draft" and args.output:
            with args.output.open("x",encoding="utf-8") as file:
                file.write(payload)
        else:
            sys.stdout.buffer.write(payload.encode("utf-8"))
    except (OSError,ValueError,TypeError,KeyError) as e:
        print(f"Sourcing: {e}",file=sys.stderr)
        return 2
    return 0


if __name__=="__main__":
    raise SystemExit(main())

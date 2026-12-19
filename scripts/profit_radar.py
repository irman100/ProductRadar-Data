#!/usr/bin/env python3
"""Independent offline Profit Radar scenario and budget evaluator."""
import argparse
from datetime import date
from decimal import Decimal, ROUND_FLOOR, localcontext
import json
from pathlib import Path
import re
import sys

try:
    from . import profit_radar_core as core
except ImportError:
    import profit_radar_core as core

ROOT = Path(__file__).resolve().parents[1]
FX = ROOT / "data/market/cny_rub.json"
BUDGETS = (5000, 10000, 20000, 50000, 100000)
NAMES = ("optimistic","base","pessimistic")
IDENT = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,79}\Z")
TOP_KEYS = {"schema_version","as_of","items","target_margin_pct","dataset_kind"}
ITEM_KEYS = {"id","name","marketplace","quantity","scenarios","source_sku","source_url","offer_url"}
INPUT_KEYS = {"purchase_cny","sale_rub","costs"}


def req(condition, message):
    if not condition:
        raise ValueError(message)


def strict_keys(d, allowed, required, path):
    req(isinstance(d, dict), path + ": object required")
    req(required <= d.keys() <= allowed, path + ": unknown keys or missing fields")


def load(path):
    def pairs(xs):
        result={}
        for k,v in xs:
            req(k not in result, "duplicate JSON key: " + k)
            result[k]=v
        return result
    return json.loads(Path(path).read_text(encoding="utf-8-sig"),object_pairs_hook=pairs,parse_float=Decimal)


def evaluate(doc, fx):
    strict_keys(doc,TOP_KEYS,{"schema_version","as_of","items"},"portfolio")
    req(type(doc["schema_version"]) is int and doc["schema_version"] == 1,"unsupported schema_version")
    kind=doc.get("dataset_kind","research_inputs")
    req(kind in ("research_inputs","synthetic_test"),"invalid dataset_kind")
    as_of=core._date(doc["as_of"],"as_of").isoformat()
    target=core._num(doc.get("target_margin_pct",0),"target_margin_pct")
    req(target < 100,"target_margin_pct must be below 100")
    items=doc["items"]
    req(isinstance(items,list) and 1 <= len(items) <= 500,"items: expected an array of 1–500 lots")
    seen=set()
    results=[]
    for item in items:
        strict_keys(item,ITEM_KEYS,{"id","name","marketplace","quantity","scenarios"},"item")
        ident=item["id"]
        req(isinstance(ident,str) and IDENT.fullmatch(ident) and ident not in seen,"missing, invalid or duplicate lot id")
        seen.add(ident)
        req(isinstance(item["name"],str) and 0 < len(item["name"].strip()) <= 250,ident+": invalid name")
        req(type(item["quantity"]) is int and 0 < item["quantity"] <= 1_000_000,ident+": quantity must be an integer from 1 to 1000000")
        for key in ("source_url","offer_url"):
            if item.get(key) is not None:
                core._source(item[key],ident+"."+key)
        if item.get("source_sku") is not None:
            req(isinstance(item["source_sku"],str) and IDENT.fullmatch(item["source_sku"]),ident+": invalid source SKU")
        src=item["scenarios"]
        strict_keys(src,set(NAMES),set(NAMES),ident+".scenarios")
        scenarios={}
        for key in NAMES:
            case=src[key]
            if case is None:
                case={}
            strict_keys(case,INPUT_KEYS,set(),ident+"."+key)
            scenarios[key]=core.calculate({**case,"id":ident,"marketplace":item["marketplace"],"as_of":as_of,"quantity":item["quantity"]},fx,target)
        complete=all(x["metrics"] is not None for x in scenarios.values())
        worst = min((Decimal(x["metrics"]["profit_lot_rub"]) for x in scenarios.values()), default=None) if complete else None
        highest= max((Decimal(x["metrics"]["startup_capital_rub"]) for x in scenarios.values()),default=None) if complete else None
        flags=sorted({warning for x in scenarios.values() for warning in x["basis"]["warnings"]})
        ordered=True
        if complete:
            profits=[Decimal(scenarios[x]["metrics"]["profit_lot_rub"]) for x in NAMES]
            if profits != sorted(profits,reverse=True):
                flags.append("scenario_labels_not_ordered_by_profit")
                ordered=False
        assumptions=any(x["basis"]["assumptions"] for x in scenarios.values())
        result={
            "id":ident,"name":item["name"].strip(),"marketplace":item["marketplace"],"quantity":item["quantity"],
            **{k:item.get(k) for k in ("source_sku","source_url","offer_url")},
            "status":"scenario" if complete else "needs_inputs",
            "evidence_state":("incomplete" if not complete else "assumptions_present" if assumptions else "inputs_documented"),
            "scenarios":scenarios,"warnings":flags,"scenario_labels_ordered":ordered if complete else None,
            "worst_profit_lot_rub":str(worst) if worst is not None else None,
            "max_startup_capital_rub":str(highest) if highest is not None else None,
        }
        results.append(result)
    return {
        "schema_version":1,"dataset_kind":kind,"as_of":as_of,"target_margin_pct":format(target,"f"),
        "results":results,"budgets":[budget_result(b,results) for b in BUDGETS],
        "notice":"All profit figures are scenario results, not actual sales, audited expenses, or purchase recommendations."
    }


def cap_for_budget(budget, item):
    """Fixed-cost price ceiling, jointly constrained by budget and target margin."""
    with localcontext() as ctx:
        ctx.prec=96
        limits=[]
        for sc in item["scenarios"].values():
            m = sc["metrics"]
            r=Decimal(sc["basis"]["fx"]["rate_rub_per_cny"])
            margin=m["max_purchase_cny_for_target_margin"]
            if margin is None or Decimal(margin) <= 0:
                return None
            b=(Decimal(budget)-Decimal(m["startup_excluding_goods_rub_exact"]))/(r*item["quantity"])
            if b <= 0:
                return None
            limits += [Decimal(margin),b]
        out=min(limits).quantize(Decimal("0.01"),rounding=ROUND_FLOOR)
        return format(out,".2f") if out > 0 else None


def budget_result(budget, rows):
    groups={k:[] for k in ("screening","watchlist","over_budget","negative_or_zero_profit","needs_inputs")}
    for row in rows:
        sc=row["scenarios"]
        base=sc["base"]["metrics"]
        worst=row["worst_profit_lot_rub"]
        cap=row["max_startup_capital_rub"]
        headroom=(Decimal(budget)-Decimal(cap)) if cap is not None else None
        price_cap=cap_for_budget(budget,row) if cap is not None else None
        reason=None
        if row["status"]=="needs_inputs":
            group,reason="needs_inputs","not_all_scenarios_complete"
        elif Decimal(cap)>budget:
            group,reason="over_budget","at_least_one_scenario_over_budget"
        elif Decimal(worst)<=0:
            group,reason="negative_or_zero_profit","at_least_one_scenario_not_profitable"
        elif not all(s["metrics"]["target_margin_met"] for s in sc.values()):
            group,reason="watchlist","target_margin_not_met_in_all_scenarios"
        elif row["evidence_state"]!="inputs_documented" or row["warnings"]:
            group,reason="watchlist","assumptions_or_warnings"
        else:
            group="screening"
        groups[group].append({
            "id":row["id"],"marketplace":row["marketplace"],"quantity":row["quantity"],
            "evidence_state":row["evidence_state"],"reason":reason,
            "base_roi_pct":base["roi_pct"] if base else None,
            "worst_profit_lot_rub":worst,"max_startup_capital_rub":cap,
            "headroom_rub":format(headroom,".2f") if headroom is not None else None,
            "max_purchase_cny_budget_and_margin":price_cap,
        })
    for name in ("screening","watchlist","over_budget","negative_or_zero_profit"):
        groups[name].sort(key=lambda row:(-Decimal(row["worst_profit_lot_rub"]),-Decimal(row["base_roi_pct"]),
                                          Decimal(row["max_startup_capital_rub"]),row["id"]))
    return {"budget_rub":budget,**groups}


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("input",type=Path)
    parser.add_argument("--fx",type=Path,default=FX)
    parser.add_argument("--out",type=Path,help="UTF-8 JSON; refuses to overwrite an existing report")
    args=parser.parse_args()
    try:
        fx=load(args.fx) if args.fx.exists() else None
        result=evaluate(load(args.input),fx)
        payload=json.dumps(result,ensure_ascii=False,indent=2,allow_nan=False)+"\n"
        if args.out:
            with args.out.open("x",encoding="utf-8") as file:
                file.write(payload)
        else:
            sys.stdout.buffer.write(payload.encode("utf-8"))
    except (OSError,ValueError,TypeError,ArithmeticError) as exc:
        print("Profit Radar: "+str(exc),file=sys.stderr)
        return 2
    return 0


if __name__=="__main__":
    raise SystemExit(main())

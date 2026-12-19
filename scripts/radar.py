#!/usr/bin/env python3
"""Public catalogue observations. No requests, credentials, or paid dependencies."""
import argparse
from collections import Counter
from datetime import datetime, timezone
import hashlib
import json
import math
import os
from pathlib import Path
import re
import statistics
import sys
import tempfile
from urllib.parse import urlsplit, parse_qs

DEFAULT = Path(__file__).resolve().parents[1] / "data/research/observations"
BATCH = set("schema_version marketplace query region sort researched_at source_url collector status observations".split())
ROW = set("sku name price_minor currency price_type rating rating_count position source_url".split())
PRICE_TYPES = {"standard", "wb_wallet", "platform_wallet", "member", "other_conditional"}
COLLECTORS = {"playwright_mcp", "embedded_browser", "manual_browser"}
ID = re.compile(r"[a-z0-9][a-z0-9_-]{0,39}\Z")
SKU = re.compile(r"[A-Za-z0-9_.-]{1,80}\Z")
STAMP = re.compile(r"\d{4}-\d{2}-\d{2}(?:T\d{2}:\d{2}:\d{2}(?:\.\d{1,6})?(?:Z|[+-]\d{2}:\d{2}))?\Z")


def require(ok, message):
    if not ok:
        raise ValueError(message)


def string(value, limit=240):
    return isinstance(value, str) and 0 < len(value) <= limit and value == value.strip() and not any(ord(c) < 32 for c in value)


def integer(value, minimum=0):
    return type(value) is int and value >= minimum


def stamp(value):
    require(isinstance(value, str) and STAMP.fullmatch(value), "researched_at: use YYYY-MM-DD or ISO timestamp with offset")
    dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
    return dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt.astimezone(timezone.utc)


def source(value):
    require(string(value, 2048), "missing or invalid source URL")
    u = urlsplit(value)
    require(u.scheme == "https" and u.hostname and not u.username and not u.password and not u.fragment, "expected public HTTPS source")
    return u


def normalized(value):
    return " ".join(value.casefold().split())


def scope(run):
    return tuple(normalized(run[k]) for k in ("marketplace", "query", "region", "sort"))


def validate(run):
    require(isinstance(run, dict) and set(run) == BATCH, "invalid batch fields")
    require(type(run["schema_version"]) is int and run["schema_version"] == 1, "unsupported schema version")
    require(run["status"] == "ok", "blocked or incomplete runs must not be ingested")
    require(isinstance(run["collector"], str) and run["collector"] in COLLECTORS, "unsupported browser adapter")
    mp = run["marketplace"]
    require(isinstance(mp, str) and ID.fullmatch(mp), "invalid marketplace")
    require(all(string(run[k]) for k in ("query", "region", "sort")), "missing query, region or sort")
    stamp(run["researched_at"])
    search = source(run["source_url"])
    if mp == "wildberries":
        require(search.hostname in {"www.wildberries.ru", "wildberries.ru"} and search.path == "/catalog/0/search.aspx"
                and parse_qs(search.query).get("search") == [run["query"]], "Wildberries source does not match the query")
    observations = run["observations"]
    require(isinstance(observations, list) and 1 <= len(observations) <= 100, "expected 1–100 observed listings")
    seen, order = set(), 0
    for row in observations:
        require(isinstance(row, dict) and set(row) == ROW, "invalid observation fields")
        sku = row["sku"]
        require(isinstance(sku, str) and SKU.fullmatch(sku) and sku not in seen, "missing or duplicate SKU")
        seen.add(sku)
        require(integer(row["position"], 1) and row["position"] > order, "positions must increase strictly")
        order = row["position"]
        require(string(row["name"], 320), "missing or invalid listing name")
        currency = row["currency"]
        require(isinstance(currency, str) and re.fullmatch(r"[A-Z]{3}", currency), "invalid currency")
        require(row["price_minor"] is None or integer(row["price_minor"], 1), "invalid price in minor units")
        pt = row["price_type"]
        require(pt is None or (isinstance(pt, str) and pt in PRICE_TYPES and row["price_minor"] is not None), "invalid price class")
        r = row["rating"]
        require(r is None or (type(r) in (float, int) and 1 <= r <= 5 and math.isfinite(r)), "invalid rating")
        require(row["rating_count"] is None or integer(row["rating_count"]), "invalid rating_count")
        u = source(row["source_url"])
        if mp == "wildberries":
            require(currency == "RUB" and sku.isascii() and sku.isdigit() and
                    u.hostname in {"www.wildberries.ru", "wildberries.ru"} and
                    u.path == f"/catalog/{sku}/detail.aspx", "Wildberries product URL or currency mismatch")
    return run


def json_text(x):
    return json.dumps(x, ensure_ascii=False, indent=2, allow_nan=False) + "\n"


def load(file):
    return json.loads(Path(file).read_text(encoding="utf-8-sig"))


def destination(run, directory):
    label = run["researched_at"] if len(run["researched_at"]) == 10 else stamp(run["researched_at"]).strftime("%Y-%m-%dT%H%M%S%fZ")
    key = hashlib.sha256(json.dumps(scope(run), ensure_ascii=False).encode("utf-8")).hexdigest()[:16]
    return Path(directory) / f'{label}-{run["marketplace"]}-{key}.json'


def ingest(run, directory):
    validate(run)
    path = destination(run, directory)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temp = tempfile.mkstemp(prefix=".radar-", dir=path.parent)
    try:
        with os.fdopen(fd, "wb") as writer:
            writer.write(json_text(run).encode("utf-8"))
            writer.flush()
            os.fsync(writer.fileno())
        try:
            os.link(temp, path)  # Atomic no-replace on NTFS and typical Unix filesystems.
            status = "inserted"
        except FileExistsError:
            require(load(path) == run, f"conflicting observation: {path.name}; previous file unchanged")
            status = "unchanged"
    finally:
        os.unlink(temp)
    return dict(status=status, path=str(path), observations=len(run["observations"]))


def comparable_time(old, new):
    a, b = old["researched_at"], new["researched_at"]
    left, right = stamp(a), stamp(b)
    if len(a) == 10 or len(b) == 10:
        # A date-only capture has no trustworthy hour. Use the calendar dates recorded.
        days = (datetime.fromisoformat(b[:10]) - datetime.fromisoformat(a[:10])).days
        require(days > 0, "observations must have distinct, ordered dates when one lacks time")
        return float(days)
    days = (right - left).total_seconds() / 86400
    require(days > 0, "new observation must be later")
    return days


def compare(old, new):
    validate(old)
    validate(new)
    require(scope(old) == scope(new), "marketplace/query/region/sort differ")
    days = comparable_time(old, new)
    before = {r["sku"]: r for r in old["observations"]}
    after = {r["sku"]: r for r in new["observations"]}
    pairs = []
    for sku in after:
        if sku not in before:
            continue
        a, b = before[sku], after[sku]
        ap, bp = a["price_minor"], b["price_minor"]
        price = bp - ap if a["currency"] == b["currency"] and a["price_type"] is not None and a["price_type"] == b["price_type"] and ap is not None and bp is not None else None
        av, bv = a["rating_count"], b["rating_count"]
        change = bv - av if av is not None and bv is not None else None
        pairs.append(dict(sku=sku, price_delta_minor=price, price_delta_percent=round(price * 100 / ap, 2) if price is not None else None,
                          currency=b["currency"], old_price_type=a["price_type"], new_price_type=b["price_type"], rating_count_delta=change,
                          counter_decreased=change is not None and change < 0, old_position=a["position"], new_position=b["position"]))
    return dict(days=round(days, 8), matched=pairs, added=[s for s in after if s not in before],
                absent=[s for s in before if s not in after], notice="Rating-count changes are not sales; absent means absent from this sample.")


def score(new, old=None):
    validate(new)
    rows = new["observations"]
    counts = sorted((r["rating_count"] for r in rows if r["rating_count"] is not None), reverse=True)
    top3 = sum(counts[:3]) / sum(counts) if counts and sum(counts) else None
    price_groups = {}
    for r in rows:
        if r["price_minor"] is not None and r["price_type"] is not None:
            price_groups.setdefault(f'{r["currency"]}:{r["price_type"]}', []).append(r["price_minor"])
    summary = dict(items=len(rows), rating_count_coverage=len(counts), top3_rating_count_share=round(top3,4) if top3 is not None else None,
                   prices={k:dict(n=len(v),median_minor=statistics.median(v),min_minor=min(v),max_minor=max(v)) for k,v in sorted(price_groups.items())})
    result = dict(method="screening-v1", score=None, summary=summary, status="baseline_only", reason="Need a second comparable observation.",
                  notice="Exploratory ranking only: not sales, profit, or a buying recommendation. Shared variant rating counters may distort concentration.")
    if old is None:
        return result
    delta = compare(old, new)
    measured = [p["rating_count_delta"] for p in delta["matched"] if p["rating_count_delta"] is not None and not p["counter_decreased"]]
    fraction = len(measured) / len(rows)
    summary.update(days=delta["days"], comparable_counters=len(measured), coverage=round(fraction,4))
    if delta["days"] < 1 or len(measured) < 5 or fraction < .6 or len(counts) != len(rows) or top3 is None:
        result.update(status="insufficient_evidence", reason="Need ≥1 day, ≥5 comparable counters, ≥60% matched coverage and latest rating counts for every row.")
        return result
    weekly = statistics.median(measured) * 7 / delta["days"]
    momentum = min(1, weekly / 10)
    dispersion = 1 - top3
    summary.update(median_rating_count_gain_per_7_days=round(weekly,3), momentum=round(momentum,4), dispersion=round(dispersion,4))
    result.update(score=round(60*momentum + 40*dispersion,1), status="experimental", reason=None)
    return result


THEMES = {
    "durability": r"слом|трес|хлип|лопнул|погнул",
    "fit": r"размер|не подош|не влез|не помещ",
    "material": r"запах|ржав|пластик|материал",
    "attachment": r"креплен|крепёж|крепеж|отвал|не держ|липуч",
    "condition": r"брак|царап|повреж|вмят|разбит",
    "completeness": r"комплект|недост|не хват|положили",
}


def reviews(doc):
    require(isinstance(doc, dict) and set(doc) == {"source_url", "sku", "researched_at", "sample"}, "invalid review sample")
    url = source(doc["source_url"]).geturl()
    require(string(doc["sku"],80), "invalid review SKU")
    stamp(doc["researched_at"])
    sample = doc["sample"]
    require(isinstance(sample,list) and len(sample) <= 100, "invalid review sample size")
    themes, written, negative = Counter(), 0, 0
    for row in sample:
        require(isinstance(row,dict) and set(row) == {"stars","text"}, "review row must include only stars and text")
        stars, text = row["stars"], row["text"]
        require(integer(stars,1) and stars <= 5 and (text is None or isinstance(text,str) and len(text)<=5000), "invalid review")
        if stars > 3 or not text or not text.strip():
            continue
        negative += 1
        matches = [k for k,p in THEMES.items() if re.search(p,text.casefold())]
        written += bool(matches)
        themes.update(matches)
    return dict(source_url=url, sku=doc["sku"], researched_at=doc["researched_at"], sampled=len(sample),
                negative_with_text=negative, classified=written, top_themes=dict(themes.most_common()),
                notice="Keyword matches in the observed sample only; not market-wide frequencies. Multiple themes per review; no raw text exported.")


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    sub = p.add_subparsers(dest="action",required=True)
    def add(name,*args):
        cmd = sub.add_parser(name)
        for arg in args:
            cmd.add_argument(arg, type=Path)
        return cmd
    add("validate","input")
    add("ingest","input").add_argument("--history",type=Path,default=DEFAULT)
    add("compare","old","new")
    add("score","new").add_argument("--old",type=Path)
    add("reviews","input")
    args = p.parse_args(argv)
    try:
        if args.action == "validate":
            out = dict(status="valid", observations=len(validate(load(args.input))["observations"]))
        elif args.action == "ingest":
            out = ingest(load(args.input),args.history)
        elif args.action == "compare":
            out = compare(load(args.old),load(args.new))
        elif args.action == "score":
            out = score(load(args.new),load(args.old) if args.old else None)
        else:
            out = reviews(load(args.input))
        sys.stdout.buffer.write(json_text(out).encode("utf-8"))
    except (ValueError,TypeError,OSError) as exc:
        print(f"Radar: {exc}",file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

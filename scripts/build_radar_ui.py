#!/usr/bin/env python3
"""Build a static, deterministic read model for the existing Product Radar pages."""
import argparse
import json
from pathlib import Path
import sys

import radar
import sourcing
import profit_radar

ROOT = Path(__file__).resolve().parents[1]
PHOTOS = ROOT / "data/research/china/radar-photo-evidence.json"
OUT = ROOT / "docs/assets/radar-data.json"


def clean_photos(photos):
    result = {}
    for platform, records in photos.items():
        if platform not in {"wildberries", "alibaba"}:
            raise ValueError(f"Unknown photo platform: {platform}")
        result[platform] = {}
        for ident, photo in records.items():
            if not isinstance(ident,str) or not ident.isdigit():
                raise ValueError("Photo key must be a marketplace identifier")
            if set(photo) != {"url", "source_url"}:
                raise ValueError("Photo evidence must have url and source_url")
            img = radar.source(photo["url"])
            origin = radar.source(photo["source_url"])
            if platform == "wildberries":
                if not img.hostname.endswith((".wbbasket.ru",".wb.ru",".wbstatic.net")):
                    raise ValueError(f"Not a known WB image host: {img.hostname}")
                if not (origin.hostname.endswith((".wildberries.ru",".wildberries.by")) and origin.path == f"/catalog/{ident}/detail.aspx"):
                    raise ValueError(f"WB photo source mismatch: {ident}")
            elif (not img.hostname.endswith((".alicdn.com",".alibaba.com"))
                  or not sourcing.alibaba_host(origin.hostname) or "/product-detail/" not in origin.path or ident not in origin.path):
                raise ValueError(f"Alibaba photo source mismatch: {ident}")
            result[platform][ident] = photo
    return result


def package():
    runs = [radar.validate(radar.load(p)) for p in radar.DEFAULT.glob("*.json")]
    runs.sort(key=lambda r: (radar.stamp(r["researched_at"]), radar.scope(r)))
    if not runs:
        raise ValueError("No verified public observations to build")
    base = radar.validate(radar.load(sourcing.WB_DEFAULT))
    research = sourcing.validate(sourcing.load(sourcing.ITEM_DEFAULT),base)
    # Pin the official comparison FX to the research date, not daily refresh time.
    reference=research["reference_fx"]["CNY"]
    fx=dict(currency="CNY",base_currency="RUB",status="ok",effective_date=reference["effective_date"],
            source=reference["source_url"],rate_rub_per_cny=reference["rate_rub_per_unit"])
    photos = clean_photos(radar.load(PHOTOS) if PHOTOS.exists() else {})
    pdir=ROOT / "data/profit-radar"
    template=profit_radar.load(pdir / "template-input.json")
    demo=profit_radar.load(pdir / "example-input.json")
    if demo.get("dataset_kind") != "synthetic_test":
        raise ValueError("the Profit Radar demo must be explicitly synthetic")
    pinned=profit_radar.load(ROOT / "tests/fixtures/profit-radar/cny-rub-2026-12-19.json")
    return dict(schema_version=1, runs=runs, research=research, photos=photos, cny=fx,
                research_file="data/research/china/" + sourcing.ITEM_DEFAULT.name,
                profit=dict(template=template,synthetic=profit_radar.evaluate(demo,pinned)))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    payload = radar.json_text(package())
    if args.check:
        if not OUT.exists() or OUT.read_text(encoding="utf-8") != payload:
            return sys.exit("Stale UI data: python scripts/build_radar_ui.py")
    else:
        OUT.parent.mkdir(exist_ok=True,parents=True)
        OUT.write_bytes(payload.encode("utf-8"))
    print(f"Radar UI bundle OK: {len(payload.encode('utf-8'))} bytes")


if __name__ == "__main__":
    main()

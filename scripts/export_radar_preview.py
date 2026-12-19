#!/usr/bin/env python3
"""Package the existing main page for offline review. Doesn't publish or edit it."""
import argparse
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ASSETS = ROOT / "docs/assets"


def single(s, marker, replacement):
    if s.count(marker) != 1:
        raise ValueError(f"Unexpected preview marker: {marker}")
    return s.replace(marker,replacement,1)


def pack():
    page=(ROOT / "docs/index.html").read_text(encoding="utf-8")
    page=re.sub(r'<link rel="manifest"[^>]+>',"",page)
    page=page.replace("if('serviceWorker' in navigator)","if(location.protocol !== 'file:' && 'serviceWorker' in navigator)")
    for stem in ("radar-research","radar-calculator"):
        css=(ASSETS / (stem+".css")).read_text(encoding="utf-8")
        if "</style" in css.lower():
            raise ValueError("Unsafe stylesheet terminator")
        page=single(page,f'<link rel="stylesheet" href="./assets/{stem}.css">',"<style>"+css+"</style>")
    data=(ASSETS / "radar-data.json").read_text(encoding="utf-8")
    data=data.replace("<",r"\u003c").replace(">",r"\u003e").replace("&",r"\u0026")
    for stem in ("radar-calculator","radar-profit-view"):
        page=single(page,f'<script defer src="./assets/{stem}.js"></script>',"")
    page=single(page,'<script defer src="./assets/radar-research.js" data-radar-assets="./assets/"></script>',"")
    scripts=[]
    for stem in ("radar-calculator","radar-profit-view","radar-research"):
        code=(ASSETS / (stem+".js")).read_text(encoding="utf-8")
        if "</script" in code.lower():
            raise ValueError("Unsafe script terminator")
        scripts.append('<script data-radar-assets="./">'+code+"</script>")
    page=single(page,"</body>",'<script type="application/json" id="radar-embedded-data">'+data+"</script>"+"".join(scripts)+"</body>")
    return page


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output",type=Path)
    p=parser.parse_args().output
    with p.open("x",encoding="utf-8") as file:
        file.write(pack())
    print(p)


if __name__=="__main__":
    main()

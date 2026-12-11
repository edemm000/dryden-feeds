#!/usr/bin/env python3
"""
Checks every generated feed against RSS 2.0 and Pinterest's auto-publish rules.
Exits non-zero on any error, so a bad build is never deployed.

    python generator/validate_feeds.py public
"""
import email.utils
import json
import sys
import urllib.parse
import xml.etree.ElementTree as ET
from pathlib import Path

MEDIA = "{http://search.yahoo.com/mrss/}"
ATOM = "{http://www.w3.org/2005/Atom}"


def check_feed(path: Path, out_root: Path, claimed_host: str) -> tuple[list[str], list[str], int]:
    errors, warnings = [], []
    raw = path.read_bytes()
    if not raw.startswith(b'<?xml version="1.0" encoding="UTF-8"?>'):
        errors.append("missing XML declaration")
    try:
        root = ET.fromstring(raw)
    except ET.ParseError as e:
        return [f"not well-formed XML: {e}"], [], 0
    if root.tag != "rss" or root.get("version") != "2.0":
        errors.append("root element is not <rss version=\"2.0\">")
    ch = root.find("channel")
    if ch is None:
        return errors + ["no <channel>"], warnings, 0
    for req in ("title", "link", "description"):
        if not (ch.findtext(req) or "").strip():
            errors.append(f"channel <{req}> missing")
    selfl = ch.find(f"{ATOM}link")
    if selfl is None or selfl.get("rel") != "self":
        warnings.append("no atom:link rel=self")
    items = ch.findall("item")
    guids = set()
    for n, it in enumerate(items, 1):
        where = f"item {n}"
        title = (it.findtext("title") or "").strip()
        link = (it.findtext("link") or "").strip()
        if not title:
            errors.append(f"{where}: no title")
        if not (it.findtext("description") or "").strip():
            errors.append(f"{where}: no description")
        u = urllib.parse.urlparse(link)
        if u.scheme != "https" or u.netloc != claimed_host:
            errors.append(f"{where}: link not on https://{claimed_host}: {link}")
        pd = it.findtext("pubDate")
        try:
            email.utils.parsedate_to_datetime(pd)
            if not pd.endswith("GMT"):
                warnings.append(f"{where}: pubDate not in GMT")
        except Exception:
            errors.append(f"{where}: bad pubDate {pd!r}")
        g = it.find("guid")
        if g is None or not (g.text or "").strip():
            errors.append(f"{where}: no guid")
        elif g.text in guids:
            errors.append(f"{where}: duplicate guid {g.text}")
        else:
            guids.add(g.text)
        mc = it.find(f"{MEDIA}content")
        if mc is None:
            errors.append(f"{where}: no media:content image")
            continue
        img = mc.get("url", "")
        iu = urllib.parse.urlparse(img)
        if iu.scheme != "https" or not iu.netloc:
            errors.append(f"{where}: image URL not absolute https: {img}")
        if mc.get("medium") != "image" or not (mc.get("type") or "").startswith("image/"):
            errors.append(f"{where}: media:content not marked as an image")
        w, h = mc.get("width"), mc.get("height")
        if w and int(w) < 600:
            warnings.append(f"{where}: image narrower than 600px")
        if "/apps/feeds/pins/" in img:
            local = out_root / "pins" / Path(iu.path).name
            if not local.exists():
                errors.append(f"{where}: generated Pin image missing: {local.name}")
    return errors, warnings, len(items)


def main() -> int:
    out_root = Path(sys.argv[1] if len(sys.argv) > 1 else "public")
    cfg = json.loads((Path(__file__).parent / "feeds_config.json").read_text())
    host = urllib.parse.urlparse(cfg["site"]["base_url"]).netloc
    report, failed = {}, False
    for f in sorted((out_root / "feeds").glob("*.xml")):
        e, w, n = check_feed(f, out_root, host)
        report[f.stem] = {"items": n, "errors": e, "warnings": w}
        failed |= bool(e)
        print(f"{f.stem:18} items={n:3}  errors={len(e)}  warnings={len(w)}")
        for msg in e[:10]:
            print("   ERROR", msg)
    (out_root / "validation.json").write_text(json.dumps(report, indent=2) + "\n")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())

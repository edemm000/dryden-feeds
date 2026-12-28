#!/usr/bin/env python3
"""
The Dryden RSS 2.0 feed generator.

Builds Pinterest-compatible RSS 2.0 feeds from the Shopify store's blog
articles, pages and metaobjects, and writes them as static XML files that are
served on https://thedryden.com/apps/feeds/<slug>.xml through a Shopify app
proxy.

Standard library only (Python 3.10+). Typical use (GitHub Actions):

    SHOPIFY_CLIENT_ID=... SHOPIFY_CLIENT_SECRET=... \
        python generator/build_feeds.py --out public

Other options (see README.md for setup):
    --limit N              override the item limit for every feed
    --from-survey DIR      build from JSONL snapshots instead of the live API
    --no-image-check       skip HTTP checks of image URLs
"""
from __future__ import annotations

import argparse
import datetime as dt
import email.utils
import hashlib
import html
import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
CONFIG_PATH = HERE / "feeds_config.json"
sys.path.insert(0, str(HERE))
PIN_VERSION = "2"  # bump to redraw every Pin image after a design change

# --------------------------------------------------------------------------
# Shopify Admin API
# --------------------------------------------------------------------------

class Shopify:
    def __init__(self, shop: str, api_version: str):
        self.shop = shop
        self.api_version = api_version
        self.token = os.environ.get("SHOPIFY_ADMIN_TOKEN") or self._client_credentials_token()
        self.calls = 0

    def _client_credentials_token(self) -> str:
        cid = os.environ.get("SHOPIFY_CLIENT_ID")
        secret = os.environ.get("SHOPIFY_CLIENT_SECRET")
        if not cid or not secret:
            sys.exit("Set SHOPIFY_CLIENT_ID and SHOPIFY_CLIENT_SECRET (or SHOPIFY_ADMIN_TOKEN).")
        body = urllib.parse.urlencode({
            "grant_type": "client_credentials", "client_id": cid, "client_secret": secret,
        }).encode()
        req = urllib.request.Request(
            f"https://{self.shop}/admin/oauth/access_token", data=body,
            headers={"Content-Type": "application/x-www-form-urlencoded", "Accept": "application/json"})
        with urllib.request.urlopen(req, timeout=30) as r:
            return json.load(r)["access_token"]

    def gql(self, query: str, variables: dict | None = None) -> dict:
        url = f"https://{self.shop}/admin/api/{self.api_version}/graphql.json"
        payload = json.dumps({"query": query, "variables": variables or {}}).encode()
        for attempt in range(6):
            req = urllib.request.Request(url, data=payload, headers={
                "Content-Type": "application/json", "X-Shopify-Access-Token": self.token})
            try:
                with urllib.request.urlopen(req, timeout=60) as r:
                    data = json.load(r)
            except urllib.error.HTTPError as e:
                if e.code in (429, 500, 502, 503, 504) and attempt < 5:
                    time.sleep(2 ** attempt)
                    continue
                raise
            self.calls += 1
            errs = data.get("errors")
            if errs:
                if any("THROTTLED" in json.dumps(x) for x in errs) and attempt < 5:
                    time.sleep(2 ** attempt)
                    continue
                raise RuntimeError(json.dumps(errs)[:2000])
            # Gentle on the rate limit: wait if the bucket is low.
            cost = data.get("extensions", {}).get("cost", {}).get("throttleStatus", {})
            if cost and cost.get("currentlyAvailable", 1000) < 300:
                time.sleep(2)
            return data["data"]
        raise RuntimeError("Shopify API: too many retries")

    def paginate(self, query: str, root: str, variables: dict | None = None):
        after = None
        while True:
            v = dict(variables or {}, after=after)
            conn = self.gql(query, v)[root]
            yield from conn["nodes"]
            if not conn["pageInfo"]["hasNextPage"]:
                return
            after = conn["pageInfo"]["endCursor"]


IMAGE_FRAGMENT = "reference { ... on MediaImage { image { url width height altText } } }"

ARTICLES_Q = """
query($after: String) {
  articles(first: 100, after: $after, sortKey: ID) {
    pageInfo { hasNextPage endCursor }
    nodes {
      id handle title publishedAt isPublished tags summary body
      image { url width height altText }
      blog { handle }
      canon: metafield(namespace: "dryden", key: "canonical") { value }
      hidden: metafield(namespace: "seo", key: "hidden") { value }
      desc: metafield(namespace: "global", key: "description_tag") { value }
      excl: metafield(namespace: "rss", key: "exclude") { value }
      pin: metafield(namespace: "rss", key: "pin_image") { %s }
    }
  }
}""" % IMAGE_FRAGMENT

PAGES_Q = """
query($after: String) {
  pages(first: 100, after: $after, sortKey: ID) {
    pageInfo { hasNextPage endCursor }
    nodes {
      id handle title templateSuffix isPublished publishedAt createdAt updatedAt bodySummary body
      hidden: metafield(namespace: "seo", key: "hidden") { value }
      desc: metafield(namespace: "global", key: "description_tag") { value }
      excl: metafield(namespace: "rss", key: "exclude") { value }
      pin: metafield(namespace: "rss", key: "pin_image") { %s }
    }
  }
}""" % IMAGE_FRAGMENT

METAOBJECTS_Q = """
query($type: String!, $after: String) {
  metaobjects(type: $type, first: 100, after: $after) {
    pageInfo { hasNextPage endCursor }
    nodes {
      id handle type createdAt updatedAt
      capabilities { publishable { status } onlineStore { templateSuffix } }
      fields { key value type %s }
    }
  }
}""" % IMAGE_FRAGMENT

METAOBJECT_DEF_Q = """
query($type: String!) {
  metaobjectDefinitionByType(type: $type) {
    capabilities { onlineStore { enabled data { urlHandle } } publishable { enabled } }
  }
}"""


def fetch_live(cfg: dict) -> dict:
    s = Shopify(cfg["site"]["shop_domain"], cfg["site"]["api_version"])
    data = {"articles": list(s.paginate(ARTICLES_Q, "articles")),
            "pages": list(s.paginate(PAGES_Q, "pages")),
            "metaobjects": [], "metaobject_defs": {}}
    for t in cfg["metaobject_types"]:
        try:  # needs read_metaobject_definitions; optional
            d = s.gql(METAOBJECT_DEF_Q, {"type": t})["metaobjectDefinitionByType"]
        except Exception:
            d = None
        data["metaobject_defs"][t] = d
        try:
            data["metaobjects"] += list(s.paginate(METAOBJECTS_Q, "metaobjects", {"type": t}))
        except Exception as e:  # noqa: BLE001
            print(f"::warning title=Metaobjects skipped::{t}: {str(e)[:200]}")
    data["api_calls"] = s.calls
    return data


def fetch_survey(folder: Path) -> dict:
    """Offline mode: JSONL snapshots with the same shape as the API nodes."""
    def load(name):
        p = folder / f"{name}.jsonl"
        return [json.loads(l) for l in p.open()] if p.exists() else []
    pages = {p["id"]: p for p in load("pages") + load("pages_nf")}
    mo = load("mo")
    defs = {t: {"capabilities": {"onlineStore": {"enabled": True}, "publishable": {"enabled": True}}}
            for t in {m["type"] for m in mo}}
    return {"articles": load("articles"), "pages": list(pages.values()),
            "metaobjects": mo, "metaobject_defs": defs, "api_calls": 0}

def fetch_bulk(folder: Path) -> dict:
    """Fallback: JSONL exports from Shopify bulk operations (same node shape as the API)."""
    import gzip
    def load(name):
        for p, opener in ((folder / f"{name}.jsonl", open), (folder / f"{name}.jsonl.gz", gzip.open)):
            if p.exists():
                with opener(p, "rt") as fh:
                    return [json.loads(l) for l in fh if l.strip()]
        return []
    defs, mos = {}, []
    for row in load("metaobjects"):
        if "__parentId" in row:
            mos.append(row)
        elif row.get("type"):
            defs[row["type"]] = {"capabilities": row.get("capabilities")}
    arts = [r for r in load("articles") if "__parentId" not in r]
    pages = [r for r in load("pages") if "__parentId" not in r]
    if not arts or not mos:
        raise RuntimeError(f"snapshot in {folder} is incomplete")
    return {"articles": arts, "pages": pages, "metaobjects": mos,
            "metaobject_defs": defs, "api_calls": 0}

# --------------------------------------------------------------------------
# Normalising content into feed items
# --------------------------------------------------------------------------

TAG_RE = re.compile(r"<[^>]+>")
WS_RE = re.compile(r"\s+")
IMG_RE = re.compile(r"<img[^>]+src=[\"']([^\"']+)[\"']", re.I)
# Characters that are not allowed in XML 1.0.
BAD_XML_RE = re.compile("[\x00-\x08\x0b\x0c\x0e-\x1f￾￿]")


def plain_text(s: str | None) -> str:
    if not s:
        return ""
    s = re.sub(r"<(script|style)[^>]*>.*?</\1>", " ", s, flags=re.S | re.I)
    s = TAG_RE.sub(" ", s)
    s = html.unescape(s)
    s = BAD_XML_RE.sub("", s)
    return WS_RE.sub(" ", s).strip()


def truncate(s: str, n: int) -> str:
    if len(s) <= n:
        return s
    cut = s[: n - 1].rsplit(" ", 1)[0].rstrip(" ,;:-")
    return cut + "…"


def https(url: str | None) -> str | None:
    if not url:
        return None
    url = url.strip()
    if url.startswith("//"):
        url = "https:" + url
    elif url.startswith("http://"):
        url = "https://" + url[7:]
    if not url.startswith("https://"):
        return None
    return url


def image_type(url: str) -> str:
    path = urllib.parse.urlparse(url).path.lower()
    for ext, t in ((".png", "image/png"), (".webp", "image/webp"), (".gif", "image/gif")):
        if path.endswith(ext):
            return t
    return "image/jpeg"


def image_obj(img: dict | None) -> dict | None:
    if not img or not img.get("url"):
        return None
    url = https(img["url"])
    if not url:
        return None
    return {"url": url, "width": img.get("width"), "height": img.get("height"),
            "alt": img.get("altText") or "", "type": image_type(url)}


def ref_image(mf: dict | None) -> dict | None:
    if not mf:
        return None
    ref = mf.get("reference") or {}
    return image_obj(ref.get("image"))


def truthy(mf: dict | None) -> bool:
    return bool(mf) and str(mf.get("value", "")).strip().lower() in ("true", "1", "yes")


def gid_num(gid: str) -> str:
    return gid.rsplit("/", 1)[-1]


def parse_date(s: str | None) -> dt.datetime | None:
    if not s:
        return None
    return dt.datetime.fromisoformat(s.replace("Z", "+00:00"))


class Item:
    __slots__ = ("guid", "kind", "url", "title", "description", "feed_description", "feed_date", "feed_guid", "feed_link", "date", "image",
                 "tags", "handle", "suffix", "mo_type", "exclude_reason")

    def __init__(self, **kw):
        for k in self.__slots__:
            setattr(self, k, kw.get(k))


def build_items(data: dict, cfg: dict, now: dt.datetime) -> list[Item]:
    base = cfg["site"]["base_url"].rstrip("/")
    dmax = cfg["defaults"]["description_max_chars"]
    ex = cfg["exclude"]
    ex_handles = set(ex["page_handles"])
    ex_suffixes = set(ex["page_template_suffixes"])
    ex_tags = {t.lower() for t in ex["article_tags"]}
    blogs = set(cfg["site"]["blog_handles"])
    items: list[Item] = []

    for a in data["articles"]:
        blog = (a.get("blog") or {}).get("handle") or "blog"
        url = f"{base}/blogs/{blog}/{a['handle']}"
        img = ref_image(a.get("pin")) or image_obj(a.get("image"))
        if not img and a.get("first_img"):          # offline snapshot
            img = image_obj({"url": a["first_img"]})
        if not img and a.get("body"):
            m = IMG_RE.search(a["body"])
            img = image_obj({"url": m.group(1)}) if m else None
        desc = (a.get("desc") or {}).get("value") or plain_text(a.get("summary")) \
            or plain_text(a.get("body"))
        it = Item(guid=f"thedryden-article-{gid_num(a['id'])}", kind="article", url=url,
                  title=plain_text(a["title"]), description=truncate(plain_text(desc), dmax),
                  date=parse_date(a.get("publishedAt")), image=img,
                  tags=[t for t in a.get("tags", [])], handle=a["handle"])
        canon = (a.get("canon") or {}).get("value")
        if blog not in blogs:
            it.exclude_reason = "other blog"
        elif not a.get("isPublished") or not it.date or it.date > now:
            it.exclude_reason = "draft or unpublished"
        elif truthy(a.get("hidden")):
            it.exclude_reason = "noindex (hidden from search)"
        elif truthy(a.get("excl")) or ex_tags & {t.lower() for t in it.tags}:
            it.exclude_reason = "manually excluded"
        elif canon and canon.rstrip("/") != f"/blogs/{blog}/{a['handle']}":
            it.exclude_reason = "duplicate (canonical points elsewhere)"
        items.append(it)

    for p in data["pages"]:
        url = f"{base}/pages/{p['handle']}"
        img = ref_image(p.get("pin"))
        if not img and p.get("first_img"):
            img = image_obj({"url": p["first_img"]})
        if not img and p.get("body"):
            m = IMG_RE.search(p["body"])
            img = image_obj({"url": m.group(1)}) if m else None
        desc = (p.get("desc") or {}).get("value") or plain_text(p.get("bodySummary"))
        if not desc:  # food pages keep the useful line in the title after the colon
            desc = p["title"]
        it = Item(guid=f"thedryden-page-{gid_num(p['id'])}", kind="page", url=url,
                  title=plain_text(p["title"]), description=truncate(plain_text(desc), dmax),
                  date=parse_date(p.get("publishedAt") or p.get("createdAt")), image=img,
                  tags=[], handle=p["handle"], suffix=p.get("templateSuffix") or "")
        if not p.get("isPublished") or not it.date or it.date > now:
            it.exclude_reason = "draft or unpublished"
        elif truthy(p.get("hidden")):
            it.exclude_reason = "noindex (hidden from search)"
        elif truthy(p.get("excl")) or p["handle"] in ex_handles or it.suffix in ex_suffixes:
            it.exclude_reason = "utility, hub or excluded page"
        items.append(it)

    mo_cfg = cfg["metaobject_types"]
    for m in data["metaobjects"]:
        t = m["type"]
        c = mo_cfg.get(t)
        if not c:
            continue
        d = (data["metaobject_defs"].get(t) or {}).get("capabilities", {})
        url_handle = ((d.get("onlineStore") or {}).get("data") or {}).get("urlHandle") or c["url_handle"]
        f = {x["key"]: x for x in m.get("fields", [])}
        val = lambda k: (f.get(k) or {}).get("value")
        title = plain_text(val(c["title_field"]) or m["handle"].replace("-", " ").capitalize())
        desc = next((plain_text(val(k)) for k in c["description_fields"] if val(k)), "") or title
        img = ref_image(f.get(c["image_field"]))
        it = Item(guid=f"thedryden-{t.replace('_', '-')}-{gid_num(m['id'])}", kind="metaobject",
                  url=f"{base}/pages/{url_handle}/{m['handle']}", title=title,
                  description=truncate(desc, dmax), date=parse_date(m.get("createdAt")),
                  image=img, tags=[], handle=m["handle"], mo_type=t)
        status = ((m.get("capabilities") or {}).get("publishable") or {}).get("status", "ACTIVE")
        if status != "ACTIVE":
            it.exclude_reason = "draft or unpublished"
        elif not (d.get("onlineStore") or {}).get("enabled", True):
            it.exclude_reason = "no web page"
        items.append(it)

    # Broken: missing title or link outside the claimed domain.
    host = urllib.parse.urlparse(base).netloc
    for it in items:
        if it.exclude_reason:
            continue
        if not it.title:
            it.exclude_reason = "broken (no title)"
        elif urllib.parse.urlparse(it.url).netloc != host:
            it.exclude_reason = "link outside claimed domain"

    # Duplicates: same URL or same normalised title -> keep the earliest (stable GUID).
    seen_url, seen_title = {}, {}
    for it in sorted([i for i in items if not i.exclude_reason], key=lambda i: (i.date, i.guid)):
        key_t = re.sub(r"[^a-z0-9]+", " ", it.title.lower()).strip()
        if it.url in seen_url or key_t in seen_title:
            it.exclude_reason = "duplicate title or URL"
            continue
        seen_url[it.url] = it
        seen_title[key_t] = it
    return items

# --------------------------------------------------------------------------
# Image checks (cached between runs)
# --------------------------------------------------------------------------

def check_images(items: list[Item], cache_path: Path, max_new: int = 400) -> None:
    cache = {}
    if cache_path.exists():
        cache = json.loads(cache_path.read_text())
    checked = 0
    for it in items:
        if it.exclude_reason or not it.image:
            continue
        u = it.image["url"]
        if u not in cache and checked < max_new:
            checked += 1
            ok = False
            try:
                req = urllib.request.Request(u, method="HEAD", headers={"User-Agent": "TheDrydenFeeds/1.0"})
                with urllib.request.urlopen(req, timeout=20) as r:
                    ctype = r.headers.get("Content-Type", "")
                    ok = r.status == 200 and ctype.startswith("image/")
                    if ok and ctype in ("image/png", "image/webp", "image/gif", "image/jpeg"):
                        it.image["type"] = ctype
                    length = r.headers.get("Content-Length")
                    cache[u] = {"ok": ok, "type": ctype, "length": int(length) if length else None}
            except Exception:
                cache[u] = {"ok": False}
        entry = cache.get(u)
        if entry and not entry.get("ok"):
            it.image = None  # broken image: treated as no image
        elif entry and entry.get("type", "").startswith("image/"):
            it.image["type"] = entry["type"]
    cache_path.parent.mkdir(parents=True, exist_ok=True)
    cache_path.write_text(json.dumps(cache, indent=0, sort_keys=True))

# --------------------------------------------------------------------------
# Feed membership
# --------------------------------------------------------------------------

def matches(it: Item, rule: dict) -> bool:
    if it.kind == "article":
        r = rule.get("articles")
        if not r:
            return False
        if r.get("all"):
            return True
        if r.get("tag_regex"):
            rx = re.compile(r["tag_regex"], re.I)
            if any(rx.search(t) for t in it.tags):
                return True
        if r.get("title_regex") and re.search(r["title_regex"], it.title, re.I):
            return True
        return False
    if it.kind == "page":
        r = rule.get("pages")
        if not r:
            return False
        if r.get("not_title_regex") and re.search(r["not_title_regex"], it.title, re.I):
            return False
        if r.get("all"):
            return True
        if it.suffix and it.suffix in r.get("template_suffixes", []):
            return True
        if r.get("handle_regex") and re.search(r["handle_regex"], it.handle, re.I):
            return True
        if r.get("title_regex") and re.search(r["title_regex"], it.title, re.I):
            return True
        return False
    if it.kind == "metaobject":
        types = rule.get("metaobjects") or []
        return "*" in types or it.mo_type in types
    return False

# --------------------------------------------------------------------------
# RSS 2.0 output
# --------------------------------------------------------------------------

def x(s) -> str:
    """Escape text for XML element content and attribute values."""
    s = BAD_XML_RE.sub("", str(s))
    return (s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
             .replace('"', "&quot;").replace("'", "&apos;"))


def rfc822(d: dt.datetime) -> str:
    return email.utils.format_datetime(d.astimezone(dt.timezone.utc), usegmt=True)


# --------------------------------------------------------------------------
# Hashtags (added to the end of each description)
# --------------------------------------------------------------------------

TOPIC_TAGS = {
    "calculator": ["FreeCalculator", "OnlineCalculator"], "tool": ["FreeTools", "OnlineTools"], "nutrition": ["Nutrition", "HealthyEating"],
    "recipe": ["HealthyRecipes", "EasyRecipes"], "workout": ["Workout", "HomeWorkout"],
    "running": ["Running", "RunningTips"], "finance": ["PersonalFinance", "MoneyTips"],
    "printable": ["FreePrintable", "Printables"], "fitness": ["Fitness", "FitnessTips"],
    "challenge": ["FitnessChallenge", "30DayChallenge"], "guide": ["HowTo", "UsefulTips"],
}
TYPE_TAGS = {
    "recipe": ["Recipe"], "smoothie": ["Smoothie", "SmoothieRecipe"], "exercise": ["StrengthTraining", "ExerciseTips"],
    "class_workout": ["WorkoutPlan"], "pilates_workout": ["Pilates", "PilatesWorkout"],
    "yoga_flow": ["Yoga", "YogaFlow"], "yoga_pose": ["Yoga", "YogaPoses"],
    "pilates_exercise": ["Pilates"], "activity": ["StayActive"],
}
KEYWORD_TAGS = [
    (r"\bmarathon\b", "Marathon"), (r"\bhalf marathon\b", "HalfMarathon"), (r"\b5k\b", "5K"), (r"\b10k\b", "10K"),
    (r"\brunn?(ing|er|s)?\b", "Running"), (r"\bpace\b", "RunningPace"), (r"\bwalk(ing)?\b", "Walking"),
    (r"\bsteps?\b", "StepCount"), (r"\bhyrox\b", "HYROX"), (r"\bcalorie|\bkcal\b", "Calories"),
    (r"\bprotein\b", "HighProtein"), (r"\bketo\b", "Keto"), (r"\bmacros?\b", "Macros"), (r"\bcarbs?\b", "Carbs"),
    (r"\bweight loss\b|\blose weight\b", "WeightLoss"), (r"\bbmi\b", "BMI"), (r"\btdee\b", "TDEE"),
    (r"\bbmr\b", "BMR"), (r"\bmeal prep\b", "MealPrep"), (r"\bmeal plan", "MealPlan"), (r"\bsmoothie", "Smoothie"),
    (r"\bvegan\b", "Vegan"), (r"\bvegetarian\b", "Vegetarian"), (r"\bbreakfast\b", "BreakfastIdeas"),
    (r"\bsoup\b", "SoupRecipe"), (r"\bsalad\b", "SaladRecipe"), (r"\bchicken\b", "ChickenRecipes"),
    (r"\bfruit|\bberr(y|ies)\b|\bapple|\bbanana|\bmango|\borange\b", "Fruit"),
    (r"\bvegetable|\bcabbage|\bspinach|\bkale|\bcarrot|\bbroccoli|\bpotato", "Vegetables"),
    (r"\byoga\b", "Yoga"), (r"\bpilates\b", "Pilates"), (r"\bstretch", "Stretching"), (r"\bsquat", "Squats"),
    (r"\bplank\b", "Plank"), (r"\bpush-?ups?\b", "PushUps"), (r"\bglute", "GluteWorkout"), (r"\babs?\b|\bcore\b", "CoreWorkout"),
    (r"\bgym\b", "GymLife"), (r"\bstrength\b", "StrengthTraining"), (r"\bhiit\b", "HIIT"), (r"\bkettlebell", "Kettlebell"),
    (r"\bdumbbell", "Dumbbells"), (r"\bcycling|\bbike\b", "Cycling"), (r"\bswim", "Swimming"),
    (r"\bsleep\b", "Sleep"), (r"\bwater intake|\bhydration", "Hydration"), (r"\bchallenge\b", "Challenge"),
    (r"\bbudget", "Budgeting"), (r"\bsav(ing|ings|e)\b", "SavingMoney"), (r"\bdebt\b", "DebtFree"),
    (r"\bsalary|\bpay rise|\bwage", "Salary"), (r"\binterest\b", "CompoundInterest"), (r"\bmortgage", "Mortgage"),
    (r"\bvat\b", "VAT"), (r"\bchecklist\b", "Checklist"), (r"\bplanner\b", "Planner"), (r"\bcalendar\b", "Calendar"),
    (r"\btemplate\b", "Template"), (r"\bconvert|\bconverter|\bin miles\b|\bin km\b|\bto cups\b", "UnitConversion"),
    (r"\bbaking|\bcups?\b|\bgrams?\b", "BakingTips"), (r"\bworkouts?\b", "Workout"), (r"\browing\b", "Rowing"),
    (r"\bmeals?\b", "MealIdeas"), (r"\btrampoline|\brebounder", "Rebounding"), (r"\btip\b|\bbill split", "MoneyTips"),
    (r"\bcertificate|\bpersonal trainer|\bclient", "PersonalTrainer"), (r"\bsugar\b", "LessSugar"),
    (r"\bmindful", "Mindfulness"), (r"\btraining plan", "TrainingPlan"), (r"\buk\b", "UK"),
]
SKIP_TAG = re.compile(r"^(q&a|how-to guide|explainer|plan|health|beginner guides|education|app|digital|"
                      r"dryden-seo-\d+|age[- ].*|age-grade.*|class by age|uk|black-friday|.*\d{3,}.*)$", re.I)


def camel(tag: str) -> str:
    words = re.findall(r"[A-Za-z0-9]+", tag)
    out = "".join(w if w.isupper() and len(w) <= 4 else w[:1].upper() + w[1:].lower() for w in words)
    return out if 3 <= len(out) <= 28 and not out.isdigit() else ""


def hashtags_for(it: "Item", style: str, n: int = 5) -> list[str]:
    tags: list[str] = []
    for t in it.tags:
        if not SKIP_TAG.match(t.strip()):
            c = camel(t)
            if c:
                tags.append(c)
    tags += TYPE_TAGS.get(it.mo_type or "", [])
    for rx, tg in KEYWORD_TAGS:
        if re.search(rx, it.title, re.I):
            tags.append(tg)
    tags += TOPIC_TAGS.get(style, [])
    tags += ["TheDryden", "HealthyLiving" if style not in ("finance", "printable", "guide") else "LifeHacks"]
    seen, out = set(), []
    for t in tags:
        if t.lower() not in seen:
            seen.add(t.lower())
            out.append(t)
    return out[:n]


def with_hashtags(desc: str, tags: list[str], limit: int = 500) -> str:
    if not tags:
        return desc
    tail = " ".join("#" + t for t in tags)
    room = limit - len(tail) - 2
    return f"{truncate(desc, room)}\n\n{tail}" if room > 40 else desc


def render_feed(feed: dict, items: list[Item], cfg: dict) -> str:
    site = cfg["site"]
    self_url = f"{site['feed_base_url'].rstrip('/')}/{feed['slug']}.xml"
    title = f"{site['name']} – {feed['title']}"
    last = max((getattr(i, "feed_date", None) or i.date for i in items), default=None)
    out = ['<?xml version="1.0" encoding="UTF-8"?>',
           '<rss version="2.0" xmlns:atom="http://www.w3.org/2005/Atom" '
           'xmlns:media="http://search.yahoo.com/mrss/">',
           "<channel>",
           f"<title>{x(title)}</title>",
           f"<link>{x(site['base_url'])}</link>",
           f"<description>{x(feed['description'])}</description>",
           f"<language>{x(site['language'])}</language>",
           f'<atom:link href="{x(self_url)}" rel="self" type="application/rss+xml"/>',
           "<generator>The Dryden feed generator</generator>",
           "<ttl>60</ttl>"]
    if last:
        out.append(f"<lastBuildDate>{rfc822(last)}</lastBuildDate>")
        out.append(f"<pubDate>{rfc822(last)}</pubDate>")
    if site.get("logo_url"):
        out += ["<image>", f"<url>{x(site['logo_url'])}</url>", f"<title>{x(title)}</title>",
                f"<link>{x(site['base_url'])}</link>", "</image>"]
    for it in items:
        img = it.image
        out.append("<item>")
        out.append(f"<title>{x(it.title)}</title>")
        out.append(f"<link>{x(getattr(it, 'feed_link', None) or it.url)}</link>")
        out.append(f"<description>{x(getattr(it, 'feed_description', None) or it.description)}</description>")
        out.append(f"<pubDate>{rfc822(getattr(it, 'feed_date', None) or it.date)}</pubDate>")
        out.append(f'<guid isPermaLink="false">{x(getattr(it, "feed_guid", None) or it.guid)}</guid>')
        for t in it.tags[:5]:
            out.append(f"<category>{x(t)}</category>")
        attrs = f'url="{x(img["url"])}" medium="image" type="{x(img["type"])}"'
        if img.get("width") and img.get("height"):
            attrs += f' width="{int(img["width"])}" height="{int(img["height"])}"'
        out.append(f"<media:content {attrs}>")
        out.append(f"<media:title>{x(it.title)}</media:title>")
        if img.get("alt"):
            out.append(f'<media:description type="plain">{x(img["alt"])}</media:description>')
        out.append("</media:content>")
        out.append("</item>")
    out += ["</channel>", "</rss>", ""]
    return "\n".join(out)

# --------------------------------------------------------------------------
# Main
# --------------------------------------------------------------------------

def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default="public")
    ap.add_argument("--limit", type=int)
    ap.add_argument("--from-survey")
    ap.add_argument("--fallback-snapshot", help="bulk-export folder to use if the live API refuses")
    ap.add_argument("--no-image-check", action="store_true")
    ap.add_argument("--reuse", help="previous build folder; unchanged Pin images are copied from it")
    ap.add_argument("--now", help="ISO time to use as 'now' (testing)")
    args = ap.parse_args()

    cfg = json.loads(CONFIG_PATH.read_text())
    d = cfg["defaults"]
    now = parse_date(args.now) if args.now else dt.datetime.now(dt.timezone.utc)
    if args.from_survey:
        data = fetch_survey(Path(args.from_survey))
    else:
        try:
            data = fetch_live(cfg)
        except Exception as e:  # noqa: BLE001
            snap = Path(args.fallback_snapshot) if args.fallback_snapshot else Path(__file__).parent / "snapshot"
            if not (snap and snap.exists()):
                raise
            print(f"::warning title=Using saved copy of the store::Shopify refused the live request "
                  f"({str(e)[:160]}). Built from the saved export in {snap}; new content added since "
                  f"the export will appear once the live connection works again.")
            data = fetch_bulk(snap)
    items = build_items(data, cfg, now)

    if d.get("check_images") and not args.no_image_check:
        check_images(items, Path(args.out).parent / ".cache" / "image_checks.json")

    min_w = d.get("min_image_width") or 0
    fallback = image_obj({"url": d["fallback_image"]}) if d.get("fallback_image") else None
    gen = d.get("generate_pins", True)
    pin_base = f"{cfg['site']['feed_base_url'].rstrip('/')}/pins"
    for it in items:
        if it.exclude_reason:
            continue
        if it.image and it.image.get("width") and it.image["width"] < min_w:
            it.image = None                      # too small for a good Pin
        if it.image:
            continue
        if gen:
            it.image = {"url": f"{pin_base}/{it.guid}.jpg", "width": 1000, "height": 1500,
                        "alt": it.title, "type": "image/jpeg", "generated": True}
        elif fallback:
            it.image = dict(fallback)
        elif d.get("require_image", True):
            it.exclude_reason = "no image"

    out_dir = Path(args.out)  # the app proxy maps /apps/feeds/FILE to the site root
    out_dir.mkdir(parents=True, exist_ok=True)
    stats = {"generated_at": now.isoformat(timespec="seconds"), "api_calls": data["api_calls"],
             "content_scanned": {"articles": len(data["articles"]), "pages": len(data["pages"]),
                                 "metaobjects": len(data["metaobjects"])},
             "exclusions": {}, "feeds": {}}
    for it in items:
        if it.exclude_reason:
            stats["exclusions"][it.exclude_reason] = stats["exclusions"].get(it.exclude_reason, 0) + 1

    if d.get("hashtags", True):
        from pins import style_for
        for it in items:
            if not it.exclude_reason:
                st = style_for(it.kind, it.title, it.tags, it.suffix or "", it.mo_type or "", it.handle)
                it.feed_description = with_hashtags(it.description, hashtags_for(it, st, d.get("max_hashtags", 5)))

    # Drip release: Pinterest only picks up items newer than the last ones it
    # has seen, so each day a fresh batch of older content is "released" with
    # that day's date. New content joins the front of the queue.
    drip = d.get("drip") or {}
    state = None
    if drip.get("per_day"):
        state_name = "drip-state.json"
        prev = Path(args.reuse) / state_name if args.reuse else None
        if prev and prev.exists():
            state = json.loads(prev.read_text())
        elif (out_dir / state_name).exists():
            state = json.loads((out_dir / state_name).read_text())
    eligible_by_feed = {}
    for feed in cfg["feeds"]:
        el = [i for i in items if matches(i, feed["match"]) and not i.exclude_reason]
        el.sort(key=lambda i: (i.date, i.guid), reverse=True)
        eligible_by_feed[feed["slug"]] = el
    all_eligible = {i.guid: i for el in eligible_by_feed.values() for i in el}
    if drip.get("per_day"):
        if state is not None and state.get("epoch") != drip.get("epoch"):
            state = None    # config asked for a fresh start
        if state is None:   # first run: what Pinterest already saw keeps its real date
            state = {"started": now.isoformat(timespec="seconds"), "released": {}, "last_release_day": "",
                     "epoch": drip.get("epoch")}
            for slug in drip.get("seed_feeds", list(eligible_by_feed)):
                for i in eligible_by_feed.get(slug, [])[: drip.get("seed_per_feed", 50)]:
                    state["released"][i.guid] = i.date.isoformat(timespec="seconds")
        rel = state["released"]
        started = parse_date(state["started"])
        # New content is not released at once any more (a bulk import could flood the
        # feed past Pinterest's 200 a day); it is newest, so it heads the daily queue.
        today = now.date().isoformat()
        done_today = state.get("last_release_count", 0) if state.get("last_release_day") == today else 0
        if done_today < drip["per_day"]:
            # Take turns across the feeds (newest first within each) so every
            # feed gets some new items each day.
            queues = [[i for i in eligible_by_feed[f["slug"]] if i.guid not in rel] for f in cfg["feeds"]]
            todo, picked, want = [], set(), drip["per_day"] - done_today
            while len(todo) < want and any(queues):
                for q in queues:
                    while q and q[0].guid in picked:
                        q.pop(0)
                    if q and len(todo) < want:
                        i = q.pop(0); picked.add(i.guid); todo.append(i)
            for n, i in enumerate(todo):
                rel[i.guid] = (now - dt.timedelta(seconds=n)).replace(microsecond=0).isoformat()
            state["last_release_day"] = today
            state["last_release_count"] = done_today + len(todo)
        # Pinterest remembers every item ID it has processed, including the ones
        # it saw (but never pinned) when the feeds briefly held everything, so
        # items released from now on get a fresh ID and a tagged link. The few
        # items Pinterest already pinned keep their old ID, so none are pinned twice.
        sfx = drip.get("guid_suffix", "")
        utm = drip.get("link_params", "")
        for g, i in all_eligible.items():
            if g in rel:
                i.feed_date = parse_date(rel[g])
                if i.feed_date != i.date.replace(microsecond=0):   # re-dated by the drip, not original
                    if sfx:
                        i.feed_guid = f"{g}-{sfx}"
                    if utm:
                        i.feed_link = i.url + ("&" if "?" in i.url else "?") + utm
        state["remaining"] = sum(1 for g in all_eligible if g not in rel)
        (out_dir / "drip-state.json").write_text(json.dumps(state, sort_keys=True))
        stats["drip"] = {k: state.get(k) for k in ("started", "last_release_day", "last_release_count", "remaining")}
        stats["drip"]["released"] = len(rel)

    in_any_feed: list[Item] = list(all_eligible.values())   # Pin images for everything, ready for release
    for feed in cfg["feeds"]:
        limit = args.limit if args.limit is not None else feed.get("limit", d["limit"])
        eligible = eligible_by_feed[feed["slug"]]
        if state is not None:
            # Leave out the items Pinterest already pinned before the drip started
            # (they keep their original date), so reconnecting a feed can't repin them.
            manual = set(json.loads((Path(__file__).parent / "manual_posted.json").read_text())) \
                if (Path(__file__).parent / "manual_posted.json").exists() else set()
            pool = [i for i in eligible if i.guid in state["released"] and i.guid not in manual
                    and (i.feed_date != i.date.replace(microsecond=0) or i.date >= started)]
            pool.sort(key=lambda i: (i.feed_date, i.guid), reverse=True)
            limit = limit or drip.get("window", 300)
            chosen = pool[:limit]
        else:
            chosen = eligible[:limit] if limit else eligible
        xml = render_feed(feed, chosen, cfg)
        path = out_dir / f"{feed['slug']}.xml"
        if not path.exists() or path.read_text() != xml:   # write only on change
            path.write_text(xml)
        missing_img = sum(1 for i in eligible if i.image and i.image.get("generated"))
        stats["feeds"][feed["slug"]] = {
            "url": f"{cfg['site']['feed_base_url']}/{feed['slug']}.xml",
            "eligible": len(eligible), "in_feed": len(chosen), "limit": limit,
            "with_real_photo": len(eligible) - missing_img, "using_generated_pin": missing_img,
            "content_hash": hashlib.sha256(xml.encode()).hexdigest()[:16]}

    # Make the branded Pin images for every item that is in a feed and needs one.
    # An image is only redrawn when its title or style changes: unchanged ones are
    # copied from the previous build (--reuse), so a run stays quick.
    needed = {i.guid: i for i in in_any_feed if i.image and i.image.get("generated")}
    pin_dir = Path(args.out) / "pins"
    reuse_dir = Path(args.reuse) / "pins" if args.reuse else None
    old_manifest = {}
    if reuse_dir and (reuse_dir / "manifest.json").exists():
        old_manifest = json.loads((reuse_dir / "manifest.json").read_text())
    manifest, drawn, reused = {}, 0, 0
    if needed:
        import shutil
        from pins import make_pin, style_for
        pin_dir.mkdir(parents=True, exist_ok=True)
        for guid, it in needed.items():
            style = style_for(it.kind, it.title, it.tags, it.suffix or "", it.mo_type or "", it.handle)
            key = hashlib.sha1(f"{PIN_VERSION}|{style}|{it.title}|{it.description}".encode()).hexdigest()[:16]
            manifest[guid] = key
            target = pin_dir / f"{guid}.jpg"
            if target.exists() and old_manifest.get(guid) == key:
                reused += 1
                continue
            src = reuse_dir / f"{guid}.jpg" if reuse_dir else None
            if src and src.exists() and old_manifest.get(guid) == key:
                shutil.copyfile(src, target)
                reused += 1
                continue
            make_pin(it.title, style, target, seed=int(hashlib.md5(guid.encode()).hexdigest()[:6], 16),
                     description=it.description)
            drawn += 1
    if pin_dir.exists():
        for f in pin_dir.glob("*.jpg"):   # items that have left every feed
            if f.stem not in needed:
                f.unlink()
        (pin_dir / "manifest.json").write_text(json.dumps(manifest, sort_keys=True))
    stats["pin_images"] = {"generated": len(needed), "drawn_this_run": drawn, "reused": reused,
                           "real_photos": len({i.guid for i in in_any_feed if i.image and not i.image.get("generated")})}

    (Path(args.out) / "stats.json").write_text(json.dumps(stats, indent=2) + "\n")
    rows = "".join(
        f'<li><a href="{x(v["url"])}">{x(f["title"])}</a> – {v["in_feed"]} items</li>'
        for f in cfg["feeds"] for v in [stats["feeds"][f["slug"]]])
    (Path(args.out) / "index.html").write_text(
        '<!doctype html><meta charset="utf-8"><title>The Dryden RSS feeds</title>'
        '<meta name="robots" content="noindex"><h1>The Dryden RSS feeds</h1>'
        f"<ul>{rows}</ul>\n")
    print(json.dumps(stats, indent=2))
    return 0


def _run() -> int:
    """Run main(); on failure, print a one-line GitHub annotation (no secrets)."""
    try:
        return main()
    except urllib.error.HTTPError as e:
        body = e.read()[:300].decode("utf-8", "replace").replace("\n", " ")
        print(f"::error title=Shopify request failed::HTTP {e.code} from {e.url.split('?')[0]} - {body}")
        return 1
    except SystemExit as e:
        if e.code not in (0, None):
            print(f"::error title=Feed build stopped::{e.code}")
        raise
    except Exception as e:  # noqa: BLE001
        print(f"::error title=Feed build failed::{type(e).__name__}: {str(e)[:300]}")
        return 1


if __name__ == "__main__":
    sys.exit(_run())

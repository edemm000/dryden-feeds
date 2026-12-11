"""
Branded Pin image maker for The Dryden feeds.

Makes a 1000 x 1500 JPEG (Pinterest's recommended 2:3 ratio) for any feed item
that has no photo of its own: topic label, headline, a key number when the
title has one, a topic-specific motif, a call to action and the site name.
Output is deterministic, so an unchanged item always gives the same bytes.
"""
from __future__ import annotations

import math
import re
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

W, H = 1000, 1500
M = 84  # outer margin
FONT_DIR = Path(__file__).resolve().parent / "fonts"

# Palettes follow the site's own look: deep forest green, warm paper, lime.
PALETTES = {
    "calculator": dict(bg="#17251d", fg="#f3f2ec", muted="#a9b3a5", accent="#dcef7f", cta_fg="#17251d"),
    "tool":       dict(bg="#1d2b33", fg="#f2f4f2", muted="#a7b4ba", accent="#9fd3ff", cta_fg="#14212a"),
    "nutrition":  dict(bg="#f3f2ec", fg="#17251d", muted="#5d6a58", accent="#e2613a", cta_fg="#ffffff"),
    "recipe":     dict(bg="#f6eee2", fg="#2a1d14", muted="#7a6656", accent="#c8553d", cta_fg="#ffffff"),
    "workout":    dict(bg="#141a16", fg="#f3f2ec", muted="#9aa59a", accent="#dcef7f", cta_fg="#141a16"),
    "running":    dict(bg="#1b2a22", fg="#f3f2ec", muted="#a9b3a5", accent="#ff8a4c", cta_fg="#1b2a22"),
    "finance":    dict(bg="#eef1ea", fg="#13302a", muted="#566b63", accent="#2f6f5e", cta_fg="#ffffff"),
    "printable":  dict(bg="#fbfaf6", fg="#1f2a1f", muted="#667061", accent="#6b8f3c", cta_fg="#ffffff"),
    "fitness":    dict(bg="#f3f2ec", fg="#17251d", muted="#5d6a58", accent="#4f7a3a", cta_fg="#ffffff"),
    "challenge":  dict(bg="#17251d", fg="#f3f2ec", muted="#a9b3a5", accent="#dcef7f", cta_fg="#17251d"),
    "guide":      dict(bg="#f3f2ec", fg="#17251d", muted="#5d6a58", accent="#3d5a80", cta_fg="#ffffff"),
}

LABELS = {
    "calculator": ("FREE CALCULATOR", "Use the free calculator"),
    "tool":       ("FREE ONLINE TOOL", "Try the free tool"),
    "nutrition":  ("NUTRITION", "See the full breakdown"),
    "recipe":     ("RECIPE", "Get the recipe"),
    "workout":    ("WORKOUT", "Start the workout"),
    "running":    ("RUNNING", "Read the guide"),
    "finance":    ("MONEY", "Work it out free"),
    "printable":  ("FREE PRINTABLE", "Get the free printable"),
    "fitness":    ("FITNESS", "Read the guide"),
    "guide":      ("GUIDE", "Read the guide"),
    "challenge":  ("FREE CHALLENGE", "Start the challenge"),
}

_fonts: dict = {}


def font(name: str, size: int) -> ImageFont.FreeTypeFont:
    key = (name, size)
    if key not in _fonts:
        _fonts[key] = ImageFont.truetype(str(FONT_DIR / name), size)
    return _fonts[key]


def hex_rgb(h: str) -> tuple:
    h = h.lstrip("#")
    return tuple(int(h[i:i + 2], 16) for i in (0, 2, 4))


def mix(a: str, b: str, t: float) -> tuple:
    ra, rb = hex_rgb(a), hex_rgb(b)
    return tuple(round(ra[i] + (rb[i] - ra[i]) * t) for i in range(3))


# --------------------------------------------------------------------------
# Choosing the style for an item
# --------------------------------------------------------------------------

def style_for(kind: str, title: str, tags: list[str], suffix: str = "", mo_type: str = "",
              handle: str = "") -> str:
    t = title.lower()
    tg = " ".join(tags).lower()
    if kind == "metaobject":
        if mo_type in ("recipe", "smoothie"):
            return "recipe"
        if mo_type in ("class_workout", "pilates_workout", "yoga_flow"):
            return "workout"
        return "fitness"
    if kind == "page":
        if handle.startswith("calories-in-") or suffix == "food":
            return "nutrition"
        if re.search(r"\b(printable|template|certificate|welcome pack)\b", t):
            return "printable"
        if re.search(r"\b(budget|saving|interest|loan|credit card|debt|vat|profit|break-even|salary|cost|rent vs buy|emergency fund)\b", t):
            return "finance"
        if re.search(r"\b(calculator|predictor|converter)\b", t) or suffix == "gym-calories":
            return "calculator"
        if suffix == "challenge" or "challenge" in t:
            return "challenge"
        return "tool"
    # articles
    if re.search(r"\b(printable|template|planner|checklist|calendar|chart|journal|packing list|to do list)\b", tg):
        return "printable"
    if re.search(r"\b(budget\w*|saving\w*|money|finance|debt|salary|income|loan|vat)\b", tg):
        return "finance"
    if re.search(r"\b(running|marathon|jogging|5k|10k|race guides)\b", tg):
        return "running"
    if re.search(r"\b(recipes?|meal prep|smoothie)\b", tg):
        return "recipe"
    if re.search(r"\b(nutrition|calorie\w*|diet|protein|macros?|keto|weight loss|fat loss)\b", tg):
        return "nutrition"
    if re.search(r"\b(workouts?|hiit|circuit training|home workout)\b", tg):
        return "workout"
    if re.search(r"\b(fitness|strength|exercise|training|walking|cardio|yoga|pilates)\b", tg):
        return "fitness"
    return "guide"


# --------------------------------------------------------------------------
# Text helpers
# --------------------------------------------------------------------------

def split_title(title: str) -> tuple[str, str]:
    """'Calories in Tuna: 110 kcal per 100g' -> ('Calories in Tuna', '110 kcal per 100g')."""
    for sep in (": ", " – ", " — ", " | ", " - "):
        if sep in title:
            a, b = title.split(sep, 1)
            if len(a) >= 8:
                return a.strip(), b.strip()
    m = re.match(r"^(.{12,}?\?)\s+(.+)$", title)
    if m:
        return m.group(1), m.group(2)
    return title.strip(), ""


STAT_RE = re.compile(r"(\d[\d,]*(?:\.\d+)?)\s?(kcal|calories|steps|miles|km|%|kg|g)\b", re.I)


def find_stat(text: str) -> tuple[str, str, str] | None:
    m = STAT_RE.search(text)
    if not m:
        return None
    rest = (text[:m.start()] + text[m.end():]).strip(" ,.:;-–")
    return m.group(1), m.group(2), rest


def wrap(draw: ImageDraw.ImageDraw, text: str, f: ImageFont.FreeTypeFont, width: int) -> list[str]:
    words, lines, cur = text.split(), [], ""
    for w in words:
        trial = f"{cur} {w}".strip()
        if draw.textlength(trial, font=f) <= width:
            cur = trial
        else:
            if cur:
                lines.append(cur)
            cur = w
            while draw.textlength(cur, font=f) > width and len(cur) > 1:  # very long word
                lines.append(cur[:-1])
                cur = cur[-1]
    if cur:
        lines.append(cur)
    return lines


def fit_text(draw, text, font_name, width, max_lines, sizes):
    for s in sizes:
        f = font(font_name, s)
        lines = wrap(draw, text, f, width)
        if len(lines) <= max_lines:
            return f, lines
    f = font(font_name, sizes[-1])
    lines = wrap(draw, text, f, width)[:max_lines]
    while lines and draw.textlength(lines[-1] + "…", font=f) > width:
        lines[-1] = lines[-1].rsplit(" ", 1)[0] if " " in lines[-1] else lines[-1][:-1]
    lines[-1] = lines[-1].rstrip(" ,;:-") + "…"
    return f, lines


def tracked(draw, xy, text, f, fill, spacing):
    x, y = xy
    for ch in text:
        draw.text((x, y), ch, font=f, fill=fill)
        x += draw.textlength(ch, font=f) + spacing
    return x


# --------------------------------------------------------------------------
# Motifs: drawn at 2x on a small layer, then scaled down (smooth edges)
# --------------------------------------------------------------------------

def motif(style: str, pal: dict, box: tuple[int, int, int, int], seed: int) -> Image.Image:
    x0, y0, x1, y1 = box
    w, h = x1 - x0, y1 - y0
    S = 2
    layer = Image.new("RGBA", (w * S, h * S), (0, 0, 0, 0))
    d = ImageDraw.Draw(layer)
    acc = hex_rgb(pal["accent"])
    soft = mix(pal["bg"], pal["accent"], 0.22)
    mid = mix(pal["bg"], pal["accent"], 0.5)
    rnd = (seed % 997) / 997.0
    cx, cy = w * S // 2, h * S // 2

    if style in ("calculator", "nutrition"):
        r = int(min(w, h) * S * 0.46)
        th = int(r * 0.22)
        bb = (cx - r, cy - r, cx + r, cy + r)
        d.ellipse(bb, outline=soft, width=th)
        a1 = -90 + 360 * (0.35 + 0.4 * rnd)
        d.arc(bb, -90, a1, fill=acc, width=th)
        d.arc(bb, a1 + 4, a1 + 4 + 360 * 0.12, fill=mid, width=th)
    elif style == "running":
        for i in range(5):
            r = int(min(w, h) * S * (0.18 + i * 0.075))
            d.arc((cx - int(r * 1.6), cy - r, cx + int(r * 1.6), cy + r), 180, 360,
                  fill=acc if i == 2 else soft, width=10 * S)
    elif style in ("workout", "fitness", "challenge"):
        n = 7
        bw = w * S / (n * 1.6)
        for i in range(n):
            hh = h * S * (0.25 + 0.65 * abs(math.sin((i + 1) * 1.3 + rnd * 3)))
            x = cx - (n * bw * 1.6) / 2 + i * bw * 1.6
            d.rounded_rectangle((x, h * S - hh, x + bw, h * S), radius=int(bw / 2),
                                fill=acc if i == 3 else soft)
    elif style == "finance":
        n = 6
        bw = w * S / (n * 1.7)
        for i in range(n):
            hh = h * S * (0.2 + 0.13 * i + 0.05 * math.sin(i + rnd * 6))
            x = cx - (n * bw * 1.7) / 2 + i * bw * 1.7
            d.rounded_rectangle((x, h * S - hh, x + bw, h * S), radius=int(bw / 4),
                                fill=acc if i == n - 1 else soft)
    elif style == "recipe":
        r = int(min(w, h) * S * 0.46)
        d.ellipse((cx - r, cy - r, cx + r, cy + r), fill=soft)
        r2 = int(r * 0.7)
        d.ellipse((cx - r2, cy - r2, cx + r2, cy + r2), outline=acc, width=8 * S)
        for i in range(3):
            a = rnd * 6 + i * 2.1
            px, py = cx + math.cos(a) * r2 * 0.45, cy + math.sin(a) * r2 * 0.45
            pr = r2 * 0.18
            d.ellipse((px - pr, py - pr, px + pr, py + pr), fill=mid)
    elif style == "printable":
        rows = 5
        lh = h * S / (rows + 1)
        for i in range(rows):
            y = lh * (i + 0.7)
            bs = lh * 0.42
            d.rounded_rectangle((cx - w * S * 0.38, y, cx - w * S * 0.38 + bs, y + bs), radius=8,
                                outline=acc, width=5 * S)
            if i < 2 + int(rnd * 3):
                d.line((cx - w * S * 0.38 + bs * 0.2, y + bs * 0.55, cx - w * S * 0.38 + bs * 0.42,
                        y + bs * 0.8, cx - w * S * 0.38 + bs * 0.85, y + bs * 0.2), fill=acc, width=5 * S)
            d.rounded_rectangle((cx - w * S * 0.38 + bs * 1.6, y + bs * 0.3, cx + w * S * 0.38,
                                 y + bs * 0.7), radius=12, fill=soft)
    else:  # tool, guide
        cols, rows = 7, 4
        gx, gy = w * S / cols, h * S / rows
        for i in range(cols):
            for j in range(rows):
                r = min(gx, gy) * 0.16
                px, py = gx * (i + 0.5), gy * (j + 0.5)
                hit = (i * 3 + j * 5 + int(rnd * 11)) % 9 == 0
                d.ellipse((px - r, py - r, px + r, py + r), fill=acc if hit else soft)
    return layer.resize((w, h), Image.LANCZOS)


# --------------------------------------------------------------------------
# Pin
# --------------------------------------------------------------------------

def make_pin(title: str, style: str, out_path: Path, seed: int = 0, label: str | None = None) -> None:
    pal = PALETTES.get(style, PALETTES["guide"])
    tag, cta = LABELS.get(style, LABELS["guide"])
    tag = label or tag
    img = Image.new("RGB", (W, H), pal["bg"])
    d = ImageDraw.Draw(img)
    inner = W - 2 * M

    # Top: brand + topic label
    fb = font("InterDisplay-Bold.otf", 34)
    d.text((M, M), "The Dryden", font=fb, fill=pal["fg"])
    fl = font("Inter-SemiBold.otf", 22)
    lw = sum(d.textlength(c, font=fl) + 4 for c in tag) - 4
    tracked(d, (W - M - lw, M + 9), tag, fl, pal["accent"], 4)
    d.line((M, M + 70, W - M, M + 70), fill=mix(pal["bg"], pal["fg"], 0.18), width=2)

    head, sub = split_title(title)
    stat = find_stat(sub) if sub else None
    y = M + 120

    # Headline
    fh, lines = fit_text(d, head, "InterDisplay-Bold.otf", inner, 5, [112, 100, 92, 84, 76, 68, 62])
    lh = int(fh.size * 1.06)
    for ln in lines:
        d.text((M, y), ln, font=fh, fill=pal["fg"])
        y += lh
    y += 26

    # Key number (e.g. "354 kcal") or subtitle
    if stat:
        num, unit, rest = stat
        fn = font("InterDisplay-Bold.otf", 170)
        d.text((M - 6, y), num, font=fn, fill=pal["accent"])
        nx = M + d.textlength(num, font=fn) + 14
        fu = font("InterDisplay-SemiBold.otf", 64)
        d.text((nx, y + 86), unit, font=fu, fill=pal["accent"])
        y += 200
        if rest:
            fs, sl = fit_text(d, rest, "Inter-Medium.otf", inner, 3, [42, 38, 34])
            for ln in sl:
                d.text((M, y), ln, font=fs, fill=pal["muted"])
                y += int(fs.size * 1.3)
    elif sub:
        fs, sl = fit_text(d, sub, "Inter-Medium.otf", inner, 4, [46, 42, 38, 34])
        for ln in sl:
            d.text((M, y), ln, font=fs, fill=pal["muted"])
            y += int(fs.size * 1.32)

    # Motif fills the free space above the footer
    foot_top = H - M - 120
    top = int(y + 50)
    if foot_top - top > 220:
        box = (M, top, W - M, foot_top - 40)
        layer = motif(style, pal, box, seed)
        img.paste(layer, box[:2], layer)

    # Footer: CTA pill + domain
    fc = font("Inter-SemiBold.otf", 36)
    label_txt = f"{cta}  →"
    pw = int(d.textlength(label_txt, font=fc)) + 72
    py = H - M - 92
    d.rounded_rectangle((M, py, M + pw, py + 92), radius=46, fill=pal["accent"])
    d.text((M + 36, py + 23), label_txt, font=fc, fill=pal["cta_fg"])
    fd = font("Inter-Medium.otf", 30)
    dom = "thedryden.com"
    d.text((W - M - d.textlength(dom, font=fd), py + 29), dom, font=fd, fill=pal["muted"])

    out_path.parent.mkdir(parents=True, exist_ok=True)
    img.save(out_path, "JPEG", quality=86, optimize=False, progressive=True)

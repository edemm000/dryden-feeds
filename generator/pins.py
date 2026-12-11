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


def hex_rgb(h) -> tuple:
    if isinstance(h, tuple):
        return h[:3]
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
    longest = max(text.split(), key=len) if text.split() else ""
    for s in sizes:
        f = font(font_name, s)
        if draw.textlength(longest, font=f) > width and s != sizes[-1]:
            continue  # a word would be split across lines: try a smaller size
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


# --------------------------------------------------------------------------
# Templates
# --------------------------------------------------------------------------
# Every template draws the same facts (brand, topic label, headline, subtitle or
# key number, call to action, domain) in a different layout. An item always
# gets the same template (chosen from its ID), so its image never changes
# between runs unless its title does.

def _p(pal, k):
    return hex_rgb(pal[k]) if isinstance(pal[k], str) else pal[k]


def is_dark(color) -> bool:
    r, g, b = hex_rgb(color)
    return (0.299 * r + 0.587 * g + 0.114 * b) < 128


def on_accent(pal):
    """Text colour that reads on the accent colour."""
    return pal["cta_fg"]


def draw_lines(d, lines, f, x, y, fill, lh=1.06, align="left", width=None):
    step = int(f.size * lh)
    for ln in lines:
        if align == "center":
            d.text((x + (width - d.textlength(ln, font=f)) / 2, y), ln, font=f, fill=fill)
        elif align == "right":
            d.text((x + width - d.textlength(ln, font=f), y), ln, font=f, fill=fill)
        else:
            d.text((x, y), ln, font=f, fill=fill)
        y += step
    return y


def cta_pill(d, x, y, text, bg, fg, size=36, align="left", width=None):
    fc = font("Inter-SemiBold.otf", size)
    label = f"{text}  →"
    pw = int(d.textlength(label, font=fc)) + 2 * int(size)
    ph = int(size * 2.55)
    if align == "center":
        x = x + (width - pw) // 2
    d.rounded_rectangle((x, y, x + pw, y + ph), radius=ph // 2, fill=bg)
    d.text((x + size, y + int(size * 0.64)), label, font=fc, fill=fg)
    return pw, ph


def brand(d, x, y, fill, size=34):
    d.text((x, y), "The Dryden", font=font("InterDisplay-Bold.otf", size), fill=fill)


def label_text(d, x, y, text, fill, size=22, align="left", width=None):
    fl = font("Inter-SemiBold.otf", size)
    lw = sum(d.textlength(c, font=fl) + 4 for c in text) - 4
    if align == "right":
        x = x + width - lw
    elif align == "center":
        x = x + (width - lw) / 2
    tracked(d, (x, y), text, fl, fill, 4)
    return lw


def domain(d, x, y, fill, align="left", width=None, size=30):
    fd = font("Inter-Medium.otf", size)
    t = "thedryden.com"
    if align == "right":
        x = x + width - d.textlength(t, font=fd)
    elif align == "center":
        x = x + (width - d.textlength(t, font=fd)) / 2
    d.text((x, y), t, font=fd, fill=fill)


def paste_motif(img, style, pal, box, seed):
    if box[2] - box[0] > 60 and box[3] - box[1] > 60:
        layer = motif(style, pal, box, seed)
        img.paste(layer, box[:2], layer)


def subtitle_or_stat(d, c, x, y, width, fg_accent, fg_muted, max_lines=4, big=170):
    """Draws the key number (if any) or the subtitle. Returns new y."""
    if c["stat"]:
        num, unit, rest = c["stat"]
        fn = font("InterDisplay-Bold.otf", big)
        d.text((x - 6, y), num, font=fn, fill=fg_accent)
        nx = x + d.textlength(num, font=fn) + 14
        fu = font("InterDisplay-SemiBold.otf", int(big * 0.38))
        d.text((nx, y + int(big * 0.5)), unit, font=fu, fill=fg_accent)
        y += int(big * 1.18)
        if rest:
            fs, sl = fit_text(d, rest, "Inter-Medium.otf", width, 3, [42, 38, 34])
            y = draw_lines(d, sl, fs, x, y, fg_muted, 1.3)
    elif c["sub"]:
        fs, sl = fit_text(d, c["sub"], "Inter-Medium.otf", width, max_lines, [46, 42, 38, 34])
        y = draw_lines(d, sl, fs, x, y, fg_muted, 1.32)
    return y


# 1. Classic: brand row, big headline, motif, pill
def t_classic(img, d, pal, c):
    inner = W - 2 * M
    brand(d, M, M, pal["fg"])
    label_text(d, M, M + 9, c["tag"], pal["accent"], align="right", width=inner)
    d.line((M, M + 70, W - M, M + 70), fill=mix(pal["bg"], pal["fg"], 0.18), width=2)
    fh, lines = fit_text(d, c["head"], "InterDisplay-Bold.otf", inner, 5, [112, 100, 92, 84, 76, 68, 62])
    y = draw_lines(d, lines, fh, M, M + 120, pal["fg"]) + 26
    y = subtitle_or_stat(d, c, M, y, inner, pal["accent"], pal["muted"])
    paste_motif(img, c["style"], pal, (M, int(y + 50), W - M, H - M - 160), c["seed"])
    py = H - M - 92
    cta_pill(d, M, py, c["cta"], pal["accent"], on_accent(pal))
    domain(d, M, py + 29, pal["muted"], align="right", width=inner)


# 2. Split: accent block on top with headline, motif on the lower half
def t_split(img, d, pal, c):
    inner = W - 2 * M
    fg = on_accent(pal)
    fh, lines = fit_text(d, c["head"], "InterDisplay-Bold.otf", inner, 4, [110, 98, 88, 78, 70, 62])
    fs, sl = (None, [])
    if c["sub"] and not c["stat"]:
        fs, sl = fit_text(d, c["sub"], "Inter-Medium.otf", inner, 3, [42, 38, 34])
    top = M + 130 + len(lines) * int(fh.size * 1.06) + (20 + len(sl) * int(fs.size * 1.3) if fs else 0) + 90
    top = max(top, 620)
    d.rectangle((0, 0, W, top), fill=pal["accent"])
    brand(d, M, M, fg)
    label_text(d, M, M + 9, c["tag"], fg, align="right", width=inner)
    y = draw_lines(d, lines, fh, M, M + 130, fg) + 20
    if fs:
        draw_lines(d, sl, fs, M, y, fg, 1.3)
    if c["stat"]:
        num, unit, _ = c["stat"]
        f = font("InterDisplay-Bold.otf", 150)
        d.text((M, top + 70), num, font=f, fill=pal["accent"])
        d.text((M + d.textlength(num, font=f) + 14, top + 150), unit,
               font=font("InterDisplay-SemiBold.otf", 58), fill=pal["accent"])
        paste_motif(img, c["style"], pal, (W // 2 + 40, top + 60, W - M, H - M - 150), c["seed"])
    else:
        paste_motif(img, c["style"], pal, (M, top + 60, W - M, H - M - 150), c["seed"])
    py = H - M - 92
    cta_pill(d, M, py, c["cta"], pal["fg"], pal["bg"])
    domain(d, M, py + 29, pal["muted"], align="right", width=inner)


# 3. Framed card: content on a card with a thick border
def t_frame(img, d, pal, c):
    pad = 46
    d.rectangle((0, 0, W, H), fill=pal["accent"])
    card = mix(pal["bg"], "#ffffff", 0.0)
    d.rounded_rectangle((pad, pad, W - pad, H - pad), radius=36, fill=card)
    x, inner = pad + 64, W - 2 * (pad + 64)
    label_text(d, x, pad + 66, c["tag"], pal["accent"])
    fh, lines = fit_text(d, c["head"], "InterDisplay-Bold.otf", inner, 5, [104, 94, 86, 78, 70, 62])
    y = draw_lines(d, lines, fh, x, pad + 130, pal["fg"]) + 24
    y = subtitle_or_stat(d, c, x, y, inner, pal["accent"], pal["muted"], big=150)
    paste_motif(img, c["style"], pal, (x, int(y + 40), W - pad - 64, H - pad - 200), c["seed"])
    py = H - pad - 64 - 92
    cta_pill(d, x, py, c["cta"], pal["accent"], on_accent(pal))
    domain(d, x, py + 29, pal["muted"], align="right", width=inner)


# 4. Bottom-up: motif fills the top, headline sits at the bottom
def t_bottom(img, d, pal, c):
    inner = W - 2 * M
    brand(d, M, M, pal["fg"])
    label_text(d, M, M + 9, c["tag"], pal["accent"], align="right", width=inner)
    fh, lines = fit_text(d, c["head"], "InterDisplay-Bold.otf", inner, 4, [104, 94, 86, 78, 70])
    sub_lines, fs = [], None
    if c["sub"]:
        fs, sub_lines = fit_text(d, c["sub"], "Inter-Medium.otf", inner, 3, [40, 36, 34])
    block = len(lines) * int(fh.size * 1.06) + (len(sub_lines) * int(fs.size * 1.3) + 20 if fs else 0)
    py = H - M - 92
    y0 = py - 60 - block
    paste_motif(img, c["style"], pal, (M, M + 110, W - M, y0 - 50), c["seed"])
    y = draw_lines(d, lines, fh, M, y0, pal["fg"])
    if fs:
        draw_lines(d, sub_lines, fs, M, y + 20, pal["muted"], 1.3)
    cta_pill(d, M, py, c["cta"], pal["accent"], on_accent(pal))
    domain(d, M, py + 29, pal["muted"], align="right", width=inner)


# 5. Centred: everything centred, ring motif behind
def t_center(img, d, pal, c):
    inner = W - 2 * M
    paste_motif(img, c["style"], pal, (M + 60, 640, W - M - 60, 1180), c["seed"])
    label_text(d, M, M + 10, c["tag"], pal["accent"], align="center", width=inner)
    fh, lines = fit_text(d, c["head"], "InterDisplay-Bold.otf", inner, 5, [104, 94, 86, 78, 70, 62])
    y = draw_lines(d, lines, fh, M, M + 90, pal["fg"], align="center", width=inner) + 24
    if c["stat"]:
        num, unit, rest = c["stat"]
        f = font("InterDisplay-Bold.otf", 150)
        t = f"{num}"
        tw = d.textlength(t, font=f)
        fu = font("InterDisplay-SemiBold.otf", 56)
        uw = d.textlength(unit, font=fu)
        x = M + (inner - tw - uw - 14) / 2
        d.text((x, y), t, font=f, fill=pal["accent"])
        d.text((x + tw + 14, y + 76), unit, font=fu, fill=pal["accent"])
    elif c["sub"]:
        fs, sl = fit_text(d, c["sub"], "Inter-Medium.otf", inner, 3, [42, 38, 34])
        draw_lines(d, sl, fs, M, y, pal["muted"], 1.3, align="center", width=inner)
    py = H - M - 180
    cta_pill(d, M, py, c["cta"], pal["accent"], on_accent(pal), align="center", width=inner)
    brand(d, M + (inner - d.textlength("The Dryden", font=font("InterDisplay-Bold.otf", 30))) / 2,
          H - M - 50, pal["fg"], 30)


# 6. Side stripe: vertical accent bar with the topic written up it
def t_stripe(img, d, pal, c):
    bar = 120
    d.rectangle((0, 0, bar, H), fill=pal["accent"])
    lab = Image.new("RGBA", (H, bar), (0, 0, 0, 0))
    ld = ImageDraw.Draw(lab)
    label_text(ld, 0, (bar - 30) // 2, c["tag"] + "  ·  THE DRYDEN", on_accent(pal), size=28,
               align="center", width=H)
    lab = lab.rotate(90, expand=True)
    img.paste(lab, (0, 0), lab)
    x, inner = bar + 70, W - bar - 70 - M
    fh, lines = fit_text(d, c["head"], "InterDisplay-Bold.otf", inner, 6, [100, 90, 82, 74, 66, 60])
    y = draw_lines(d, lines, fh, x, M + 20, pal["fg"]) + 24
    y = subtitle_or_stat(d, c, x, y, inner, pal["accent"], pal["muted"], big=140)
    paste_motif(img, c["style"], pal, (x, int(y + 40), W - M, H - M - 150), c["seed"])
    py = H - M - 92
    cta_pill(d, x, py, c["cta"], pal["accent"], on_accent(pal), size=32)
    domain(d, x, py - 50, pal["muted"])


# 7. Poster: huge uppercase headline filling the page
def t_poster(img, d, pal, c):
    inner = W - 2 * M
    brand(d, M, M, pal["fg"])
    label_text(d, M, M + 9, c["tag"], pal["accent"], align="right", width=inner)
    head = c["head"].upper()
    fh, lines = fit_text(d, head, "InterDisplay-Bold.otf", inner, 7, [150, 132, 118, 104, 92, 82, 74, 66])
    y = draw_lines(d, lines, fh, M, M + 130, pal["fg"], 0.98) + 30
    d.rectangle((M, y, M + 140, y + 14), fill=pal["accent"])
    y += 50
    if c["sub"]:
        fs, sl = fit_text(d, c["sub"], "Inter-Medium.otf", inner, 3, [42, 38, 34])
        draw_lines(d, sl, fs, M, y, pal["muted"], 1.3)
    py = H - M - 92
    cta_pill(d, M, py, c["cta"], pal["accent"], on_accent(pal))
    domain(d, M, py + 29, pal["muted"], align="right", width=inner)


# 8. Big number: the key number is the hero (falls back to a big initial)
def t_bignum(img, d, pal, c):
    inner = W - 2 * M
    brand(d, M, M, pal["fg"])
    label_text(d, M, M + 9, c["tag"], pal["accent"], align="right", width=inner)
    if c["stat"]:
        num, unit, rest = c["stat"]
    else:
        m = re.search(r"\d[\d,\.]*", c["head"])
        num, unit, rest = (m.group(0) if m else c["head"][:1].upper()), "", c["sub"]
    f = None
    for size in (360, 320, 280, 240, 200, 170):
        f = font("InterDisplay-Bold.otf", size)
        if d.textlength(num, font=f) <= inner:
            break
    d.text((M - 10, M + 80), num, font=f, fill=pal["accent"])
    y = M + 80 + int(f.size * 1.05)
    if unit:
        d.text((M, y), unit, font=font("InterDisplay-SemiBold.otf", 70), fill=pal["accent"])
        y += 100
    fh, lines = fit_text(d, c["head"], "InterDisplay-Bold.otf", inner, 4, [84, 76, 68, 62, 56])
    y = draw_lines(d, lines, fh, M, y + 20, pal["fg"]) + 18
    if rest:
        fs, sl = fit_text(d, rest, "Inter-Medium.otf", inner, 3, [40, 36, 32])
        draw_lines(d, sl, fs, M, y, pal["muted"], 1.3)
    py = H - M - 92
    cta_pill(d, M, py, c["cta"], pal["accent"], on_accent(pal))
    domain(d, M, py + 29, pal["muted"], align="right", width=inner)


# 9. Key points: headline plus up to three short points from the description
def t_points(img, d, pal, c):
    inner = W - 2 * M
    brand(d, M, M, pal["fg"])
    label_text(d, M, M + 9, c["tag"], pal["accent"], align="right", width=inner)
    fh, lines = fit_text(d, c["head"], "InterDisplay-Bold.otf", inner, 4, [96, 86, 78, 70, 62])
    y = draw_lines(d, lines, fh, M, M + 120, pal["fg"]) + 40
    pts = [p.strip() for p in re.split(r"(?<=[.!?])\s+", c["desc"] or "") if len(p.strip()) > 12][:3]
    if not pts and c["sub"]:
        pts = [c["sub"]]
    fp = "Inter-Medium.otf"
    for i, ptxt in enumerate(pts):
        if y > H - M - 330:
            break
        d.ellipse((M, y + 6, M + 54, y + 60), fill=pal["accent"])
        n = str(i + 1)
        fn = font("Inter-SemiBold.otf", 30)
        d.text((M + 27 - d.textlength(n, font=fn) / 2, y + 14), n, font=fn, fill=on_accent(pal))
        fs, sl = fit_text(d, ptxt, fp, inner - 80, 3, [36, 33, 30])
        yy = draw_lines(d, sl, fs, M + 80, y + 6, pal["fg"], 1.3)
        y = max(yy, y + 70) + 30
    paste_motif(img, c["style"], pal, (M, int(y + 30), W - M, H - M - 160), c["seed"])
    py = H - M - 92
    cta_pill(d, M, py, c["cta"], pal["accent"], on_accent(pal))
    domain(d, M, py + 29, pal["muted"], align="right", width=inner)


# 10. Quote: oversized quote mark with the item's summary
def t_quote(img, d, pal, c):
    inner = W - 2 * M
    brand(d, M, M, pal["fg"])
    label_text(d, M, M + 9, c["tag"], pal["accent"], align="right", width=inner)
    fq = font("InterDisplay-Bold.otf", 300)
    d.text((M - 10, M + 30), "“", font=fq, fill=pal["accent"])
    quote = c["desc"] or c["sub"] or c["head"]
    fs, sl = fit_text(d, quote, "InterDisplay-SemiBold.otf", inner, 7, [60, 54, 50, 46, 42])
    y = draw_lines(d, sl, fs, M, M + 300, pal["fg"], 1.22) + 40
    d.line((M, y, M + 120, y), fill=pal["accent"], width=6)
    fh, lines = fit_text(d, c["head"], "Inter-SemiBold.otf", inner, 3, [38, 34, 30])
    y = draw_lines(d, lines, fh, M, y + 30, pal["muted"], 1.3)
    paste_motif(img, c["style"], pal, (M, int(y + 50), W - M, H - M - 160), c["seed"])
    py = H - M - 92
    cta_pill(d, M, py, c["cta"], pal["accent"], on_accent(pal))
    domain(d, M, py + 29, pal["muted"], align="right", width=inner)


# 11. Ticket: receipt-style card with dashed separators
def t_ticket(img, d, pal, c):
    d.rectangle((0, 0, W, H), fill=mix(pal["bg"], pal["fg"], 0.08))
    x0, x1, y0, y1 = 70, W - 70, 90, H - 90
    paper = pal["bg"]
    d.rounded_rectangle((x0, y0, x1, y1), radius=28, fill=paper)
    for cy in (430, y1 - 260):
        d.ellipse((x0 - 30, cy - 30, x0 + 30, cy + 30), fill=mix(pal["bg"], pal["fg"], 0.08))
        d.ellipse((x1 - 30, cy - 30, x1 + 30, cy + 30), fill=mix(pal["bg"], pal["fg"], 0.08))
        for dx in range(x0 + 50, x1 - 50, 34):
            d.line((dx, cy, dx + 18, cy), fill=mix(pal["bg"], pal["fg"], 0.3), width=4)
    x, inner = x0 + 60, x1 - x0 - 120
    brand(d, x, y0 + 60, pal["fg"])
    label_text(d, x, y0 + 69, c["tag"], pal["accent"], align="right", width=inner)
    fh, lines = fit_text(d, c["head"], "InterDisplay-Bold.otf", inner, 2, [84, 74, 66, 58, 52])
    draw_lines(d, lines, fh, x, y0 + 150, pal["fg"])
    y = 480
    if c["stat"]:
        num, unit, rest = c["stat"]
        f = font("InterDisplay-Bold.otf", 190)
        d.text((x, y), num, font=f, fill=pal["accent"])
        d.text((x + d.textlength(num, font=f) + 14, y + 100), unit,
               font=font("InterDisplay-SemiBold.otf", 64), fill=pal["accent"])
        y += 240
        if rest:
            fs, sl = fit_text(d, rest, "Inter-Medium.otf", inner, 3, [40, 36])
            y = draw_lines(d, sl, fs, x, y, pal["muted"], 1.3)
    else:
        text = c["sub"] or c["desc"]
        if text:
            fs, sl = fit_text(d, text, "Inter-Medium.otf", inner, 6, [46, 42, 38, 34])
            y = draw_lines(d, sl, fs, x, y, pal["muted"], 1.32)
    paste_motif(img, c["style"], pal, (x, int(y + 30), x1 - 60, y1 - 300), c["seed"])
    cta_pill(d, x, y1 - 200, c["cta"], pal["accent"], on_accent(pal), size=34)
    domain(d, x, y1 - 200 + 28, pal["muted"], align="right", width=inner)


# 12. Duotone: left half accent, right half background, headline across
def t_duotone(img, d, pal, c):
    d.rectangle((0, 0, W, 520), fill=pal["accent"])
    fg = on_accent(pal)
    inner = W - 2 * M
    brand(d, M, M, fg)
    label_text(d, M, M + 9, c["tag"], fg, align="right", width=inner)
    paste_motif(img, c["style"], {**pal, "bg": pal["accent"], "accent": pal["bg"]},
                (M, M + 110, W - M, 470), c["seed"])
    fh, lines = fit_text(d, c["head"], "InterDisplay-Bold.otf", inner, 5, [100, 90, 82, 74, 66, 60])
    y = draw_lines(d, lines, fh, M, 590, pal["fg"]) + 24
    subtitle_or_stat(d, c, M, y, inner, pal["accent"], pal["muted"], max_lines=3, big=140)
    py = H - M - 92
    cta_pill(d, M, py, c["cta"], pal["accent"], on_accent(pal))
    domain(d, M, py + 29, pal["muted"], align="right", width=inner)


# 13. Magazine: large masthead, issue line, headline
def t_magazine(img, d, pal, c):
    inner = W - 2 * M
    fm = font("InterDisplay-Bold.otf", 150)
    d.text((M - 6, M - 20), "Dryden", font=fm, fill=pal["accent"])
    d.line((M, M + 170, W - M, M + 170), fill=pal["fg"], width=3)
    label_text(d, M, M + 190, c["tag"], pal["fg"], size=24)
    label_text(d, M, M + 190, "FREE ON THEDRYDEN.COM", pal["muted"], size=24, align="right", width=inner)
    d.line((M, M + 240, W - M, M + 240), fill=pal["fg"], width=3)
    fh, lines = fit_text(d, c["head"], "InterDisplay-Bold.otf", inner, 5, [104, 94, 86, 78, 70, 62])
    y = draw_lines(d, lines, fh, M, M + 290, pal["fg"]) + 24
    y = subtitle_or_stat(d, c, M, y, inner, pal["accent"], pal["muted"], max_lines=3, big=140)
    paste_motif(img, c["style"], pal, (M, int(y + 40), W - M, H - M - 150), c["seed"])
    py = H - M - 92
    cta_pill(d, M, py, c["cta"], pal["accent"], on_accent(pal))


# 14. Minimal: lots of space, small type, accent dot
def t_minimal(img, d, pal, c):
    inner = W - 2 * M
    d.ellipse((M, M, M + 36, M + 36), fill=pal["accent"])
    label_text(d, M + 56, M + 6, c["tag"], pal["muted"])
    paste_motif(img, c["style"], pal, (W // 2, 230, W - M, 700), c["seed"])
    fh, lines = fit_text(d, c["head"], "InterDisplay-SemiBold.otf", inner, 5, [86, 78, 70, 64, 58])
    sub_lines, fs = [], None
    if c["sub"]:
        fs, sub_lines = fit_text(d, c["sub"], "Inter-Medium.otf", inner, 3, [38, 34, 30])
    block = len(lines) * int(fh.size * 1.08) + (len(sub_lines) * int(fs.size * 1.3) + 24 if fs else 0)
    y = H - M - 160 - block
    y = draw_lines(d, lines, fh, M, y, pal["fg"], 1.08)
    if fs:
        draw_lines(d, sub_lines, fs, M, y + 24, pal["muted"], 1.3)
    fc = font("Inter-SemiBold.otf", 34)
    t = f"{c['cta']}  →"
    d.text((M, H - M - 50), t, font=fc, fill=pal["accent"])
    domain(d, M, H - M - 46, pal["muted"], align="right", width=inner)


# 15. Badge: big circle with the key number or topic in the middle
def t_badge(img, d, pal, c):
    inner = W - 2 * M
    brand(d, M, M, pal["fg"])
    r = 250
    cx, cy = W // 2, 470
    d.ellipse((cx - r, cy - r, cx + r, cy + r), fill=pal["accent"])
    fg = on_accent(pal)
    if c["stat"]:
        num, unit, _ = c["stat"]
        f = font("InterDisplay-Bold.otf", 150 if len(num) <= 4 else 110)
        tw = d.textlength(num, font=f)
        d.text((cx - tw / 2, cy - 120), num, font=f, fill=fg)
        fu = font("InterDisplay-SemiBold.otf", 54)
        d.text((cx - d.textlength(unit, font=fu) / 2, cy + 50), unit, font=fu, fill=fg)
    else:
        words = c["tag"].split()
        fl = font("InterDisplay-Bold.otf", 64)
        yy = cy - len(words) * 38
        for w in words:
            d.text((cx - d.textlength(w, font=fl) / 2, yy), w, font=fl, fill=fg)
            yy += 76
    fh, lines = fit_text(d, c["head"], "InterDisplay-Bold.otf", inner, 4, [88, 80, 72, 64, 58])
    y = draw_lines(d, lines, fh, M, 790, pal["fg"], align="center", width=inner) + 16
    if c["sub"] and not c["stat"]:
        fs, sl = fit_text(d, c["sub"], "Inter-Medium.otf", inner, 2, [38, 34, 30])
        draw_lines(d, sl, fs, M, y, pal["muted"], 1.3, align="center", width=inner)
    py = H - M - 150
    cta_pill(d, M, py, c["cta"], pal["accent"], on_accent(pal), align="center", width=inner)
    domain(d, M, H - M - 36, pal["muted"], align="center", width=inner, size=28)


# 16. Inverted: accent background, dark type
def t_inverted(img, d, pal, c):
    d.rectangle((0, 0, W, H), fill=pal["accent"])
    fg = on_accent(pal)
    soft = mix(pal["accent"], fg if isinstance(fg, str) else "#000000", 0.55)
    inner = W - 2 * M
    brand(d, M, M, fg)
    label_text(d, M, M + 9, c["tag"], fg, align="right", width=inner)
    d.line((M, M + 70, W - M, M + 70), fill=soft, width=2)
    fh, lines = fit_text(d, c["head"], "InterDisplay-Bold.otf", inner, 5, [112, 100, 90, 80, 72, 64])
    y = draw_lines(d, lines, fh, M, M + 120, fg) + 26
    subtitle_or_stat(d, c, M, y, inner, fg, soft, max_lines=4)
    paste_motif(img, c["style"], {**pal, "bg": pal["accent"], "accent": pal["bg"]},
                (M, 900, W - M, H - M - 160), c["seed"])
    py = H - M - 92
    cta_pill(d, M, py, c["cta"], pal["bg"], pal["fg"])
    domain(d, M, py + 29, fg, align="right", width=inner)


# 17. Checklist: headline above a ruled checklist (good for printables & plans)
def t_checklist(img, d, pal, c):
    if is_dark(pal["bg"]):
        pal = {**PALETTES["printable"], "accent": pal["cta_fg"] if not is_dark(pal["cta_fg"]) else "#4f7a3a"}
        pal["accent"] = PALETTES["printable"]["accent"] if not is_dark(pal["accent"]) else pal["accent"]
    inner = W - 2 * M
    d.rectangle((0, 0, W, H), fill=pal["bg"])
    brand(d, M, M, pal["fg"])
    label_text(d, M, M + 9, c["tag"], pal["accent"], align="right", width=inner)
    fh, lines = fit_text(d, c["head"], "InterDisplay-Bold.otf", inner, 4, [96, 86, 78, 70, 62])
    y = draw_lines(d, lines, fh, M, M + 120, pal["fg"]) + 50
    pts = [p.strip() for p in re.split(r"(?<=[.!?,;])\s+", c["desc"] or "") if len(p.strip()) > 6][:5]
    rows = max(4, len(pts))
    row_h = 92
    for i in range(rows):
        if y + row_h > H - M - 170:
            break
        d.rounded_rectangle((M, y + 10, M + 50, y + 60), radius=10, outline=pal["accent"], width=5)
        if i < 2:
            d.line((M + 11, y + 36, M + 22, y + 48, M + 40, y + 20), fill=pal["accent"], width=6)
        if i < len(pts):
            fs, sl = fit_text(d, pts[i], "Inter-Medium.otf", inner - 80, 1, [34, 30, 28])
            d.text((M + 80, y + 14), sl[0], font=fs, fill=pal["fg"])
        else:
            d.line((M + 80, y + 48, W - M, y + 48), fill=mix(pal["bg"], pal["fg"], 0.2), width=3)
        y += row_h
    py = H - M - 92
    cta_pill(d, M, py, c["cta"], pal["accent"], on_accent(pal))
    domain(d, M, py + 29, pal["muted"], align="right", width=inner)


# 18. Grid tile: headline in a tile among smaller tiles
def t_tiles(img, d, pal, c):
    g = 24
    cols, rows = 2, 3
    tw, th = (W - g * 3) // cols, (H - g * 4) // rows
    soft = mix(pal["bg"], pal["accent"], 0.2)
    d.rectangle((0, 0, W, H), fill=pal["bg"])
    tiles = [(g + i * (tw + g), g + j * (th + g)) for j in range(rows) for i in range(cols)]
    big = (g, g, W - g, g + 2 * th + g)
    d.rounded_rectangle(big, radius=30, fill=mix(pal["bg"], pal["fg"], 0.06))
    for k, (x, y) in enumerate(tiles[4:]):
        fill = pal["accent"] if k == 0 else soft
        d.rounded_rectangle((x, y, x + tw, y + th), radius=30, fill=fill)
    x, inner = g + 56, W - 2 * (g + 56)
    brand(d, x, g + 50, pal["fg"])
    label_text(d, x, g + 59, c["tag"], pal["accent"], align="right", width=inner)
    fh, lines = fit_text(d, c["head"], "InterDisplay-Bold.otf", inner, 5, [100, 90, 82, 74, 66, 60])
    y = draw_lines(d, lines, fh, x, g + 150, pal["fg"]) + 22
    y = subtitle_or_stat(d, c, x, y, inner, pal["accent"], pal["muted"], max_lines=3, big=130)
    if c["desc"] and y < g + 2 * th + g - 260:
        room = int((g + 2 * th + g - 60 - (y + 30)) / (34 * 1.35))
        fs2, sl2 = fit_text(d, c["desc"], "Inter-Medium.otf", inner, max(1, min(room, 5)), [34, 31, 28])
        draw_lines(d, sl2, fs2, x, y + 30, pal["fg"], 1.35)
    # bottom-left tile: CTA, bottom-right: domain + motif
    bx, by = tiles[4]
    fc = font("InterDisplay-Bold.otf", 44)
    fs, sl = fit_text(d, c["cta"], "InterDisplay-Bold.otf", tw - 80, 3, [52, 46, 40])
    yy = draw_lines(d, sl, fs, bx + 40, by + 50, on_accent(pal), 1.1)
    d.text((bx + 40, yy + 10), "→", font=fc, fill=on_accent(pal))
    rx, ry = tiles[5]
    paste_motif(img, c["style"], {**pal, "bg": soft}, (rx + 30, ry + 30, rx + tw - 30, ry + th - 110), c["seed"])
    domain(d, rx + 30, ry + th - 70, pal["muted"], size=28)


TEMPLATES = [
    ("classic", t_classic), ("split", t_split), ("frame", t_frame), ("bottom", t_bottom),
    ("center", t_center), ("stripe", t_stripe), ("poster", t_poster), ("bignum", t_bignum),
    ("points", t_points), ("quote", t_quote), ("ticket", t_ticket), ("duotone", t_duotone),
    ("magazine", t_magazine), ("minimal", t_minimal), ("badge", t_badge), ("inverted", t_inverted),
    ("checklist", t_checklist), ("tiles", t_tiles),
]
TEMPLATE_NAMES = [n for n, _ in TEMPLATES]


def pick_template(seed: int, has_stat: bool, has_desc: bool) -> str:
    names = list(TEMPLATE_NAMES)
    if not has_desc:
        names = [n for n in names if n not in ("points", "quote", "checklist")]
    if not has_stat:
        names = [n for n in names if n != "bignum"]
    return names[seed % len(names)]


def make_pin(title: str, style: str, out_path: Path, seed: int = 0, label: str | None = None,
             description: str = "", template: str | None = None) -> str:
    pal = PALETTES.get(style, PALETTES["guide"])
    tag, cta = LABELS.get(style, LABELS["guide"])
    head, sub = split_title(title)
    desc = description if description and description.strip() != title.strip() else ""
    stat = find_stat(sub) if sub else None
    c = dict(head=head, sub=sub, stat=stat, desc=desc, tag=label or tag, cta=cta, style=style, seed=seed)
    has_num = bool(stat) or bool(re.search(r"\d", head))
    name = template or pick_template(seed, has_num, bool(desc))
    img = Image.new("RGB", (W, H), pal["bg"])
    d = ImageDraw.Draw(img)
    dict(TEMPLATES)[name](img, d, pal, c)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    img.save(out_path, "JPEG", quality=86, optimize=False, progressive=True)
    return name

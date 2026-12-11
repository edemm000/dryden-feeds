#!/usr/bin/env python3
"""
Video Pin maker for The Dryden exercise library.

Records the animated exercise figure from each live exercise page
(https://thedryden.com/pages/exercise/<handle>) and turns it into a branded
1080 x 1920 (9:16) MP4 for Pinterest, plus a cover image and a Pinterest
bulk-upload CSV.

    pip install playwright pillow && playwright install chromium
    python generator/video_pins.py --out public/videos bodyweight-squat push-up ...
    python generator/video_pins.py --out public/videos --all     (every exercise in the sitemap list)

The browser clock is stepped frame by frame, so the recording is smooth and
exact whatever the speed of the machine.
"""
from __future__ import annotations

import argparse
import csv
import io
import json
import re
import subprocess
import sys
from pathlib import Path

from PIL import Image, ImageDraw

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from pins import fit_text, draw_lines, font, label_text, mix  # noqa: E402

import os
SITE = os.environ.get("DRYDEN_SITE", "https://thedryden.com")
W, H = 1080, 1920
FPS = 25  # 40 ms per frame (the browser clock steps in whole milliseconds)
SECONDS = 6
BG = "#f3f2ec"
INK = "#17251d"
MUTED = "#5d6a58"
ACCENT = "#e2613a"   # matches the orange highlight on the site's figures
LIME = "#dcef7f"
CARD = "#e8ede0"

HIDE_OVERLAYS_JS = """
() => {
  for (const el of document.querySelectorAll('body *')) {
    const s = getComputedStyle(el);
    if ((s.position === 'fixed' || s.position === 'sticky') && !el.closest('[data-ex-anim]')) {
      el.style.setProperty('display', 'none', 'important');
    }
  }
}
"""

READ_TEXT_JS = """
() => {
  const txt = el => (el && el.textContent || '').replace(/\\s+/g, ' ').trim();
  const out = {name: txt(document.querySelector('h1'))};
  for (const el of document.querySelectorAll('*')) {
    const t = txt(el);
    if (!out.muscles && t === 'Main muscles') out.muscles = txt(el.parentElement.querySelector('strong'));
    if (!out.equipment && t === 'Equipment' && el.parentElement.querySelector('strong'))
      out.equipment = txt(el.parentElement.querySelector('strong'));
    if (!out.level && t === 'Level' && el.parentElement.querySelector('strong'))
      out.level = txt(el.parentElement.querySelector('strong'));
  }
  const cue = [...document.querySelectorAll('p')].find(p => /Coach/.test(txt(p)));
  if (cue) out.cue = txt(cue).replace(/^Coach.s cue\\s*/, '');
  const kicker = [...document.querySelectorAll('p')].find(p => /EXERCISE$/i.test(txt(p)));
  if (kicker) out.kicker = txt(kicker);
  const intro = document.querySelector('h1 ~ p');
  if (intro) out.intro = txt(intro);
  return out;
}
"""


# --------------------------------------------------------------------------
# Recording
# --------------------------------------------------------------------------

def record(page, handle: str, frames: int) -> tuple[list[Image.Image], dict]:
    page.clock.install()
    page.goto(f"{SITE}/pages/exercise/{handle}", wait_until="domcontentloaded", timeout=60000)
    el = page.wait_for_selector("[data-ex-anim] svg", timeout=30000)
    page.clock.run_for(1500)   # let the page settle and the animation start
    page.evaluate(HIDE_OVERLAYS_JS)
    info = page.evaluate(READ_TEXT_JS)
    anim = page.query_selector("[data-ex-anim]")
    anim.scroll_into_view_if_needed()
    shots = []
    step = 1000 // FPS
    for i in range(frames):
        t = i * step
        page.clock.run_for(step)
        # Also step any CSS / Web Animations the figure uses.
        page.evaluate("(t) => { for (const a of document.getAnimations()) { a.pause(); a.currentTime = t; } }", t)
        png = anim.screenshot(type="png", animations="allow")
        shots.append(Image.open(io.BytesIO(png)).convert("RGB"))
    return shots, info


# --------------------------------------------------------------------------
# Layout
# --------------------------------------------------------------------------

def static_layer(info: dict, card_fill=CARD) -> tuple[Image.Image, tuple[int, int, int, int]]:
    img = Image.new("RGB", (W, H), BG)
    d = ImageDraw.Draw(img)
    m = 80
    inner = W - 2 * m
    d.text((m, 74), "The Dryden", font=font("InterDisplay-Bold.otf", 40), fill=INK)
    kicker = (info.get("kicker") or "EXERCISE").upper()
    lvl = (info.get("level") or "").upper()
    label = f"{kicker} · {lvl}" if lvl else kicker
    label_text(d, m, 88, label, ACCENT, size=24, align="right", width=inner)
    d.line((m, 150, W - m, 150), fill=mix(BG, INK, 0.15), width=2)

    fh, lines = fit_text(d, info.get("name") or "", "InterDisplay-Bold.otf", inner, 2, [118, 104, 92, 82, 72])
    y = draw_lines(d, lines, fh, m, 196, INK, 1.04) + 26
    sub = "How to do it, step by step"
    d.text((m, y), sub, font=font("Inter-Medium.otf", 40), fill=MUTED)
    y += 100

    # Figure card (filled with the figure's own background colour so it blends)
    card = (m - 20, y, W - m + 20, y + 820)
    d.rounded_rectangle(card, radius=48, fill=card_fill)
    fig_box = (card[0] + 24, card[1] + 24, card[2] - 24, card[3] - 24)

    # Facts
    y = card[3] + 50
    facts = []
    if info.get("muscles"):
        facts.append(("Works", info["muscles"]))
    if info.get("equipment"):
        facts.append(("You need", info["equipment"]))
    py = H - 80 - 96          # top of the CTA button
    col_w = (inner - 40) // 2
    for i, (k, v) in enumerate(facts[:2]):
        x = m + i * (col_w + 40)
        d.text((x, y), k.upper(), font=font("Inter-SemiBold.otf", 24), fill=MUTED)
        fs, vl = fit_text(d, v, "InterDisplay-SemiBold.otf", col_w, 2, [42, 38, 34, 30])
        draw_lines(d, vl, fs, x, y + 36, INK, 1.15)
    y += 136 if facts else 0
    if info.get("cue"):
        fq, ql = fit_text(d, "\u201c" + info["cue"] + "\u201d", "Inter-Medium.otf", inner, 2, [36, 33, 30])
        if y + len(ql) * int(fq.size * 1.3) < py - 30:
            draw_lines(d, ql, fq, m, y, INK, 1.3)

    # CTA
    label2 = "Full guide on thedryden.com  →"
    fc = font("Inter-SemiBold.otf", 38)
    pw = int(d.textlength(label2, font=fc)) + 80
    d.rounded_rectangle((m, py, m + pw, py + 96), radius=48, fill=INK)
    d.text((m + 40, py + 25), label2, font=fc, fill=LIME)
    return img, fig_box


def compose(base: Image.Image, fig_box, shot: Image.Image) -> Image.Image:
    bw, bh = fig_box[2] - fig_box[0], fig_box[3] - fig_box[1]
    s = min(bw / shot.width, bh / shot.height)
    fw, fh = int(shot.width * s), int(shot.height * s)
    fig = shot.resize((fw, fh), Image.LANCZOS)
    out = base.copy()
    out.paste(fig, (fig_box[0] + (bw - fw) // 2, fig_box[1] + (bh - fh) // 2))
    return out


def encode(frames: list[Image.Image], path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    cmd = ["ffmpeg", "-y", "-loglevel", "error", "-f", "rawvideo", "-pix_fmt", "rgb24",
           "-s", f"{W}x{H}", "-r", str(FPS), "-i", "-",
           "-c:v", "libx264", "-preset", "veryfast", "-crf", "22", "-pix_fmt", "yuv420p",
           "-movflags", "+faststart", str(path)]
    p = subprocess.Popen(cmd, stdin=subprocess.PIPE)
    for f in frames:
        p.stdin.write(f.tobytes())
    p.stdin.close()
    if p.wait() != 0:
        raise RuntimeError(f"ffmpeg failed for {path}")


# --------------------------------------------------------------------------
# Main
# --------------------------------------------------------------------------

def main() -> int:
    from playwright.sync_api import sync_playwright

    ap = argparse.ArgumentParser()
    ap.add_argument("handles", nargs="*")
    ap.add_argument("--out", default="public/videos")
    ap.add_argument("--handles-file", help="text file with one exercise handle per line")
    ap.add_argument("--board", default="Exercise How-To Videos")
    ap.add_argument("--media-base", default="https://edemm000.github.io/dryden-feeds/videos")
    ap.add_argument("--seconds", type=int, default=SECONDS)
    args = ap.parse_args()

    handles = list(args.handles)
    if args.handles_file:
        handles += [l.strip() for l in Path(args.handles_file).read_text().splitlines() if l.strip()]
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    manifest_path = out / "manifest.json"
    manifest = json.loads(manifest_path.read_text()) if manifest_path.exists() else {}
    frames_n = FPS * args.seconds

    with sync_playwright() as pw:
        browser = pw.chromium.launch()
        for h in handles:
            ctx = browser.new_context(viewport={"width": 1200, "height": 1400}, device_scale_factor=2,
                                      locale="en-GB", reduced_motion="no-preference")
            page = ctx.new_page()
            try:
                shots, info = record(page, h, frames_n)
                base, box = static_layer(info, shots[0].getpixel((4, shots[0].height // 2)))
                frames = [compose(base, box, s) for s in shots]
                encode(frames, out / f"{h}.mp4")
                frames[len(frames) // 2].save(out / f"{h}.jpg", "JPEG", quality=88)
                manifest[h] = info
                print(f"ok  {h}")
            except Exception as e:  # noqa: BLE001
                print(f"::warning title=Video skipped::{h}: {type(e).__name__}: {str(e)[:200]}")
            finally:
                ctx.close()
        browser.close()

    manifest_path.write_text(json.dumps(manifest, indent=1, sort_keys=True))
    write_csv(manifest, out, args.board, args.media_base)
    return 0


def write_csv(manifest: dict, out: Path, board: str, media_base: str) -> None:
    """Pinterest bulk-create CSV (max 200 rows per file)."""
    rows = []
    for h, info in sorted(manifest.items()):
        if not (out / f"{h}.mp4").exists():
            continue
        name = info.get("name") or h.replace("-", " ").capitalize()
        muscles = info.get("muscles") or ""
        desc = (f"How to do a {name.lower()}: start to finish on a loop. "
                + (f"Works your {muscles.lower()}. " if muscles else "")
                + (f"Coach's cue: {info['cue']} " if info.get("cue") else "")
                + "Full step-by-step guide, sets, reps and common mistakes on The Dryden.")
        tags = ["ExerciseTips", "HowToExercise", "WorkoutVideo", "FitnessTips", "TheDryden"]
        desc = desc[:430].rsplit(" ", 1)[0] + "\n\n" + " ".join("#" + t for t in tags)
        rows.append({
            "Title": f"How to do a {name} – form, muscles worked"[:100],
            "Media URL": f"{media_base}/{h}.mp4",
            "Pinterest board": board,
            "Thumbnail": f"{media_base}/{h}.jpg",
            "Description": desc,
            "Link": f"{SITE}/pages/exercise/{h}",
            "Publish date": "",
            "Keywords": ", ".join(filter(None, [name.lower(), "how to " + name.lower(),
                                               muscles.lower(), "exercise form", "workout"])),
        })
    for part in range(0, len(rows), 200):
        name = out / f"pinterest-video-pins-{part // 200 + 1}.csv"
        with name.open("w", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
            w.writeheader()
            w.writerows(rows[part:part + 200])


if __name__ == "__main__":
    sys.exit(main())

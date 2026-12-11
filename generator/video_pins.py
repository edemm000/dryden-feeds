#!/usr/bin/env python3
"""
Video Pin maker for The Dryden exercise library (v2 design).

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
  const howH = [...document.querySelectorAll('h2')].find(h => /How to do it/i.test(txt(h)));
  const howList = howH ? howH.parentElement.querySelector('ol') : null;
  out.steps = howList ? [...howList.querySelectorAll('li')].map(li => txt(li.querySelector('p') || li)) : [];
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
# Layout (v2): dark brand design, steps in sync, progress bar, end card
# --------------------------------------------------------------------------

VIDEO_VERSION = "3"   # bump to rebuild every video after a design change
DARK = "#142019"
CREAM = "#f3f2ec"
SOFT = "#9fae9a"
LINE = "#2a3a30"
DEMO_SECONDS = 6
END_SECONDS = 1.6
M = 80


def pill(d, x, y, text, size, bg, fg, outline=None, pad=None):
    f = font("Inter-SemiBold.otf", size)
    pad = pad or int(size * 0.9)
    w = int(d.textlength(text, font=f)) + 2 * pad
    h = int(size * 2.1)
    d.rounded_rectangle((x, y, x + w, y + h), radius=h // 2, fill=bg, outline=outline, width=3 if outline else 0)
    d.text((x + pad, y + int(size * 0.5)), text, font=f, fill=fg)
    return w, h


def header(d, info):
    inner = W - 2 * M
    d.text((M, 78), "The Dryden", font=font("InterDisplay-Bold.otf", 40), fill=CREAM)
    kicker = (info.get("kicker") or "EXERCISE").replace(" EXERCISE", "").upper()
    lvl = (info.get("level") or "").upper()
    label = " \u00b7 ".join(x for x in (kicker, lvl) if x)
    f = font("Inter-SemiBold.otf", 24)
    w = int(d.textlength(label, font=f)) + 48
    d.rounded_rectangle((W - M - w, 72, W - M, 72 + 54), radius=27, outline=LIME, width=3)
    d.text((W - M - w + 24, 84), label, font=f, fill=LIME)


def demo_layers(info: dict, card_fill) -> tuple[list[Image.Image], tuple, tuple]:
    """One background per step (the step caption changes), plus the figure box."""
    inner = W - 2 * M
    base = Image.new("RGB", (W, H), DARK)
    d = ImageDraw.Draw(base)
    header(d, info)
    label_text(d, M, 190, "SAVE THIS FORM GUIDE", LIME, size=26)
    fh, lines = fit_text(d, info.get("name") or "", "InterDisplay-Bold.otf", inner, 2, [124, 110, 98, 88, 78])
    y = draw_lines(d, lines, fh, M, 236, CREAM, 1.02) + 34
    x = M
    for mtag in [t.strip() for t in (info.get("muscles") or "").split(",") if t.strip()][:3]:
        w, hh = pill(d, x, y, mtag, 28, LIME, DARK)
        x += w + 14
    y += 100
    card = (M - 24, y, W - M + 24, y + 860)
    d.rounded_rectangle(card, radius=52, fill=card_fill)
    fig_box = (card[0] + 20, card[1] + 20, card[2] - 20, card[3] - 32)
    bar = (card[0] + 40, card[3] - 22, card[2] - 40, card[3] - 14)   # progress bar track
    d.rounded_rectangle(bar, radius=4, fill=mix(card_fill if isinstance(card_fill, str) else "#e6ebe0", DARK, 0.15))

    steps = [st for st in (info.get("steps") or []) if st][:3] or ["Start position", "Move with control", "Finish strong"]
    layers = []
    sy = card[3] + 50
    for i, st in enumerate(steps):
        img = base.copy()
        dd = ImageDraw.Draw(img)
        label_text(dd, M, sy, f"STEP {i + 1} OF {len(steps)}", LIME, size=26)
        py = H - M - 96
        room = py - 36 - (sy + 48)            # space between the step label and the button
        for size in (46, 42, 38, 34, 31, 28):
            fs, sl = fit_text(dd, st, "InterDisplay-SemiBold.otf", inner, 4, [size])
            if len(sl) * int(size * 1.22) <= room:
                break
        draw_lines(dd, sl, fs, M, sy + 48, CREAM, 1.22)
        label2 = "Full guide on thedryden.com  \u2192"
        fc = font("Inter-SemiBold.otf", 36)
        pw = int(dd.textlength(label2, font=fc)) + 80
        dd.rounded_rectangle((M, py, M + pw, py + 96), radius=48, fill=LIME)
        dd.text((M + 40, py + 27), label2, font=fc, fill=DARK)
        layers.append(img)
    return layers, fig_box, bar


def end_card(info: dict) -> Image.Image:
    inner = W - 2 * M
    img = Image.new("RGB", (W, H), DARK)
    d = ImageDraw.Draw(img)
    header(d, info)
    cx, cy, r = W // 2, 640, 170
    d.ellipse((cx - r, cy - r, cx + r, cy + r), fill=LIME)
    d.line((cx - 75, cy + 5, cx - 20, cy + 62, cx + 85, cy - 60), fill=DARK, width=30, joint="curve")
    fh, lines = fit_text(d, "Save this for your next workout", "InterDisplay-Bold.otf", inner, 3, [96, 88, 80])
    y = draw_lines(d, lines, fh, M, 900, CREAM, 1.05, align="center", width=inner) + 30
    fs, sl = fit_text(d, f"How to do a {(info.get('name') or '').lower()}, step by step, with sets, reps and common mistakes.",
                      "Inter-Medium.otf", inner, 3, [40, 36, 32])
    draw_lines(d, sl, fs, M, y, SOFT, 1.3, align="center", width=inner)
    py = H - M - 200
    label2 = "Full guide on thedryden.com  \u2192"
    fc = font("Inter-SemiBold.otf", 40)
    pw = int(d.textlength(label2, font=fc)) + 90
    x = (W - pw) // 2
    d.rounded_rectangle((x, py, x + pw, py + 104), radius=52, fill=LIME)
    d.text((x + 45, py + 28), label2, font=fc, fill=DARK)
    return img


def build_frames(info: dict, shots: list[Image.Image]) -> list[Image.Image]:
    card_fill = shots[0].getpixel((4, shots[0].height // 2))
    layers, fig_box, bar = demo_layers(info, card_fill)
    n = len(shots)
    bw, bh = fig_box[2] - fig_box[0], fig_box[3] - fig_box[1]
    out = []
    for i, shot in enumerate(shots):
        base = layers[min(len(layers) - 1, i * len(layers) // n)]
        s = min(bw / shot.width, bh / shot.height)
        fw, fhh = int(shot.width * s), int(shot.height * s)
        frame = base.copy()
        frame.paste(shot.resize((fw, fhh), Image.LANCZOS), (fig_box[0] + (bw - fw) // 2, fig_box[1] + (bh - fhh) // 2))
        d = ImageDraw.Draw(frame)
        x1 = bar[0] + int((bar[2] - bar[0]) * (i + 1) / n)
        d.rounded_rectangle((bar[0], bar[1], x1, bar[3]), radius=4, fill=ACCENT)
        out.append(frame)
    out += [end_card(info)] * int(END_SECONDS * FPS)
    return out


def ffmpeg_exe() -> str:
    import shutil
    exe = shutil.which("ffmpeg")
    if exe:
        return exe
    import imageio_ffmpeg  # pip install imageio-ffmpeg (bundles a static ffmpeg)
    return imageio_ffmpeg.get_ffmpeg_exe()


def encode(frames: list[Image.Image], path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    cmd = [ffmpeg_exe(), "-y", "-loglevel", "error", "-f", "rawvideo", "-pix_fmt", "rgb24",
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
    ap.add_argument("--seconds", type=int, default=DEMO_SECONDS)
    ap.add_argument("--skip-existing", action="store_true", help="skip exercises already built with this design version")
    ap.add_argument("--max", type=int, default=0, help="build at most this many videos in this run")
    args = ap.parse_args()

    handles = list(args.handles)
    if args.handles_file:
        handles += [l.strip() for l in Path(args.handles_file).read_text().splitlines()
                    if l.strip() and not l.startswith("#")]
    if "ALL" in handles:        # every published exercise, straight from Shopify
        handles = [h for h in handles if h != "ALL"] + all_exercise_handles()
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    manifest_path = out / "manifest.json"
    manifest = json.loads(manifest_path.read_text()) if manifest_path.exists() else {}
    frames_n = FPS * (args.seconds or DEMO_SECONDS)
    if args.skip_existing:
        handles = [h for h in dict.fromkeys(handles)
                   if not ((out / f"{h}.mp4").exists() and manifest.get(h, {}).get("v") == VIDEO_VERSION)]
        print(f"To build: {len(handles)}")
    if args.max:
        handles = handles[:args.max]
    Path(out / ".last_batch").write_text(str(len(handles)))

    with sync_playwright() as pw:
        browser = pw.chromium.launch()
        for h in handles:
            ctx = browser.new_context(viewport={"width": 1200, "height": 1400}, device_scale_factor=2,
                                      locale="en-GB", reduced_motion="no-preference")
            page = ctx.new_page()
            try:
                shots, info = record(page, h, frames_n)
                frames = build_frames(info, shots)
                encode(frames, out / f"{h}.mp4")
                frames[int(FPS * 1.2)].save(out / f"{h}.jpg", "JPEG", quality=88)
                manifest[h] = {**info, "v": VIDEO_VERSION}
                print(f"ok  {h}")
            except Exception as e:  # noqa: BLE001
                print(f"::warning title=Video skipped::{h}: {type(e).__name__}: {str(e)[:200]}")
            finally:
                ctx.close()
        browser.close()

    manifest_path.write_text(json.dumps(manifest, indent=1, sort_keys=True))
    write_csv(manifest, out, args.board, args.media_base)
    return 0


def all_exercise_handles() -> list[str]:
    import build_feeds as bf
    cfg = json.loads(bf.CONFIG_PATH.read_text())
    shop = bf.Shopify(cfg["site"]["shop_domain"], cfg["site"]["api_version"])
    q = """query($after: String) { metaobjects(type: "exercise", first: 100, after: $after) {
      pageInfo { hasNextPage endCursor } nodes { handle capabilities { publishable { status } } } } }"""
    return [n["handle"] for n in shop.paginate(q, "metaobjects")
            if ((n.get("capabilities") or {}).get("publishable") or {}).get("status", "ACTIVE") == "ACTIVE"]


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

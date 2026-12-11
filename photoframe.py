#!/usr/bin/env python3
import datetime
import glob
import logging
import os
import random
import time
from datetime import datetime as dt

from PIL import Image
from inky.auto import auto as auto_display

PHOTO_DIR = os.environ.get("PHOTO_DIR", os.path.expanduser("~/photos"))
HALF_LIFE_DAYS = 30
SCHEDULE_HOURS = (0, 12)
WIDTH, HEIGHT = 640, 400
RECENT_MEMORY = 5

logging.basicConfig(
    level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s"
)
log = logging.getLogger("photoframe")


def photo_time(path):
    try:
        with Image.open(path) as im:
            taken = im.getexif().get(36867)
            if taken:
                return dt.strptime(taken, "%Y:%m:%d %H:%M:%S").timestamp()
    except Exception:
        pass
    return os.path.getmtime(path)


def list_photos():
    files = []
    for ext in ("jpg", "jpeg", "png"):
        for variant in (ext, ext.upper()):
            files += glob.glob(
                os.path.join(PHOTO_DIR, "**", f"*.{variant}"), recursive=True
            )
    return files


def weighted_pick(paths, exclude):
    now = time.time()
    candidates = [p for p in paths if p not in exclude] or paths
    weights = [
        0.5 ** ((now - photo_time(p)) / 86400 / HALF_LIFE_DAYS)
        for p in candidates
    ]
    return random.choices(candidates, weights=weights, k=1)[0]


def next_run(now):
    todays = [
        now.replace(hour=h, minute=0, second=0, microsecond=0)
        for h in SCHEDULE_HOURS
    ]
    future = [t for t in todays if t > now]
    if future:
        return min(future)
    return min(todays) + datetime.timedelta(days=1)


def show_photo(display, recent):
    photos = list_photos()
    if not photos:
        log.warning("no photos found in %s", PHOTO_DIR)
        return
    path = weighted_pick(photos, set(recent))
    recent.append(path)
    del recent[:-RECENT_MEMORY]
    log.info("displaying %s", path)
    with Image.open(path) as im:
        img = im.convert("RGB").resize((WIDTH, HEIGHT))
    # Quantize ourselves to the board's 7-color palette; works around the
    # inky library "empty palette" ValueError with newer Pillow versions.
    palette = getattr(display, "SATURATED_PALETTE", None) or [
        (0, 0, 0), (255, 255, 255), (255, 0, 0), (255, 255, 0),
        (0, 0, 255), (0, 255, 0), (255, 128, 0),
    ]
    flat = []
    for entry in palette:
        flat.extend(entry if isinstance(entry, (list, tuple)) else [entry])
    flat = (flat + [0] * 768)[:768]
    pal = Image.new("P", (1, 1))
    pal.putpalette(flat)
    img = img.quantize(palette=pal, dither=Image.FLOYDSTEINBERG)
    display.set_image(img)
    display.show()


def main():
    display = auto_display()  # detects the Inky Impression 4.0 (640x400, 7-color)
    # ensure the board palette is populated (inky bug workaround)
    if not getattr(display, "palette", None):
        sat = getattr(display, "SATURATED_PALETTE", [])
        flat = []
        for entry in sat:
            flat.extend(entry if isinstance(entry, (list, tuple)) else [entry])
        display.palette = (flat + [0] * 768)[:768]
    log.info("display: %dx%d", display.width, display.height)
    recent = []
    while True:
        target = next_run(datetime.datetime.now())
        delay = (target - datetime.datetime.now()).total_seconds()
        log.info("next refresh at %s (in %.0f s)", target, delay)
        time.sleep(max(0, delay))
        try:
            show_photo(display, recent)
        except Exception:
            log.exception("display failed")


if __name__ == "__main__":
    main()

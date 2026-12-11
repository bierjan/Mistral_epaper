#!/usr/bin/env python3
import datetime
import glob
import logging
import os
import random
import time
from datetime import datetime as dt

from PIL import Image
from waveshare_epd import epd4in01f

PHOTO_DIR = "/mnt/protondrive/Photos"
HALF_LIFE_DAYS = 30
SCHEDULE_HOURS = (0, 12)
WIDTH, HEIGHT = 640, 400
RECENT_MEMORY = 5
PALETTE = [
    (0, 0, 0),
    (255, 255, 255),
    (0, 255, 0),
    (0, 0, 255),
    (255, 0, 0),
    (255, 255, 0),
    (255, 128, 0),
]

logging.basicConfig(
    level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s"
)
log = logging.getLogger("photoframe")

palette_image = Image.new("P", (1, 1))
palette_image.putpalette([c for rgb in PALETTE for c in rgb] + [0] * 744)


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


def show_photo(epd, recent):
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
    img = img.quantize(
        palette=palette_image, dither=Image.FLOYDSTEINBERG
    ).convert("RGB")
    epd.display(epd.getbuffer(img))


def main():
    epd = epd4in01f.EPD()
    epd.init()
    recent = []
    try:
        while True:
            target = next_run(datetime.datetime.now())
            delay = (target - datetime.datetime.now()).total_seconds()
            log.info("next refresh at %s (in %.0f s)", target, delay)
            time.sleep(max(0, delay))
            try:
                show_photo(epd, recent)
            except Exception:
                log.exception("display failed")
    finally:
        epd.sleep()


if __name__ == "__main__":
    main()

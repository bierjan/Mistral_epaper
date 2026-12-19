#!/usr/bin/env python3
import datetime
import glob
import logging
import os
import random
import re
import threading
import time
from datetime import datetime as dt
from functools import lru_cache

from PIL import Image, ImageOps
from inky.auto import auto as auto_display

try:
    import gpiod
    BUTTON_PINS = {"A": 5, "B": 6, "C": 16, "D": 24}  # Inky Impression 4.0
except ImportError:  # no gpiod -> buttons disabled, scheduled refresh only
    gpiod = None
    BUTTON_PINS = {}

PHOTO_DIR = os.environ.get("PHOTO_DIR", os.path.expanduser("~/photos"))
HALF_LIFE_DAYS = 365
SCHEDULE_HOURS = (0, 12)
WIDTH, HEIGHT = 640, 400
ROTATE = 180  # degrees to rotate the image before display (0/90/180/270)
RECENT_MEMORY = 5
OLDER_THAN = {"C": 2 * 365.25 * 86400, "D": 4 * 365.25 * 86400}  # seconds

logging.basicConfig(
    level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s"
)
log = logging.getLogger("photoframe")


@lru_cache(maxsize=None)
def photo_time(path):
    # 1) EXIF DateTimeOriginal
    try:
        with Image.open(path) as im:
            taken = im.getexif().get(36867)
            if taken:
                return dt.strptime(taken, "%Y:%m:%d %H:%M:%S").timestamp()
    except Exception:
        pass
    # 2) date embedded in the filename, e.g. IMG_20140101_031811.jpg
    m = re.search(r"(20\d{6})[_\-]?(\d{6})?", os.path.basename(path))
    if m:
        try:
            return dt.strptime(m.group(1) + (m.group(2) or "000000"), "%Y%m%d%H%M%S").timestamp()
        except ValueError:
            pass
    # 3) year in a parent folder name, e.g. "Photos from 2021/2021/11/..."
    m = re.search(r"(20\d{2})", path)
    if m:
        try:
            return dt(int(m.group(1)), 1, 1).timestamp()
        except ValueError:
            pass
    # 4) file mtime (last resort — wrong if files were copied without -p)
    return os.path.getmtime(path)


EXCLUDE_NAMES = ("screenshot", "-wa", "whatsapp", "status", "stickers")


def list_photos():
    files = []
    for ext in ("jpg", "jpeg", "png"):
        for variant in (ext, ext.upper()):
            files += glob.glob(
                os.path.join(PHOTO_DIR, "**", f"*.{variant}"), recursive=True
            )
    return [
        f for f in files
        if not any(pat in os.path.basename(f).lower() for pat in EXCLUDE_NAMES)
    ]


def weighted_pick(paths, exclude, max_age=None):
    now = time.time()
    candidates = [p for p in paths if p not in exclude]
    if max_age is not None:
        old = [p for p in candidates if now - photo_time(p) >= max_age]
        candidates = old or candidates  # fall back to any photo if none old enough
    if not candidates:
        candidates = list(paths)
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


class Frame:
    def __init__(self, display):
        self.display = display
        self.lock = threading.Lock()
        self.history = []       # stack of shown photos (for button B)
        self.recent = []        # last N shown (avoid immediate repeats)

    def _render(self, img):
        palette = getattr(self.display, "SATURATED_PALETTE", None) or [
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
        self.display.set_image(img)
        self.display.show()

    def show(self, path):
        with self.lock:
            try:
                t0 = time.time()
                log.info("displaying %s", path)
                with Image.open(path) as im:
                    img = ImageOps.fit(im.convert("RGB"), (WIDTH, HEIGHT), Image.LANCZOS)
                    if ROTATE:
                        img = img.rotate(ROTATE, expand=True)
                log.info("image loaded+resized in %.1f s", time.time() - t0)
                self._render(img)
                log.info("display.show() done in %.1f s", time.time() - t0)
                self.history.append(path)
                del self.history[:-50]
                self.recent.append(path)
                del self.recent[:-RECENT_MEMORY]
            except Exception:
                log.exception("display failed")

    # button handlers
    def on_button_a(self):
        t0 = time.time()
        photos = list_photos()
        log.info("list_photos: %d photos in %.1f s", len(photos), time.time() - t0)
        if not photos:
            return log.warning("no photos found in %s", PHOTO_DIR)
        t1 = time.time()
        path = weighted_pick(photos, set(self.recent))
        log.info("picked in %.1f s", time.time() - t1)
        self.show(path)

    def on_button_b(self):
        if len(self.history) > 1:
            self.history.pop()  # current
            self.show(self.history[-1])
        else:
            log.info("no previous image")

    def on_button_cd(self, max_age):
        photos = list_photos()
        if not photos:
            return log.warning("no photos found in %s", PHOTO_DIR)
        self.show(weighted_pick(photos, set(self.recent), max_age=max_age))
        log.info("picked (age-filtered)")


def main():
    display = auto_display()  # Inky Impression 4.0 (640x400, 7-color)
    if not getattr(display, "palette", None):
        sat = getattr(display, "SATURATED_PALETTE", [])
        flat = []
        for entry in sat:
            flat.extend(entry if isinstance(entry, (list, tuple)) else [entry])
        display.palette = (flat + [0] * 768)[:768]
    log.info("display: %dx%d", display.width, display.height)

    frame = Frame(display)

    if gpiod is not None:
        try:
            from gpiod.line import Bias, Direction, Value
            req = gpiod.request_lines(
                "/dev/gpiochip0",
                consumer="photoframe",
                config={
                    pin: gpiod.LineSettings(
                        direction=Direction.INPUT, bias=Bias.PULL_UP
                    )
                    for pin in BUTTON_PINS.values()
                },
            )
            handlers = {
                "A": frame.on_button_a,
                "B": frame.on_button_b,
                "C": lambda: frame.on_button_cd(OLDER_THAN["C"]),
                "D": lambda: frame.on_button_cd(OLDER_THAN["D"]),
            }
            stop = threading.Event()

            def poll():
                last = {p: 1 for p in BUTTON_PINS.values()}
                while not stop.is_set():
                    try:
                        for name, pin in BUTTON_PINS.items():
                            v = req.get_value(pin)
                            if v == Value.INACTIVE and last[pin] == 1:  # falling edge = pressed
                                log.info("button %s pressed", name)
                                threading.Thread(target=handlers[name], daemon=True).start()
                            last[pin] = 1 if v == Value.ACTIVE else 0
                    except Exception:
                        log.exception("button poll error")
                        time.sleep(1)
                    time.sleep(0.05)

            threading.Thread(target=poll, daemon=True).start()
            log.info("buttons armed: A=new, B=previous, C=older than 2y, D=older than 4y")
        except Exception:
            log.exception("button setup failed; continuing without buttons")

    # warm the photo-time cache in the background so button presses are instant
    threading.Thread(
        target=lambda: [photo_time(p) for p in list_photos()],
        daemon=True,
    ).start()

    while True:
        target = next_run(datetime.datetime.now())
        delay = (target - datetime.datetime.now()).total_seconds()
        log.info("next scheduled refresh at %s (in %.0f s)", target, delay)
        time.sleep(max(0, delay))
        frame.on_button_a()  # scheduled refresh = same as button A


if __name__ == "__main__":
    main()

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

try:
    from PIL import Image, ImageOps
except ImportError:  # allows testing the selection logic without Pillow
    Image = None
    ImageOps = None

try:
    from inky.auto import auto as auto_display
except ImportError:  # no display attached (dev machine) -> main() refuses to run
    auto_display = None

try:
    import gpiod
    BUTTON_PINS = {"A": 5, "B": 6, "C": 16, "D": 24}  # Inky Impression 4.0
except ImportError:  # no gpiod -> buttons disabled, scheduled refresh only
    gpiod = None
    BUTTON_PINS = {}

from proton_photos import EXCLUDE_NAMES, ProtonAuthError, ProtonDrive, cache_path_for

PHOTO_SOURCE = os.environ.get("PHOTO_SOURCE", "local")  # "local" or "proton"
PHOTO_DIR = os.environ.get("PHOTO_DIR", os.path.expanduser("~/photos"))
CACHE_DIR = os.environ.get(
    "PHOTO_CACHE_DIR", os.path.expanduser("~/.cache/photoframe/downloads")
)
CACHE_FILES = int(os.environ.get("PHOTO_CACHE_FILES", 5))
HALF_LIFE_DAYS = 365
SCHEDULE_HOURS = (0, 12)
WIDTH, HEIGHT = 640, 400
ROTATE = 180  # degrees to rotate the image before display (0/90/180/270)
RECENT_MEMORY = 5
MAX_PICK_ATTEMPTS = 10  # re-picks when a picked photo turns out to be a video etc.
OLDER_THAN = {"C": 2 * 365.25 * 86400, "D": 4 * 365.25 * 86400}  # seconds

logging.basicConfig(
    level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s"
)
log = logging.getLogger("photoframe")


# --- photo sources ----------------------------------------------------------
#
# A source provides:
#   list_photos() -> list of photo objects with .key, .name, .timestamp
#   fetch(photo)  -> local file path ready for PIL (downloads if needed)
#
# "local" keeps the original behavior: photos already on disk under PHOTO_DIR.
# "proton" streams from Proton Drive via the official CLI: the listing is
# metadata-cached, each displayed photo is downloaded on demand into a small
# LRU cache (CACHE_FILES files) — no local copy of the library is kept.

@lru_cache(maxsize=None)
def photo_time(path):
    # 1) EXIF DateTimeOriginal
    if Image is not None:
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


class LocalPhoto:
    __slots__ = ("path",)

    def __init__(self, path):
        self.path = path

    @property
    def key(self):
        return self.path

    @property
    def name(self):
        return os.path.basename(self.path)

    @property
    def timestamp(self):
        return photo_time(self.path)


class LocalSource:
    def list_photos(self):
        files = []
        for ext in ("jpg", "jpeg", "png"):
            for variant in (ext, ext.upper()):
                files += glob.glob(
                    os.path.join(PHOTO_DIR, "**", f"*.{variant}"), recursive=True
                )
        # dedup: on case-insensitive filesystems the upper/lower variants
        # match the same files
        files = list(dict.fromkeys(files))
        return [
            LocalPhoto(f) for f in files
            if not any(pat in os.path.basename(f).lower() for pat in EXCLUDE_NAMES)
        ]

    def fetch(self, photo):
        return photo.path  # already local

    def is_displayable(self, photo):
        return True  # local listing already filters by extension and name


class ProtonSource:
    def __init__(self, drive=None):
        self.drive = drive or ProtonDrive()

    def list_photos(self):
        return self.drive.get_photos()

    def is_displayable(self, photo):
        return self.drive.is_displayable(photo)

    def fetch(self, photo):
        dest = cache_path_for(photo, CACHE_DIR)
        if os.path.exists(dest):
            os.utime(dest)  # LRU: mark as recently used
            return dest
        log.info("downloading %s", photo.key)
        path = self.drive.download(photo, dest)
        self._evict()
        return path

    def _evict(self):
        try:
            files = glob.glob(os.path.join(CACHE_DIR, "*"))
            files = [f for f in files if os.path.isfile(f)]
            files.sort(key=os.path.getmtime)
            while len(files) > CACHE_FILES:
                victim = files.pop(0)
                log.debug("evicting cached photo %s", victim)
                os.remove(victim)
        except OSError:
            log.exception("cache eviction failed")


def make_source():
    if PHOTO_SOURCE == "proton":
        return ProtonSource()
    if PHOTO_SOURCE == "local":
        return LocalSource()
    raise SystemExit(
        f"unknown PHOTO_SOURCE {PHOTO_SOURCE!r} (expected 'local' or 'proton')"
    )


# --- selection ----------------------------------------------------------------

def weighted_pick(photos, exclude, max_age=None):
    now = time.time()
    candidates = [p for p in photos if p.key not in exclude]
    if max_age is not None:
        old = [p for p in candidates if now - p.timestamp >= max_age]
        candidates = old or candidates  # fall back to any photo if none old enough
    if not candidates:
        candidates = [p for p in photos if p.key not in exclude] or list(photos)
    if not candidates:
        return None
    weights = [
        0.5 ** ((now - p.timestamp) / 86400 / HALF_LIFE_DAYS)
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
    def __init__(self, display, source):
        self.display = display
        self.source = source
        self.lock = threading.Lock()
        self.history = []       # stack of shown photos (for button B)
        self.recent = []        # keys of last N shown (avoid immediate repeats)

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

    def show(self, photo):
        with self.lock:
            try:
                t0 = time.time()
                log.info("displaying %s", photo.key)
                local_path = self.source.fetch(photo)
                with Image.open(local_path) as im:
                    img = ImageOps.fit(im.convert("RGB"), (WIDTH, HEIGHT), Image.LANCZOS)
                    if ROTATE:
                        img = img.rotate(ROTATE, expand=True)
                log.info("image loaded+resized in %.1f s", time.time() - t0)
                self._render(img)
                log.info("display.show() done in %.1f s", time.time() - t0)
                self.history.append(photo)
                del self.history[:-50]
                self.recent.append(photo.key)
                del self.recent[:-RECENT_MEMORY]
            except Exception:
                log.exception("display failed")

    def _pick_and_show(self, max_age=None):
        try:
            photos = self.source.list_photos()
        except ProtonAuthError as e:
            log.error("%s", e)
            return
        except Exception:
            log.exception("could not list photos")
            return
        if not photos:
            return log.warning("no photos found (source=%s)", PHOTO_SOURCE)
        excluded = set(self.recent)
        for _ in range(MAX_PICK_ATTEMPTS):
            photo = weighted_pick(photos, excluded, max_age=max_age)
            if photo is None:
                break
            try:
                displayable = self.source.is_displayable(photo)
            except ProtonAuthError as e:
                log.error("%s", e)
                return
            if displayable:
                self.show(photo)
                return
            excluded.add(photo.key)  # video/screenshot/etc — try another
        log.warning("no displayable photo found after %d attempts", MAX_PICK_ATTEMPTS)

    # button handlers
    def on_button_a(self):
        t0 = time.time()
        self._pick_and_show()
        log.info("button A handled in %.1f s", time.time() - t0)

    def on_button_b(self):
        if len(self.history) > 1:
            self.history.pop()  # current
            self.show(self.history[-1])
        else:
            log.info("no previous image")

    def on_button_cd(self, max_age):
        self._pick_and_show(max_age=max_age)
        log.info("picked (age-filtered)")


def create_display():
    """Detect the Inky board; fall back to manual UC8159 init (Impression 4.0")
    when the HAT EEPROM cannot be read (auto-detect needs it)."""
    if auto_display is not None:
        try:
            return auto_display()
        except Exception as e:
            log.warning("display auto-detect failed (%s); using manual UC8159 init", e)
    from inky.inky_uc8159 import Inky as UC8159Inky
    return UC8159Inky(resolution=(WIDTH, HEIGHT), colour="multi")


def main():
    if auto_display is None:
        raise SystemExit("inky library not available (pip install inky)")
    if Image is None:
        raise SystemExit("Pillow not available (pip install Pillow)")
    display = create_display()  # Inky Impression 4.0 (640x400, 7-color)
    if not getattr(display, "palette", None):
        sat = getattr(display, "SATURATED_PALETTE", [])
        flat = []
        for entry in sat:
            flat.extend(entry if isinstance(entry, (list, tuple)) else [entry])
        display.palette = (flat + [0] * 768)[:768]
    log.info("display: %dx%d", display.width, display.height)

    source = make_source()
    log.info("photo source: %s", PHOTO_SOURCE)
    frame = Frame(display, source)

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

    # warm the photo list (and local photo-time cache) in the background so
    # button presses are instant
    threading.Thread(
        target=lambda: [p.timestamp for p in source.list_photos()],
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

#!/usr/bin/env python3
"""Proton Drive photo source for the e-paper photo frame.

Uses the official Proton Drive CLI (``proton-drive``, linux-arm64 build) to
list photos and download them one at a time, so the Pi never keeps a local
copy of the library:

- the photo *listing* (metadata only) is cached as JSON on disk;
- displayed photos are downloaded on demand into a small LRU cache dir
  (managed by photoframe.py) and evicted automatically.

Supported sources (``PROTON_PATH``, comma-separated):

- ``/photos``   — the Proton Photos backup timeline (``photo timeline``).
                  Light listing: node UID + capture time only.
- ``/albums``   — all albums (``album list`` + ``album photos <uid>``).
                  Light listing: node UID + capture time only.
- any other path (e.g. ``/my-files/Fotos``) — a regular Drive folder,
                  walked recursively via ``filesystem list`` (one folder per
                  CLI invocation, so large folder trees are slow to list).

Photos-backup items (/photos, /albums) are listed *light*: name and media
type are fetched lazily per photo via ``filesystem info`` when the photo is
picked, so videos and screenshots can be filtered without downloading
anything. Downloading uses ``photo download /photos/<uid>`` for
photos-backup items and ``filesystem download`` for regular files.

Photo dates: capture time from the listing (photos backup) or, for regular
folders, the file's original mtime preserved on upload
(``activeRevision.claimedModificationTime``), then filename date, folder
year, and server timestamps as fallbacks. EXIF is deliberately not read for
the whole library (that would mean downloading everything).

Environment variables:

- ``PROTON_CLI`` — CLI invocation, split on whitespace (default ``proton-drive``)
- ``PROTON_PATH`` — comma-separated sources (default ``/my-files``)
- ``PROTON_CACHE`` — listing cache file (default ``~/.cache/photoframe/proton-photos.json``)
- ``PROTON_CACHE_TTL_HOURS`` — listing cache TTL (default 6)
- ``PROTON_TIMEOUT`` — per-invocation timeout in seconds (default 120)
"""

import hashlib
import json
import logging
import os
import re
import shlex
import subprocess
import tempfile
import threading
import time
from dataclasses import dataclass
from datetime import datetime as dt

log = logging.getLogger("proton_photos")

EXCLUDE_NAMES = ("screenshot", "-wa", "whatsapp", "status", "stickers")
IMAGE_EXTENSIONS = (".jpg", ".jpeg", ".png", ".gif", ".bmp", ".webp", ".tif", ".tiff")

PHOTOS_ROOT = "/photos"   # Proton Photos backup timeline
ALBUMS_ROOT = "/albums"    # Proton Photos albums


class ProtonError(RuntimeError):
    """The proton-drive CLI failed or produced unexpected output."""


class ProtonAuthError(ProtonError):
    """The Proton session is missing or expired; re-run `proton-drive auth login`."""


@dataclass
class ProtonPhoto:
    path: str       # download path: /photos/<uid> or /my-files/.../name.jpg
    name: str = ""  # file name; "" = not yet fetched (photos-backup items)
    timestamp: float = 0.0  # epoch seconds, best-effort capture date
    size: int = 0
    kind: str = "fs"       # "fs" (regular Drive file) or "photo" (Photos backup)
    media_type: str = ""   # "" = not yet fetched

    @property
    def key(self):
        return self.path


def _result_value(value):
    """Unwrap SDK Result objects: {"ok": true, "value": x} -> x."""
    if isinstance(value, dict) and "ok" in value:
        return value.get("value") if value.get("ok") else None
    return value


def _parse_iso(value):
    if not value:
        return None
    try:
        return dt.fromisoformat(str(value).replace("Z", "+00:00")).timestamp()
    except ValueError:
        return None


def _filename_timestamp(name):
    m = re.search(r"(20\d{6})[_\-]?(\d{6})?", name)
    if m:
        try:
            return dt.strptime(m.group(1) + (m.group(2) or "000000"), "%Y%m%d%H%M%S").timestamp()
        except ValueError:
            pass
    return None


def _folder_year_timestamp(path):
    m = re.search(r"(20\d{2})", path)
    if m:
        try:
            return dt(int(m.group(1)), 1, 1).timestamp()
        except ValueError:
            pass
    return None


def _fs_photo_timestamp(node, path, name):
    """Best-effort date for a regular Drive file, from listing metadata."""
    revision = node.get("activeRevision") or {}
    for candidate in (
        _parse_iso(revision.get("claimedModificationTime")),
        _filename_timestamp(name),
        _folder_year_timestamp(path),
        _parse_iso(node.get("modificationTime")),
        _parse_iso(node.get("creationTime")),
    ):
        if candidate:
            return candidate
    return time.time()


def _excluded(name):
    lowered = name.lower()
    return any(pat in lowered for pat in EXCLUDE_NAMES)


def _looks_like_image(name, media_type):
    if media_type:
        return media_type.startswith("image/")
    return name.lower().endswith(IMAGE_EXTENSIONS)


def _parse_stream(text):
    """Parse the CLI's streaming JSON array output ([\\n{...},\\n{...}\\n]).

    Yields one item at a time so large listings never sit in memory as
    one giant parsed object. Falls back to parsing the whole text if a
    line does not look like a standalone JSON object.
    """
    for line in text.splitlines():
        line = line.strip()
        if not line or line in ("[", "]"):
            continue
        if line.endswith(","):
            line = line[:-1]
        try:
            yield json.loads(line)
        except ValueError:
            # not line-delimited after all — parse the whole payload
            start, end = text.find("["), text.rfind("]")
            if start == -1 or end == -1:
                raise ProtonError(f"unexpected CLI output: {text[:200]!r}")
            data = json.loads(text[start:end + 1])
            if isinstance(data, list):
                yield from data
            return


class ProtonDrive:
    def __init__(self, cli=None, roots=None, cache_file=None,
                 cache_ttl_hours=None, timeout=None):
        self.cli = shlex.split(cli or os.environ.get("PROTON_CLI", "proton-drive"))
        raw_roots = roots if roots is not None else os.environ.get("PROTON_PATH", "/my-files")
        if isinstance(raw_roots, str):
            raw_roots = raw_roots.split(",")
        self.roots = [r.strip() for r in raw_roots if r.strip()]
        if not self.roots:
            raise ProtonError("PROTON_PATH is empty")
        self.cache_file = cache_file or os.environ.get(
            "PROTON_CACHE",
            os.path.expanduser("~/.cache/photoframe/proton-photos.json"),
        )
        ttl_hours = cache_ttl_hours if cache_ttl_hours is not None else float(
            os.environ.get("PROTON_CACHE_TTL_HOURS", 6)
        )
        self.cache_ttl = ttl_hours * 3600
        self.timeout = int(timeout or os.environ.get("PROTON_TIMEOUT", 120))
        self._lock = threading.Lock()
        self._refresh_lock = threading.Lock()
        # Serializes all CLI invocations: concurrent proton-drive processes
        # refresh the session token concurrently, and Proton's refresh-token
        # rotation then revokes the whole session ("You need to login first").
        self._cli_lock = threading.Lock()
        self._refreshing = False
        self._photos = None      # in-memory listing
        self._fetched_at = 0.0   # when the in-memory listing was fetched
        self._known_bad = set()  # paths confirmed non-displayable (videos etc.)

    # --- CLI plumbing -----------------------------------------------------

    def _run(self, args, timeout=None):
        cmd = self.cli + list(args)
        log.debug("running: %s", " ".join(cmd))
        with self._cli_lock:
            try:
                proc = subprocess.run(
                    cmd, capture_output=True, text=True,
                    timeout=timeout or self.timeout,
                )
            except FileNotFoundError:
                raise ProtonError(
                    f"proton-drive CLI not found: {self.cli[0]!r} "
                    f"(set PROTON_CLI to its full path)"
                )
            except subprocess.TimeoutExpired:
                raise ProtonError(
                    f"CLI timed out after {timeout or self.timeout}s: {' '.join(args)}"
                )
        if proc.returncode != 0:
            stderr = proc.stderr.strip()
            if "login first" in stderr.lower():
                raise ProtonAuthError(
                    "Proton session missing or expired. Re-login on the Pi: "
                    "PROTON_DRIVE_CREDENTIALS_STORE=unsafe_file proton-drive auth login"
                )
            raise ProtonError(f"CLI exited {proc.returncode}: {stderr[:500]!r}")
        return proc.stdout

    def _run_stream(self, args, timeout=None):
        """Run a CLI command and yield items from its streaming JSON array."""
        return _parse_stream(self._run(args, timeout=timeout))

    # --- listing: regular Drive folders -------------------------------------

    def list_folder(self, path):
        """List one regular Drive folder; yields raw node dicts."""
        return self._run_stream(["filesystem", "list", "--json", path])

    def walk_folder(self, root):
        """Recursively list all photos under a regular Drive folder."""
        photos = []
        queue = [root]
        seen = set()
        while queue:
            folder = queue.pop(0)
            if folder in seen:
                continue
            seen.add(folder)
            log.info("listing %s", folder)
            for node in self.list_folder(folder):
                name = _result_value(node.get("name")) or node.get("uid", "?")
                path = folder.rstrip("/") + "/" + name
                node_type = node.get("type")
                if node_type == "folder":
                    queue.append(path)
                elif node_type == "file":
                    media_type = node.get("mediaType") or ""
                    if not _looks_like_image(name, media_type) or _excluded(name):
                        continue
                    revision = node.get("activeRevision") or {}
                    photos.append(ProtonPhoto(
                        path=path,
                        name=name,
                        timestamp=_fs_photo_timestamp(node, path, name),
                        size=revision.get("claimedSize") or 0,
                        kind="fs",
                        media_type=media_type,
                    ))
        return photos

    # --- listing: Photos backup (timeline + albums) --------------------------

    def _photo_item(self, item):
        """Map a light photos-backup listing item to a ProtonPhoto."""
        uid = item.get("nodeUid")
        if not uid:
            return None
        return ProtonPhoto(
            path=f"{PHOTOS_ROOT}/{uid}",
            timestamp=_parse_iso(item.get("captureTime")) or time.time(),
            kind="photo",
        )

    def walk_timeline(self):
        """List the whole Photos backup timeline (light: uid + capture time)."""
        log.info("listing Photos timeline %s", PHOTOS_ROOT)
        photos = []
        for item in self._run_stream(["photo", "timeline", "--json"],
                                     timeout=max(self.timeout, 600)):
            photo = self._photo_item(item)
            if photo:
                photos.append(photo)
        return photos

    def walk_albums(self):
        """List all photos in all albums (light: uid + capture time)."""
        log.info("listing albums %s", ALBUMS_ROOT)
        albums = {}
        for node in self._run_stream(["album", "list", "--json"]):
            uid = node.get("uid")
            if uid:
                albums[uid] = _result_value(node.get("name")) or uid
        photos = []
        for i, (uid, name) in enumerate(sorted(albums.items(), key=lambda kv: kv[1])):
            log.info("listing album %d/%d: %s", i + 1, len(albums), name)
            for item in self._run_stream(
                ["album", "photos", "--json", f"{ALBUMS_ROOT}/{uid}"],
                timeout=max(self.timeout, 300),
            ):
                photo = self._photo_item(item)
                if photo:
                    photos.append(photo)
        return photos

    # --- recursive walk over all configured roots ---------------------------

    def walk(self):
        """List all photos from all configured roots, deduplicated by path."""
        photos = {}
        for root in self.roots:
            if root == PHOTOS_ROOT:
                found = self.walk_timeline()
            elif root == ALBUMS_ROOT:
                found = self.walk_albums()
            else:
                found = self.walk_folder(root)
            for photo in found:
                photos.setdefault(photo.path, photo)
            log.info("root %s: %d photos (%d total unique)", root, len(found), len(photos))
        return list(photos.values())

    # --- per-photo details (lazy, photos-backup items) -----------------------

    def ensure_details(self, photo):
        """Fetch name/media type for a photos-backup item via filesystem info."""
        if photo.kind != "photo" or photo.name:
            return photo
        if photo.path in self._known_bad:
            return photo
        log.info("fetching details for %s", photo.path[:60])
        out = self._run(["filesystem", "info", "--json", photo.path],
                        timeout=max(self.timeout, 60))
        start, end = out.find("{"), out.rfind("}")
        if start == -1 or end == -1:
            raise ProtonError(f"unexpected info output: {out[:200]!r}")
        node = json.loads(out[start:end + 1])
        photo.name = _result_value(node.get("name")) or ""
        photo.media_type = node.get("mediaType") or ""
        revision = node.get("activeRevision") or {}
        photo.size = revision.get("claimedSize") or photo.size
        return photo

    def is_displayable(self, photo):
        """Check (fetching details if needed) that a photo can be shown.

        Filters out videos and excluded names (screenshots, WhatsApp) without
        downloading the file. Remembers confirmed non-displayable paths for
        the lifetime of the process.
        """
        if photo.path in self._known_bad:
            return False
        try:
            self.ensure_details(photo)
        except ProtonAuthError:
            raise  # retrying won't help; let the caller abort with a clear message
        except ProtonError:
            log.exception("could not fetch details for %s", photo.path[:60])
            return False
        if not photo.name:
            return False
        if not _looks_like_image(photo.name, photo.media_type) or _excluded(photo.name):
            log.info("skipping non-displayable: %s (%s)", photo.name, photo.media_type)
            self._known_bad.add(photo.path)
            return False
        return True

    # --- listing cache -----------------------------------------------------

    def _load_cache(self):
        try:
            with open(self.cache_file, encoding="utf-8") as f:
                data = json.load(f)
            if data.get("roots") != self.roots:
                return None
            photos = [ProtonPhoto(**p) for p in data.get("photos", [])]
            return photos, float(data.get("fetched", 0))
        except (OSError, ValueError, TypeError):
            return None

    def _save_cache(self, photos):
        directory = os.path.dirname(self.cache_file)
        if directory:
            os.makedirs(directory, exist_ok=True)
        tmp = self.cache_file + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump({
                "roots": self.roots,
                "fetched": time.time(),
                "photos": [vars(p) for p in photos],
            }, f)
        os.replace(tmp, self.cache_file)

    def get_photos(self):
        """Return the photo list.

        Serves the cached listing when available (even if stale) and refreshes
        in the background once the cache TTL has expired. Blocks only when no
        listing exists yet at all.
        """
        with self._lock:
            if self._photos is None:
                cached = self._load_cache()
                if cached:
                    self._photos, self._fetched_at = cached
            photos = self._photos
            fresh = photos is not None and (time.time() - self._fetched_at) < self.cache_ttl
        if photos is None:
            return self.refresh()
        if not fresh:
            self._refresh_async()
        return photos

    def refresh(self):
        """Blocking refresh from Proton Drive; returns the new list."""
        with self._refresh_lock:
            with self._lock:
                self._refreshing = True
            try:
                log.info("refreshing photo list from Proton Drive (roots %s)", self.roots)
                photos = self.walk()
                # preserve lazily-fetched details (name/media type) across refreshes
                with self._lock:
                    old = {p.path: p for p in (self._photos or [])}
                for p in photos:
                    o = old.get(p.path)
                    if o is not None and o.name:
                        p.name = o.name
                        p.media_type = o.media_type
                        p.size = o.size or p.size
                with self._lock:
                    self._photos = photos
                    self._fetched_at = time.time()
                try:
                    self._save_cache(photos)
                except OSError:
                    log.exception("could not write photo-list cache")
                log.info("photo list refreshed: %d photos", len(photos))
                return photos
            finally:
                with self._lock:
                    self._refreshing = False

    def _refresh_async(self):
        with self._lock:
            if self._refreshing:
                return
            self._refreshing = True

        def run():
            try:
                self.refresh()
            except ProtonAuthError as e:
                log.error("photo-list refresh failed: %s", e)
            except Exception:
                log.exception("background photo-list refresh failed")
            finally:
                with self._lock:
                    self._refreshing = False

        threading.Thread(target=run, daemon=True).start()

    # --- download ------------------------------------------------------------

    def download(self, photo, dest_path):
        """Download a single photo to dest_path; returns dest_path.

        Downloads into a fresh temporary directory first (so the CLI never
        prompts about conflicts) and then moves the file into place.
        """
        dest_dir = os.path.dirname(dest_path)
        if dest_dir:
            os.makedirs(dest_dir, exist_ok=True)
        if photo.kind == "photo":
            args = ["photo", "download", "--json", photo.path, None]
        else:
            args = ["filesystem", "download", "--json", "--preserve=timestamps",
                    photo.path, None]
        with tempfile.TemporaryDirectory(dir=dest_dir or None) as tmp:
            args[-1] = tmp
            self._run(args, timeout=max(self.timeout, 300))
            found = []
            for dirpath, _, filenames in os.walk(tmp):
                for filename in filenames:
                    found.append(os.path.join(dirpath, filename))
            if not found:
                raise ProtonError(f"download of {photo.path} produced no file")
            src = max(found, key=os.path.getsize)
            os.replace(src, dest_path)
        return dest_path


def cache_path_for(photo, cache_dir):
    """Deterministic local cache file name for a remote photo."""
    digest = hashlib.sha1(photo.key.encode("utf-8")).hexdigest()[:10]
    ext = os.path.splitext(photo.name)[1].lower() if photo.name else ".jpg"
    return os.path.join(cache_dir, digest + ext)

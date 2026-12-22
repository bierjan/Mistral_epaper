# Project prompt — Mistral_epaper photo frame

Original request: build a Raspberry Pi Zero W + Pimoroni Inky Impression 4.0"
(640x400, 7-color) e-paper photo frame that shows photos from a cloud backup,
refreshes on a schedule, and reacts to the HAT's 4 buttons.

Upgrade (this branch): move to a **Raspberry Pi Zero 2 W** and stream photos
**directly from Proton Drive** via the official Proton Drive CLI, instead of
syncing a local copy.

## Requirements as built

- Photos sourced from **Proton Drive** via the official `proton-drive` CLI
  (linux-arm64 build — the Zero 2 W is 64-bit, so the CLI runs natively; the
  old Zero W was 32-bit ARMv6, which is why Proton Drive was impossible before)
- Sources (PROTON_PATH, comma-separated): `/photos` (Photos backup timeline),
  `/albums` (all albums, deduped by photo UID), or regular Drive folders
- No local copy of the library: listing (metadata only) cached as JSON on disk
  (TTL 6 h, background refresh, stale-while-revalidate); each displayed photo
  downloaded on demand into a small LRU cache (default 5 files)
- Photos-backup items are listed LIGHT (uid + captureTime); name/media type
  fetched lazily per pick via `filesystem info` so videos and
  screenshots/WhatsApp images are filtered without downloading (rejected picks
  are re-picked, up to MAX_PICK_ATTEMPTS); details persist across refreshes
- Photo dating: captureTime (photos backup) or claimedModificationTime ->
  filename date -> folder year -> server timestamps (regular folders);
  screenshots/WhatsApp images excluded by name
- Recency-weighted random selection, `HALF_LIFE_DAYS = 365`
- Scheduled refresh at 00:00 and 12:00; systemd service, enabled at boot
- Buttons (GPIO 5/6/16/24 on this board): A = new photo, B = previous,
  C = photo older than 2 years, D = older than 4 years (polled via python-gpiod)
- Images center-cropped to fill 640x400 (ImageOps.fit), rotated 180° (ROTATE)
- Inky library "empty palette" workaround: explicit palette quantize
- `PHOTO_SOURCE=local` keeps the original local-folder behavior for testing

## Gotchas encountered

- Pi Zero 2 W needs **64-bit** Raspberry Pi OS (aarch64) for the arm64 CLI
- `proton-drive filesystem list` lists **one folder per invocation** (not
  recursive) -> proton_photos.py walks folder by folder; a full walk of a large
  library is slow, hence the on-disk listing cache
- Photos backup (/photos, /albums) uses different commands (photo timeline,
  album list/photos, photo download) than regular folders; light listings lack
  name/mediaType, so details are fetched lazily via `filesystem info
  /photos/<uid>`; `photo timeline -d` (full details upfront) takes 10+ min for
  ~29k photos — too heavy
- Album names are not unique (73 albums, 53 unique names) -> use UID-based
  album paths `/albums/<uid>`
- Headless sign-in: `proton-drive auth login` prints a URL that can be opened
  on any device; the session goes to a credential store — the default OS
  keyring (`keychain`) needs a keyring daemon a headless systemd service
  lacks, so use `pass` or `unsafe_file` (`PROTON_DRIVE_CREDENTIALS_STORE`)
- EXIF dating is not used for the library (would require downloading every
  photo); `activeRevision.claimedModificationTime` is the best metadata proxy
- Bookworm blocks system pip (PEP 668) -> use a venv
- Enable SPI + I2C, add `dtoverlay=spi0-0cs` to /boot/firmware/config.txt
- systemd units need the real user/home (hardcoded /home/dkernkam)
- gpiozero/lgpio fails under systemd (notify pipe); use python-gpiod v2 API
- gpiod v2: `gpiod.request_lines("/dev/gpiochip0", ...)`, values are `Value` enums
- Display bring-up on current Raspberry Pi OS (trixie, kernel 6.18):
  - HAT EEPROM not detected by `inky.auto()` -> photoframe.py falls back to
    manual `inky_uc8159.Inky(resolution=(640,400))` init (create_display())
  - kernel claims GPIO8 as "spi0 CS0", blocking inky's gpiod claim -> fixed with
    `dtoverlay=spi0-0cs` in config.txt (frees CS pins; spidev keeps working
    with no_cs since inky bit-bangs CS itself)
  - `dtparam=i2c_vc=on` exposes the HAT EEPROM bus (/dev/i2c-0)
  - "Busy Wait: Held high" warnings during refresh are cosmetic
- scp from a Windows checkout copies CRLF files -> broken shebangs; always
  `sed -i 's/\r$//'` after scp, or git clone on the Pi instead

## History (pre-upgrade)

- Originally sourced from Google Photos via Takeout export + rsync/scp, later
  rclone, because Google's 2025 API change blocks third-party library access
  and the Proton Drive CLI had no 32-bit ARM build for the Zero W
- Local photo dir `~/photos` (env `PHOTO_DIR`), EXIF -> filename -> folder-year
  timestamp resolution, screenshots/WhatsApp images excluded by filename
- scp without -p loses mtimes -> use `rsync -a` / `scp -p`

# photoframe

Raspberry Pi **Zero 2 W** + Pimoroni Inky Impression 4.0" e-paper display
(640x400, 7-color ACeP) showing photos **streamed directly from Proton Drive**.
No local copy of the photo library is kept on the Pi: the photo *listing*
(metadata only) is cached, and each displayed photo is downloaded on demand,
shown, and kept only in a small LRU cache of the last few displayed files.

Photos are picked with an exponential-decay weight so recent photos are shown
more often. The display refreshes at 00:00 and 12:00, and the HAT's four
buttons let you browse.

The Zero 2 W is 64-bit (arm64), so the **official Proton Drive CLI**
(`proton-drive`, linux-arm64 build) runs natively — this is what the old
32-bit Pi Zero W could not do.

## Photo sources

`PROTON_PATH` (in `photoframe.service`) takes a comma-separated list of sources:

| Source | What it is | CLI commands used |
|---|---|---|
| `/photos` | Your **Proton Photos backup timeline** (mobile auto-upload) | `photo timeline`, `photo download` |
| `/albums` | **All your albums** (deduplicated by photo UID) | `album list`, `album photos`, `photo download` |
| `/my-files/...` | A regular Drive folder, walked recursively | `filesystem list`, `filesystem download` |

Example: `Environment=PROTON_PATH=/photos,/albums`

## How it works

- `proton_photos.py` wraps the `proton-drive` CLI and caches the resulting
  listing (metadata only) as JSON on disk (default TTL 6 h, refreshed in the
  background while stale results keep being served).
- Photos-backup sources (`/photos`, `/albums`) are listed **light**: just the
  photo UID + capture time. Name and media type are fetched lazily per photo
  (`filesystem info`) when it is picked, so videos and screenshots/WhatsApp
  images are filtered out **without downloading anything** (a rejected pick
  costs one extra CLI call and the frame simply picks again).
- Regular folders are walked recursively — `filesystem list` handles one
  folder per invocation, so large folder trees are slow to list (another
  reason the listing is cached).
- When a photo is picked, `photoframe.py` downloads just that one file into
  `~/.cache/photoframe/downloads`, displays it, and evicts the oldest cached
  file once more than `PHOTO_CACHE_FILES` (default 5) are present. Button B
  (previous) usually hits this small cache.
- Photo dates: capture time from the listing (photos backup), or for regular
  folders the file's original mtime as preserved on upload
  (`claimedModificationTime`), then filename date, folder year, and server
  timestamps as fallbacks. EXIF is not read for the whole library (that would
  mean downloading everything).

## Requirements

- Pi Zero 2 W with **64-bit Raspberry Pi OS** (aarch64) — check with `uname -m`
- SPI + I2C enabled, plus these `config.txt` entries (all verified needed on
  current Raspberry Pi OS):
  ```
  dtparam=spi=on
  dtparam=i2c_arm=on
  dtparam=i2c_vc=on        # HAT EEPROM bus (pins 27/28)
  dtoverlay=spi0-0cs       # frees the CS GPIOs so inky can bit-bang chip select
  ```
  Without `spi0-0cs` the kernel claims GPIO8 as "spi0 CS0" and the inky driver
  exits with "Woah there, some pins we need are in use!". Reboot after editing.
- Photos in Proton Drive — either the Photos backup (mobile app) or a regular
  folder

## Setup on the Pi

```bash
sudo apt update
sudo apt install -y python3-pip python3-venv python3-full git curl python3-dev libgpiod-dev
cd ~
git clone https://github.com/bierjan/Mistral_epaper.git
cd Mistral_epaper
python3 -m venv venv
./venv/bin/pip install -r requirements.txt   # Pillow + inky + gpiod

# Install the official Proton Drive CLI (linux-arm64, checksum-verified):
chmod +x install-proton-cli.sh
sudo INSTALL_DIR=/usr/local/bin ./install-proton-cli.sh
```

(Installing to `/usr/local/bin` lets the systemd service find the CLI; the
default `~/.local/bin` is not on the service's PATH. If you copy files with
`scp` from a Windows checkout instead of cloning, convert line endings first:
`sed -i 's/\r$//' *.py *.sh *.service`.)

## Sign in to Proton Drive (once, headless-friendly)

```bash
proton-drive auth login
```

The CLI prints a sign-in URL — open it **on any device** (phone or laptop),
sign in, and keep the terminal open until it reports success. The session is
then stored in a credential store:

| Store | Value of `PROTON_DRIVE_CREDENTIALS_STORE` | Notes |
|---|---|---|
| `pass` | `pass` | Recommended. Needs [password-store](https://www.passwordstore.org/) + gpg set up for the Pi user. |
| `unsafe_file` | `unsafe_file` | Plaintext session token under `~/.local/share/proton-drive-cli`. Pragmatic for an appliance; protect the Pi (SSH keys, updates). |
| OS keyring | `keychain` (default) | Needs a running keyring daemon (GNOME Keyring etc.), which a headless systemd service does not have — usually fails on a headless Pi. |

Set the variable **before** logging in (e.g. `export PROTON_DRIVE_CREDENTIALS_STORE=unsafe_file`
and add it to `~/.bashrc` for interactive use). The systemd unit shipped here
sets `unsafe_file` — switch it to `pass` in `photoframe.service` if you set
that up, and keep the two in sync.

Verify: `proton-drive filesystem list /my-files` or `proton-drive photo timeline | head`

## Configure and run

Edit `photoframe.service`: set `PROTON_PATH` to your sources (see above) and
check the credentials-store line matches how you signed in, then:

```bash
cd ~/Mistral_epaper
sudo cp photoframe.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now photoframe
journalctl -u photoframe -f
```

The first photo listing can take several minutes for a large library (the
Photos timeline is one command, but 70+ albums means 70+ CLI invocations); it
runs in the background at startup and is cached, so button presses are instant
afterwards. Tip: pre-build the cache before starting the service:

```bash
PROTON_DRIVE_CREDENTIALS_STORE=unsafe_file PROTON_PATH=/photos,/albums \
  ./venv/bin/python -c "import proton_photos; proton_photos.ProtonDrive().refresh()"
```

## Configuration

Environment variables (set in `photoframe.service`):

| Variable | Default | Meaning |
|---|---|---|
| `PHOTO_SOURCE` | `local` in code, `proton` in the unit | `proton` = stream from Proton Drive, `local` = read from `PHOTO_DIR` (original behavior, handy for testing) |
| `PROTON_PATH` | `/my-files` | Comma-separated sources: `/photos`, `/albums`, and/or regular folders |
| `PROTON_CLI` | `proton-drive` | CLI invocation (full path if not on PATH) |
| `PROTON_CACHE` | `~/.cache/photoframe/proton-photos.json` | Listing cache file (metadata only) |
| `PROTON_CACHE_TTL_HOURS` | `6` | How long the listing cache is fresh |
| `PROTON_TIMEOUT` | `120` | Per-CLI-invocation timeout (s) |
| `PHOTO_CACHE_DIR` | `~/.cache/photoframe/downloads` | Downloaded-photo LRU cache dir |
| `PHOTO_CACHE_FILES` | `5` | How many downloaded photos to keep |
| `PHOTO_DIR` | `~/photos` | Local photo folder (only for `PHOTO_SOURCE=local`) |

Constants at the top of `photoframe.py`: `HALF_LIFE_DAYS` (recency weighting),
`SCHEDULE_HOURS`, `ROTATE`, `RECENT_MEMORY`, `OLDER_THAN`, `MAX_PICK_ATTEMPTS`.

## Buttons (Inky Impression 4.0: A=GPIO5, B=GPIO6, C=GPIO16, D=GPIO24)

- **A** — show a new photo (same recency-weighted random pick as the schedule)
- **B** — go back to the previous photo
- **C** — show a new photo older than 2 years (falls back to any photo)
- **D** — show a new photo older than 4 years (falls back to any photo)

The scheduled refresh (00:00 and 12:00) behaves like button A.

## Notes

- The 4.0" Inky Impression panel has no partial refresh and a full refresh
  takes ~15-30 s; keep refreshes minutes apart, not seconds.
- The image persists with zero display power between refreshes, so the
  service can safely sleep between scheduled updates.
- A photo download over Wi-Fi takes a few seconds on the Zero 2 W — well
  within the panel's refresh time. First display of a photos-backup photo
  adds one `filesystem info` call (~1-2 s) to fetch its name/media type.
- Detailed up-front listing of a large Photos timeline (`photo timeline -d`)
  takes 10+ minutes — that is why the frame lists light and fetches details
  lazily instead.
- If the HAT EEPROM cannot be read, `inky.auto()` raises "No EEPROM detected";
  `photoframe.py` then falls back to manual UC8159 init (Impression 4.0",
  640x400) automatically — no configuration needed.
- The 7-color ACeP panel's colors are inherently muted (dusty red/green/blue,
  not vivid screen colors). To verify color output, display a test pattern of
  the seven palette colors rather than judging by a photo.
- "Busy Wait: Held high" warnings during refresh are cosmetic on this setup;
  the panel still updates correctly.

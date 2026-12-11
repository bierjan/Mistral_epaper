# photoframe

Raspberry Pi Zero W + Pimoroni Inky Impression 4.0" e-paper display
(640x400, 7-color ACeP) showing photos from Google Photos. Photos are synced
to the Pi with rclone (Google Photos backend) and picked with an
exponential-decay weight so recent photos are shown more often. The display
refreshes at 00:00 and 12:00.

Note: the official Proton Drive CLI only ships x64/arm64 binaries, so it
cannot run on the 32-bit Pi Zero W — that's why Google Photos + rclone is used.

## Setup on the Pi

```bash
sudo apt update
sudo apt install -y python3-pip python3-venv python3-full fuse3 git rclone
cd ~
git clone https://github.com/bierjan/Mistral_epaper.git
cd Mistral_epaper
python3 -m venv venv
./venv/bin/pip install -r requirements.txt   # Pillow + inky
sudo raspi-config nonint do_spi 0   # enable SPI, then reboot
```

## Authorize Google Photos (once, headless-friendly)

On your **laptop** (needs a browser once):

```bash
rclone config            # or: rclone authorize "googlephotos"
```

Create a remote named `gphotos` of type `google photos`, complete the OAuth
in the browser, then copy the config to the Pi:

```bash
scp ~/.config/rclone/rclone.conf pi@<ip>:/home/pi/.config/rclone/rclone.conf
```

Verify on the Pi: `rclone lsd gphotos:` (or `rclone lsd gphotos:album`).

## Run

```bash
cd ~/Mistral_epaper
chmod +x sync-photos.sh
./sync-photos.sh                 # first sync (or sync an album: edit the script)

sudo cp photoframe.service sync-photos.service sync-photos.timer /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now photoframe
sudo systemctl enable --now sync-photos.timer
systemctl status photoframe
journalctl -u photoframe -f
```

## Configuration

All settings are constants at the top of `photoframe.py`:

- `PHOTO_DIR` — local folder with photos (default `/home/pi/photos`,
  overridable via the `PHOTO_DIR` env var)
- `HALF_LIFE_DAYS` — recency weighting; a photo this many days old has half
  the selection probability of a new one (smaller = stronger bias to recent)
- `SCHEDULE_HOURS` — hours of day (24 h clock) at which the display refreshes
- `RECENT_MEMORY` — how many previously shown photos are excluded from the
  next pick

## Buttons (Inky Impression 4.0: A=GPIO5, B=GPIO6, C=GPIO13, D=GPIO19)

- **A** — show a new photo (same recency-weighted random pick as the schedule)
- **B** — go back to the previous photo
- **C** — show a new photo older than 2 years (falls back to any photo)
- **D** — show a new photo older than 4 years (falls back to any photo)

The scheduled refresh (00:00 and 12:00) behaves like button A.

Photo age uses the EXIF `DateTimeOriginal` when available, falling back to
file mtime. `sync-photos.sh` can be pointed at a single album with
`gphotos:album/<album-id>`.

## Notes

- The 4.0" Inky Impression panel has no partial refresh and a full refresh
  takes ~15-30 s; keep refreshes minutes apart, not seconds.
- The image persists with zero display power between refreshes, so the
  service can safely sleep between scheduled updates.

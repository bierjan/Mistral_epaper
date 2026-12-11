# photoframe

Raspberry Pi Zero W + Waveshare 4.01inch e-Paper HAT (F) (640x400, ACeP
7-color) showing photos from a Proton Drive backup. Photos are picked with an
exponential-decay weight so recent photos are shown more often, and the
display refreshes at 00:00 and 12:00.

## Setup on the Pi

```bash
sudo apt update
sudo apt install -y python3-pip python3-venv fuse git
pip3 install -r requirements.txt
sudo raspi-config   # Interface Options -> SPI -> Enable, then reboot
```

Mount Proton Drive (official CLI):

```bash
proton-drive-cli login
proton-drive-cli mount /mnt/protondrive
```

Install and start the service:

```bash
sudo cp photoframe.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now photoframe
```

## Configuration

All settings are constants at the top of `photoframe.py`:

- `PHOTO_DIR` — folder with photos inside the Proton Drive mount
- `HALF_LIFE_DAYS` — recency weighting; a photo this many days old has half
  the selection probability of a new one (smaller = stronger bias to recent)
- `SCHEDULE_HOURS` — hours of day (24 h clock) at which the display refreshes
- `RECENT_MEMORY` — how many previously shown photos are excluded from the
  next pick

Photo age uses the EXIF `DateTimeOriginal` when available, falling back to
file mtime.

## Notes

- The 4.01inch panel has no partial refresh and a full refresh takes ~15-30 s;
  keep refreshes minutes apart, not seconds.
- The image persists with zero display power between refreshes; `epd.sleep()`
  puts the panel in deep sleep when the service stops.

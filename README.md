# photoframe

Raspberry Pi Zero W + Pimoroni Inky Impression 4.0" e-paper display
(640x400, 7-color ACeP) showing photos from a Proton Drive backup. Photos
are picked with an exponential-decay weight so recent photos are shown more
often, and the display refreshes at 00:00 and 12:00.

## Setup on the Pi

```bash
sudo apt update
sudo apt install -y python3-pip python3-venv python3-full fuse3 git
cd ~
git clone https://github.com/bierjan/Mistral_epaper.git
cd Mistral_epaper
python3 -m venv venv
./venv/bin/pip install -r requirements.txt   # Pillow, inky
./venv/bin/pip install proton-drive-cli
sudo raspi-config nonint do_spi 0   # enable SPI, then reboot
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

- The 4.0" Inky Impression panel has no partial refresh and a full refresh
  takes ~15-30 s; keep refreshes minutes apart, not seconds.
- The image persists with zero display power between refreshes, so the
  service can safely sleep between scheduled updates.

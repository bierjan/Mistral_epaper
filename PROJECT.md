# Project prompt — Mistral_epaper photo frame

Original request: build a Raspberry Pi Zero W + Pimoroni Inky Impression 4.0"
(640x400, 7-color) e-paper photo frame that shows photos from a cloud backup,
refreshes on a schedule, and reacts to the HAT's 4 buttons.

## Requirements as built

- Photos sourced from Google Photos (via Google Takeout export + rsync/scp to the
  Pi, because Google's 2025 API change blocks third-party library access and the
  official Proton Drive CLI has no 32-bit ARM build for the Zero W)
- Local photo dir `~/photos` (env `PHOTO_DIR`), EXIF -> filename -> folder-year
  timestamp resolution, screenshots/WhatsApp images excluded by filename
- Recency-weighted random selection, `HALF_LIFE_DAYS = 365`
- Scheduled refresh at 00:00 and 12:00; systemd service, enabled at boot
- Buttons (GPIO 5/6/16/24 on this board): A = new photo, B = previous,
  C = photo older than 2 years, D = older than 4 years (polled via python-gpiod)
- Images center-cropped to fill 640x400 (ImageOps.fit), rotated 180° (ROTATE)
- Inky library "empty palette" workaround: explicit palette quantize

## Gotchas encountered

- Pi Zero W is 32-bit (ARMv6): no arm64 binaries (Proton Drive CLI won't run)
- Bookworm blocks system pip (PEP 668) -> use a venv
- Enable SPI + I2C, add `dtoverlay=spi0-0cs` to /boot/firmware/config.txt
- systemd units need the real user/home (hardcoded /home/dkernkam)
- gpiozero/lgpio fails under systemd (notify pipe); use python-gpiod v2 API
- gpiod v2: `gpiod.request_lines("/dev/gpiochip0", ...)`, values are `Value` enums
- scp without -p loses mtimes -> use `rsync -a` / `scp -p`

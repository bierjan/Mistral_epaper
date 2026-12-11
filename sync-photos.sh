#!/bin/bash
# Sync Google Photos (via rclone "gphotos" remote) to the local photo folder.
# Run hourly via sync-photos.timer, or manually: ./sync-photos.sh
set -euo pipefail

DEST="${PHOTO_DIR:-/home/pi/photos}"
mkdir -p "$DEST"

# media/by-month keeps the original year/month folder structure.
# Use "gphotos:album/<album-id>" to sync a single album instead.
rclone sync "gphotos:media/by-month" "$DEST" \
    --include "*.{jpg,jpeg,png}" \
    --transfers 4 --checkers 8 \
    --log-level INFO --log-file /var/log/sync-photos.log

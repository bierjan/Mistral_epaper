#!/bin/bash
# Install the official Proton Drive CLI (linux-arm64 build) on the Pi.
# The Pi Zero 2 W is 64-bit, so the arm64 build runs natively — unlike the
# old Pi Zero W (32-bit ARMv6), which is why this project previously could
# not use Proton Drive directly.
#
# Usage: ./install-proton-cli.sh
# Env:   PROTON_CLI_VERSION  pin a version (default: latest from the download page)
#        INSTALL_DIR         where to put the binary (default: ~/.local/bin)
set -euo pipefail

INSTALL_DIR="${INSTALL_DIR:-$HOME/.local/bin}"
INDEX_URL="https://proton.me/download/drive/cli/index.html"

if [ "$(uname -m)" != "aarch64" ]; then
    echo "error: this installs the linux-arm64 build, but uname -m reports '$(uname -m)'." >&2
    echo "The Pi Zero 2 W requires 64-bit Raspberry Pi OS (aarch64)." >&2
    exit 1
fi

echo "Fetching $INDEX_URL ..."
index=$(curl -fsSL "$INDEX_URL")

VERSION="${PROTON_CLI_VERSION:-}"
if [ -z "$VERSION" ]; then
    VERSION=$(grep -oP 'Proton Drive CLI \K[0-9]+\.[0-9]+\.[0-9]+' <<<"$index" | head -1 || true)
fi
if [ -z "$VERSION" ]; then
    echo "error: could not determine the latest CLI version from the download page." >&2
    echo "Set PROTON_CLI_VERSION explicitly, e.g. PROTON_CLI_VERSION=0.9.0 $0" >&2
    exit 1
fi

URL="https://proton.me/download/drive/cli/$VERSION/linux-arm64/proton-drive"
# The download page is an HTML table; the checksum sits a couple of lines
# below the platform cell, so grab the lines following the exact arm64 cell
# (the closing </td> keeps this from matching the linux/arm64-musl row).
CHECKSUM=$(grep -A2 '<td>linux/arm64</td>' <<<"$index" | grep -oP '[0-9a-f]{128}' | head -1 || true)

mkdir -p "$INSTALL_DIR"
tmp=$(mktemp)
trap 'rm -f "$tmp"' EXIT

echo "Downloading proton-drive $VERSION (linux-arm64) ..."
curl -fsSL "$URL" -o "$tmp"

if [ -n "$CHECKSUM" ]; then
    echo "$CHECKSUM  $tmp" | sha512sum -c - >/dev/null \
        && echo "SHA-512 checksum OK" \
        || { echo "error: checksum mismatch!" >&2; exit 1; }
else
    echo "warning: could not find the SHA-512 checksum on the download page; skipping verification." >&2
fi

install -m 0755 "$tmp" "$INSTALL_DIR/proton-drive"
echo "Installed to $INSTALL_DIR/proton-drive"
"$INSTALL_DIR/proton-drive" version || true
echo
echo "Next: run '$INSTALL_DIR/proton-drive auth login' and open the printed"
echo "URL on any device (phone/laptop) to sign in."

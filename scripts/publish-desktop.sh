#!/bin/bash
# Build Kestrel Desktop and publish it at https://<your server>/download (signed-in people only).
# Keeps the three newest builds. Run on the Mac that serves Kestrel, from the repo.
set -euo pipefail
cd "$(dirname "$0")/.."
ROOT="$(pwd)"
VER="$(cat VERSION)"
cd desktop
npm install --no-audit --no-fund
rm -rf dist
npm run dist
DMG="$(ls dist/*.dmg | head -1)"
mkdir -p "$ROOT/data/downloads"
OUT="$ROOT/data/downloads/Kestrel-$VER-arm64.dmg"
cp "$DMG" "$OUT"
shasum -a 256 "$OUT" | awk '{print $1}' > "$OUT.sha256"
ls -t "$ROOT"/data/downloads/Kestrel-*.dmg | tail -n +4 | while read -r old; do rm -f "$old" "$old.sha256"; done
echo "Published $(basename "$OUT") ($(du -h "$OUT" | cut -f1)), SHA-256 $(cat "$OUT.sha256")"
echo "Download page: /download"

#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT_DIR"

echo "==> Running Family Schedule test gate..."
python3 -m unittest discover -s tests -v

echo "==> Checking fnOS package files..."
for f in manifest ICON.PNG ICON_256.PNG config/privilege config/resource app/ui/config cmd/main; do
    if [ ! -f "$f" ]; then
        echo "::error::Missing required fnOS file: $f"
        exit 1
    fi
done

echo "==> Checking LF line endings in cmd/*..."
for f in cmd/*; do
    if grep -q $'\r' "$f"; then
        echo "::error::CRLF detected in $f (must be LF)"
        exit 1
    fi
done

echo "门禁通过"

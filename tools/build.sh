#!/usr/bin/env bash
# Builds dist/ColorSpeck-Setup.exe (Windows, amd64) from manager/ + resolve/.
# Needs Go 1.24+ and rsrc (go install github.com/akavel/rsrc@latest).
set -euo pipefail
cd "$(dirname "$0")/.."
VER="$(tr -d ' \r\n' < VERSION)"
M=manager
rm -rf "$M/payload" && mkdir -p "$M/payload"
cp -r resolve/Scripts resolve/LUT "$M/payload/"
find "$M/payload" -name '__pycache__' -prune -exec rm -rf {} +
RSRC="$(command -v rsrc || echo "$(go env GOPATH)/bin/rsrc")"
"$RSRC" -arch amd64 -manifest "$M/app.manifest" -ico "$M/colorspeck.ico" -o "$M/rsrc_windows_amd64.syso"
mkdir -p dist
( cd "$M" && GOOS=windows GOARCH=amd64 CGO_ENABLED=0 \
    go build -trimpath -ldflags "-H windowsgui -s -w -X main.Version=$VER" -o ../dist/ColorSpeck-Setup.exe . )
ls -la dist/ColorSpeck-Setup.exe
echo "built ColorSpeck $VER"

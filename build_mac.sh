#!/bin/bash
# Builds dist/FileShelf.app and a zip of it, for the kind of Mac it runs on (Intel or Apple silicon).
set -euo pipefail
cd "$(dirname "$0")"
py=.venv/bin/python
[ -x "$py" ] || python3 -m venv .venv
"$py" -m pip install -q --disable-pip-version-check -r requirements.txt pyinstaller pillow
mkdir -p build
"$py" make_icon.py build/icon.png
"$py" -m PyInstaller --noconfirm --clean --log-level ERROR --onedir --windowed \
    --name FileShelf --icon "$PWD/build/icon.png" --osx-bundle-identifier io.github.eshelwise.fileshelf \
    --specpath build fileshelf.pyw
app=dist/FileShelf.app
plutil -replace LSUIElement -bool YES "$app/Contents/Info.plist"  # menu bar only, no Dock icon
codesign --force --deep --sign - "$app"  # editing the plist broke the seal
codesign --verify --deep --strict "$app"
case "$(uname -m)" in arm64) kind=Apple-silicon ;; *) kind=Intel ;; esac
ditto -c -k --keepParent "$app" "dist/FileShelf-Mac-$kind.zip"
echo "Built dist/FileShelf-Mac-$kind.zip"

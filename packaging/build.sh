#!/usr/bin/env bash
# One-folder desktop build with PyInstaller (run on the OS you are building for; it does not cross-compile).
# Output: dist/EMGine/ - zip that folder and hand it out. UNTESTED: see packaging/README note in the main README.
set -euo pipefail
cd "$(dirname "$0")/.."
python -m pip install pyinstaller
# --add-data uses ':' on macOS/Linux and ';' on Windows
sep=":"; case "$(uname -s)" in MINGW*|MSYS*|CYGWIN*) sep=";";; esac
python -m PyInstaller --noconfirm --windowed --name EMGine \
  --add-data "configs${sep}configs" \
  --collect-submodules bleak \
  packaging/entry.py
echo "built dist/EMGine"

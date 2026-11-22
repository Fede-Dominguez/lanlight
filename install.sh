#!/usr/bin/env bash
# Installer for LAN Light.
#
# Installs three launchers into ~/.local/bin (lanlight, lanlight-sync,
# lanlight-gui) that run this repo in place — no pip needed, which keeps it
# working on distros with an externally-managed Python (Arch, Debian 12+, etc.).
set -euo pipefail

REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
BIN="${HOME}/.local/bin"
APPS="${HOME}/.local/share/applications"
mkdir -p "$BIN" "$APPS"

make_launcher() {
    local name="$1" entry="$2" dest="${BIN}/$1"
    if [[ -e "$dest" && ! -L "$dest" ]] && ! grep -q "lanlight" "$dest" 2>/dev/null; then
        echo "  backing up existing $name -> ${name}.bak"
        mv "$dest" "${dest}.bak"
    fi
    cat > "$dest" <<EOF
#!/usr/bin/env python3
import sys
sys.path.insert(0, $(python3 -c "import json,sys; print(json.dumps(sys.argv[1]))" "$REPO"))
from ${entry%:*} import ${entry#*:} as _main
sys.exit(_main())
EOF
    chmod +x "$dest"
    echo "  installed $name"
}

echo "Installing launchers into $BIN ..."
make_launcher lanlight      "lanlight.cli:main"
make_launcher lanlight-sync "lanlight.ambilight:main"
make_launcher lanlight-gui  "lanlight.gui:main"

echo "Building the capture helper ..."
if "${REPO}/capture/build.sh" "$BIN" >/dev/null 2>&1; then
    echo "  installed lanlight-capture"
else
    echo "  skipped: could not build lanlight-capture (needs gcc, pkg-config,"
    echo "  wayland-scanner and wayland-protocols >= 1.34)."
    echo "  The ambilight still works, falling back to grim — at a much higher"
    echo "  CPU cost. Run capture/build.sh by hand to see the error."
fi

echo "Installing desktop entry ..."
sed "s|@EXEC@|${BIN}/lanlight-gui|" "${REPO}/data/lanlight.desktop" \
    > "${APPS}/lanlight.desktop"

echo
echo "Done. Make sure $BIN is on your PATH."
echo "First run:  lanlight scan   (discovers and caches your device IP)"
echo "Then:       lanlight-gui"

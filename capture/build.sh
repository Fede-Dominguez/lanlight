#!/usr/bin/env bash
# Builds lanlight-capture. Optional: without it the ambilight falls back to
# the (slower) grim backend.
#
#   ./build.sh [OUTDIR]     default OUTDIR: this directory
set -euo pipefail

cd "$(dirname "$0")"
OUT="${1:-$PWD}"

for tool in wayland-scanner pkg-config cc; do
	command -v "$tool" >/dev/null || { echo "missing: $tool"; exit 1; }
done

PROTO="$(pkg-config --variable=pkgdatadir wayland-protocols)"
SRC="$PROTO/staging/ext-image-copy-capture/ext-image-copy-capture-v1.xml"
SRC2="$PROTO/staging/ext-image-capture-source/ext-image-capture-source-v1.xml"
# ext-image-capture-source declares a toplevel source too, so it needs the
# foreign-toplevel interfaces at link time even though we only use outputs
SRC3="$PROTO/staging/ext-foreign-toplevel-list/ext-foreign-toplevel-list-v1.xml"
for f in "$SRC" "$SRC2" "$SRC3"; do
	[ -f "$f" ] || { echo "missing protocol: $f (need wayland-protocols >= 1.34)"; exit 1; }
done

TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT

wayland-scanner client-header "$SRC"  "$TMP/ext-image-copy-capture-v1-client-protocol.h"
wayland-scanner private-code  "$SRC"  "$TMP/ext-image-copy-capture-v1.c"
wayland-scanner client-header "$SRC2" "$TMP/ext-image-capture-source-v1-client-protocol.h"
wayland-scanner private-code  "$SRC2" "$TMP/ext-image-capture-source-v1.c"
wayland-scanner client-header "$SRC3" "$TMP/ext-foreign-toplevel-list-v1-client-protocol.h"
wayland-scanner private-code  "$SRC3" "$TMP/ext-foreign-toplevel-list-v1.c"

cc -O2 -Wall -Wextra -o "$OUT/lanlight-capture" \
	lanlight-capture.c "$TMP"/*.c -I"$TMP" \
	$(pkg-config --cflags --libs wayland-client)

echo "built: $OUT/lanlight-capture"

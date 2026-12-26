#!/usr/bin/env bash
# Build the complete XPF panel source bundle. The matching XuiFactor engine is
# published separately and downloaded by install.sh with its SHA-256 sidecar.
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
OUT="${1:-$ROOT/dist/xpf-v1.6.2-full-source.zip}"
command -v sha256sum >/dev/null 2>&1 || { echo "sha256sum is required" >&2; exit 1; }
command -v zip >/dev/null 2>&1 || { echo "zip is required" >&2; exit 1; }
mkdir -p "$(dirname "$OUT")"
rm -f "$OUT" "$OUT.sha256"
PARENT="$(dirname "$ROOT")"; NAME="$(basename "$ROOT")"
(
  cd "$PARENT"
  zip -qr9 "$OUT" "$NAME" \
    -x "$NAME/.git/*" "$NAME/**/__pycache__/*" "$NAME/**/*.pyc" "$NAME/dist/*"
)
sha256sum "$OUT" | tee "$OUT.sha256"
echo "XPF v1.6.2 full source created: $OUT"
echo "The installer will fetch XuiFactor v0.8.0 and verify its published SHA-256 asset."

#!/usr/bin/env bash
# Build the complete XPF source bundle with the verified AMD64 engine included.
# If an ARM64 asset exists in vendor/, it is verified and included too.
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
OUT="${1:-$ROOT/dist/xpf-v1.5.3-full-source.zip}"
command -v sha256sum >/dev/null 2>&1 || { echo "sha256sum is required" >&2; exit 1; }
command -v tar >/dev/null 2>&1 || { echo "tar is required" >&2; exit 1; }
command -v zip >/dev/null 2>&1 || { echo "zip is required" >&2; exit 1; }
verify_asset() {
  local arch="$1" expected="$2" name file
  name="xui-factor_v0.7.0_linux_${arch}.tar.gz"
  file="$ROOT/vendor/$name"
  local entries
  [ -s "$file" ] || return 1
  echo "$expected  $file" | sha256sum -c -
  entries="$(tar -tzf "$file")" || return 1
  grep -Fqx "xui-factor_v0.7.0_linux_${arch}/xui-factor" <<< "$entries" || return 1
  grep -Fqx "xui-factor_v0.7.0_linux_${arch}/VERSION" <<< "$entries" || return 1
}
verify_asset amd64 c1b4a79e79790e475bffac9c289f596ac45620d3d1578b115a104561a2b0eab3 || {
  echo "The official AMD64 XuiFactor 0.7.0 asset is missing or invalid." >&2; exit 1;
}
if [ -f "$ROOT/vendor/xui-factor_v0.7.0_linux_arm64.tar.gz" ]; then
  verify_asset arm64 482e548665671a20c9dd8aeb812fdec451c17d2c69f266ffb10d766288491fc6 || {
    echo "The optional ARM64 engine archive is invalid." >&2; exit 1;
  }
fi
mkdir -p "$(dirname "$OUT")"
rm -f "$OUT" "$OUT.sha256"
PARENT="$(dirname "$ROOT")"; NAME="$(basename "$ROOT")"
(
  cd "$PARENT"
  zip -qr9 "$OUT" "$NAME" \
    -x "$NAME/.git/*" "$NAME/**/__pycache__/*" "$NAME/**/*.pyc" "$NAME/dist/*"
)
sha256sum "$OUT" | tee "$OUT.sha256"
echo "Full XPF bundle created: $OUT"

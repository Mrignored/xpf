#!/usr/bin/env bash
# XuiFactor + web panel installer / updater.
#
#   One line from GitHub (after you publish the repo, see README):
#     bash <(curl -Ls https://raw.githubusercontent.com/OWNER/REPO/main/install.sh)
#
#   From an unpacked copy:
#     sudo ./install.sh                  interactive
#     sudo ./install.sh --yes --no-web   unattended, factor service only
#     sudo ./install.sh --yes --port 909 --username admin --password 'S3cret!pass' --domain panel.example.com
#   Options: --version vX.Y.Z (pick a release)  --repo owner/name  --update (used by `xfp update`)
set -euo pipefail

# >>> Your GitHub repository as owner/name. `tools/set-repo.sh owner/name` edits this line for you.
XFP_REPO="${XFP_REPO:-Mrignored/xpf}"
# <<<

ORIG_ARGS=("$@")
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" 2>/dev/null && pwd || echo /nonexistent)"
ROOT="${DESTDIR:-}"
FACTOR_CONFIG="$ROOT/etc/xui-factor/config.json"
APP_DIR="$ROOT/opt/xui-factor-panel"
BIN_DIR="$ROOT/usr/local/bin"
SRC_STASH="$ROOT/opt/xui-factor-panel-src"
SYSTEMD_DIR="$ROOT/etc/systemd/system"

WEB=ask; YES=0; UPDATE=0; VERSION_TAG=""; WEB_ARGS=()
while [ $# -gt 0 ]; do
  case "$1" in
    --no-web) WEB=no ;;
    --web) WEB=yes ;;
    --yes|-y) YES=1; WEB_ARGS+=(--yes) ;;
    --update) UPDATE=1; YES=1; WEB=no ;;
    --version) VERSION_TAG="${2:?missing value for --version}"; shift ;;
    --repo) XFP_REPO="${2:?missing value for --repo}"; shift ;;
    --port|--username|--password|--domain|--acme-port) WEB=yes; WEB_ARGS+=("$1" "${2:?missing value for $1}"); shift ;;
    --ip-cert|--no-ssl) WEB=yes; WEB_ARGS+=("$1") ;;
    -h|--help) sed -n '2,13p' "${BASH_SOURCE[0]}" 2>/dev/null || true; exit 0 ;;
    *) echo "unknown option: $1" >&2; exit 1 ;;
  esac
  shift
done

die()  { echo "error: $*" >&2; exit 1; }
info() { echo "==> $*"; }
SLUG_RE='^[A-Za-z0-9][A-Za-z0-9_.-]*/[A-Za-z0-9][A-Za-z0-9_.-]*$'

[ "$(uname -s)" = Linux ] || die "Linux only"
[ -n "$ROOT" ] || [ "$(id -u)" -eq 0 ] || die "run as root (sudo ...)"

install_deps() {
  [ -z "$ROOT" ] || return 0
  local need=() c
  for c in python3 curl tar openssl socat; do command -v "$c" >/dev/null 2>&1 || need+=("$c"); done
  command -v crontab >/dev/null 2>&1 || need+=(cron)
  [ ${#need[@]} -gt 0 ] || return 0
  info "Installing missing packages: ${need[*]}"
  if command -v apt-get >/dev/null 2>&1; then apt-get update -qq && DEBIAN_FRONTEND=noninteractive apt-get install -y -qq "${need[@]}"
  elif command -v dnf >/dev/null 2>&1; then dnf install -y -q "${need[@]//cron/cronie}"
  elif command -v yum >/dev/null 2>&1; then yum install -y -q "${need[@]//cron/cronie}"
  elif command -v pacman >/dev/null 2>&1; then pacman -Sy --noconfirm --needed "${need[@]//cron/cronie}"
  elif command -v apk >/dev/null 2>&1; then apk add --no-cache "${need[@]//cron/dcron}"
  else die "unsupported package manager; install manually: ${need[*]}"; fi
}

check_python() {
  command -v python3 >/dev/null 2>&1 || die "python3 is required"
  python3 -c 'import sys; sys.exit(0 if sys.version_info >= (3, 8) else 1)' || die "Python 3.8 or newer is required"
}

# ------------------------------------------------------------ online (one-line) mode
latest_tag() {   # latest_tag owner/repo -> newest release tag, else highest version tag, else empty
  local slug="$1" tag
  tag="$(curl -fsSL -H 'Accept: application/vnd.github+json' "https://api.github.com/repos/$slug/releases/latest" 2>/dev/null \
        | python3 -c 'import json,sys; print(json.load(sys.stdin).get("tag_name",""))' 2>/dev/null || true)"
  if [ -z "$tag" ]; then
    tag="$(curl -fsSL "https://api.github.com/repos/$slug/tags?per_page=50" 2>/dev/null | python3 -c '
import json, re, sys
best = None
for t in json.load(sys.stdin):
    m = re.match(r"^v?(\d+)\.(\d+)\.(\d+)(?:-(.+))?$", t.get("name", ""))
    if m:
        key = (int(m[1]), int(m[2]), int(m[3]), 0 if m[4] else 1)
        if best is None or key > best[0]:
            best = (key, t["name"])
print(best[1] if best else "")' 2>/dev/null || true)"
  fi
  printf '%s' "$tag"
}

bootstrap_online() {
  local slug="$XFP_REPO" tag="$VERSION_TAG" tmp dir url rc=0
  [[ "$slug" =~ $SLUG_RE ]] && [ "$slug" != "OWNER/REPO" ] || die "no GitHub repository configured: run with --repo owner/name (or edit XFP_REPO at the top of install.sh)"
  install_deps
  check_python
  [ -n "$tag" ] || tag="$(latest_tag "$slug")"
  tmp="$(mktemp -d)"
  if [ -n "$tag" ]; then url="https://github.com/$slug/archive/refs/tags/$tag.tar.gz"; info "Downloading release $tag of $slug"
  else url="https://github.com/$slug/archive/refs/heads/main.tar.gz"; info "No release found; downloading the main branch of $slug"; fi
  curl -fSL --retry 3 --connect-timeout 15 --max-time 600 -o "$tmp/src.tar.gz" "$url" || { rm -rf "$tmp"; die "download failed: $url"; }
  tar -xzf "$tmp/src.tar.gz" -C "$tmp" || { rm -rf "$tmp"; die "the downloaded archive is not valid"; }
  dir="$(find "$tmp" -mindepth 2 -maxdepth 2 -name install.sh -printf '%h\n' | head -n1)"
  [ -n "$dir" ] && [ -f "$dir/xfpanel/__init__.py" ] || { rm -rf "$tmp"; die "the archive does not look like this project"; }
  XFP_REPO_SLUG="$slug" bash "$dir/install.sh" "${ORIG_ARGS[@]}" || rc=$?
  rm -rf "$tmp"
  exit "$rc"
}

# ------------------------------------------------------------------- local install
# Pin the matching engine release. The repository can be overridden for a private fork.
# The installer downloads both the package and its published .sha256 sidecar before
# touching the existing engine. XFP_FACTOR_PACKAGE/XFP_FACTOR_SHA256 are test hooks.
FACTOR_VERSION="0.8.0"
FACTOR_REPO="${XUI_FACTOR_REPO:-Mrignored/XuiFactor}"
FACTOR_RELEASE="https://github.com/${FACTOR_REPO}/releases/download/v${FACTOR_VERSION}"

version_at_least() {  # version_at_least HAVE NEED; stable release sorts above prerelease
  python3 - "$1" "$2" <<'PYVER'
import re, sys

def parse(value):
    m = re.match(r"^v?(\d+)\.(\d+)\.(\d+)(?:-([0-9A-Za-z.-]+))?(?:\+[0-9A-Za-z.-]+)?$", value.strip())
    if not m:
        return None
    return (int(m[1]), int(m[2]), int(m[3]), 0 if m[4] else 1)

have, need = parse(sys.argv[1]), parse(sys.argv[2])
sys.exit(0 if have is not None and need is not None and have >= need else 1)
PYVER
}

factor_service_active() {
  command -v systemctl >/dev/null 2>&1 && [ -d /run/systemd/system ] \
    && [ -f "$SYSTEMD_DIR/xui-factor.service" ] \
    && systemctl is-active --quiet xui-factor.service
}

factor_service_enabled() {
  command -v systemctl >/dev/null 2>&1 && [ -d /run/systemd/system ] \
    && [ -f "$SYSTEMD_DIR/xui-factor.service" ] \
    && systemctl is-enabled --quiet xui-factor.service
}

restore_factor_snapshot() {
  local tmp_pkg="$1" had_binary="$2" had_share="$3" had_unit="$4" had_stash="$5" had_config="$6" was_active="$7" was_enabled="$8"
  warn "restoring the previous XuiFactor installation"
  if [ "$had_binary" = 1 ]; then install -m 0755 "$tmp_pkg/old-xui-factor" "$BIN_DIR/xui-factor"; else rm -f "$BIN_DIR/xui-factor"; fi
  if [ "$had_share" = 1 ]; then rm -rf "$ROOT/usr/local/share/xui-factor"; cp -a "$tmp_pkg/old-share" "$ROOT/usr/local/share/xui-factor"; else rm -rf "$ROOT/usr/local/share/xui-factor"; fi
  if [ "$had_unit" = 1 ]; then install -D -m 0644 "$tmp_pkg/old-unit" "$SYSTEMD_DIR/xui-factor.service"; else rm -f "$SYSTEMD_DIR/xui-factor.service"; fi
  if [ "$had_stash" = 1 ]; then rm -rf "$SRC_STASH"; cp -a "$tmp_pkg/old-stash" "$SRC_STASH"; else rm -rf "$SRC_STASH"; fi
  if [ "$had_config" = 1 ]; then install -D -m 0600 "$tmp_pkg/old-config.json" "$FACTOR_CONFIG"; else rm -f "$FACTOR_CONFIG"; fi
  if command -v systemctl >/dev/null 2>&1 && [ -d /run/systemd/system ]; then
    systemctl daemon-reload >/dev/null 2>&1 || true
    if [ "$had_unit" = 1 ]; then
      if [ "$was_enabled" = 1 ]; then systemctl enable xui-factor.service >/dev/null 2>&1 || true
      else systemctl disable xui-factor.service >/dev/null 2>&1 || true; fi
      if [ "$was_active" = 1 ]; then systemctl restart xui-factor.service >/dev/null 2>&1 || true
      else systemctl stop xui-factor.service >/dev/null 2>&1 || true; fi
    else
      systemctl disable --now xui-factor.service >/dev/null 2>&1 || true
    fi
  fi
}

install_factor() {   # install_factor [only-if-different]
  local arch pkg dir installed bundled actual expected tmp_pkg install_rc sha_file
  local had_binary=0 had_share=0 had_unit=0 had_stash=0 had_config=0 was_active=0 was_enabled=0 use_update_script=0
  case "$(uname -m)" in
    x86_64|amd64) arch=amd64 ;;
    aarch64|arm64) arch=arm64 ;;
    *) die "unsupported CPU: $(uname -m)" ;;
  esac

  installed=""
  if [ -x "$BIN_DIR/xui-factor" ]; then
    installed="$("$BIN_DIR/xui-factor" version 2>/dev/null | sed -n '1{s/^XuiFactor[[:space:]]\+//;p;}' || true)"
  fi

  # An already-installed supported engine is not an instruction to start it.
  # In particular, preserve an intentionally stopped/disabled factor service.
  # If `xfp purge` removed the unit, reinstall the pinned package to recreate it.
  if version_at_least "$installed" "$FACTOR_VERSION"; then
    if [ -f "$SYSTEMD_DIR/xui-factor.service" ]; then
      info "xui-factor $installed is already installed; preserving its current service state"
      return 0
    elif version_at_least "$installed" "0.8.1"; then
      die "xui-factor $installed is newer than the pinned minimum, but its service unit is missing; refusing to replace it with $FACTOR_VERSION"
    fi
  fi

  tmp_pkg="$(mktemp -d)"
  TMP_PKG="$tmp_pkg"
  trap 'rm -rf "${TMP_PKG:-}"' EXIT

  if [ -n "${XFP_FACTOR_PACKAGE:-}" ]; then
    pkg="$XFP_FACTOR_PACKAGE"
    expected="${XFP_FACTOR_SHA256:-}"
    [ -s "$pkg" ] || die "XFP_FACTOR_PACKAGE does not point to a readable engine archive"
    [[ "$expected" =~ ^[0-9a-fA-F]{64}$ ]] || die "XFP_FACTOR_SHA256 must contain the 64-character SHA-256 of XFP_FACTOR_PACKAGE"
  else
    pkg="$HERE/vendor/xui-factor_v${FACTOR_VERSION}_linux_${arch}.tar.gz"
    if [ ! -f "$pkg" ]; then
      pkg="$tmp_pkg/xui-factor_v${FACTOR_VERSION}_linux_${arch}.tar.gz"
      sha_file="$pkg.sha256"
      info "Downloading XuiFactor $FACTOR_VERSION for linux_$arch from $FACTOR_REPO"
      curl -fL --retry 3 --connect-timeout 15 --max-time 600 \
        -o "$pkg" "$FACTOR_RELEASE/xui-factor_v${FACTOR_VERSION}_linux_${arch}.tar.gz" \
        || die "could not download XuiFactor $FACTOR_VERSION; the current engine was not intentionally replaced"
      curl -fL --retry 3 --connect-timeout 15 --max-time 120 \
        -o "$sha_file" "$FACTOR_RELEASE/xui-factor_v${FACTOR_VERSION}_linux_${arch}.tar.gz.sha256" \
        || die "could not download the XuiFactor checksum; refusing to install an unverified engine"
    else
      sha_file="$pkg.sha256"
    fi
    [ -s "$sha_file" ] || die "XuiFactor checksum sidecar is missing: $sha_file"
    expected="$(awk 'NF {print $1; exit}' "$sha_file" | tr '[:upper:]' '[:lower:]')"
    [[ "$expected" =~ ^[0-9a-f]{64}$ ]] || die "XuiFactor checksum sidecar has an invalid SHA-256"
  fi

  actual="$(sha256sum "$pkg" | awk '{print $1}')"
  expected="$(printf '%s' "$expected" | tr '[:upper:]' '[:lower:]')"
  [ "$actual" = "$expected" ] || die "XuiFactor archive checksum mismatch (expected $expected, got $actual); refusing to install"
  mkdir -p "$tmp_pkg/extracted"
  tar -tzf "$pkg" >/dev/null 2>&1 || die "XuiFactor archive is not a valid gzip tarball"
  tar -xzf "$pkg" -C "$tmp_pkg/extracted"
  dir="$(find "$tmp_pkg/extracted" -mindepth 1 -maxdepth 1 -type d -print -quit)"
  [ -n "$dir" ] && [ -f "$dir/scripts/install.sh" ] && [ -f "$dir/scripts/update.sh" ] && [ -x "$dir/xui-factor" ] \
    || die "unexpected XuiFactor package layout"
  bundled="$(tr -d '[:space:]v' < "$dir/VERSION" 2>/dev/null || true)"
  [ "$bundled" = "$FACTOR_VERSION" ] || die "expected XuiFactor $FACTOR_VERSION, found '${bundled:-unknown}'"

  # Snapshot the complete engine footprint before the official installer is allowed to touch it.
  if [ -x "$BIN_DIR/xui-factor" ]; then cp -a "$BIN_DIR/xui-factor" "$tmp_pkg/old-xui-factor"; had_binary=1; fi
  if [ -d "$ROOT/usr/local/share/xui-factor" ]; then cp -a "$ROOT/usr/local/share/xui-factor" "$tmp_pkg/old-share"; had_share=1; fi
  if [ -f "$SYSTEMD_DIR/xui-factor.service" ]; then cp -a "$SYSTEMD_DIR/xui-factor.service" "$tmp_pkg/old-unit"; had_unit=1; fi
  if [ -d "$SRC_STASH" ]; then cp -a "$SRC_STASH" "$tmp_pkg/old-stash"; had_stash=1; fi
  if [ -f "$FACTOR_CONFIG" ]; then cp -a "$FACTOR_CONFIG" "$tmp_pkg/old-config.json"; had_config=1; fi
  if factor_service_active; then was_active=1; fi
  if factor_service_enabled; then was_enabled=1; fi
  [ "$had_unit" = 1 ] && use_update_script=1

  info "Installing verified XuiFactor $FACTOR_VERSION ($(basename "$pkg"))"
  rm -rf "$SRC_STASH"; mkdir -p "$SRC_STASH"; cp -a "$dir" "$SRC_STASH/"
  install_rc=0
  if [ "$use_update_script" = 1 ]; then
    # Do not change enablement. Restart only if the service was active before.
    if [ "$was_active" = 1 ]; then
      (cd "$dir" && sh scripts/update.sh --no-enable) || install_rc=$?
    else
      (cd "$dir" && sh scripts/update.sh --no-enable --no-restart) || install_rc=$?
    fi
  else
    (cd "$dir" && sh scripts/install.sh) || install_rc=$?
  fi

  # Validate the installed binary, preserved config, doctor and live service.
  if [ "$install_rc" -eq 0 ]; then
    installed="$("$BIN_DIR/xui-factor" version 2>/dev/null | sed -n '1{s/^XuiFactor[[:space:]]\+//;p;}' || true)"
    version_at_least "$installed" "$FACTOR_VERSION" || install_rc=1
    [ -s "$FACTOR_CONFIG" ] || install_rc=1
    if [ "$install_rc" -eq 0 ] && [ -z "$ROOT" ]; then
      python3 -c 'import json,sys; d=json.load(open(sys.argv[1])); sys.exit(0 if isinstance(d,dict) else 1)' "$FACTOR_CONFIG" >/dev/null 2>&1 || install_rc=1
      "$BIN_DIR/xui-factor" --config "$FACTOR_CONFIG" doctor >/dev/null 2>&1 || install_rc=1
      if [ -f "$SYSTEMD_DIR/xui-factor.service" ] && command -v systemctl >/dev/null 2>&1 && [ -d /run/systemd/system ]; then
        if [ "$had_unit" = 1 ] && [ "$was_active" = 1 ]; then factor_service_active || install_rc=1
        elif [ "$had_unit" = 0 ]; then factor_service_active || install_rc=1
        else ! factor_service_active || install_rc=1
        fi
      fi
    fi
  fi
  if [ "$install_rc" -ne 0 ]; then
    warn "XuiFactor installation or health validation failed; restoring the previous engine and config"
    restore_factor_snapshot "$tmp_pkg" "$had_binary" "$had_share" "$had_unit" "$had_stash" "$had_config" "$was_active" "$was_enabled"
    return 1
  fi

  info "XuiFactor $installed is ready"
}

install_panel() {
  info "Installing web panel files"
  local prev_repo=""
  [ -f "$APP_DIR/REPO" ] && prev_repo="$(tr -d '[:space:]' < "$APP_DIR/REPO")"
  rm -rf "$APP_DIR"; mkdir -p "$APP_DIR" "$BIN_DIR"
  cp -a "$HERE/xfpanel" "$APP_DIR/"
  find "$APP_DIR" -name '__pycache__' -type d -prune -exec rm -rf {} +
  # remember where updates come from (the repo this copy was downloaded from, else the previous value)
  local repo="${XFP_REPO_SLUG:-$prev_repo}"
  if [ -z "$repo" ] && [ "$XFP_REPO" != "OWNER/REPO" ]; then repo="$XFP_REPO"; fi
  if [[ "$repo" =~ $SLUG_RE ]]; then printf '%s\n' "$repo" > "$APP_DIR/REPO"; fi
  install -m 0755 "$HERE/scripts/xfp.sh" "$BIN_DIR/xfp"
  ln -sf xfp "$BIN_DIR/xui-factor-panel"
}

main_local() {
  check_python
  if [ "$UPDATE" = 1 ]; then
    local web_was=0
    [ -f "$APP_DIR/xfpanel/web/index.html" ] && web_was=1
    install_deps
    install_factor only-if-different
    install_panel
    [ "$web_was" = 1 ] || rm -rf "$APP_DIR/xfpanel/web"   # a removed web panel must stay removed
    if [ "$web_was" = 1 ] && [ -f "$SYSTEMD_DIR/xui-factor-web.service" ]; then "$BIN_DIR/xfp" refresh-web; fi
    return 0
  fi
  install_deps
  install_factor
  install_panel
  local want="$WEB"
  if [ "$want" = ask ]; then
    if [ "$YES" = 1 ] || [ ! -t 0 ]; then want=no
    else read -r -p "Do you want the web panel? [y/N]: " a || true; [[ "${a:-n}" =~ ^[Yy] ]] && want=yes || want=no; fi
  fi
  if [ "$want" = yes ]; then
    "$BIN_DIR/xfp" web-setup "${WEB_ARGS[@]}"
  else
    echo "Web panel skipped. Enable it any time with: sudo xfp web-setup"
  fi
  echo
  echo "Done. Manage everything from the terminal with:  sudo xfp"
}

if [ -f "$HERE/xfpanel/__init__.py" ] && [ -f "$HERE/scripts/xfp.sh" ]; then main_local; else bootstrap_online; fi

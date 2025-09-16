#!/bin/sh
set -eu

# Home-based Mudfish installer (no sudo, no sysext)
# - Downloads the official self-extracting installer
# - Extracts into "$XDG_DATA_HOME/mudfish/versions/<version>" (or "$HOME/.local/share/mudfish/versions/<version>")
# - Updates a "current" symlink under "$XDG_DATA_HOME/mudfish"
# - Leaves binaries under ".../current/bin" and data under ".../current/var"

# --------- CONFIG (edit only this if you must) ----------
URL="https://mudfish.net/releases/mudfish-5.17.19-linux-x86_64.sh"
# Prefer explicit runtime base passed from backend, then Decky runtime, else fallback to XDG
INSTALL_BASE="${MUD_RUNTIME_BASE:-${DECKY_PLUGIN_RUNTIME_DIR:-${XDG_DATA_HOME:-$HOME/.local/share}/decky-runtime}/mudfish}"
# --------------------------------------------------------

TMPDIR=${TMPDIR:-/tmp}

tmp_installer=""
extracted_dir=""

cleanup() {
  rc=$1
  if [ -n "$tmp_installer" ] && [ -f "$tmp_installer" ]; then
    rm -f "$tmp_installer" || true
  fi
  # Only remove partially extracted dir on failure
  if [ "$rc" -ne 0 ] && [ -n "$extracted_dir" ] && [ -d "$extracted_dir" ]; then
    rm -rf "$extracted_dir" || true
  fi
  exit "$rc"
}

trap 'cleanup $?' EXIT

command -v curl >/dev/null 2>&1 || { echo "curl required"; exit 1; }

installer_basename="$(basename "$URL")"
version="$(printf '%s' "$installer_basename" | sed -n 's/.*mudfish-\([0-9.]\+\)-linux.*/\1/p')"
if [ -z "$version" ]; then
  echo "Could not parse version from $installer_basename"
  exit 1
fi
echo "Installing Mudfish $version into user space"

versions_dir="$INSTALL_BASE/versions"
target_dir="$versions_dir/$version"
current_link="$INSTALL_BASE/current"

mkdir -p "$versions_dir"

if [ -d "$target_dir" ]; then
  echo "Version $version already installed at $target_dir"
else
  tmp_installer="$(mktemp "$TMPDIR/mudfish-installer-XXXX.sh")"
  echo "Downloading $URL -> $tmp_installer"
  curl -L -o "$tmp_installer" "$URL"
  chmod +x "$tmp_installer"

  echo "Extracting to $target_dir (noexec)"
  mkdir -p "$target_dir"
  extracted_dir="$target_dir"
  sh "$tmp_installer" --target "$target_dir" --noexec
fi

# Ensure required subdirs
mkdir -p "$target_dir/var" "$target_dir/bin"

# Update current symlink atomically
tmp_link="$INSTALL_BASE/.current.tmp"
ln -sfn "$target_dir" "$tmp_link"
mv -Tf "$tmp_link" "$current_link"

echo "Installed. Current -> $current_link"
echo "- Binary dir: $current_link/bin"
echo "- Data dir:   $current_link/var"
echo "You can launch with: $current_link/bin/mudrun-headless -a 0.0.0.0"
exit 0

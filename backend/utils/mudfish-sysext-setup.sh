#!/bin/sh
set -eu

# --------- CONFIG (edit only this if you must) ----------
URL="https://mudfish.net/releases/mudfish-5.17.19-linux-x86_64.sh"
TARGET_DIR="./mudfish"
EXT_DEST_DIR="$HOME/extensions"
EXT_BASENAME="mudfish"
# --------------------------------------------------------

TMPDIR=${TMPDIR:-/tmp}

tmp_installer=""
workdir=""
out_raw=""
created_symlink=0
keep_out_raw=0

cleanup() {
  rc=$1
  echo "=== cleanup (rc=$rc) ==="
  if [ -n "$tmp_installer" ] && [ -f "$tmp_installer" ]; then
    echo "Removing temporary installer $tmp_installer"
    rm -f "$tmp_installer" || true
  fi
  if [ -n "$TARGET_DIR" ] && [ -d "$TARGET_DIR" ]; then
    echo "Removing extracted target dir $TARGET_DIR"
    rm -rf "$TARGET_DIR" || true
  fi
  if [ -n "$workdir" ] && [ -d "$workdir" ]; then
    echo "Removing workdir $workdir"
    rm -rf "$workdir" || true
  fi
  if [ "$created_symlink" -eq 1 ]; then
    echo "Removing symlink /var/lib/extensions (created by this script)"
    sudo rm -f /var/lib/extensions || true
  fi
  if [ "$keep_out_raw" -ne 1 ] && [ -n "$out_raw" ] && [ -f "$out_raw" ]; then
    echo "Removing incomplete/temporary output $out_raw"
    rm -f "$out_raw" || true
  fi
  echo "=== cleanup complete ==="
  if [ "$rc" -ne 0 ]; then
    exit "$rc"
  fi
}

trap 'cleanup $?' EXIT

command -v curl >/dev/null 2>&1 || { echo "curl required"; exit 1; }
command -v mksquashfs >/dev/null 2>&1 || { echo "mksquashfs required (squashfs-tools)"; exit 1; }

tmp_installer="$(mktemp "$TMPDIR/mudfish-installer-XXXX.sh")"
echo "Downloading $URL -> $tmp_installer"
curl -L -o "$tmp_installer" "$URL"
chmod +x "$tmp_installer"

echo "Extracting to $TARGET_DIR (noexec)"
sh "$tmp_installer" --target "$TARGET_DIR" --noexec

installer_basename="$(basename "$URL")"
version="$(printf '%s' "$installer_basename" | sed -n 's/.*mudfish-\([0-9.]\+\)-linux.*/\1/p')"
if [ -z "$version" ]; then
  echo "Could not parse version from $installer_basename"
  exit 1
fi
echo "Parsed version: $version"

workdir="$(mktemp -d -t mudfish-ext-XXXX)"
extdir="$workdir/extension-$version"
mkdir -p "$extdir"

mkdir -p "$extdir/opt/mudfish/$version"
cp -a "$TARGET_DIR/"* "$extdir/opt/mudfish/$version/"

mkdir -p "$extdir/usr/lib/extension-release.d"
if [ -r /etc/os-release ]; then
  ID_VAL="$(grep '^ID=' /etc/os-release | head -n1 | cut -d= -f2 | tr -d '\"')"
  VERSION_ID_VAL="$(grep '^VERSION_ID=' /etc/os-release | head -n1 | cut -d= -f2 | tr -d '\"')"
else
  ID_VAL="steamos"
  VERSION_ID_VAL=""
fi
ext_release_file="$extdir/usr/lib/extension-release.d/extension-release.$EXT_BASENAME-${version}"
printf 'ID=%s\nVERSION_ID=%s\n' "$ID_VAL" "$VERSION_ID_VAL" > "$ext_release_file"

# ---------------- new: check for overlay conflicts ----------------
# We will compute all target absolute paths this extension would overlay (e.g. /opt/mudfish)
check_for_overlay_conflicts() {
  conflicts=""
  # find all paths under extdir that will be placed on the root filesystem (strip extdir/)
  # limit depth to reasonable (two levels: opt/<name> and usr/<name/...>)
  cd "$extdir" || return 0
  # get unique top-level relative paths (e.g. opt/mudfish/..., usr/lib/...)
  find . -mindepth 2 -type f -o -type d | sed 's|^\./||' | awk -F/ '{print $1"/"$2}' | sort -u | while read -r rel; do
    target="/$rel"
    # normalize: remove trailing slash
    target="${target%/}"
    # If target is a symlink, check its resolved destination: if it points into EXT_DEST_DIR, treat safe
    if [ -L "$target" ]; then
      link_resolved="$(readlink -f "$target" 2>/dev/null || true)"
      dest_resolved="$(readlink -f "$EXT_DEST_DIR" 2>/dev/null || true)"
      if [ -n "$link_resolved" ] && [ -n "$dest_resolved" ] && [ "$link_resolved" = "$dest_resolved" ]; then
        # ok, already sysext managed
        continue
      else
        conflicts="$conflicts
$target (symlink -> $link_resolved)"
        continue
      fi
    fi
    # If it exists and is non-empty directory OR is a regular file -> conflict
    if [ -e "$target" ]; then
      if [ -d "$target" ]; then
        # consider empty dir acceptable; non-empty is conflict
        if [ "$(ls -A "$target" 2>/dev/null || true)" != "" ]; then
          conflicts="$conflicts
$target (non-empty directory)"
        fi
      else
        # file or other node
        conflicts="$conflicts
$target (exists and is not a directory)"
      fi
    fi
  done
  # print and return
  if [ -n "$conflicts" ]; then
    printf '%s\n' "$conflicts"
    return 1
  fi
  return 0
}

echo "Checking for pre-existing installation / overlay conflicts..."
if ! check_for_overlay_conflicts >"$TMPDIR/mudfish-overlay-conflicts.txt" 2>&1; then
  echo "ERROR: Detected one or more existing files/directories that this extension would overlay."
  echo "This usually means Mudfish (or parts of it) are already installed on the system and applying the sysext overlay would conflict."
  echo ""
  echo "Conflicting paths:"
  sed -n '1,200p' "$TMPDIR/mudfish-overlay-conflicts.txt"
  echo ""
  echo "Action: please remove or backup these paths first (for example: sudo mv /opt/mudfish /opt/mudfish.bak), or uninstall the prior installation."
  echo "Exiting without creating the extension image to avoid causing overlay corruption."
  exit 2
fi
rm -f "$TMPDIR/mudfish-overlay-conflicts.txt" || true
# ---------------- end conflict check ----------------

mkdir -p "$EXT_DEST_DIR"
out_raw="$EXT_DEST_DIR/${EXT_BASENAME}-${version}.raw"
echo "Creating squash image $out_raw"
cwd="$(pwd)"
cd "$workdir"
if mksquashfs "extension-$version" "$out_raw" -noappend >/dev/null 2>&1; then
  echo "Created extension image: $out_raw"
  keep_out_raw=1
else
  echo "mksquashfs failed"
  exit 1
fi
cd "$cwd"

if [ ! -e /var/lib/extensions ]; then
  echo "Creating /var/lib/extensions -> $EXT_DEST_DIR (requires sudo)"
  sudo ln -s "$EXT_DEST_DIR" /var/lib/extensions
  created_symlink=1
else
  echo "/var/lib/extensions already exists; not modifying"
fi

echo "Enabling and starting systemd-sysext (requires sudo)"
sudo systemctl enable --now systemd-sysext
echo "Refreshing systemd-sysext to apply new extensions"
sudo systemd-sysext refresh

echo "Done. Extension file at: $out_raw"
echo "Check enabled extensions with: systemd-sysext status"
exit 0

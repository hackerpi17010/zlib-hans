#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
VERSION="${VERSION:-1.0.4}"
ARCH="all"
STAGE="$(mktemp -d)"
trap 'rm -rf "$STAGE"' EXIT

SRC="$STAGE/usr/share/zlib-comb"
install -d "$SRC/lib" "$SRC/config" "$SRC/assets"
install -d "$STAGE/usr/bin" "$STAGE/usr/share/applications" \
  "$STAGE/usr/share/icons/hicolor/512x512/apps" "$STAGE/usr/share/doc/zlib-comb" "$STAGE/DEBIAN"

install -m755 "$ROOT/zlib-comb" "$ROOT/zlib-comb-gui.py" "$SRC/"
install -m644 "$ROOT/lib/"*.py "$ROOT/lib/"*.js "$ROOT/lib/zh-hans.json" "$SRC/lib/"
install -m644 "$ROOT/config/domains.json" "$SRC/config/"
install -m644 "$ROOT/assets/icon.png" "$SRC/assets/icon.png"
install -m644 "$ROOT/README.md" "$ROOT/LICENSE" "$SRC/"
install -m644 "$ROOT/README.md" "$STAGE/usr/share/doc/zlib-comb/README.md"
install -m644 "$ROOT/LICENSE" "$STAGE/usr/share/doc/zlib-comb/LICENSE"
install -m644 "$ROOT/assets/icon.png" "$STAGE/usr/share/icons/hicolor/512x512/apps/zlib-comb.png"

cat > "$STAGE/usr/bin/zlib-comb" <<'WRAPPER'
#!/bin/sh
set -eu
SRC="${ZLIB_COMB_SRC:-/usr/share/zlib-comb}"
DATA="${XDG_DATA_HOME:-$HOME/.local/share}/zlib-comb"
VERSION="__VERSION__"
if [ ! -f "$DATA/.version" ] || [ "$(cat "$DATA/.version" 2>/dev/null || true)" != "$VERSION" ]; then
    mkdir -p "$DATA"
    for dir in lib config assets; do
        mkdir -p "$DATA/$dir"
        cp -a "$SRC/$dir/." "$DATA/$dir/"
    done
    cp -a "$SRC/zlib-comb" "$SRC/zlib-comb-gui.py" "$DATA/"
    printf '%s\n' "$VERSION" > "$DATA/.version"
fi
if [ "$(basename "$0")" = "zlib-comb-gui" ]; then
    exec /usr/bin/python3 "$DATA/zlib-comb-gui.py" "$@"
fi
exec "$DATA/zlib-comb" "$@"
WRAPPER
sed -i "s/__VERSION__/$VERSION/" "$STAGE/usr/bin/zlib-comb"
chmod 755 "$STAGE/usr/bin/zlib-comb"
ln -s zlib-comb "$STAGE/usr/bin/zlib-comb-gui"

cat > "$STAGE/usr/share/applications/zlib-comb.desktop" <<'DESKTOP'
[Desktop Entry]
Version=1.0
Type=Application
Name=Z-Library 汉化启动器
Comment=启动汉化版 Z-Library 并管理账号
Exec=/usr/bin/zlib-comb-gui
Icon=zlib-comb
Terminal=false
Categories=Utility;
StartupNotify=true
DESKTOP

INSTALLED_SIZE="$(du -sk "$STAGE/usr" | cut -f1)"
cat > "$STAGE/DEBIAN/control" <<CONTROL
Package: zlib-comb
Version: $VERSION
Section: utils
Priority: optional
Architecture: $ARCH
Depends: python3, python3-tk, nodejs, xdg-utils, bubblewrap
Maintainer: zlib-comb contributors <noreply@example.com>
Installed-Size: $INSTALLED_SIZE
Description: Z-Library desktop Simplified-Chinese launcher with account manager
 Localized copy of the installed Z-Library desktop app with a Tkinter launcher,
 mirror probing, and Z-Library account management. Requires Z-Library desktop
 installed at /opt/Z-Library (or ZLIB_COMB_SRC).
CONTROL

cat > "$STAGE/DEBIAN/postinst" <<'POSTINST'
#!/bin/sh
set -e
if command -v gtk-update-icon-cache >/dev/null 2>&1; then
    gtk-update-icon-cache -q -t -f /usr/share/icons/hicolor || true
fi
if command -v update-desktop-database >/dev/null 2>&1; then
    update-desktop-database -q /usr/share/applications || true
fi
exit 0
POSTINST
cp "$STAGE/DEBIAN/postinst" "$STAGE/DEBIAN/postrm"
chmod 755 "$STAGE/DEBIAN/postinst" "$STAGE/DEBIAN/postrm"

(cd "$STAGE" && find usr -type f -print0 | sort -z | xargs -0 md5sum > DEBIAN/md5sums)

mkdir -p "$ROOT/dist"
OUT="$ROOT/dist/zlib-comb_${VERSION}_${ARCH}.deb"
dpkg-deb --root-owner-group --build "$STAGE" "$OUT"
echo "已生成：$OUT"

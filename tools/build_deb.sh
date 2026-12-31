#!/usr/bin/env bash
# Builds the package for Ubuntu 24.04+, Linux Mint 22+ and Debian 13+:
#   tools/build_deb.sh verso.deb
# The package also adds the Verso repository (tools/apt_repo.sh), for updates.
set -euo pipefail

out=$(realpath -m "$1")
cd "$(dirname "$0")/.."
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
root="$work/root"
version=$(sed -n "s/^  version: '\(.*\)',/\1/p" meson.build)

meson setup "$work/build" --prefix=/usr >/dev/null
DESTDIR="$root" meson install -C "$work/build" --quiet
# Made by the system the package is installed on.
find "$root" -name __pycache__ -prune -exec rm -r {} +
rm -f "$root/usr/share/glib-2.0/schemas/gschemas.compiled" "$root/usr/share/applications/mimeinfo.cache" "$root/usr/share/icons/hicolor/icon-theme.cache"
install -Dm644 LICENSE "$root/usr/share/doc/verso/copyright"
install -Dm644 packaging/deb/verso.gpg "$root/usr/share/keyrings/verso.gpg"
install -Dm644 packaging/deb/verso.sources "$root/usr/share/verso/verso.sources"
chmod -R u=rwX,go=rX "$root"
mkdir -m 755 "$root/DEBIAN"
size=$(du -sk --exclude=DEBIAN "$root" | cut -f1)
sed "s/@VERSION@/$version/; s/@SIZE@/$size/" packaging/deb/control.in > "$root/DEBIAN/control"
install -m755 packaging/deb/postinst packaging/deb/prerm packaging/deb/postrm "$root/DEBIAN/"
dpkg-deb --root-owner-group -Zxz --build "$root" "$out"

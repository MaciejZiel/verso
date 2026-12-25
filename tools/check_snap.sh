#!/usr/bin/env bash
# Runs the installed snap in an invisible Weston and checks what the confinement could break.
set -euo pipefail
sudo apt-get update -q >/dev/null
sudo apt-get install -y -q weston >/dev/null
sudo loginctl enable-linger "$USER"
export XDG_RUNTIME_DIR="/run/user/$(id -u)" DBUS_SESSION_BUS_ADDRESS="unix:path=/run/user/$(id -u)/bus"
timeout 30 bash -c 'until [ -S "$XDG_RUNTIME_DIR/bus" ]; do sleep 0.5; done'
weston --backend=headless --socket=wayland-7 --width=1280 --height=900 >weston.log 2>&1 &
trap 'kill %1' EXIT
timeout 30 bash -c 'until [ -S "$XDG_RUNTIME_DIR/wayland-7" ]; do sleep 0.5; done' || { cat weston.log; exit 1; }
export WAYLAND_DISPLAY=wayland-7 GDK_BACKEND=wayland
mkdir -p snap-check ~/verso-check
cp tools/screenshot-samples/* ~/verso-check/

echo "== modules and dictionaries"
snap run --shell verso -c 'exec "$SNAP/snap/command-chain/desktop-launch" "$SNAP/gnome-platform/usr/bin/python3" -c "
import sys; sys.path.insert(1, \"/snap/verso/current/usr/share/verso\")
import verso.app, yaml, linkify_it, mdit_py_plugins
from gi.repository import Spelling, WebKit
codes = [l.get_code() for l in Spelling.Provider.get_default().list_languages()]
print(codes)
assert any(c.startswith(\"pl\") for c in codes) and any(c.startswith(\"en\") for c in codes)
"'
LC_ALL=pl_PL.UTF-8 snap run --shell verso -c 'exec "$SNAP/snap/command-chain/desktop-launch" "$SNAP/gnome-platform/usr/bin/python3" -c "
import locale
from gi.repository import GLib, Gtk, Spelling
locale.setlocale(locale.LC_ALL, \"\")
Gtk.init()
Spelling.init()
texts = [GLib.dgettext(\"libspelling\", \"Add to Dictionary\"), GLib.dgettext(\"gtk40\", \"_Paste\")]
print(texts)
assert texts[0] != \"Add to Dictionary\" and texts[1] != \"_Paste\"
"'
for package in libspelling hunspell-pl; do ls "/snap/verso/current/usr/share/doc/$package/"; done

echo "== the window"
picture="$HOME/snap/verso/common/window.png"
LANGUAGE=pl VERSO_SCREENSHOT="$picture" VERSO_MODE=split VERSO_DELAY=15000 \
  timeout 90 snap run verso "$HOME/verso-check/trip-notes.md" 2>&1 | tee snap-check/run.log
cp "$picture" snap-check/window.png

echo "== files"
cp tools/check_snap_files.py ~/verso-check/
snap run --shell verso -c 'exec "$SNAP/snap/command-chain/desktop-launch" "$SNAP/gnome-platform/usr/bin/python3" \
  "$SNAP_REAL_HOME/verso-check/check_snap_files.py" "$SNAP_REAL_HOME/verso-check"' >snap-check/files.log 2>&1 &
check=$!
for _ in $(seq 160); do
  if grep -q READY snap-check/files.log || ! kill -0 "$check" 2>/dev/null; then break; fi
  sleep 1
done
timeout 30 snap run verso "$HOME/verso-check/cities.csv" || true
wait "$check" && passed=yes || passed=no
grep -v '^$' snap-check/files.log
VERSO_SCREENSHOT="$picture" VERSO_MODE=split VERSO_DELAY=8000 timeout 60 snap run verso "$HOME/verso-check/note.md" >/dev/null 2>&1
cp "$picture" snap-check/pictures.png
sudo journalctl -k --no-pager | grep 'apparmor="DENIED".*snap.verso' | tail -40 >snap-check/denied.log || true
cat snap-check/denied.log
[ "$passed" = yes ]

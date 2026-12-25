#!/usr/bin/env bash
# Regenerates data/screenshots/*.png (MetaInfo and README) in an invisible GNOME Shell.
# The sample files come from tools/screenshot-samples/ and appear as ~/Documents; the UI is in English.
#   tools/screenshots.sh
set -euo pipefail
root="$(cd "$(dirname "$0")/.." && pwd)"
out="$root/data/screenshots"
work="$(mktemp -d)"
trap 'rm -rf "$work"' EXIT
mkdir -p "$out" "$work/home/Documents" "$work/config/glib-2.0/settings" "$work/schemas"
cp "$root"/tools/screenshot-samples/* "$work/home/Documents/"
glib-compile-schemas --strict --targetdir="$work/schemas" "$root/data"

# shoot NAME FILE MODE DARK(1/0) [SETTING…]: one window, one picture; settings are GSettings keyfile lines.
shoot() {
  local name="$1" file="$2" mode="$3" dark="$4"
  shift 4
  {
    echo "[io/github/maciejziel/Verso]"
    echo "spellcheck=false"
    echo "restore-session=false"
    [ "$dark" = 1 ] && echo "color-scheme='dark'" || echo "color-scheme='light'"
    printf '%s\n' "$@"
  } >"$work/config/glib-2.0/settings/keyfile"
  "$root/tools/headless.sh" env -C "$root" \
    HOME="$work/home" XDG_CONFIG_HOME="$work/config" GSETTINGS_BACKEND=keyfile GSETTINGS_SCHEMA_DIR="$work/schemas" \
    LC_ALL=C.UTF-8 LANGUAGE= VERSO_SCREENSHOT="$out/$name.png" VERSO_MODE="$mode" VERSO_DELAY="${VERSO_DELAY:-3000}" VERSO_ACTION="${VERSO_ACTION:-}" \
    VERSO_ACTION_DELAY="${VERSO_ACTION_DELAY:-900}" \
    VERSO_DARK="$dark" python3 -m verso "$work/home/Documents/$file" >/dev/null 2>&1
  echo "$out/$name.png"
}

# The file loads asynchronously and then switches to the default view, which may come after VERSO_MODE:
# the view is also set as the default for Markdown, and KaTeX gets time to typeset.
VERSO_DELAY="${VERSO_DELAY:-5000}" shoot markdown-split trip-notes.md split 0 "default-mode-markdown='split'"
shoot markdown-outline-dark trip-notes.md preview 1 "show-outline=true"
shoot json-tree weather.json preview 0
shoot csv-table-dark cities.csv preview 1
# The cursor starts on the title, so dimming around it would grey out the whole page.
VERSO_ACTION=win.focus-mode VERSO_DELAY=9000 shoot focus-mode trip-notes.md edit 0 "focus-highlight='none'"
shoot markdown-alerts-dark sourdough.md preview 1
VERSO_ACTION=win.command-palette VERSO_ACTION_DELAY=2000 shoot command-palette trip-notes.md split 0 "default-mode-markdown='split'"
shoot folder-panel sourdough.md preview 0 "folder='$work/home/Documents'" "show-folder=true"

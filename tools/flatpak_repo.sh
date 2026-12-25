#!/usr/bin/env bash
# Turns a Verso bundle into a signed Flatpak repository, ready to serve as static files:
#   tools/flatpak_repo.sh verso.flatpak OUTDIR https://maciejziel.github.io/verso KEY_FINGERPRINT
# The key comes from the current GnuPG home. .github/workflows/flatpak-repo.yml publishes OUTDIR.
set -euo pipefail

bundle=$1 out=$2 url=$3 key=$4
app=io.github.maciejziel.Verso
root=$(cd "$(dirname "$0")/.." && pwd)

mkdir "$out"  # fails when it exists: never mixes two builds
ostree init --mode=archive-z2 --repo="$out/repo"
flatpak build-import-bundle --gpg-sign="$key" --no-update-summary "$out/repo" "$bundle"
flatpak build-update-repo --title=Verso --default-branch=master --generate-static-deltas --gpg-sign="$key" "$out/repo"
public=$(gpg --export "$key" | base64 --wrap=0)

cat > "$out/verso.flatpakref" <<REF
[Flatpak Ref]
Name=$app
Branch=master
Title=Verso
Url=$url/repo/
SuggestRemoteName=verso
Homepage=https://github.com/MaciejZiel/verso
RuntimeRepo=https://dl.flathub.org/repo/flathub.flatpakrepo
IsRuntime=false
GPGKey=$public
REF

cp "$root/packaging/pages/index.html" "$root/data/icons/hicolor/scalable/apps/$app.svg" "$root/data/screenshots/markdown-split.png" "$out/"
touch "$out/.nojekyll"

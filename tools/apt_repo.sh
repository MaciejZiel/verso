#!/usr/bin/env bash
# Turns the Verso package into a signed APT repository, ready to serve as static files:
#   tools/apt_repo.sh verso.deb OUTDIR KEY_FINGERPRINT
# The key comes from the current GnuPG home. Its public part is packaging/deb/verso.gpg, installed with the package.
set -euo pipefail

deb=$1 out=$2 key=$3
root=$(cd "$(dirname "$0")/.." && pwd)
gpg --show-keys --with-colons "$root/packaging/deb/verso.gpg" 2>/dev/null | grep -q "^fpr:.*:$key:" \
  || { echo "packaging/deb/verso.gpg is not the key $key: installed copies could not update" >&2; exit 1; }

mkdir "$out"  # fails when it exists: never mixes two builds
# The version in the name: a cached index never meets another file under the same name.
cp "$deb" "$out/verso_$(dpkg-deb -f "$deb" Version)_all.deb"
cd "$out"
apt-ftparchive packages . > Packages
gzip -9kn Packages
release=$(mktemp)
apt-ftparchive -o APT::FTPArchive::Release::Origin=Verso -o APT::FTPArchive::Release::Label=Verso release . > "$release"
mv "$release" Release
chmod 644 Release
gpg --batch --yes --local-user "$key" --clearsign --output InRelease Release
gpg --batch --yes --local-user "$key" --armor --detach-sign --output Release.gpg Release

#!/usr/bin/env bash
set -euo pipefail

if [[ $# != 3 ]]; then
  echo "Usage: make-apt-repo.sh AMD64.deb ARM64.deb NEW_OUTPUT_DIRECTORY" >&2
  exit 2
fi
: "${GNUPGHOME:?select the signing keyring}"
: "${APT_SIGNING_FINGERPRINT:?set the full primary key fingerprint}"
fingerprint=${APT_SIGNING_FINGERPRINT^^}
[[ $fingerprint =~ ^([0-9A-F]{40}|[0-9A-F]{64})$ ]] || { echo "Invalid fingerprint" >&2; exit 2; }

debs=("$(realpath -e "$1")" "$(realpath -e "$2")")
out=$(realpath -m "$3")
[[ ! -e "$out" && ! -L "$out" ]] || { echo "Output already exists" >&2; exit 2; }
mkdir -p "$(dirname "$out")"
stage=$(mktemp -d "$(dirname "$out")/.apt-stage.XXXXXXXX")
trap 'rm -rf -- "$stage"' EXIT
repo=$stage/repo
mkdir "$repo"
package=$(dpkg-deb -f "${debs[0]}" Package)
version=$(dpkg-deb -f "${debs[0]}" Version)
[[ $package =~ ^[a-z0-9][a-z0-9+.-]+$ && $version =~ ^[0-9][a-zA-Z0-9.+:~-]*$ ]] || exit 2
arches=(amd64 arm64)
for i in 0 1; do
  arch=${arches[i]}
  deb=${debs[i]}
  [[ $(dpkg-deb -f "$deb" Architecture) == "$arch" &&
     $(dpkg-deb -f "$deb" Package) == "$package" &&
     $(dpkg-deb -f "$deb" Version) == "$version" ]] || {
    echo "Both inputs must contain the same package and version, in amd64 then arm64 order" >&2
    exit 1
  }
  pool=pool/main/$arch
  index=dists/stable/main/binary-$arch
  mkdir -p "$repo/$pool" "$repo/$index"
  cp -- "$deb" "$repo/$pool/${package}_${version}_${arch}.deb"
  (cd "$repo" && apt-ftparchive packages "$pool") > "$repo/$index/Packages"
  gzip -n -c "$repo/$index/Packages" > "$repo/$index/Packages.gz"
done

dist=$repo/dists/stable
days=${APT_VALID_DAYS:-7}
[[ $days =~ ^[1-9][0-9]{0,2}$ && $days -le 365 ]] || { echo "APT_VALID_DAYS must be 1..365" >&2; exit 2; }
valid_until=$(LC_ALL=C date -u -R -d "+$days days")
apt-ftparchive -o APT::FTPArchive::Release::Origin="$package" \
  -o APT::FTPArchive::Release::Suite=stable -o APT::FTPArchive::Release::Codename=stable \
  -o 'APT::FTPArchive::Release::Architectures=amd64 arm64' \
  -o APT::FTPArchive::Release::Components=main release "$dist" |
  sed '/^Valid-Until:/d' > "$stage/Release"
printf 'Valid-Until: %s\n' "$valid_until" >> "$stage/Release"
mv "$stage/Release" "$dist/Release"

# A signing-only subkey may be selected by GnuPG for this primary key.
gpg --batch --export-options export-minimal --export "$fingerprint" > "$repo/publisher.gpg"
[[ -s "$repo/publisher.gpg" ]]
actual=$(gpg --batch --show-keys --with-colons "$repo/publisher.gpg" | awk -F: '$1 == "fpr" && !seen++ { print $10 }')
[[ $actual == "$fingerprint" ]] || { echo "Public key mismatch" >&2; exit 1; }
gpg --batch --yes --pinentry-mode loopback --passphrase-fd 3 --digest-algo SHA256 \
  --local-user "$fingerprint" --output "$dist/InRelease" --clearsign "$dist/Release" \
  3<<<"${APT_SIGNING_PASSPHRASE:-}"
gpgv --keyring "$repo/publisher.gpg" "$dist/InRelease"
chmod 755 "$repo"
mv -T "$repo" "$out"
echo "Created stable $package $version amd64 arm64"

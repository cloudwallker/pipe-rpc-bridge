#!/usr/bin/env bash
# Exercise the repository and both APT verification layers without installing software.
set -euo pipefail
scripts=$(cd "$(dirname "$0")" && pwd)
lab=$(mktemp -d)
export GNUPGHOME=$lab/gnupg
cleanup() {
  gpgconf --homedir "$GNUPGHOME" --kill gpg-agent || true
  rm -rf -- "$lab"
}
trap cleanup EXIT
mkdir -m 700 "$GNUPGHOME"
gpg --batch --pinentry-mode loopback --passphrase '' \
  --quick-generate-key 'Archive Test <test@example.invalid>' ed25519 sign 1d
APT_SIGNING_FINGERPRINT=$(gpg --batch --list-secret-keys --with-colons |
  awk -F: '$1 == "fpr" && !seen++ {print $10}')
export APT_SIGNING_FINGERPRINT
gpg --batch --export "$APT_SIGNING_FINGERPRINT" > "$lab/trusted.gpg"

name=archive-fixture
for version in 1.0.0 1.1.0; do
  for arch in amd64 arm64; do
    tree=$lab/root-$version-$arch
    mkdir -p "$tree/DEBIAN" "$tree/usr/share/$name"
    cat > "$tree/DEBIAN/control" <<EOF
Package: $name
Version: $version
Architecture: $arch
Maintainer: Release Test <test@example.invalid>
Description: A text-only archive fixture
EOF
    printf '%s %s\n' "$version" "$arch" > "$tree/usr/share/$name/identity"
    dpkg-deb --build --root-owner-group "$tree" "$lab/$version-$arch.deb" >/dev/null
  done
  repo=$lab/repo-$version
  bash "$scripts/make-apt-repo.sh" "$lab/$version-amd64.deb" "$lab/$version-arm64.deb" "$repo"
  args=()
  if [[ $version == 1.1.0 ]]; then args+=(--previous-version 1.0.0 --tamper); fi
  python3 "$scripts/check-apt.py" "$repo" "$lab/trusted.gpg" "$APT_SIGNING_FINGERPRINT" \
    "$name" "$version" "${args[@]}"
done
python3 "$scripts/../../tests/apt_promotion.py" "$lab"

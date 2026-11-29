#!/usr/bin/env bash
# Run on a disposable Debian-family desktop runner with passwordless sudo.
set -euo pipefail
export LC_ALL=C
if [[ $# != 3 ]]; then
  echo 'Usage: test-desktop-upgrade.sh OLD_SNAPSHOT.tar NEW_SNAPSHOT.tar PI_EXECUTABLE' >&2
  exit 2
fi
: "${EXPECTED_PRIMARY_FPR:?supply the verified test signing fingerprint}"
: "${UI_FROM_VERSION:?supply the baseline version}"
: "${UI_TO_VERSION:?supply the candidate version}"
dpkg --compare-versions "$UI_FROM_VERSION" lt "$UI_TO_VERSION"
test -x "$3"
test "$(id -u)" != 0
sudo -n true
pkg=pipe-rpc-desktop
source_file=/etc/apt/sources.list.d/pipe-desktop-upgrade-test.list
apt_config=/etc/apt/apt.conf.d/99pipe-desktop-upgrade-test
key=/etc/apt/keyrings/pipe-desktop-upgrade-test.gpg
ca=/etc/apt/keyrings/pipe-desktop-upgrade-test-ca.crt
for config_file in "$source_file" "$apt_config" "$key" "$ca"; do
  if [[ -e "$config_file" || -L "$config_file" ]]; then
    echo 'Test APT configuration already exists' >&2
    exit 1
  fi
done
if dpkg-query -W "$pkg" >/dev/null 2>&1; then
  echo 'Start with a runner that has no prior desktop installation' >&2
  exit 1
fi

work=$(mktemp -d)
public=$work/www
server_pid=
cleanup() {
  if [[ -n "$server_pid" ]]; then
    kill "$server_pid" 2>/dev/null || true
    wait "$server_pid" 2>/dev/null || true
  fi
  if dpkg-query -W "$pkg" >/dev/null 2>&1; then sudo dpkg --purge "$pkg" || true; fi
  sudo rm -f -- "$source_file" "$apt_config" "$key" "$ca"
  rm -rf -- "$work"
}
trap cleanup EXIT
mkdir -p "$public/old" "$public/new"
tar -xf "$1" -C "$public/old"
tar -xf "$2" -C "$public/new"
for dir in "$public/old" "$public/new"; do
  fingerprint=$(gpg --batch --show-keys --with-colons "$dir/publisher.gpg" |
    awk -F: '$1 == "fpr" && !seen++ {print $10}')
  test "$fingerprint" = "$EXPECTED_PRIMARY_FPR"
  gpgv --keyring "$public/old/publisher.gpg" "$dir/dists/stable/InRelease"
done
ln -s old "$public/live"
python3 tests/apt_https.py serve "$public" "$work/tls" &
server_pid=$!
for attempt in {1..150}; do
  [[ -s "$work/tls/url" ]] && break
  kill -0 "$server_pid"
  sleep 0.1
done
origin=$(cat "$work/tls/url")
[[ $origin =~ ^https://127\.0\.0\.1:[0-9]+$ ]]
sudo install -Dm644 "$work/tls/ca.crt" "$ca"
sudo install -Dm644 "$public/old/publisher.gpg" "$key"
printf 'Acquire::https::127.0.0.1::CaInfo "%s";\nAcquire::https::Proxy::127.0.0.1 "DIRECT";\n' "$ca" |
  sudo tee "$apt_config" >/dev/null
printf 'deb [signed-by=%s] %s/live stable main\n' "$key" "$origin" |
  sudo tee "$source_file" >/dev/null

refresh() {
  sudo apt-get --error-on=any -o Dir::Etc::sourcelist="$source_file" \
    -o Dir::Etc::sourceparts=- -o APT::Get::List-Cleanup=0 update
  apt-cache policy "$pkg"
  local candidate
  candidate=$(apt-cache policy "$pkg" | awk '/Candidate:/{print $2}')
  test "$candidate" = "$1"
}
installed() {
  test "$(dpkg-query -W -f='${Status} ${Version} ${Architecture}' "$pkg")" = \
    "install ok installed $1 $(dpkg --print-architecture)"
}
refresh "$UI_FROM_VERSION"
sudo apt-get install -y "$pkg=$UI_FROM_VERSION"
installed "$UI_FROM_VERSION"
ln -s new "$public/next"
mv -Tf "$public/next" "$public/live"
refresh "$UI_TO_VERSION"
sudo apt-get install --download-only --only-upgrade -y "$pkg=$UI_TO_VERSION"
installed "$UI_FROM_VERSION"
export ELECTRON_EXECUTABLE
ELECTRON_EXECUTABLE=$(readlink -f "$(command -v "$pkg")")
timeout 200s xvfb-run -a python3 tests/desktop_pi.py "$3" --upgrade
installed "$UI_TO_VERSION"
sudo apt-get purge -y "$pkg"
if command -v "$pkg"; then exit 1; fi
echo "PASS signed HTTPS upgrade $UI_FROM_VERSION -> $UI_TO_VERSION on $(dpkg --print-architecture), followed by uninstall"

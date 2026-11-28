#!/usr/bin/env bash
set -euo pipefail

if [[ $# != 1 || $1 != /* || ! -x $1 ]]; then
    echo 'usage: bash scripts/verify-all.sh /absolute/path/to/pi' >&2
    exit 2
fi
pi=$1
cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.."

run() {
    local label=$1
    shift
    printf '\n[%s]\n' "$label"
    "$@"
}

run protocol bash verify.sh "$pi"
run concurrency python3 tests/session_checks.py "$pi"
run tools python3 tests/tool_checks.py "$pi"
run remote-fixture python3 tests/remote_checks.py
run remote-pi python3 tests/remote_checks.py "$pi"
run tls python3 tests/tls_checks.py "$pi"
run process-tree python3 tests/tree_checks.py
run supervised-devices python3 tests/supervised_devices.py "$pi"

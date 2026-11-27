#!/usr/bin/env bash
set -euo pipefail
cd -- "$(dirname -- "${BASH_SOURCE[0]}")"

bash build.sh

check() {
    local label=$1 expected_exit=$2 expected_text=$3
    shift 3
    local output status=0 pid
    output=$(timeout 18s java -cp 'target/classes:target/lib/*' bridge.rpc.PipeRpcBridge "$@" 2>&1) || status=$?
    if [[ $status != "$expected_exit" || $output != *"$expected_text"* ]]; then
        printf 'FAIL %s (exit %s)\n%s\n' "$label" "$status" "$output" >&2
        return 1
    fi
    pid=$(sed -n 's/^child pid=\([0-9][0-9]*\)$/\1/p' <<< "$output")
    if [[ -z $pid ]] || kill -0 "$pid" 2>/dev/null; then
        printf 'FAIL %s (child may still be running)\n%s\n' "$label" "$output" >&2
        return 1
    fi
    printf 'PASS %s\n' "$label"
}

empty_session=$'get_state OK, isStreaming=false\nget_messages OK, messages=0'
check normal 0 "$empty_session" --fixture normal
check event 0 'events skipped=1' --fixture event
check busy-stderr 0 'stderr bytes=524288' --fixture busy-stderr
check shutdown-output 0 'child exit=0' --fixture shutdown-output
check timeout 1 'session timed out' --fixture timeout
check early-exit 1 'stdout EOF; child exit=7' --fixture early-exit
check invalid-json 1 'invalid JSON on stdout' --fixture invalid-json
check wrong-id 1 'unexpected Pi RPC response id' --fixture wrong-id
check command-error 1 'Pi RPC command failed: get_messages' --fixture command-error

if (( $# > 0 )); then
    pi_settings=$(mktemp -d)
    trap 'rm -rf -- "$pi_settings"' EXIT
    PI_CODING_AGENT_DIR=$pi_settings check real-pi 0 "$empty_session" --pi "$1"
fi

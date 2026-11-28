#!/usr/bin/env bash
set -euo pipefail
cd -- "$(dirname -- "${BASH_SOURCE[0]}")"

bash build.sh

check() {
    local label=$1 expected_exit=$2 expected_text=$3
    shift 3
    local output status=0 pid
    output=$(timeout --kill-after=2s 18s java -cp 'target/classes:target/lib/*' bridge.rpc.PipeRpcBridge "$@" 2>&1) || status=$?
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

check_launch_failure() {
    local label=$1 executable=$2 reason=$3
    local output status=0
    output=$(LC_MESSAGES=C timeout --kill-after=2s 18s java -Duser.language=en -cp 'target/classes:target/lib/*' \
        bridge.rpc.PipeRpcBridge --pi "$executable" 2>&1) || status=$?
    if [[ $status != 1 || $output != *"Cannot run program"* || $output != *"$reason"* || $output == *"child pid="* ]]; then
        printf 'FAIL %s (exit %s)\n%s\n' "$label" "$status" "$output" >&2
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
fragmented_session=$'get_state OK, isStreaming=false\nget_messages OK, messages=2\nevents skipped=2'
check split-crlf 0 "$fragmented_session" --fixture split-crlf
check invalid-utf8 1 'invalid UTF-8 on stdout' --fixture invalid-utf8
check oversize 1 'Pi RPC record exceeded' --fixture oversize
check truncated 1 'truncated Pi RPC record' --fixture truncated
check wrong-command 1 'unexpected Pi RPC response command' --fixture wrong-command
check missing-success 1 'invalid success field' --fixture missing-success
check invalid-success 1 'invalid success field' --fixture invalid-success
check missing-messages 1 'get_messages omitted messages array' --fixture missing-messages
check invalid-streaming 1 'get_state omitted boolean isStreaming' --fixture invalid-streaming
check term-resistant 1 'session timed out' --fixture term-resistant
check late-exit 1 'child exited with status 7' --fixture late-exit

invalid_status=0
invalid_output=$(LC_ALL=C python3 worker.py unknown-fixture 2>&1) || invalid_status=$?
if [[ $invalid_status != 2 || $invalid_output != *"invalid choice"* ]]; then
    printf 'FAIL unknown-fixture (exit %s)\n%s\n' "$invalid_status" "$invalid_output" >&2
    exit 1
fi
printf 'PASS unknown-fixture\n'

scratch_dir=$(mktemp -d)
trap 'rm -rf -- "$scratch_dir"' EXIT
check_launch_failure missing-executable "$scratch_dir/missing" 'No such file or directory'
blocked_file="$scratch_dir/non-executable"
: > "$blocked_file"
chmod 600 "$blocked_file"
check_launch_failure non-executable "$blocked_file" 'Permission denied'

if (( $# > 0 )); then
    pi_settings="$scratch_dir/pi-settings"
    mkdir "$pi_settings"
    PI_CODING_AGENT_DIR=$pi_settings check real-pi 0 "$empty_session" --pi "$1"
fi

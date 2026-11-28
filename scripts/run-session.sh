#!/usr/bin/env bash
set -euo pipefail

main=bridge.rpc.PipeRpcBridge
mode=${1:-}
options=(--setenv="PATH=$PATH")
if [[ $# == 4 && $mode == --device ]]; then
    if [[ -z ${PI_DEVICE_CREDENTIAL:-} ]]; then
        echo 'Set PI_DEVICE_CREDENTIAL before starting a device session' >&2
        exit 2
    fi
    main=bridge.rpc.DeviceEndpoint
    options+=(--setenv=PI_DEVICE_CREDENTIAL)
    shift
    executable=$3
elif [[ $# == 2 && $mode == --pi ]]; then
    executable=$2
elif [[ $# == 2 && $mode == --fixture ]]; then
    executable=''
else
    echo 'usage: bash scripts/run-session.sh --pi PI | --fixture MODE | --device DEVICE PORT PI' >&2
    exit 2
fi
if [[ $mode != --fixture && $executable != /* ]]; then
    echo 'Pi executable requires an absolute path' >&2
    exit 2
fi
if [[ $mode != --device ]]; then
    options+=(--property=UnsetEnvironment=PI_DEVICE_CREDENTIAL)
fi

root=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd -P)
if [[ ! -f "$root/target/classes/${main//./\/}.class" ]]; then
    echo 'Compile the Java client using bash build.sh first' >&2
    exit 2
fi
java=$(type -P java)
read -r id < /proc/sys/kernel/random/uuid
unit="pi-rpc-$id.service"
if [[ -v PI_CODING_AGENT_DIR ]]; then
    options+=(--setenv="PI_CODING_AGENT_DIR=$PI_CODING_AGENT_DIR")
fi
printf 'session unit=%s\n' "$unit" >&2
exec systemd-run --user --wait --pipe --collect --quiet --unit="$unit" \
    --service-type=exec --property=ExitType=main --property=KillMode=control-group \
    --property=TimeoutStopSec=2s --property=SendSIGKILL=yes \
    --working-directory="$root" --expand-environment=no "${options[@]}" \
    -- "$java" -cp 'target/classes:target/lib/*' "$main" "$@"

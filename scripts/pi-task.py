"""List devices, submit a text task, read progress, or fetch a task result."""
import argparse
from http.client import HTTPException
import json
import os
import re
import sys
import time
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener
from uuid import UUID, uuid4


DEVICE_ID = re.compile(r"[A-Za-z0-9_-]{1,64}")
TASK_STATES = ("queued", "running", "succeeded", "failed", "cancelled", "unknown")


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def task_id(text):
    try:
        if str(UUID(text)) == text:
            return text
    except ValueError:
        pass
    raise argparse.ArgumentTypeError("expected a lowercase UUID")


def run(args):
    origin = urlsplit(args.relay)
    local = origin.scheme == "http" and origin.hostname == "127.0.0.1"
    if (not (local or origin.scheme == "https") or not origin.hostname or origin.username is not None
            or origin.password is not None or origin.path not in ("", "/") or origin.query or origin.fragment):
        raise ValueError("use an HTTPS relay origin or HTTP on 127.0.0.1")
    if args.device is not None and not DEVICE_ID.fullmatch(args.device):
        raise ValueError("invalid device name")
    credential = os.environ.get("PI_ACCOUNT_CREDENTIAL", "")
    if not re.fullmatch("[A-Za-z0-9_-]{32,256}", credential):
        raise ValueError("set PI_ACCOUNT_CREDENTIAL to your provisioned account credential")

    proxy = ProxyHandler({}) if local else ProxyHandler()
    opener = build_opener(proxy, NoRedirect())
    base = args.relay.rstrip("/") + "/v1/devices"

    def call(path, method="GET", payload=None):
        body = None if payload is None else json.dumps(payload, ensure_ascii=False).encode("utf-8")
        headers = {"Authorization": "Bearer " + credential}
        if body is not None:
            headers["Content-Type"] = "application/json"
        request = Request(base + path, data=body, method=method, headers=headers)
        with opener.open(request, timeout=12) as response:
            return json.load(response)

    if args.action == "devices":
        devices = call("")
        if not isinstance(devices, list) or any(
                not isinstance(device, str) or not DEVICE_ID.fullmatch(device) for device in devices):
            raise ValueError("unexpected device list")
        print(json.dumps(devices))
        return 0

    device_path = "/" + args.device
    submitting = args.action in ("run", "submit")
    if submitting:
        prompt = sys.stdin.read(2049)
        if not prompt.strip() or len(prompt.encode("utf-16-le")) > 4096:
            raise ValueError("task must contain 1 to 2048 UTF-16 code units")
        if not args.session:
            state = call(device_path + "/state")
            if not isinstance(state, dict) or state.get("device") != args.device:
                raise ValueError("unexpected device state")
            if not isinstance(state.get("session"), str):
                raise ValueError("unexpected session in device state")
            try:
                epoch = task_id(state["session"])
            except argparse.ArgumentTypeError:
                raise ValueError("unexpected session in device state") from None
            task = str(uuid4())
        else:
            epoch, task = args.session, args.task
    else:
        epoch, task = args.session, args.task
    path = f"{device_path}/sessions/{epoch}/tasks/{task}"
    print(f"device={args.device} session={epoch} task={task}", file=sys.stderr, flush=True)

    def operation(suffix="", method="GET", payload=None):
        data = call(path + suffix, method, payload)
        if not isinstance(data, dict) or (
                data.get("device"), data.get("session"), data.get("task")) != (args.device, epoch, task):
            raise ValueError("unexpected task identity in response")
        if data.get("state") not in TASK_STATES:
            raise ValueError("unexpected task state in response")
        return data

    if submitting:
        accepted = operation(method="PUT", payload={"prompt": prompt})
        if args.action == "submit":
            print(json.dumps(accepted, ensure_ascii=False))
            return 0
    elif args.action == "result":
        result = operation("/result")
        if result["state"] == "succeeded" and not isinstance(result.get("text"), str):
            raise ValueError("missing text in successful task result")
        print(json.dumps(result, ensure_ascii=False))
        return 0
    elif args.action == "cancel":
        print(json.dumps(operation("/cancel", "POST"), ensure_ascii=False))
        return 0
    cursor = args.after if args.action == "watch" else 0
    deadline = time.monotonic() + 150
    while time.monotonic() < deadline:
        page = operation("/events?after=" + str(cursor))
        if page["lost"]:
            print("Some older progress events expired. The final result is available separately.", file=sys.stderr)
        for event in page["events"]:
            print(json.dumps(event, ensure_ascii=False), file=sys.stderr, flush=True)
        cursor = page["next"]
        if page["more"]:
            continue
        if page["state"] in ("queued", "running"):
            time.sleep(.25)
            continue
        result = operation("/result")
        if result["state"] == "succeeded":
            print(result["text"])
            return 0
        print(result["state"], result.get("error", ""), file=sys.stderr)
        return 1
    raise ValueError("watch deadline reached; resume with the displayed session and task IDs")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--relay", default="http://127.0.0.1:9000")
    parser.add_argument("--device", help="device ID from the devices command")
    commands = parser.add_subparsers(dest="action", required=True)
    commands.add_parser("devices", help="print this account's device IDs as a JSON array")
    for action, help_text in (("run", "read one prompt from stdin, submit and watch"),
                              ("submit", "read one prompt from stdin and print the acknowledgement as JSON")):
        submit = commands.add_parser(action, help=help_text)
        submit.add_argument("--session", type=task_id, help="original device epoch for an idempotent retry")
        submit.add_argument("--task", type=task_id, help="original task ID for an idempotent retry")
    for action, help_text in (("watch", "watch progress and print the final text"),
                              ("cancel", "request cancellation"), ("result", "print one result snapshot as JSON")):
        sub = commands.add_parser(action, help=help_text)
        sub.add_argument("session", type=task_id)
        sub.add_argument("task", type=task_id)
        if action == "watch":
            sub.add_argument("--after", type=int, default=0, help="last event sequence already seen")
    args = parser.parse_args()
    if args.action in ("devices", "submit", "result"):
        # Machine-facing commands use UTF-8 even when invoked through a legacy code page.
        sys.stdout.reconfigure(encoding="utf-8")
        sys.stderr.reconfigure(encoding="utf-8")
    if args.action == "submit":
        # The server compares the exact prompt on an idempotent retry.
        sys.stdin.reconfigure(encoding="utf-8", errors="strict", newline="")
    if args.action != "devices" and args.device is None:
        parser.error("--device is required for task commands")
    if args.action == "devices" and args.device is not None:
        parser.error("devices lists all devices for this account; omit --device")
    if (args.action in ("run", "submit") and bool(args.session) != bool(args.task)) or getattr(args, "after", 0) < 0:
        parser.error("provide the original session and task together and a nonnegative cursor")
    try:
        return run(args)
    except HTTPError as error:
        print(f"HTTP {error.code}", file=sys.stderr)
    except HTTPException:
        print("Incomplete or invalid HTTP response", file=sys.stderr)
    except (URLError, OSError, ValueError, KeyError) as error:
        print(str(error), file=sys.stderr)
    return 1


if __name__ == "__main__":
    sys.exit(main())

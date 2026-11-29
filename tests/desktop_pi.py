"""Run the desktop client's HTTP implementation against two local Pi processes."""
import argparse
from contextlib import ExitStack
import json
import os
from pathlib import Path
import secrets
import subprocess
import tempfile

from task_checks import ROOT, Server, setup_device


def run(binary, root, upgrade=False):
    bindings = {"accounts": [], "devices": []}
    keys = {}
    fixtures = []
    with ExitStack() as cleanup:
        for device in ("desk", "studio"):
            account_key = "ACCOUNT_" + device.upper()
            device_key = "DEVICE_" + device.upper()
            keys[account_key] = secrets.token_urlsafe(32)
            keys[device_key] = secrets.token_urlsafe(32)
            # Keep the provider live while APT replaces the installed desktop.
            server = setup_device(cleanup, device, keys[device_key], root, str(binary), Server,
                                  hold_ms=105000 if upgrade else 30000)
            owner = device + "-owner"
            bindings["accounts"].append({"id": owner, "credentialEnv": account_key})
            bindings["devices"].append({"id": device, "owner": owner, "credentialEnv": device_key,
                                        "baseUrl": f"http://127.0.0.1:{server.port}"})
            fixtures.append({"device": device, "key": keys[account_key], "work": str(root / device)})
        config = root / "bindings.json"
        config.write_text(json.dumps(bindings))
        relay = Server("AccountRelay", [str(config), "0"], root, dict(os.environ, **keys))
        cleanup.callback(relay.close)
        value = {"origin": f"http://127.0.0.1:{relay.port}", "devices": fixtures}
        script = "desktop-upgrade.cjs" if upgrade else "desktop-pi.cjs"
        subprocess.run(["node", str(ROOT / "tests" / script)], input=json.dumps(value),
                       text=True, check=True, timeout=165 if upgrade else 100)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("pi", type=Path)
    parser.add_argument("--upgrade", action="store_true", help="check installed windows across a package upgrade")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="desktop-pi-") as temp:
        run(args.pi.absolute(), Path(temp), args.upgrade)

"""Check local prerequisites. Run the suggested commands from the repository root."""

import argparse
import json
import platform
import re
import shutil
import subprocess
import sys


PROFILES = ("client", "desktop-test", "backend-test")


def host():
    if sys.platform.startswith("linux"):
        return "wsl" if "microsoft" in platform.release().lower() else "linux"
    return {"win32": "windows", "darwin": "macos"}.get(sys.platform, "other")


def output(program, *args):
    """Keep version banners (including JVM option messages) out of the report."""
    executable = shutil.which(program)
    if executable:
        try:
            result = subprocess.run([executable, *args], stdin=subprocess.DEVNULL,
                                    stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=5)
            if result.returncode == 0:
                return result.stdout.decode("utf-8", errors="replace")
        except (OSError, subprocess.TimeoutExpired):
            pass
    return ""


def check(name, ok, detail):
    return {"name": name, "ok": ok, "detail": detail}


def version_check(program, args, pattern, minimum):
    match = re.search(pattern, output(program, *args), re.MULTILINE)
    if not match:
        return check(program, False, "missing or version unavailable")
    version = match.group(1)
    numbers = tuple(int(part) for part in version.split("."))
    return check(program, numbers >= minimum, version)


def inspect_profile(name, system):
    if name == "client":
        checks = [check("python", sys.version_info >= (3, 7), platform.python_version())]
        python = ("py -3" if shutil.which("py") else "python") if system == "windows" else "python3"
        command = python + " scripts/pi-task.py --help"
        remedy = "Use Python 3.7 or newer."
    elif name == "desktop-test":
        # Probe the APIs used by relay.cjs and its tests, including on non-Linux hosts.
        probe = ("[process.versions.node, typeof fetch === 'function' && "
                 "typeof AbortSignal.any === 'function' && typeof require('node:test') === 'function' && "
                 "typeof require('node:http').Server.prototype.closeAllConnections === 'function'].join(' ')")
        match = re.fullmatch(r"(\d+(?:\.\d+)+) (true|false)", output("node", "-p", probe).strip())
        checks = [check("node", bool(match and match[2] == "true"),
                        match[1] if match else "missing or test APIs unavailable")]
        command = "node --test desktop/test/relay.test.cjs"
        remedy = "Use Node 24, the version used by desktop CI."
    elif system not in ("linux", "wsl"):
        checks = [check("linux", False, "verify.sh requires Linux")]
        remedy = ("Run this check inside a Linux WSL distribution." if system == "windows"
                  else "Run this check on a Linux host or in a Linux VM.")
        return {"ready": False, "checks": checks, "next": remedy}
    else:
        checks = [
            version_check("java", ["-version"], r'^(?:openjdk|java) version "(\d+(?:\.\d+)*)', (17,)),
            version_check("javac", ["-version"], r"^javac (\d+(?:\.\d+)*)", (17,)),
            version_check("python3", ["--version"], r"^Python (\d+(?:\.\d+)*)", (3, 7)),
            version_check("bash", ["--version"], r"^GNU bash, [^\d\n]*(\d+(?:\.\d+)*)", (4,)),
        ]
        utilities = ("chmod", "curl", "dirname", "mkdir", "mktemp", "mv", "rm", "sed", "sha256sum", "timeout")
        missing = [tool for tool in utilities if not shutil.which(tool)]
        checks.append(check("tools", not missing, "missing: " + ", ".join(missing) if missing else "available"))
        for program in ("mv", "timeout"):
            gnu = "(GNU coreutils)" in output(program, "--version")
            checks.append(check(program, gnu, "GNU coreutils" if gnu else "GNU version unavailable"))
        command = "bash verify.sh"
        remedy = "Provide JDK 17+, Python 3.7+, Bash 4+, GNU coreutils, sed and curl on PATH."

    ready = all(item["ok"] for item in checks)
    return {"ready": ready, "checks": checks, "next": command if ready else remedy}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--profile", choices=PROFILES,
                        help="check one profile and exit 1 when unavailable; the overview exits 0")
    parser.add_argument("--json", action="store_true", help="emit a single JSON report")
    args = parser.parse_args(argv)
    system = host()
    names = (args.profile,) if args.profile else PROFILES
    profiles = {name: inspect_profile(name, system) for name in names}
    if args.json:
        print(json.dumps({"platform": system, "profiles": profiles}))
    else:
        print("Platform:", system)
        for name, report in profiles.items():
            print(name, "READY" if report["ready"] else "UNAVAILABLE")
            for item in report["checks"]:
                print(" ", "OK" if item["ok"] else "FAIL", item["name"], item["detail"])
            print("  Next:", report["next"])
    return int(bool(args.profile) and not profiles[args.profile]["ready"])


if __name__ == "__main__":
    sys.exit(main())

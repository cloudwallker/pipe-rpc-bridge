"""Offline checks for the command-line environment report."""
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch


ENTRY = Path(__file__).resolve().parents[1] / "scripts" / "doctor.py"
spec = importlib.util.spec_from_file_location("doctor", ENTRY)
doctor = importlib.util.module_from_spec(spec)
spec.loader.exec_module(doctor)


class DoctorTests(unittest.TestCase):
    def test_overview_and_selected_profile_exit_codes_with_tools_unavailable(self):
        with tempfile.TemporaryDirectory() as directory:
            def run(*args):
                return subprocess.run([sys.executable, str(ENTRY), "--json", *args], cwd=directory,
                                      env=dict(os.environ, PATH=directory), capture_output=True,
                                      text=True, timeout=10)

            overview = run()
            self.assertEqual(overview.returncode, 0, overview.stderr)
            profiles = json.loads(overview.stdout)["profiles"]
            self.assertEqual(set(profiles), {"client", "desktop-test", "backend-test"})
            self.assertTrue(profiles["client"]["ready"])
            self.assertFalse(profiles["desktop-test"]["ready"])
            self.assertNotIn(directory, overview.stdout)
            one = run("--profile", "desktop-test")
            self.assertEqual(one.returncode, 1, one.stderr)
            self.assertEqual(json.loads(one.stdout)["profiles"], {"desktop-test": profiles["desktop-test"]})
            self.assertEqual(run("--profile", "client").returncode, 0)
            self.assertEqual(run("--profile", "unknown").returncode, 2)

    def test_non_linux_backend_does_not_invoke_host_tools(self):
        with patch.object(doctor, "output", side_effect=AssertionError("unexpected invocation")):
            for system in ("macos", "windows"):
                report = doctor.inspect_profile("backend-test", system)
                self.assertFalse(report["ready"])
                self.assertFalse(report["checks"][0]["ok"])
                self.assertIn("Linux", report["next"])

    def test_jdk_version_checks_discard_unrelated_banner_text(self):
        for version, expected in (("1.8.0", False), ("17.0.1", True), ("25", True)):
            banner = 'VM options: local-only marker\nopenjdk version "' + version + '"\n'
            with patch.object(doctor, "output", return_value=banner):
                report = doctor.inspect_profile("backend-test", "linux")
            java = next(item for item in report["checks"] if item["name"] == "java")
            self.assertEqual(java, {"name": "java", "ok": expected, "detail": version})
            self.assertNotIn("local-only marker", json.dumps(report))

    def test_node_must_expose_required_apis(self):
        for banner, ready in (("24.15.0 true\n", True), ("24.15.0 false\n", False), ("", False)):
            with patch.object(doctor, "output", return_value=banner):
                report = doctor.inspect_profile("desktop-test", "macos")
            self.assertEqual(report["ready"], ready)


if __name__ == "__main__":
    unittest.main()

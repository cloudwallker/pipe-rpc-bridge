"""Check the offline context exporter and the bytes received by the task client."""
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from uuid import uuid4

from test_task_cli import relay


ROOT = Path(__file__).resolve().parents[1]
EXPORTER = ROOT / "scripts" / "project-context.py"
TOPICS = {
    "overview": "中继", "setup": "build.sh", "tasks": "result", "isolation": "429",
    "pipes": "stderr", "tools": "toolCallId", "cleanup": "systemd", "desktop": "书签",
    "packaging": "arm64", "signing": "InRelease", "diagnosis": "401", "verify": "verify-all.sh",
}


class ProjectContextTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.directory = directory.name
        self.env = dict(os.environ, PATH=self.directory, PYTHONIOENCODING="ascii")
        self.env.pop("PI_ACCOUNT_CREDENTIAL", None)

    def export(self, *args):
        return subprocess.run([sys.executable, str(EXPORTER), *args], cwd=self.directory, env=self.env,
                              stdin=subprocess.DEVNULL, capture_output=True, timeout=10)

    def test_catalog_and_excerpts_work_outside_checkout_without_git_or_credentials(self):
        listing = self.export("--list")
        self.assertEqual(listing.returncode, 0, listing.stderr)
        for topic, subject in TOPICS.items():
            with self.subTest(topic=topic):
                self.assertRegex(listing.stdout.decode("utf-8"), rf"\b{topic}\b")
                result = self.export(topic)
                self.assertEqual(result.returncode, 0, result.stderr)
                text = result.stdout.decode("utf-8")
                self.assertIn(subject, text)
                self.assertLessEqual(len(text.encode("utf-16-le")) // 2, 2048)
                self.assertNotIn(self.directory, text)
                source = re.search(r"^来源：\s*(docs/[\w./-]+\.md)$", text, re.MULTILINE)
                self.assertIsNotNone(source, "expected a repository-relative source reference")
                source_lines = (ROOT / source[1]).read_text(encoding="utf-8").splitlines()
                self.assertTrue(any(len(line) >= 32 and not line.startswith("#") and line[:32] in text
                                    for line in source_lines), "expected material from the referenced source")

    @unittest.skipUnless(shutil.which("node"), "desktop comparison requires Node.js")
    def test_desktop_and_cli_export_the_same_topics_and_text(self):
        catalog = json.loads(subprocess.check_output([
            "node", "-e",
            "process.stdout.write(JSON.stringify(require('./desktop/handbook.cjs').loadHandbook('./docs')))",
        ], cwd=ROOT, timeout=10))
        listing = self.export("--list")
        self.assertEqual(listing.returncode, 0, listing.stderr)
        self.assertEqual(listing.stdout.decode("utf-8").splitlines(),
                         [row["key"] + "\t" + row["title"] for row in catalog])
        for row in catalog:
            with self.subTest(topic=row["key"]):
                exported = self.export(row["key"])
                self.assertEqual(exported.returncode, 0, exported.stderr)
                self.assertEqual(exported.stdout, row["text"].encode("utf-8"))

    def test_exact_utf16_budget_includes_question_and_line_endings(self):
        prefix = "问题"
        base = self.export("pipes", "--question", prefix)
        self.assertEqual(base.returncode, 0, base.stderr)
        room = 2048 - len(base.stdout.decode("utf-8").encode("utf-16-le")) // 2
        self.assertGreater(room, 2)
        question = prefix + "🧪" * (room // 2) + "字" * (room % 2)
        limit = self.export("pipes", "--question", question)
        self.assertEqual(limit.returncode, 0, limit.stderr)
        text = limit.stdout.decode("utf-8")
        self.assertEqual(len(text.encode("utf-16-le")) // 2, 2048)
        self.assertIn(question, text)
        for args in (("pipes", "--question", question + "界"), ("missing-topic",)):
            with self.subTest(case=args[0]):
                invalid = self.export(*args)
                self.assertNotEqual(invalid.returncode, 0)
                self.assertEqual(invalid.stdout, b"")

    def test_catalog_budget_covers_the_question_separator_and_filters(self):
        listing = json.loads(self.export("--catalog-json").stdout)
        self.assertEqual({row["key"] for row in listing}, set(TOPICS))
        found = json.loads(self.export("--catalog-json", "--find", "pipes").stdout)
        self.assertEqual(found, [row for row in listing if row["key"] == "pipes"])
        room = found[0]["question_units"]
        self.assertGreater(room, 2)
        question = "🧪" + "字" * (room - 2)
        exact = self.export("pipes", "--budget", "--question", question)
        self.assertEqual(json.loads(exact.stdout)["remaining"], 0)
        self.assertEqual(json.loads(self.export("--search", "missing-xyz", "--catalog-json").stdout), [])
        self.assertEqual(self.export("pipes", "--catalog-json").returncode, 2)

    def test_search_combines_terms_within_the_same_topic(self):
        terms = ["verify", "VERIFY-ALL.SH"]
        matches = [set(self.export("--search", term).stdout.splitlines()) for term in terms]
        result = self.export("--search", terms[0], "--search", terms[1])
        self.assertEqual(result.returncode, 0)
        self.assertTrue(result.stdout)
        self.assertEqual(set(result.stdout.splitlines()), matches[0] & matches[1])
        self.assertEqual(self.export("--search", terms[0], "--search", " ").returncode, 2)

    def test_body_search_returns_only_matching_catalog_rows(self):
        query = "VERIFY-ALL.SH"
        self.assertFalse(self.export("--find", query).stdout)
        search = self.export("--search", query)
        self.assertEqual(search.returncode, 0, search.stderr)
        self.assertIn(b"verify\t", search.stdout)
        self.assertNotIn(query.lower().encode(), search.stdout.lower())
        catalog = self.export("--list").stdout.splitlines()
        self.assertTrue(all(line in catalog for line in search.stdout.splitlines()))
        self.assertFalse(self.export("--search", ".*never-present.*").stdout)
        for args in (("--search", " "), ("--search", query, "--list"),
                     ("--search", query, "--question-stdin")):
            self.assertEqual(self.export(*args).returncode, 2)

    def test_multiline_question_from_stdin_matches_argument_and_budget(self):
        def pipe(data, *options):
            return subprocess.run([sys.executable, str(EXPORTER), "tasks", "--question-stdin", *options],
                                  cwd=self.directory, env=self.env, input=data,
                                  capture_output=True, timeout=10)

        text = "检查 🌏\n第二行"
        data = (text + "\r\n").encode("utf-8-sig")
        for flags in ((), ("--budget",)):
            result = pipe(data, *flags)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(result.stdout, self.export("tasks", "--question", text, *flags).stdout)
        for body in (b"\xff", b"  ", b"n\x00ul", b"x" * 8000):
            result = pipe(body)
            self.assertEqual(result.returncode, 2)
            self.assertFalse(result.stdout)
        self.assertEqual(pipe(data, "--question", "extra").returncode, 2)

    def test_same_export_can_be_sent_unchanged_through_submit(self):
        args = ("tasks", "--question", "两个账号使用同一个任务 UUID 时，怎样核对结果？ 🌏")
        export = self.export(*args)
        self.assertEqual(export.returncode, 0, export.stderr)
        self.assertEqual(self.export(*args).stdout, export.stdout)
        prompt = export.stdout.decode("utf-8")
        self.assertIn(args[-1], prompt)

        session, task = str(uuid4()), str(uuid4())
        ref = {"device": "desk", "session": session, "task": task, "state": "queued"}
        with relay(lambda *unused: (202, ref)) as (cli, calls):
            result = cli("--device", "desk", "submit", "--session", session, "--task", task, prompt=prompt)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(json.loads(result.stdout), ref)
            path = f"/v1/devices/desk/sessions/{session}/tasks/{task}"
            self.assertEqual(calls, [("PUT", path, {"prompt": prompt})])


if __name__ == "__main__":
    unittest.main()

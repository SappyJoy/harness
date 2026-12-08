"""Type errors after edits: which files a call changed, the copies of the project, the
checks on them, and the hook that compares them."""

import json
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import unittest
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "scripts"
sys.path.insert(0, str(SCRIPTS))

import after_edit  # noqa: E402
import edits  # noqa: E402
import pycheck  # noqa: E402
import trees  # noqa: E402
import tscheck  # noqa: E402


def git(root: Path, *args: str) -> str:
    return subprocess.run(["git", "-C", str(root), *args], check=True, capture_output=True,
                          text=True).stdout


def make_repo(d: str, files: dict[str, str]) -> Path:
    root = Path(d) / "repo"
    root.mkdir()
    git(root, "init", "-q", "-b", "main")
    for rel, text in files.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text)
    git(root, "add", "-A")
    git(root, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "-m", "init")
    return root


def run_script(name: str, event: dict, env: dict) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, str(SCRIPTS / name)], input=json.dumps(event),
                          env={**os.environ, **env}, capture_output=True, text=True, timeout=60)


class EditsTest(unittest.TestCase):
    def test_changed_files_between_snapshots(self):
        with tempfile.TemporaryDirectory() as d:
            root = make_repo(d, {"a.py": "x = 1\n", "b.py": "y = 2\n"})
            (root / "a.py").write_text("x = 10\n")
            before = edits.snapshot(root)
            (root / "b.py").write_text("y = 20\n")
            (root / "c.py").write_text("z = 3\n")
            os.utime(root / "a.py", ns=(1, 1))
            self.assertEqual(edits.changed(before, edits.snapshot(root)), ["a.py", "b.py", "c.py"])
            self.assertEqual(edits.changed(before, before), [])
            self.assertEqual(sorted(edits.files(root)), ["a.py", "b.py", "c.py"])
            self.assertEqual(edits.git_root(root / "."), root.resolve())

    def test_outside_git(self):
        with tempfile.TemporaryDirectory() as d:
            self.assertIsNone(edits.git_root(Path(d)))


class PycheckTest(unittest.TestCase):
    def test_module_names(self):
        self.assertEqual(pycheck.module_names("src/odi/models/base.py"), {"base", "odi.models.base"})
        self.assertEqual(pycheck.module_names("pkg/__init__.py"), {"pkg"})

    def test_changed_names_from_a_diff(self):
        diff = ("--- a/m.py\n+++ b/m.py\n@@ -1 +1 @@\n-    calls: list = field()\n"
                "+    tool_calls: list = field()\n@@ -9 +9 @@\n-def timed(stats, started, finished):\n"
                "+def timed(stats, seconds):\n-    c.seconds = round(finished - started, 4)\n"
                "+    c.seconds = round(seconds, 4)\n-LIMIT = 3\n-    f(retries=2)\n+    f(tries=2)\n"
                "-    if x == y:\n")
        self.assertEqual(pycheck.changed_names(diff), {"calls", "timed", "LIMIT", "retries"})

    def test_a_signature_over_several_lines(self):
        old = ("class M:\n    def timed(\n        self,\n        started: float,\n"
               "        finished: float,\n    ) -> None:\n        print(finished - started)\n")
        new = ("class M:\n    def timed(\n        self,\n        seconds: float,\n"
               "    ) -> None:\n        print(seconds)\n")
        diff = ("diff --git a/m.py b/m.py\n--- a/m.py\n+++ b/m.py\n@@ -4,2 +4 @@\n"
                "-        started: float,\n-        finished: float,\n+        seconds: float,\n"
                "@@ -7 +6 @@\n-        print(finished - started)\n+        print(seconds)\n")
        self.assertEqual(pycheck.changed_names(diff, old, new), {"timed"})
        self.assertEqual(pycheck.changed_names(diff), {"started", "finished"})  # without the texts

    def test_diffs_and_texts_from_one_call_each(self):
        with tempfile.TemporaryDirectory() as d:
            root = make_repo(d, {"a.py": "x = 1\n", "b c.py": "y = 2\n"})
            (root / "a.py").write_text("x = 10\n")
            (root / "b c.py").write_text("y = 20\n")
            (root / "new.py").write_text("z = 3\n")
            diffs = pycheck.diffs_against_head(root, ["a.py", "b c.py"])
            self.assertEqual(sorted(diffs), ["a.py", "b c.py"])
            self.assertIn("+x = 10", diffs["a.py"])
            self.assertIn("+y = 20", diffs["b c.py"])
            self.assertEqual(pycheck.head_texts(root, ["a.py", "new.py", "b c.py"]),
                             {"a.py": "x = 1\n", "b c.py": "y = 2\n"})

    def test_dependents_import_or_mention(self):
        texts = {"src/odi/base.py": "class C: calls = 1\n",
                 "src/odi/user.py": "from odi.base import C\n",
                 "src/odi/other.py": "def f(c): return c.calls\n",
                 "src/odi/far.py": "x = 1\n"}
        self.assertEqual(pycheck.dependents(texts, ["src/odi/base.py"], {"calls"}),
                         ["src/odi/base.py", "src/odi/user.py", "src/odi/other.py"])

    def test_errors_from_basedpyright_json(self):
        with tempfile.TemporaryDirectory() as d:
            tree = Path(d)
            (tree / "a.py").write_text("")
            launcher = tree / "fake"
            report = {"generalDiagnostics": [
                {"file": str(tree / "a.py"), "severity": "error", "rule": "reportCallIssue",
                 "message": f"No parameter named \"calls\" in {tree}/a.py",
                 "range": {"start": {"line": 4}}},
                {"file": str(tree / "a.py"), "severity": "warning", "rule": "x", "message": "w"}]}
            launcher.write_text(f"#!/bin/sh\ncat <<'EOF'\n{json.dumps(report)}\nEOF\n")
            launcher.chmod(launcher.stat().st_mode | stat.S_IXUSR)
            found = pycheck.errors(tree, ["a.py", "gone.py"], launcher, None, 10)
            self.assertEqual(found, {"a.py": [(5, "reportCallIssue", 'No parameter named "calls" in a.py')],
                                     "gone.py": []})


class TscheckTest(unittest.TestCase):
    def test_projects_and_parse(self):
        tracked = ["demo/web/tsconfig.json", "packages/jev/tsconfig.json",
                   "packages/jev/tsconfig.build.json", "tsconfig.json", "node_modules/x/tsconfig.json"]
        self.assertEqual(tscheck.projects(tracked, []),
                         ["tsconfig.json", "demo/web/tsconfig.json", "packages/jev/tsconfig.json"])
        # the changed file's project first, the nearest of those first
        self.assertEqual(tscheck.projects(tracked, ["packages/jev/src/a.ts"]),
                         ["packages/jev/tsconfig.json", "tsconfig.json", "demo/web/tsconfig.json"])
        out = ("/t/demo/web/src/a.ts(99,7): error TS2339: Property 'atMs' does not exist on type "
               "'typeof import(\"/t/demo/web/src/e\")'.\n  continued\nFound 1 error.\n"
               "error TS5083: Cannot read file '/t/demo/base.json'.\n")
        self.assertEqual(tscheck.parse(out, Path("/t"), "demo/web/tsconfig.json"),
                         {"demo/web/src/a.ts": [(99, "TS2339", "Property 'atMs' does not exist on type "
                                                 "'typeof import(\"demo/web/src/e\")'.")],
                          "demo/web/tsconfig.json": [(0, "TS5083", "Cannot read file 'demo/base.json'.")]})
        self.assertTrue(tscheck.is_typescript("a.tsx"))
        self.assertTrue(tscheck.is_typescript("types.d.ts"))
        self.assertEqual(tscheck.files_of("web/tsconfig.json", ["web/a.ts", "b.ts", "web/c.py"]), ["web/a.ts"])

    def test_a_solution_style_config_checks_its_references(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            (root / "tsconfig.json").write_text(
                '{\n  // solution\n  "files": [],\n  "references": [{"path": "./tsconfig.app.json"},'
                ' {"path": "./tools"}]\n}\n')
            (root / "tsconfig.app.json").write_text("{}")
            (root / "tools").mkdir()
            (root / "tools" / "tsconfig.json").write_text("{}")
            self.assertEqual(tscheck.projects(["tsconfig.json"], ["src/a.ts"], root),
                             ["tsconfig.app.json", "tools/tsconfig.json"])


class TreesTest(unittest.TestCase):
    def test_head_and_live_copies(self):
        with tempfile.TemporaryDirectory() as d:
            root = make_repo(d, {"a.py": "x = 1\n", "web/package.json": "{}", "img.png": "x",
                                 "pkg/lib.ts": "export const a = 1\n"})
            (root / "web" / "node_modules" / "@scope").mkdir(parents=True)
            (root / "web" / "node_modules" / "@scope" / "lib").symlink_to("../../../pkg")
            (root / "web" / "node_modules" / "dep").mkdir()
            (root / "a.py").write_text("x = 2\n")
            (root / "new.py").write_text("y = 1\n")
            sha = trees.head_sha(root)
            head = trees.head_tree(root, sha, Path(d) / "cache")
            self.assertEqual((head / "a.py").read_text(), "x = 1\n")
            self.assertFalse((head / "img.png").exists())
            self.assertFalse((head / "new.py").exists())
            self.assertEqual(json.loads((head / "pyrightconfig.json").read_text()), trees.PYRIGHT_CONFIG)
            self.assertEqual(trees.head_tree(root, sha, Path(d) / "cache"), head)
            live = trees.live_tree(root, edits.files(root), Path(d) / "live")
            self.assertEqual((live / "a.py").read_text(), "x = 2\n")
            self.assertTrue((live / "new.py").exists())
            linked = live / "web" / "node_modules" / "@scope" / "lib"
            self.assertEqual(os.readlink(linked), "../../../pkg")
            self.assertEqual((linked / "lib.ts").resolve(), (live / "pkg" / "lib.ts").resolve())
            self.assertEqual(os.readlink(live / "web" / "node_modules" / "dep"),
                             str(root / "web" / "node_modules" / "dep"))

    def test_editable_installs_resolve_in_the_copy(self):
        with tempfile.TemporaryDirectory() as d:
            root = make_repo(d, {"packages/core/src/core/__init__.py": "", "a.py": "x = 1\n"})
            site = root / ".venv" / "lib" / "python3.12" / "site-packages"
            site.mkdir(parents=True)
            (site / "_core.pth").write_text(f"{root}/packages/core/src\n")
            (site / "_virtualenv.pth").write_text("import _virtualenv\n")
            (site / "other.pth").write_text("/usr/lib/elsewhere\n")
            head = trees.head_tree(root, trees.head_sha(root), Path(d) / "cache")
            self.assertEqual(json.loads((head / "pyrightconfig.json").read_text()),
                             {**trees.PYRIGHT_CONFIG, "extraPaths": ["packages/core/src"]})

    def test_a_commit_git_cant_read(self):
        with tempfile.TemporaryDirectory() as d:
            root = make_repo(d, {"a.py": "x = 1\n"})
            with self.assertRaises(OSError):
                trees.head_tree(root, "0" * 40, Path(d) / "cache")
            self.assertEqual(list((Path(d) / "cache").iterdir()), [])

    def test_prune_keeps_the_latest(self):
        with tempfile.TemporaryDirectory() as d:
            cache = Path(d)
            for i, name in enumerate(("old", "mid", "new")):
                (cache / name).mkdir()
                (cache / name / trees.READY).touch()
                os.utime(cache / name / trees.READY, (i, i))
            trees.prune(cache, 2)
            self.assertEqual(sorted(p.name for p in cache.iterdir()), ["mid", "new"])


class AfterEditTest(unittest.TestCase):
    def test_only_new_errors_count(self):
        before = {"a.py": [(3, "r", "old")]}
        after = {"a.py": [(4, "r", "old"), (9, "r", "old"), (5, "r2", "new")], "b.py": [(1, "r", "x")]}
        self.assertEqual(after_edit.new_errors(before, after, Counter()),
                         [("a.py", 4, "r", "old"), ("a.py", 5, "r2", "new"), ("b.py", 1, "r", "x")])
        self.assertEqual(after_edit.new_errors(before, after, Counter({("b.py", "r", "x"): 1, ("a.py", "r2", "new"): 1,
                                                                       ("a.py", "r", "old"): 1})), [])

    def test_a_fixed_error_leaves_the_count(self):
        reported = Counter({("a.py", "r", "m"): 2, ("far.py", "r", "m"): 1})
        after = {"a.py": [(1, "r", "m")]}  # one of two fixed; far.py wasn't checked
        self.assertEqual(after_edit.still_there(reported, {}, after),
                         Counter({("a.py", "r", "m"): 1, ("far.py", "r", "m"): 1}))
        self.assertEqual(after_edit.still_there(reported, {}, {"a.py": []}), Counter({("far.py", "r", "m"): 1}))

    def test_note_is_short(self):
        text = after_edit.note([("a.py", i, "r", f"m{i}") for i in range(14)])
        self.assertIn("14 new errors", text)
        self.assertIn("and 4 more", text)
        self.assertEqual(text.count("\n- "), 11)
        self.assertIn("- a.py:1:  [r]", after_edit.note([("a.py", 1, "r", "")]))  # no IndexError

    def fake_plugin(self, d: str) -> Path:
        """A plugin root whose launcher stands in for basedpyright: an error for each
        checked file that says BROKEN."""
        plugin = Path(d) / "plugin"
        (plugin / "libexec").mkdir(parents=True)
        launcher = plugin / "libexec" / "mason"
        launcher.write_text(
            "#!/usr/bin/env python3\nimport json, sys, os\n"
            "files = [a for a in sys.argv[1:] if a.endswith('.py')]\n"
            "diags = [{'file': os.path.abspath(f), 'severity': 'error', 'rule': 'reportX',\n"
            "          'message': 'broken use', 'range': {'start': {'line': 0}}}\n"
            "         for f in files if 'BROKEN' in open(f).read()]\n"
            "print(json.dumps({'generalDiagnostics': diags}))\n")
        launcher.chmod(launcher.stat().st_mode | stat.S_IXUSR)
        return plugin

    def test_hook_reports_a_broken_dependent_once(self):
        with tempfile.TemporaryDirectory() as d:
            root = make_repo(d, {"pkg/base.py": "class C:\n    calls = 1\n",
                                 "pkg/user.py": "from pkg.base import C\nprint(C.calls)\n",
                                 "pkg/old.py": "BROKEN before the edit\n"})
            env = {"PLUGIN_ROOT": str(self.fake_plugin(d)), "PLUGIN_DATA": f"{d}/data",
                   "MASON_LSP_AFTER_EDIT": "1"}

            def call(tool_use_id, change, response=""):
                after = "PostToolUse"
                event = {"tool_name": "Bash", "tool_use_id": tool_use_id, "session_id": "s1", "cwd": str(root)}
                pre = run_script("after_edit.py", {**event, "hook_event_name": "PreToolUse"}, env)
                self.assertEqual(pre.stdout, "", pre.stderr)
                change()
                post = run_script("after_edit.py", {**event, "hook_event_name": after, "tool_response": response}, env)
                self.assertEqual(post.returncode, 0, post.stderr)
                if post.stdout:
                    self.assertEqual(json.loads(post.stdout)["hookSpecificOutput"]["hookEventName"], after)
                return post.stdout

            out = call("t1", lambda: (root / "pkg/base.py").write_text("class C:\n    tool_calls = 1\n"
                                                                        "# BROKEN on purpose\n"))
            # the edited file's own new error; user.py has no BROKEN, old.py's error isn't new
            context = json.loads(out)["hookSpecificOutput"]["additionalContext"]
            self.assertIn("pkg/base.py:1: broken use [reportX]", context)
            self.assertNotIn("old.py", context)
            out = call("t2", lambda: (root / "pkg/user.py").write_text("BROKEN\n"))
            self.assertIn("pkg/user.py", out)
            self.assertNotIn("pkg/base.py", out)  # reported already
            self.assertEqual(call("t3", lambda: None), "")  # nothing changed
            # a command that changed files and then failed (sed -i … && pytest)
            out = call("t4", lambda: (root / "pkg/user.py").write_text("print(1)\n"), "Process exited with code 1")
            self.assertEqual(out, "")  # user.py fixed
            out = call("t5", lambda: (root / "pkg/user.py").write_text("BROKEN again\n"), "Process exited with code 1")
            self.assertIn("pkg/user.py", out)  # broken again: reported again
            off = run_script("after_edit.py", {"hook_event_name": "PreToolUse", "cwd": str(root)},
                             {**env, "MASON_LSP_AFTER_EDIT": "0"})
            self.assertEqual((off.returncode, off.stdout), (0, ""), off.stderr)

    def test_prune_drops_old_snapshots_and_copies(self):
        with tempfile.TemporaryDirectory() as d:
            folder = Path(d)
            for rel in ("pending/old.json", "pending/new.json"):
                (folder / rel).parent.mkdir(parents=True, exist_ok=True)
                (folder / rel).write_text("{}")
            for rel in ("head/old", "head/new", "results/old", "live/live-old", "live/live-new",
                        "head/new/.tmp-old"):
                (folder / rel).mkdir(parents=True)
            now = 10 * after_edit.STALE_AFTER_S
            for rel in ("pending/old.json", "head/old", "results/old"):
                os.utime(folder / rel, (0, 0))
            for rel in ("live/live-old", "head/new/.tmp-old"):
                os.utime(folder / rel, (now - after_edit.LEFTOVER_AFTER_S - 10,) * 2)
            for rel in ("pending/new.json", "head/new", "live/live-new"):
                os.utime(folder / rel, (now,) * 2)
            after_edit._prune(folder, now)
            left = sorted(str(p.relative_to(folder)) for p in folder.glob("**/*"))
            self.assertEqual(left, ["head", "head/new", "live", "live/live-new", "pending", "pending/new.json",
                                    "results"])

    def test_hook_is_quiet_outside_git(self):
        with tempfile.TemporaryDirectory() as d:
            env = {"PLUGIN_DATA": f"{d}/data", "MASON_LSP_AFTER_EDIT": "1"}
            event = {"tool_name": "Bash", "tool_use_id": "t", "session_id": "s", "cwd": d}
            for name in ("PreToolUse", "PostToolUse"):
                done = run_script("after_edit.py", {**event, "hook_event_name": name}, env)
                self.assertEqual((done.returncode, done.stdout), (0, ""), done.stderr)
        shutil.rmtree(Path(d), ignore_errors=True)


if __name__ == "__main__":
    unittest.main()

import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

PLUGIN_ROOT = Path(__file__).resolve().parents[1]
SKILLS_DIR = PLUGIN_ROOT / "skills"
SCRIPTS_DIR = PLUGIN_ROOT / "scripts"
PREFS_AGENTS = PLUGIN_ROOT.parent / "preferences" / "rules" / "AGENTS.md"

MILESTONE_SKILL = SKILLS_DIR / "milestone" / "SKILL.md"
GATE_SKILL = SKILLS_DIR / "gate" / "SKILL.md"
LAYOUT_SKILL = SKILLS_DIR / "layout" / "SKILL.md"
ROADMAP_SKILL = SKILLS_DIR / "roadmap" / "SKILL.md"

sys.path.insert(0, str(SCRIPTS_DIR))
import suites  # noqa: E402


def git(root: Path, *args: str) -> str:
    r = subprocess.run(
        ["git", "-C", str(root), "-c", "user.name=Test", "-c", "user.email=t@t", *args],
        check=True,
        capture_output=True,
        text=True,
    )
    return r.stdout.strip()


class CommitAndSquashMergeContractTest(unittest.TestCase):
    def test_milestone_drops_ceremony_commits_and_squash_merges(self):
        text = MILESTONE_SKILL.read_text(encoding="utf-8")
        self.assertIn("no standalone `start M<n>` commit", text)
        self.assertIn("no standalone\n   `plan checks` commit", text)
        self.assertIn("never make a standalone commit\n  just to tick Plan boxes", text)
        self.assertIn("standalone `docs(map)` commit", text)
        self.assertIn("git merge --squash", text)
        self.assertIn("git branch -D", text)
        self.assertNotIn("fast-forward when its history is linear", text)
        self.assertIn("git log -1 --diff-filter=A --format=%H main -- <files>", text)

    def test_layout_and_gate_align_on_checkpoint_commits_and_squash_merge(self):
        layout = LAYOUT_SKILL.read_text(encoding="utf-8")
        self.assertIn("## Commits", layout)
        self.assertIn("drop standalone ceremony commits", layout)
        self.assertIn("squash-merge", layout)
        self.assertIn("git merge --squash", layout)
        self.assertIn("git branch -D", layout)

        gate = GATE_SKILL.read_text(encoding="utf-8")
        self.assertIn("squash-merge", gate)
        self.assertIn("git merge --squash", gate)
        self.assertIn("git branch -D", gate)
        self.assertNotIn("the way the project usually merges", gate)

    def test_preferences_relaxes_commits_and_removes_gate_stop_contradiction(self):
        prefs = PREFS_AGENTS.read_text(encoding="utf-8")
        self.assertIn("Commit at meaningful checkpoints", prefs)
        self.assertIn("no ceremony or bookkeeping commits", prefs)
        self.assertIn("squash-merge finished milestones", prefs)
        self.assertIn("`-D` after `--squash`", prefs)
        self.assertNotIn("unless it is a 🚦 gate; at a gate, stop with REVIEW.md", prefs)


class ContinuousAsyncGatesContractTest(unittest.TestCase):
    def test_layout_decouples_after_from_review_and_defines_wait_for(self):
        layout = LAYOUT_SKILL.read_text(encoding="utf-8")
        self.assertIn("**Dependencies (`After:` vs `Wait-for:`).**", layout)
        self.assertIn("`After: M<k>[, M<j>]` (merge-order only)", layout)
        self.assertIn("`Wait-for: M<k>[, M<j>]` (review-approval block, rare)", layout)
        self.assertIn("Wait-for: M<n>[, M<k>]", layout)
        # Old implicit Result-file blocking must be removed.
        self.assertNotIn("**Depends.**", layout)
        self.assertNotIn("when the gate's Result names a file, format or command", layout)

    def test_milestone_and_roadmap_follow_async_gates(self):
        milestone = MILESTONE_SKILL.read_text(encoding="utf-8")
        self.assertIn("Unaccepted\nreviews in REVIEW.md don't stop you", milestone)
        self.assertIn("`After:` is already merged to `main`", milestone)
        self.assertIn("`Wait-for:` is both merged and no longer waiting in REVIEW.md", milestone)

        roadmap = ROADMAP_SKILL.read_text(encoding="utf-8")
        self.assertIn("merge-order only", roadmap)
        self.assertIn("Wait-for: M<k>", roadmap)
        self.assertNotIn("leave it out when it doesn't, so it\n   can go on while that gate's review waits", roadmap)

    def test_gate_documents_stacked_composed_review_md(self):
        gate = GATE_SKILL.read_text(encoding="utf-8")
        self.assertIn("composed, stacked file", gate)
        self.assertIn("separated by `---`", gate)
        self.assertIn("# Reviews waiting", gate)
        self.assertIn("nothing is blocked", gate)
        self.assertIn("Wait-for:", gate)


class SquashMergeAndSuitesIntegrationTest(unittest.TestCase):
    def test_squash_merge_preserves_suites_verification_and_archive_base_lookup(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            git(root, "init", "-b", "main")
            (root / ".agent" / "milestones").mkdir(parents=True)
            (root / ".agent" / "archive").mkdir()
            (root / ".agent" / "README.md").write_text("milestone-flow\n", encoding="utf-8")
            (root / "ROADMAP.md").write_text("# App\n\n## Next\n\n- [ ] M1 🚦 Gate\n- [ ] M2 Next\n", encoding="utf-8")
            (root / ".agent" / "milestones" / "M1-gate.md").write_text(
                "# M1 🚦 Gate\n\nStatus: planned\nBranch: feat/m1\n\n## Goal\n\nGate test.\n\n## Plan\n\n- [ ] build\n",
                encoding="utf-8",
            )
            (root / ".agent" / "milestones" / "M2-next.md").write_text(
                "# M2 Next\n\nStatus: planned\nBranch: feat/m2\nAfter: M1\n",
                encoding="utf-8",
            )
            git(root, "add", "-A")
            git(root, "commit", "-qm", "init")
            init_count = int(git(root, "rev-list", "--count", "main"))

            # M1 branch: Start updates stay uncommitted until checkpoint commit (no ceremony commit).
            git(root, "checkout", "-qb", "feat/m1")
            (root / "ROADMAP.md").write_text("# App\n\n## Now\n\nRunning M1.\n\n## Next\n\n- [ ] M1 🚦 Gate\n- [ ] M2 Next\n", encoding="utf-8")
            (root / "app.py").write_text("VALUE = 1\n", encoding="utf-8")
            (root / ".agent" / "milestones" / "M1-gate.md").write_text(
                "# M1 🚦 Gate\n\nStatus: active\nBranch: feat/m1\n\n## Goal\n\nGate test.\n\n## Plan\n\n- [x] build\n",
                encoding="utf-8",
            )
            git(root, "add", "-A")
            git(root, "commit", "-qm", "feat(app): implement M1")

            # suites.py records branch code commit cleanly.
            self.assertEqual(suites.main_in(root, [sys.executable, "-c", "pass"]), 0)
            self.assertTrue(suites.passed(root))

            # Finish commits docs/book/archive/REVIEW.md once on branch; suites record stays valid.
            (root / "book" / "assets").mkdir(parents=True)
            (root / "book" / "assets" / "hero.png").write_bytes(b"\x89PNG\r\n\x1a\n")
            (root / "book" / "posts").mkdir(parents=True)
            (root / "book" / "posts" / "001-intro.md").write_text("# Intro\n", encoding="utf-8")
            (root / ".agent" / "milestones" / "M1-gate.md").write_text(
                "# M1 🚦 Gate\n\nStatus: done\nBranch: feat/m1\n\n## Goal\n\nGate test.\n\n## Plan\n\n- [x] build\n",
                encoding="utf-8",
            )
            git(root, "mv", ".agent/milestones/M1-gate.md", ".agent/archive/M1-gate.md")
            (root / "REVIEW.md").write_text("# Review: M1 🚦 Gate\n", encoding="utf-8")
            git(root, "add", "-A")
            git(root, "commit", "-qm", "docs(review): M1 waits")
            self.assertTrue(suites.passed(root))

            # Squash-merge M1 onto main -> exactly 1 new commit on main, branch deleted.
            git(root, "checkout", "-q", "main")
            git(root, "merge", "--squash", "feat/m1")
            git(root, "commit", "-qm", "feat(app): M1 gate")
            git(root, "branch", "-D", "feat/m1")
            m1_squash = git(root, "rev-parse", "main")
            self.assertEqual(int(git(root, "rev-list", "--count", "main")), init_count + 1)

            # Accept M1 later on main (edits archived M1 file and removes REVIEW.md).
            (root / ".agent" / "archive" / "M1-gate.md").write_text(
                "# M1 🚦 Gate\n\nStatus: done\n\n## Review\n\nAccepted.\n", encoding="utf-8"
            )
            git(root, "rm", "-q", "REVIEW.md")
            git(root, "add", "-A")
            git(root, "commit", "-qm", "docs(review): accept M1")

            # M2 runs and squash-merges -> 1 commit on main.
            git(root, "checkout", "-qb", "feat/m2")
            (root / "app2.py").write_text("VALUE = 2\n", encoding="utf-8")
            git(root, "mv", ".agent/milestones/M2-next.md", ".agent/archive/M2-next.md")
            git(root, "add", "-A")
            git(root, "commit", "-qm", "feat(app2): implement M2")
            git(root, "checkout", "-q", "main")
            git(root, "merge", "--squash", "feat/m2")
            git(root, "commit", "-qm", "feat(app2): M2 next")
            git(root, "branch", "-D", "feat/m2")

            # <base> lookup on main still finds M1's squash-merge commit and diffs M2 cleanly.
            base = git(
                root,
                "log",
                "-1",
                "--diff-filter=A",
                "--format=%H",
                "main",
                "--",
                ".agent/archive/M1-gate.md",
            )
            self.assertEqual(base, m1_squash)
            changed = set(git(root, "diff", "--name-only", f"{base}..main").splitlines())
            self.assertIn("app2.py", changed)
            self.assertIn(".agent/archive/M2-next.md", changed)


if __name__ == "__main__":
    unittest.main()

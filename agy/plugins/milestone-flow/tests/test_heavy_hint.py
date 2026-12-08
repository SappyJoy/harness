import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "heavy_hint.py"


def run(event, with_heavy=True, with_gpu=True, subagents=None):
    with tempfile.TemporaryDirectory() as tmp:
        home, bin_ = Path(tmp) / "home", Path(tmp) / "bin"
        bin_.mkdir()
        if with_heavy:
            (home / ".local" / "bin").mkdir(parents=True)
            (home / ".local" / "bin" / "heavy").write_text("#!/bin/sh\n")
        if with_gpu:
            (bin_ / "nvidia-smi").write_text("#!/bin/sh\n")
            (bin_ / "nvidia-smi").chmod(0o755)
        brain = home / ".gemini" / "antigravity-cli" / "brain"
        for parent_id, child_id, type_name in subagents or []:
            sub_dir = brain / parent_id / ".system_generated" / "subagents"
            sub_dir.mkdir(parents=True, exist_ok=True)
            (sub_dir / f"{child_id}.json").write_text(
                json.dumps({"subagentDescriptor": {"typeName": type_name}}),
                encoding="utf-8",
            )
        ev = dict(event)
        if "conversationId" in ev and "artifactDirectoryPath" not in ev and subagents:
            ev["artifactDirectoryPath"] = str(brain / ev["conversationId"])
        env = {**os.environ, "HOME": str(home), "PATH": str(bin_), "MILESTONE_FLOW_SUBAGENT_ROLE": ""}
        p = subprocess.run([sys.executable, str(SCRIPT)], input=json.dumps(ev), capture_output=True, text=True, env=env)
    if not p.stdout:
        return None
    return json.loads(p.stdout)["injectSteps"][0]["systemMessage"]["systemMessage"]


class HeavyHintTest(unittest.TestCase):
    def test_a_session_on_a_gpu_machine_with_heavy_is_told_to_use_it(self):
        text = run({"hookEventName": "SessionStart", "conversationId": "c1", "rootConversationId": "c1"})
        self.assertIn("heavy -g", text)
        self.assertIn("WaitMsBeforeAsync", text)
        self.assertIn("check the `fleet` skill for other GPU machines", text)

    def test_injects_for_self_worker_and_skips_readonly_research_subagents(self):
        tree = [
            ("root-1", "sub-self", "self"),
            ("root-1", "sub-research", "research"),
            ("root-1", "sub-think", "think-context"),
            ("sub-self", "sub-reviewer", "milestone-reviewer"),
        ]
        # Native `self` execution worker still receives heavy hint
        text_self = run(
            {"hookEventName": "SessionStart", "conversationId": "sub-self", "rootConversationId": "root-1"},
            subagents=tree,
        )
        self.assertIsNotNone(text_self)
        self.assertIn("heavy -g", text_self)

        # Read-only / research / depth-2 reviewer subagents receive 0 bytes
        for cid in ("sub-research", "sub-think", "sub-reviewer", "unknown-sub"):
            self.assertIsNone(
                run(
                    {"hookEventName": "SessionStart", "conversationId": cid, "rootConversationId": "root-1"},
                    subagents=tree,
                ),
                f"{cid} should be skipped",
            )

    def test_silent_without_heavy_or_without_a_gpu(self):
        self.assertIsNone(run({"hookEventName": "SessionStart"}, with_heavy=False))
        self.assertIsNone(run({"hookEventName": "SessionStart"}, with_gpu=False))

    def test_silent_for_other_events_and_bad_input(self):
        self.assertIsNone(run({"hookEventName": "PostToolUse"}))


if __name__ == "__main__":
    unittest.main()

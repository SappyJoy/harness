import json
import subprocess
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import fake  # noqa: E402

NOTE = fake.SCRIPTS / "note.py"


def note(event="SessionStart", payload=None, subagents=None, **kw):
    with fake.Sandbox(**kw) as box:
        brain = Path(box.env["HOME"]) / ".gemini" / "antigravity-cli" / "brain"
        for parent_id, child_id, type_name in subagents or []:
            sub_dir = brain / parent_id / ".system_generated" / "subagents"
            sub_dir.mkdir(parents=True, exist_ok=True)
            (sub_dir / f"{child_id}.json").write_text(
                json.dumps({"subagentDescriptor": {"typeName": type_name}}),
                encoding="utf-8",
            )
        ev = {"hookEventName": event, **(payload or {})}
        if "conversationId" in ev and "artifactDirectoryPath" not in ev and subagents:
            ev["artifactDirectoryPath"] = str(brain / ev["conversationId"])
        env = {**box.env, "MILESTONE_FLOW_SUBAGENT_ROLE": ""}
        p = subprocess.run(
            [sys.executable, str(NOTE)],
            input=json.dumps(ev),
            capture_output=True,
            text=True,
            env=env,
        )
    if not p.stdout:
        return None
    data = json.loads(p.stdout)
    return data["injectSteps"][0]["systemMessage"]["systemMessage"]


class NoteTest(unittest.TestCase):
    def test_unconfigured_emits_clean_setup_prompt_without_error(self):
        text = note(fleet=None)
        self.assertIn("~/.config/fleet/fleet.toml", text)
        self.assertIn("fleet.toml.example", text)
        for bad in ("can't be read", "Traceback", "FileNotFoundError", "not in the fleet list"):
            self.assertNotIn(bad, text)

    def test_the_laptop_is_told_who_it_is_and_when_to_send_work_to_the_box(self):
        text = note(hostname="laptop-host")
        self.assertIn("this machine is `laptop`", text)
        self.assertIn("- `gpu-box`: 2x GPU 16 GB, 128 GB RAM, shared team server. Use it for any GPU job.", text)
        self.assertIn("Ways, first that's up: `ssh gpu-jump` (commands only, no files), `ssh gpu-direct` (files ok).", text)
        self.assertIn("Way: `ssh user@192.0.2.10` (files ok).", text)
        self.assertIn("fleet.py status", text)
        self.assertIn("House rules: one GPU at a time", text)
        self.assertNotIn("- `laptop`", text)

    def test_the_lan_node_says_what_it_serves_and_its_rules(self):
        text = note(hostname="LAN-NODE-PC")
        self.assertIn("this machine is `lan-node`", text)
        self.assertIn("It serves model-api on port 9000, planner-api on port 9001.", text)
        self.assertIn("Its rules: ask before installing anything.", text)
        self.assertIn("- `laptop`", text)

    def test_a_machine_not_in_the_list_says_so_and_how_to_add_it(self):
        text = note(hostname="newbox")
        self.assertIn("(hostname `newbox`) is not in the fleet list", text)
        self.assertIn("If it is `jump` or `mac-mini`, add \"newbox\" to that entry's hostnames", text)
        self.assertIn('hostnames = ["newbox"]', text)
        self.assertIn("- `gpu-box`", text)

    def test_a_broken_list_is_said_not_hidden(self):
        self.assertIn("can't be read", note(fleet="[machines.x\n"))

    def test_silent_for_other_events(self):
        self.assertIsNone(note("PostToolUse"))

    def test_injects_for_top_level_and_self_skips_readonly_subagents(self):
        tree = [
            ("root-1", "sub-self", "self"),
            ("root-1", "sub-research", "research"),
            ("root-1", "sub-think", "think-research"),
            ("sub-self", "sub-reviewer", "milestone-reviewer"),
        ]
        top = note(
            hostname="laptop-host",
            payload={"conversationId": "root-1", "rootConversationId": "root-1"},
            subagents=tree,
        )
        self.assertIn("this machine is `laptop`", top)
        self_sub = note(
            hostname="laptop-host",
            payload={"conversationId": "sub-self", "rootConversationId": "root-1"},
            subagents=tree,
        )
        self.assertIn("this machine is `laptop`", self_sub)
        for cid in ("sub-research", "sub-think", "sub-reviewer", "unknown-sub"):
            self.assertIsNone(
                note(
                    hostname="laptop-host",
                    payload={"conversationId": cid, "rootConversationId": "root-1"},
                    subagents=tree,
                ),
                f"{cid} should be skipped",
            )


if __name__ == "__main__":
    unittest.main()

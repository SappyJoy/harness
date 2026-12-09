import json
import subprocess
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import fake  # noqa: E402

NOTE = fake.SCRIPTS / "note.py"


def note(event="SessionStart", extra=None, **kw):
    payload = {"hook_event_name": event}
    if extra:
        payload.update(extra)
    with fake.Sandbox(**kw) as box:
        p = subprocess.run([sys.executable, str(NOTE)], input=json.dumps(payload),
                           capture_output=True, text=True, env=box.env)
    return json.loads(p.stdout)["hookSpecificOutput"] if p.stdout else None


class NoteTest(unittest.TestCase):
    def test_unconfigured_emits_clean_setup_prompt_without_error(self):
        out = note(fleet=None)
        text = out["additionalContext"]
        self.assertEqual(out["hookEventName"], "SessionStart")
        self.assertIn("~/.config/fleet/fleet.toml", text)
        self.assertIn("fleet.toml.example", text)
        for bad in ("can't be read", "Traceback", "FileNotFoundError", "not in the fleet list"):
            self.assertNotIn(bad, text)

    def test_the_laptop_is_told_who_it_is_and_when_to_send_work_to_the_box(self):
        out = note(hostname="laptop-host")
        text = out["additionalContext"]
        self.assertEqual(out["hookEventName"], "SessionStart")
        self.assertIn("this machine is `laptop`", text)
        self.assertIn("- `gpu-box`: 2x GPU 16 GB, 128 GB RAM, shared team server. Use it for any GPU job.", text)
        self.assertIn("Ways, first that's up: `ssh gpu-jump` (commands only, no files), `ssh gpu-direct` (files ok).", text)
        self.assertIn("Way: `ssh user@192.0.2.10` (files ok).", text)
        self.assertIn("fleet.py status", text)
        self.assertIn("House rules: one GPU at a time", text)
        self.assertNotIn("- `laptop`", text)

    def test_the_lan_node_says_what_it_serves_and_its_rules(self):
        text = note(hostname="LAN-NODE-PC")["additionalContext"]
        self.assertIn("this machine is `lan-node`", text)
        self.assertIn("It serves model-api on port 9000, planner-api on port 9001.", text)
        self.assertIn("Its rules: ask before installing anything.", text)
        self.assertIn("- `laptop`", text)

    def test_a_machine_not_in_the_list_says_so_and_how_to_add_it(self):
        text = note(hostname="newbox")["additionalContext"]
        self.assertIn("(hostname `newbox`) is not in the fleet list", text)
        self.assertIn("If it is `jump` or `mac-mini`, add \"newbox\" to that entry's hostnames", text)
        self.assertIn('hostnames = ["newbox"]', text)
        self.assertIn("- `gpu-box`", text)

    def test_a_runner_gets_the_note_too(self):
        self.assertEqual(note("SubagentStart")["hookEventName"], "SubagentStart")
        self.assertEqual(
            note("SubagentStart", extra={"agent_type": "milestone-runner"})["hookEventName"],
            "SubagentStart",
        )

    def test_skips_readonly_and_research_subagents(self):
        for role in ("milestone-evaluator", "milestone-reviewer", "think-context", "think-research", "research", "explorer"):
            self.assertIsNone(note("SubagentStart", extra={"agent_type": role}), f"should skip {role}")

    def test_a_broken_list_is_said_not_hidden(self):
        self.assertIn("can't be read", note(fleet="[machines.x\n")["additionalContext"])

    def test_silent_for_other_events(self):
        self.assertIsNone(note("PostToolUse"))


if __name__ == "__main__":
    unittest.main()

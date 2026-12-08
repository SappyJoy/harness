import json
import subprocess
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import fake  # noqa: E402
import fleet_list  # noqa: E402
import guard  # noqa: E402

HOSTS = {
    "jump": {"G": {"hostname": "203.0.113.7"}},
    "gpu-jump": {"G": {"hostname": "localhost", "port": 22031, "proxyjump": "jump-relay"}},
    "jump-relay": {"G": {"hostname": "203.0.113.7", "port": 22}},
    "gpu-direct": {"G": {"hostname": "localhost", "port": 22022, "proxyjump": "direct-relay"}},
    "direct-relay": {"G": {"hostname": "198.51.100.9", "port": 8443}},
    "relay-alias": {"G": {"hostname": "203.0.113.7"}},
    "box-via-jump": {"G": {"hostname": "192.0.2.23", "proxycommand": "ssh root@203.0.113.7 nc %h %p"}},
    "other-through": {"G": {"hostname": "192.0.2.5", "proxyjump": "relay-alias"}},
}


def refusal(command):
    guard.resolved.cache_clear()
    with fake.Sandbox(HOSTS):
        return guard.refusal(fleet_list.load(), command)


class GuardTest(unittest.TestCase):
    def test_copies_over_a_way_with_no_files_are_refused_with_the_way_that_may(self):
        for command in ("scp big.bin gpu-jump:/data/", "rsync -a --partial out/ user@gpu-jump:out/",
                        "sftp gpu-jump", "scp gpu-jump:/data/w.bin ."):
            why = refusal(command)
            self.assertIn("goes over `gpu-jump` (the jump host)", why, command)
            self.assertIn("copy to `gpu-box` over `gpu-direct`", why, command)

    def test_the_jump_host_is_known_by_its_address_and_by_any_alias_that_reaches_it(self):
        for command in ("scp f root@203.0.113.7:/tmp/", "scp f relay-alias:", "rsync -a f scp://jump/x"):
            why = refusal(command)
            self.assertIn("goes over `jump`", why, command)
            self.assertIn("No way to `jump` may carry files.", why, command)

    def test_a_copy_that_jumps_through_the_jump_host_is_refused(self):
        for command in ("scp -J jump f gpu-direct:", "scp -o ProxyJump=jump f gpu-direct:",
                        'rsync -av -e "ssh -J jump" f gpu-direct:/x', "rsync -a --rsh='ssh -oProxyJump=jump' f gpu-direct:x",
                        "scp f box-via-jump:", "scp f other-through:"):
            self.assertTrue(refusal(command), command)

    def test_copies_over_a_way_for_files_and_other_commands_go_through(self):
        for command in ("scp f gpu-direct:/data/", "rsync -a ./a:b/ /tmp/x", "echo scp gpu-jump:x",
                        "ssh gpu-jump nvidia-smi", "cp a b", "rsync -a -o -J src/ gpu-direct:dst/",
                        "git commit -m 'rsync to gpu-jump:x'", "sudo grep scp gpu-jump:x",
                        "nohup python t.py --via rsync gpu-jump:out", "cat > s.sh <<'EOF'\nscp a gpu-jump:x\nEOF\nls"):
            self.assertIsNone(refusal(command), command)

    def test_a_copy_after_a_wrapper_or_in_a_chain_is_seen(self):
        for command in ("cd x && timeout 60 scp f gpu-jump:", "X=1 heavy -m 2G rsync -a f gpu-jump:", "ls; sudo scp f jump:",
                        "cd /tmp\nscp a gpu-jump:/x", "for f in a b; do scp $f gpu-jump:/x; done",
                        "if true; then rsync -a f gpu-jump:; fi", "sudo -u user scp a gpu-jump:/x",
                        "timeout -s KILL 60 scp f gpu-jump:", "ionice -c 3 rsync -a f \\\n  gpu-jump:x",
                        "if scp a gpu-jump:x; then ls; fi", "while scp a gpu-jump:x; do :; done", "xargs scp a gpu-jump:x",
                        "cat > s.sh <<EOF\nhi\nEOF\nscp a gpu-jump:x"):
            self.assertTrue(refusal(command), command)


class GuardHookTest(unittest.TestCase):
    def run_hook(self, command, **kw):
        with fake.Sandbox(HOSTS, **kw) as box:
            payload = {"hook_event_name": "PreToolUse",
                       "tool_name": "Bash",
                       "tool_input": {"command": command}}
            p = subprocess.run([sys.executable, str(fake.SCRIPTS / "guard.py")],
                               input=json.dumps(payload),
                               capture_output=True, text=True, env=box.env)
        self.assertEqual(p.returncode, 0)
        return json.loads(p.stdout)["hookSpecificOutput"] if p.stdout else None

    def test_the_hook_denies_with_the_reason(self):
        out = self.run_hook("scp f gpu-jump:")
        self.assertEqual(out["permissionDecision"], "deny")
        self.assertIn("gpu-direct", out["permissionDecisionReason"])

    def test_the_hook_lets_everything_through_when_the_list_is_broken_or_unconfigured(self):
        self.assertIsNone(self.run_hook("scp f gpu-jump:", fleet="[machines.x\n"))
        self.assertIsNone(self.run_hook("scp f gpu-jump:", fleet=None))

    def test_the_hook_is_silent_for_commands_without_a_copy(self):
        self.assertIsNone(self.run_hook("ls -la"))


if __name__ == "__main__":
    unittest.main()

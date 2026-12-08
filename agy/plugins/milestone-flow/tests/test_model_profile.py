import datetime as dt
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

SCRIPTS_DIR = Path(__file__).resolve().parents[1] / "scripts"
SCRIPT = SCRIPTS_DIR / "model_profile.py"
sys.path.insert(0, str(SCRIPTS_DIR))

import agy_auth  # noqa: E402
import model_profile as mp  # noqa: E402


def _make_token(expiry: str, refresh_token: str = "1//SYNTHETIC_RT") -> str:
    return json.dumps(
        {
            "token": {
                "access_token": "ya29.SYNTHETIC",
                "token_type": "Bearer",
                "refresh_token": refresh_token,
                "expiry": expiry,
                "expires_in": 3599,
            },
            "auth_method": "consumer",
        }
    )


class ProfilePathAndNormalizeTest(unittest.TestCase):
    def test_profile_path_precedence_uses_isolated_overrides(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            self.assertEqual(
                mp.profile_path(env={"XDG_STATE_HOME": str(base / "xdg")}),
                base / "xdg" / "agy-toolkit" / "model-profile.json",
            )
            self.assertEqual(
                mp.profile_path(
                    env={
                        "XDG_STATE_HOME": str(base / "xdg"),
                        "MILESTONE_FLOW_STATE_DIR": str(base / "state"),
                    }
                ),
                base / "state" / "model-profile.json",
            )
            self.assertEqual(
                mp.profile_path(
                    env={
                        "MILESTONE_FLOW_STATE_DIR": str(base / "state"),
                        "MILESTONE_FLOW_PROFILE_FILE": str(base / "custom.json"),
                    }
                ),
                base / "custom.json",
            )
            self.assertEqual(
                mp.profile_path(
                    explicit=base / "explicit.json",
                    env={"MILESTONE_FLOW_PROFILE_FILE": str(base / "custom.json")},
                ),
                base / "explicit.json",
            )

    def test_normalize_profile_accepts_canonical_and_aliases_and_rejects_unknown(self):
        self.assertEqual(mp.normalize_profile("smart"), "smart")
        self.assertEqual(mp.normalize_profile("SMART"), "smart")
        self.assertEqual(mp.normalize_profile("max-power"), "smart")
        self.assertEqual(mp.normalize_profile("cost"), "cost")
        self.assertEqual(mp.normalize_profile("cost-efficient"), "cost")
        for bad in ("", "turbo", "carbon", "hydrogen"):
            with self.assertRaises(ValueError):
                mp.normalize_profile(bad)

    def test_normalize_model_id_handles_display_names_ids_tiered_and_auto(self):
        self.assertEqual(mp.normalize_model_id("Gemini 4 Neon (High)"), "gemini-4-neon-high")
        self.assertEqual(mp.normalize_model_id("gemini-4-neon-xhigh"), "gemini-4-neon-xhigh")
        self.assertEqual(
            mp.normalize_model_id("gemini-4-hydrogen-tiered-xhigh"), "gemini-4-hydrogen-xhigh"
        )
        self.assertEqual(mp.normalize_model_id("Gemini 4 Neon", "XHigh"), "gemini-4-neon-xhigh")
        self.assertEqual(mp.normalize_model_id("auto"), "")
        self.assertEqual(mp.normalize_model_id(""), "")


class ProfileStateAndMatchTest(unittest.TestCase):
    def test_default_is_smart_with_native_neon_think_then_persists_cost(self):
        with tempfile.TemporaryDirectory() as tmp:
            state_dir = Path(tmp) / "state"
            env = {"MILESTONE_FLOW_STATE_DIR": str(state_dir)}

            initial = mp.resolve_profile(env=env)
            self.assertEqual(initial["profile"], "smart")
            self.assertEqual(initial["source"], "default")
            self.assertIsNone(initial["stored_profile"])
            self.assertEqual(initial["orchestrator"]["model"], "gemini-4-neon-xhigh")
            self.assertEqual(initial["think"]["model"], "gemini-4-neon-xhigh")
            self.assertEqual(initial["think"]["method"], "invoke_subagent")
            self.assertEqual(initial["think"]["tier"], "inherit")
            self.assertEqual(initial["executor"]["model"], "gemini-4-neon-xhigh")
            self.assertEqual(initial["executor"]["role"], "self")
            self.assertEqual(initial["executor"]["method"], "invoke_subagent")
            self.assertEqual(initial["executor"]["tier"], "inherit")

            saved_cost = mp.save_profile("cost", env=env)
            self.assertEqual(saved_cost["profile"], "cost")
            self.assertEqual(saved_cost["source"], "file")
            self.assertEqual(saved_cost["stored_profile"], "cost")
            self.assertEqual(saved_cost["orchestrator"]["model"], "gemini-4-neon-xhigh")
            self.assertEqual(saved_cost["think"]["model"], "gemini-4-neon-xhigh")
            self.assertEqual(saved_cost["think"]["method"], "invoke_subagent")
            self.assertEqual(saved_cost["executor"]["model"], "gemini-4-hydrogen-xhigh")
            self.assertEqual(saved_cost["executor"]["role"], "self")
            self.assertEqual(saved_cost["executor"]["tier"], "pro")
            self.assertEqual(saved_cost["hard_executor"]["model"], "gemini-4-neon-xhigh")
            self.assertEqual(saved_cost["hard_executor"]["tier"], "inherit")
            self.assertEqual(saved_cost["docs_executor"]["model"], "gemini-4-hydrogen-high")
            self.assertEqual(saved_cost["docs_executor"]["tier"], "flash")
            self.assertTrue((state_dir / "model-profile.json").is_file())

            overridden = mp.resolve_profile(env={**env, "MILESTONE_FLOW_PROFILE": "smart"})
            self.assertEqual(overridden["profile"], "smart")
            self.assertEqual(overridden["source"], "env")
            self.assertEqual(overridden["stored_profile"], "cost")
            self.assertEqual(mp.get_active_profile(env=env), "cost")

    def test_corrupt_state_file_raises_unless_env_overrides(self):
        with tempfile.TemporaryDirectory() as tmp:
            state_file = Path(tmp) / "model-profile.json"
            state_file.write_text("{not valid json", encoding="utf-8")
            with self.assertRaises(ValueError):
                mp.resolve_profile(state_file=state_file, env={})

            res = mp.resolve_profile(state_file=state_file, env={"MILESTONE_FLOW_PROFILE": "cost"})
            self.assertEqual(res["profile"], "cost")
            self.assertEqual(res["source"], "env")
            self.assertIn("storage_error", res)

    def test_check_orchestrator_match(self):
        self.assertIs(mp.check_orchestrator_match("smart", "Gemini 4 Neon (XHigh)")["matches"], True)
        bad = mp.check_orchestrator_match("smart", "gemini-4-neon-high")
        self.assertIs(bad["matches"], False)
        self.assertEqual(bad["target_model"], "gemini-4-neon-xhigh")
        self.assertIs(mp.check_orchestrator_match("cost", "gemini-4-neon-xhigh")["matches"], True)
        self.assertIsNone(mp.check_orchestrator_match("smart", "auto")["matches"])


class SessionStartHookTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.base = Path(self.tmp.name)
        self.repo = self.base / "repo"
        self.repo.mkdir()
        self.tok = self.base / "antigravity-oauth-token"
        future = (dt.datetime.now(dt.timezone.utc) + dt.timedelta(hours=1)).strftime("%Y-%m-%dT%H:%M:%SZ")
        self.tok.write_text(_make_token(future), encoding="utf-8")
        self.env = {
            "MILESTONE_FLOW_STATE_DIR": str(self.base / "state"),
            "MILESTONE_FLOW_AGY_TOKEN_FILE": str(self.tok),
            "MILESTONE_FLOW_AGY_SETTINGS": str(self.base / "missing-settings.json"),
        }

    def tearDown(self):
        self.tmp.cleanup()

    def adopt_method(self):
        (self.repo / "ROADMAP.md").write_text("# P\n", encoding="utf-8")
        (self.repo / ".agent" / "milestones").mkdir(parents=True, exist_ok=True)

    @staticmethod
    def _msg(out: dict | None) -> str:
        assert out is not None
        return out["injectSteps"][0]["systemMessage"]["systemMessage"]

    def test_hook_silent_outside_method_repo_and_inside_subagents(self):
        ev = {
            "hookEventName": "SessionStart",
            "conversationId": "c1",
            "rootConversationId": "c1",
            "cwd": str(self.repo),
            "modelName": "Gemini 4 Neon (XHigh)",
        }
        # Not a milestone-flow repo -> silent
        self.assertIsNone(mp.on_session_start(ev, self.repo, env=self.env))

        self.adopt_method()
        # Subagent (conversationId != rootConversationId) -> silent
        sub_ev = {**ev, "conversationId": "sub-1", "rootConversationId": "c1"}
        self.assertIsNone(mp.on_session_start(sub_ev, self.repo, env=self.env))

        # Non-SessionStart event -> silent
        self.assertIsNone(mp.on_session_start({**ev, "hookEventName": "PreInvocation"}, self.repo, env=self.env))

    def test_hook_injects_profile_warns_on_model_mismatch_and_uses_readonly_auth_check(self):
        self.adopt_method()
        ev = {
            "hookEventName": "SessionStart",
            "conversationId": "c1",
            "rootConversationId": "c1",
            "cwd": str(self.repo),
            "modelName": "Gemini 4 Hydrogen (High)",
        }
        # Must NOT call ensure_auth() (which locks/writes); uses read-only inspect_auth_state().
        with mock.patch.object(agy_auth, "ensure_auth", side_effect=AssertionError("must not call ensure_auth")):
            out = mp.on_session_start(ev, self.repo, env=self.env)
        msg = self._msg(out)
        self.assertIn("Routing profile: smart", msg)
        self.assertIn("Think/Research: Neon XHigh (native, inherit)", msg)
        self.assertIn("/model", msg)
        self.assertNotIn("Warning: agy OAuth", msg)

        # Missing token emits auth warning without leaking secrets
        self.tok.unlink()
        out_warn = mp.on_session_start(ev, self.repo, env=self.env)
        self.assertIn("Warning: agy OAuth", self._msg(out_warn))


class ModelProfileCLITest(unittest.TestCase):
    def test_cli_get_set_status_hook_and_json(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            env = {k: v for k, v in os.environ.items() if k != "MILESTONE_FLOW_PROFILE"}
            env["MILESTONE_FLOW_STATE_DIR"] = str(base / "state")
            env["MILESTONE_FLOW_AGY_AUTH_CHECK"] = "0"

            def run_cli(*args, stdin_text=None):
                return subprocess.run(
                    [sys.executable, str(SCRIPT), *args],
                    input=stdin_text,
                    env=env,
                    capture_output=True,
                    text=True,
                )

            p_get = run_cli("get")
            self.assertEqual(p_get.returncode, 0, p_get.stderr)
            self.assertEqual(p_get.stdout.strip(), "smart")

            p_set = run_cli("set", "cost")
            self.assertEqual(p_set.returncode, 0, p_set.stderr)
            self.assertIn("Model routing profile set to cost", p_set.stdout)
            self.assertIn("/model", p_set.stdout)

            p_get_json = run_cli("--json", "get")
            self.assertEqual(p_get_json.returncode, 0, p_get_json.stderr)
            data = json.loads(p_get_json.stdout)
            self.assertEqual(data["profile"], "cost")
            self.assertEqual(data["source"], "file")

            p_status = run_cli("status", "--model", "Gemini 4 Hydrogen (High)", "--json")
            self.assertEqual(p_status.returncode, 0, p_status.stderr)
            st = json.loads(p_status.stdout)
            self.assertEqual(st["profile"], "cost")
            self.assertIs(st["orchestrator_match"]["matches"], False)

            p_bad = run_cli("set", "invalid-profile")
            self.assertEqual(p_bad.returncode, 2)
            self.assertIn("Unknown model profile", p_bad.stderr)

            # Hook subcommand end-to-end
            repo = base / "repo"
            (repo / ".agent" / "milestones").mkdir(parents=True)
            (repo / "ROADMAP.md").write_text("# R\n", encoding="utf-8")
            p_hook = run_cli(
                "hook",
                stdin_text=json.dumps(
                    {
                        "hookEventName": "SessionStart",
                        "conversationId": "c1",
                        "rootConversationId": "c1",
                        "cwd": str(repo),
                        "modelName": "Gemini 4 Neon (XHigh)",
                    }
                ),
            )
            self.assertEqual(p_hook.returncode, 0, p_hook.stderr)
            hook_msg = json.loads(p_hook.stdout)["injectSteps"][0]["systemMessage"]["systemMessage"]
            self.assertIn("Routing profile: cost", hook_msg)


if __name__ == "__main__":
    unittest.main()

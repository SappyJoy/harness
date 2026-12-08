import datetime as dt
import json
import multiprocessing
import stat
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

PLUGIN_ROOT = Path(__file__).resolve().parents[1]
SCRIPTS_DIR = PLUGIN_ROOT / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import agy_auth  # noqa: E402


def make_stored_token(
    *,
    access_token: str = "ya29" + ".SYNTHETIC_ACCESS_TOKEN_DO_NOT_LEAK",
    refresh_token: str = "1//SYNTHETIC_REFRESH_TOKEN_DO_NOT_LEAK",
    expiry: str = "2026-11-28T02:00:00.123456789+03:00",
    auth_method: str = "consumer",
    email: str = "synthetic.user@example.com",
) -> str:
    payload = {
        "token": {
            "access_token": access_token,
            "token_type": "Bearer",
            "refresh_token": refresh_token,
            "expiry": expiry,
            "expires_in": 3599,
        },
        "auth_method": auth_method,
        "id_token_email": email,
    }
    return json.dumps(payload)


def _peer_refresh_worker(token_path_str: str, lock_path_str: str, result_path_str: str) -> None:
    gate, summary = agy_auth.acquire_refresh_gate(
        Path(token_path_str),
        Path(lock_path_str),
        wait_timeout=5.0,
        max_hold_seconds=5.0,
    )
    try:
        out = {
            "gate_active": gate is not None and gate.active,
            "summary": summary,
        }
        Path(result_path_str).write_text(json.dumps(out), encoding="utf-8")
    finally:
        if gate is not None:
            gate.release()


class AgyAuthUnitTest(unittest.TestCase):
    FIXED_NOW = dt.datetime(2026, 11, 27, 21, 0, 0, tzinfo=dt.timezone.utc)

    def test_parse_rfc3339_handles_go_nanoseconds_zero_time_and_epochs(self):
        parsed = agy_auth.parse_rfc3339("2026-11-28T00:27:43.445386573+03:00")
        self.assertEqual(
            parsed,
            dt.datetime(2026, 11, 27, 21, 27, 43, 445386, tzinfo=dt.timezone.utc),
        )
        self.assertEqual(
            agy_auth.parse_rfc3339("2026-11-27T21:10:00Z"),
            dt.datetime(2026, 11, 27, 21, 10, 0, tzinfo=dt.timezone.utc),
        )
        self.assertIsNone(agy_auth.parse_rfc3339("0001-01-01T00:00:00Z"))
        self.assertIsNone(agy_auth.parse_rfc3339(""))
        self.assertIsNone(agy_auth.parse_rfc3339(None))
        self.assertEqual(
            agy_auth.parse_rfc3339(1795813200),
            dt.datetime.fromtimestamp(1795813200, tz=dt.timezone.utc),
        )
        self.assertEqual(
            agy_auth.parse_rfc3339(1795813200000),
            dt.datetime.fromtimestamp(1795813200, tz=dt.timezone.utc),
        )
        for bad in ("not-a-timestamp", "2026-99-99T00:00:00Z", True, ["bad"]):
            with self.assertRaises(ValueError):
                agy_auth.parse_rfc3339(bad)

    def test_credential_states_and_strict_secret_redaction(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            tok_file = root / "antigravity-oauth-token"
            secrets = (
                "ya29" + ".SYNTHETIC_ACCESS_TOKEN_DO_NOT_LEAK",
                "1//SYNTHETIC_REFRESH_TOKEN_DO_NOT_LEAK",
                "synthetic.user@example.com",
            )

            cases = [
                ("ya29" + ".SYNTHETIC_ACCESS_TOKEN_DO_NOT_LEAK", "2026-11-27T22:00:00Z", "1//SYNTHETIC_REFRESH_TOKEN_DO_NOT_LEAK", "valid", True),
                ("ya29" + ".SYNTHETIC_ACCESS_TOKEN_DO_NOT_LEAK", "2026-11-27T21:03:00Z", "1//SYNTHETIC_REFRESH_TOKEN_DO_NOT_LEAK", "near_expiry", True),
                (
                    "ya29" + ".SYNTHETIC_ACCESS_TOKEN_DO_NOT_LEAK",
                    "2026-11-27T18:00:00Z",
                    "1//SYNTHETIC_REFRESH_TOKEN_DO_NOT_LEAK",
                    "expired_refreshable",
                    True,
                ),
                ("", "2026-11-27T22:00:00Z", "1//SYNTHETIC_REFRESH_TOKEN_DO_NOT_LEAK", "expired_refreshable", True),
                ("ya29" + ".SYNTHETIC_ACCESS_TOKEN_DO_NOT_LEAK", "2026-11-27T18:00:00Z", "", "missing_refresh_token", False),
            ]
            for at, expiry_iso, rt, exp_state, exp_ok in cases:
                tok_file.write_text(
                    make_stored_token(access_token=at, expiry=expiry_iso, refresh_token=rt),
                    encoding="utf-8",
                )
                tok_file.chmod(0o600)
                info = agy_auth.inspect_auth_state(
                    token_file=tok_file,
                    env={},
                    now=self.FIXED_NOW,
                )
                self.assertEqual(info["state"], exp_state)
                self.assertEqual(info["ok"], exp_ok)
                serialized = json.dumps(info) + "\n" + agy_auth.format_status_text(info)
                for secret in secrets:
                    self.assertNotIn(secret, serialized)

            tok_file.write_text("{corrupt " + "ya29" + ".SYNTHETIC_ACCESS_TOKEN_DO_NOT_LEAK", encoding="utf-8")
            corrupt = agy_auth.inspect_auth_state(token_file=tok_file, env={}, now=self.FIXED_NOW)
            self.assertFalse(corrupt["ok"])
            self.assertEqual(corrupt["state"], "corrupt")
            self.assertNotIn("ya29" + ".SYNTHETIC_ACCESS_TOKEN_DO_NOT_LEAK", json.dumps(corrupt))

            tok_file.unlink()
            missing = agy_auth.inspect_auth_state(token_file=tok_file, env={}, now=self.FIXED_NOW)
            self.assertFalse(missing["ok"])
            self.assertEqual(missing["state"], "missing")

    def test_ensure_tightens_loose_permissions_to_0600_and_reports_alternate_auth(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            tok_file = root / "antigravity-oauth-token"
            lock_file = root / "agy-auth.lock"
            tok_file.write_text(
                make_stored_token(expiry="2026-11-27T21:58:00Z"),
                encoding="utf-8",
            )
            tok_file.chmod(0o644)

            res = agy_auth.ensure_auth(
                token_file=tok_file,
                lock_file=lock_file,
                env={},
                now=self.FIXED_NOW,
            )
            self.assertTrue(res["ok"])
            self.assertEqual(res["state"], "valid")
            self.assertIn("tightened_file_permissions_0600", res["actions"])
            self.assertEqual(stat.S_IMODE(tok_file.stat().st_mode), 0o600)

            # Alternate auth: GEMINI_API_KEY with modelProvider="gemini" in settings.json
            tok_file.unlink()
            settings = root / "settings.json"
            settings.write_text(json.dumps({"modelProvider": "gemini"}), encoding="utf-8")
            api_key_info = agy_auth.inspect_auth_state(
                token_file=tok_file,
                settings_file=settings,
                env={"GEMINI_API_KEY": "AIza" + "SYNTHETIC_DO_NOT_LEAK"},
                now=self.FIXED_NOW,
            )
            self.assertTrue(api_key_info["ok"])
            self.assertEqual(api_key_info["state"], "alternate_gemini_api_key")
            self.assertNotIn("AIza" + "SYNTHETIC_DO_NOT_LEAK", json.dumps(api_key_info))

    def test_prepare_headless_env_scrubs_parent_rpc_vars_and_forces_file_storage(self):
        raw_env = {
            "PATH": "/usr/bin:/bin",
            "ANTIGRAVITY_AGENT": "1",
            "ANTIGRAVITY_LS_ADDRESS": "localhost:33459",
            "ANTIGRAVITY_CSRF_TOKEN": "csrf-secret",
            "ANTIGRAVITY_CONVERSATION_ID": "parent-conv",
            "ANTIGRAVITY_CUSTOM_VAR": "x",
        }
        child_env = agy_auth.prepare_headless_env(raw_env, force_file_storage=True)
        self.assertEqual(child_env["AGY_CLI_FORCE_FILE_TOKEN_STORAGE"], "true")
        self.assertEqual(child_env["PATH"], "/usr/bin:/bin")
        for k in (
            "ANTIGRAVITY_AGENT",
            "ANTIGRAVITY_LS_ADDRESS",
            "ANTIGRAVITY_CSRF_TOKEN",
            "ANTIGRAVITY_CONVERSATION_ID",
            "ANTIGRAVITY_CUSTOM_VAR",
        ):
            self.assertNotIn(k, child_env)

    def test_refresh_gate_serializes_concurrent_expired_token_refresh(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            tok_file = root / "antigravity-oauth-token"
            lock_file = root / "agy-auth-refresh.lock"
            peer_result = root / "peer.json"

            expired_iso = (dt.datetime.now(dt.timezone.utc) - dt.timedelta(hours=3)).strftime(
                "%Y-%m-%dT%H:%M:%SZ"
            )
            fresh_iso = (dt.datetime.now(dt.timezone.utc) + dt.timedelta(hours=1)).strftime(
                "%Y-%m-%dT%H:%M:%SZ"
            )
            tok_file.write_text(make_stored_token(expiry=expired_iso), encoding="utf-8")
            tok_file.chmod(0o600)

            gate1, sum1 = agy_auth.acquire_refresh_gate(
                tok_file,
                lock_file,
                wait_timeout=3.0,
                max_hold_seconds=5.0,
            )
            self.assertIsNotNone(gate1)
            assert gate1 is not None
            self.assertTrue(gate1.active)
            self.assertEqual(sum1["state"], "expired_refreshable")

            ctx = multiprocessing.get_context("spawn")
            peer = ctx.Process(
                target=_peer_refresh_worker,
                args=(str(tok_file), str(lock_file), str(peer_result)),
            )
            peer.start()
            try:
                time.sleep(0.12)
                self.assertFalse(peer_result.exists())

                agy_auth.write_token_file_atomic(
                    tok_file,
                    make_stored_token(access_token="ya29.REFRESHED", expiry=fresh_iso),
                )
                self.assertTrue(gate1.poll_release())
                self.assertFalse(gate1.active)

                peer.join(timeout=5.0)
                self.assertEqual(peer.exitcode, 0)
                peer_out = json.loads(peer_result.read_text(encoding="utf-8"))
                self.assertFalse(peer_out["gate_active"])
                self.assertEqual(peer_out["summary"]["state"], "valid")
                self.assertTrue(peer_out["summary"]["waited_for_peer_refresh"])
            finally:
                gate1.release()
                if peer.is_alive():
                    peer.terminate()
                    peer.join(timeout=2.0)

    def test_cli_status_and_ensure_exit_codes_and_json(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            tok_file = root / "antigravity-oauth-token"
            lock_file = root / "agy-auth.lock"

            p_missing = subprocess.run(
                [
                    sys.executable,
                    str(SCRIPTS_DIR / "agy_auth.py"),
                    "status",
                    "--no-keyring",
                    "--token-file",
                    str(tok_file),
                    "--json",
                ],
                capture_output=True,
                text=True,
            )
            self.assertEqual(p_missing.returncode, 3)
            self.assertEqual(json.loads(p_missing.stdout)["state"], "missing")

            future_iso = (dt.datetime.now(dt.timezone.utc) + dt.timedelta(hours=1)).strftime(
                "%Y-%m-%dT%H:%M:%SZ"
            )
            tok_file.write_text(make_stored_token(expiry=future_iso), encoding="utf-8")
            p_ok = subprocess.run(
                [
                    sys.executable,
                    str(SCRIPTS_DIR / "agy_auth.py"),
                    "ensure",
                    "--no-keyring",
                    "--token-file",
                    str(tok_file),
                    "--lock-file",
                    str(lock_file),
                    "--json",
                ],
                capture_output=True,
                text=True,
                check=True,
            )
            out_ok = json.loads(p_ok.stdout)
            self.assertTrue(out_ok["ok"])
            self.assertEqual(out_ok["state"], "valid")
            self.assertNotIn("SYNTHETIC_REFRESH_TOKEN", p_ok.stdout)

    def test_state_and_token_paths_respect_isolated_env_home(self):
        import model_profile

        with tempfile.TemporaryDirectory() as tmp:
            fake_home = Path(tmp) / "isolated-home"
            fake_home.mkdir()
            env_iso = {"HOME": str(fake_home)}
            self.assertEqual(
                agy_auth.state_dir_path(env=env_iso),
                fake_home / ".local" / "state" / "agy-toolkit",
            )
            self.assertEqual(
                agy_auth.resolve_token_file(env=env_iso),
                fake_home / ".gemini" / "antigravity-cli" / "antigravity-oauth-token",
            )
            self.assertEqual(
                model_profile.profile_path(env=env_iso),
                fake_home / ".local" / "state" / "agy-toolkit" / "model-profile.json",
            )


if __name__ == "__main__":
    unittest.main()

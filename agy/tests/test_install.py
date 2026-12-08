import json
import os
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
INSTALL_SH = ROOT / "scripts" / "install.sh"
MAKEFILE = ROOT / "Makefile"


def parse_makefile_plugins() -> list[str]:
    text = MAKEFILE.read_text(encoding="utf-8")
    m = re.search(r"^PLUGINS\s*:=\s*(.+)$", text, re.M)
    if not m:
        raise AssertionError("Makefile missing PLUGINS :=")
    return m.group(1).split()


def parse_install_sh_plugins() -> list[str]:
    text = INSTALL_SH.read_text(encoding="utf-8")
    m = re.search(r'^plugins="([^"]+)"$', text, re.M)
    if not m:
        raise AssertionError("scripts/install.sh missing plugins=")
    return m.group(1).split()


class InstallScriptUnitTest(unittest.TestCase):
    def test_install_sh_never_runs_uninstall_and_matches_makefile_plugins(self):
        text = INSTALL_SH.read_text(encoding="utf-8")
        non_comment = "\n".join(
            line for line in text.splitlines() if not line.lstrip().startswith("#")
        )
        self.assertNotIn("agy plugin uninstall", non_comment)
        plugins = parse_install_sh_plugins()
        self.assertEqual(plugins, parse_makefile_plugins())
        self.assertNotIn("ui-design", plugins)
        self.assertEqual(
            plugins,
            ["preferences", "fleet", "milestone-flow", "playwright"],
        )


@unittest.skipUnless(shutil.which("agy"), "needs agy CLI")
class InstallScriptIntegrationTest(unittest.TestCase):
    def test_make_install_preserves_disabled_plugins_and_replaces_symlinks(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            # 1. Initial install into fresh throwaway $HOME (hermetic: disable host OAuth/keyring
            #    sync and alternate auth env vars so live-session wrappers cannot leak host credentials
            #    into the throwaway HOME).
            env = {
                **os.environ,
                "HOME": str(home),
                "MILESTONE_FLOW_AGY_AUTH_CHECK": "0",
                "MILESTONE_FLOW_AGY_KEYRING": "0",
                "MILESTONE_FLOW_AGY_TOKEN_FILE": "",
                "MILESTONE_FLOW_AGY_SETTINGS": "",
            }
            for var in (
                "GEMINI_API_KEY",
                "AGY_ADC_AUTH",
                "AGY_LLM_GATEWAY_URL",
                "AGY_LLM_GATEWAY_API_KEY",
                "DBUS_SESSION_BUS_ADDRESS",
            ):
                env.pop(var, None)
            subprocess.run(["sh", str(INSTALL_SH)], cwd=ROOT, env=env, check=True, capture_output=True)

            # 2. Disable playwright via `agy plugin disable`.
            subprocess.run(
                ["agy", "plugin", "disable", "playwright"],
                cwd=ROOT,
                env=env,
                check=True,
                capture_output=True,
            )

            cfg_path = home / ".gemini" / "config" / "config.json"
            cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
            self.assertIs(cfg["plugins"]["playwright"]["enabled"], False)

            # Also test legacy symlink replacement does not wipe disabled state.
            pref_dir = home / ".gemini" / "config" / "plugins" / "preferences"
            shutil.rmtree(pref_dir)
            pref_dir.symlink_to(ROOT / "plugins" / "preferences")

            # 3. Re-run install.sh: disabled state must survive and symlink must become a real install.
            subprocess.run(["sh", str(INSTALL_SH)], cwd=ROOT, env=env, check=True, capture_output=True)

            cfg_after = json.loads(cfg_path.read_text(encoding="utf-8"))
            self.assertIs(cfg_after["plugins"]["playwright"]["enabled"], False)
            self.assertFalse(pref_dir.is_symlink())
            self.assertTrue(pref_dir.is_dir())

            listed = json.loads(
                subprocess.check_output(
                    ["agy", "plugin", "list", "--json"],
                    cwd=ROOT,
                    env=env,
                    text=True,
                )
            )
            by_name = {entry["name"]: entry for entry in listed}
            self.assertEqual(set(by_name), set(parse_makefile_plugins()))
            self.assertIs(by_name["playwright"]["enabled"], False)
            for name in parse_makefile_plugins():
                if name != "playwright":
                    self.assertIs(by_name[name]["enabled"], True, f"{name} should remain enabled")

            # 4. Installed milestone-flow includes agy_auth.py and reports isolated status cleanly.
            installed_auth = (
                home / ".gemini" / "config" / "plugins" / "milestone-flow" / "scripts" / "agy_auth.py"
            )
            self.assertTrue(installed_auth.is_file())
            auth_proc = subprocess.run(
                [sys.executable if "sys" in globals() else "python3", str(installed_auth), "status", "--no-keyring", "--json"],
                cwd=ROOT,
                env=env,
                capture_output=True,
                text=True,
            )
            self.assertEqual(auth_proc.returncode, 3)
            self.assertEqual(json.loads(auth_proc.stdout)["state"], "missing")


if __name__ == "__main__":
    unittest.main()

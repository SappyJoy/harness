"""Tests for scripts/statusline-command.sh theme-switcher adaptation."""

import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest


REPO_ROOT = Path(__file__).resolve().parent.parent
STATUSLINE = REPO_ROOT / "scripts" / "statusline-command.sh"

SAMPLE_PAYLOAD = json.dumps(
    {
        "workspace": {"current_dir": "/tmp/demo"},
        "model": {"display_name": "Gemini 4 Neon (High)", "effort": "High"},
        "cycle_mode": "auto",
        "context_window": {
            "used_percentage": 40,
            "current_usage": {
                "input_tokens": 200,
                "cache_read_input_tokens": 800,
                "cache_creation_input_tokens": 0,
            },
        },
    }
)


class StatuslineThemeTest(unittest.TestCase):
    def _run_statusline(self, home: Path) -> str:
        env = os.environ.copy()
        env["HOME"] = str(home)
        res = subprocess.run(
            ["bash", str(STATUSLINE)],
            input=SAMPLE_PAYLOAD,
            text=True,
            capture_output=True,
            env=env,
            check=True,
        )
        return res.stdout

    def test_defaults_to_ayu_light_when_state_file_missing(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            out = self._run_statusline(Path(tmp))
        self.assertIn("\033[38;2;57;158;230m/tmp/demo", out)
        self.assertIn("\033[38;2;163;122;204m[Gemini 4 Neon · High]", out)
        self.assertIn("\033[38;2;242;174;73mauto", out)
        self.assertIn("\033[38;2;171;176;182m░░░░░░", out)

    def test_switches_to_ayu_mirage_when_dark(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            state = home / ".config" / "nvim" / ".theme_state"
            state.parent.mkdir(parents=True)
            state.write_text("dark\n", encoding="utf-8")
            out = self._run_statusline(home)
        self.assertIn("\033[38;2;115;208;255m/tmp/demo", out)
        self.assertIn("\033[38;2;212;191;255m[Gemini 4 Neon · High]", out)
        self.assertIn("\033[38;2;255;213;128mauto", out)
        self.assertIn("\033[38;2;92;103;115m░░░░░░", out)

    def test_uses_ayu_light_when_light(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            state = home / ".config" / "nvim" / ".theme_state"
            state.parent.mkdir(parents=True)
            state.write_text("light\n", encoding="utf-8")
            out = self._run_statusline(home)
        self.assertIn("\033[38;2;57;158;230m/tmp/demo", out)
        self.assertIn("\033[38;2;134;179;0m▓▓▓▓", out)


if __name__ == "__main__":
    unittest.main()

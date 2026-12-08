import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import fake  # noqa: E402
import fleet_list  # noqa: E402
import tomlish  # noqa: E402


class TomlishTest(unittest.TestCase):
    def test_the_subset_fleet_toml_uses(self):
        text = """
# a comment
top = ["a", 'b # not a comment', ]  # trailing
[t.u]
s = "x \\"y\\" \\u00e9"
n = 3
f = 1.5
b = false
ways = [
  { ssh = "h", files = true },
  {ssh="k"},
]
"""
        self.assertEqual(tomlish.loads(text), {
            "top": ["a", "b # not a comment"],
            "t": {"u": {"s": 'x "y" é', "n": 3, "f": 1.5, "b": False,
                        "ways": [{"ssh": "h", "files": True}, {"ssh": "k"}]}}})

    def test_what_it_does_not_read_is_an_error_naming_the_line(self):
        for text in ("a = 1\n[[x]]\n", "a = 1\nb = nope\n", "a = 1\na = 2\n", "a = 1\nb = \"open\n"):
            with self.assertRaisesRegex(tomlish.TomlError, "line 2"):
                tomlish.loads(text)

    @unittest.skipIf(sys.version_info < (3, 11), "tomllib is Python 3.11+")
    def test_the_shipped_example_reads_the_same_as_with_tomllib(self):
        import tomllib

        text = fleet_list.EXAMPLE.read_text(encoding="utf-8")
        self.assertEqual(tomlish.loads(text), tomllib.loads(text))


class FleetListTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / "fleet.toml"
        self.path.write_text(fake.LIST, encoding="utf-8")

    def tearDown(self):
        self.tmp.cleanup()

    def test_a_machine_finds_its_entry_by_hostname_whatever_its_case_or_domain(self):
        fleet = fleet_list.load(self.path)
        self.assertEqual(fleet.here("gpu-box-host").name, "gpu-box")
        self.assertEqual(fleet.here("lan-node-pc.local").name, "lan-node")
        self.assertIsNone(fleet.here("elsewhere"))

    def test_entries_keep_their_order_and_fields(self):
        fleet = fleet_list.load(self.path)
        self.assertEqual([m.name for m in fleet.machines], ["laptop", "gpu-box", "jump", "lan-node", "mac-mini"])
        gpu = fleet.machines[1]
        self.assertEqual(gpu.role, "GPU jobs")
        self.assertEqual([(w.ssh, w.files) for w in gpu.ways], [("gpu-jump", False), ("gpu-direct", True)])
        self.assertEqual(fleet.machines[3].ways[0].alias, "192.0.2.10")
        self.assertFalse(fleet.machines[2].ways[0].login)

    def test_a_misspelt_key_is_an_error(self):
        self.path.write_text('[machines.x]\nhostname = ["x"]\n', encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "hostname"):
            fleet_list.load(self.path)

    def test_the_shipped_example_is_valid_and_complete(self):
        self.assertTrue(fleet_list.EXAMPLE.is_file())
        self.assertFalse(fleet_list.LIST.exists(), "template plugin should not ship a personal fleet.toml")
        fleet = fleet_list.load(fleet_list.EXAMPLE)
        names = [m.name for m in fleet.machines]
        for name in ("workstation", "gpu-box", "jump-host"):
            self.assertIn(name, names)
        for m in fleet.machines:
            self.assertIn(m.os, ("linux", "macos", "windows"), m.name)
            self.assertTrue(m.role, m.name)
        jump = next(m for m in fleet.machines if m.name == "jump-host")
        self.assertFalse(any(w.files for w in jump.ways))

    def test_xdg_config_and_env_precedence_and_unconfigured_error(self):
        with tempfile.TemporaryDirectory() as td:
            home = Path(td) / "home"
            xdg = home / ".config"
            env = {"HOME": str(home), "XDG_CONFIG_HOME": str(xdg)}
            with mock.patch.dict(os.environ, env, clear=True):
                with self.assertRaises(fleet_list.NotConfiguredError):
                    fleet_list.load()

                user_cfg = xdg / "fleet" / "fleet.toml"
                user_cfg.parent.mkdir(parents=True)
                user_cfg.write_text(fake.LIST, encoding="utf-8")
                loaded_xdg = fleet_list.load()
                self.assertEqual(loaded_xdg.path, user_cfg)
                self.assertEqual(loaded_xdg.here("laptop-host").name, "laptop")

                alt = Path(td) / "alt.toml"
                alt.write_text('[machines.alt]\nhostnames = ["alt-host"]\nfor = "alt"\n', encoding="utf-8")
                os.environ["FLEET_LIST"] = str(alt)
                loaded_env = fleet_list.load()
                self.assertEqual(loaded_env.path, alt)
                self.assertEqual(loaded_env.here("alt-host").name, "alt")

    def test_a_misspelt_key_in_a_service_is_an_error(self):
        self.path.write_text('[machines.x]\nserves = [{ name = "a", prot = 1 }]\n', encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "machines.x.*prot"):
            fleet_list.load(self.path)

    def test_non_table_machines_or_entry_raises_value_error(self):
        for bad in ('machines = []\n', '[machines]\nfoo = 1\n', '[machines]\nfoo = ["os"]\n', 'house_rules = "bad"\n'):
            self.path.write_text(bad, encoding="utf-8")
            with self.assertRaises(ValueError, msg=bad):
                fleet_list.load(self.path)


if __name__ == "__main__":
    unittest.main()

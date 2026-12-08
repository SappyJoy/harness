import json
import tempfile
import unittest
from pathlib import Path

from scripts.check_package import ROOT, check


class PackageTests(unittest.TestCase):
    def test_repository_package(self):
        self.assertEqual(check(ROOT), [])

    def test_rejects_escape_path(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / ".agents/plugins").mkdir(parents=True)
            (root / ".agents/plugins" / "marketplace.json").write_text(
                json.dumps({"name": "personal", "plugins": [
                    {"name": "outside", "source": {"path": "./../outside"}}
                ]})
            )
            self.assertTrue(any("inside the repo" in e for e in check(root)))


if __name__ == "__main__":
    unittest.main()

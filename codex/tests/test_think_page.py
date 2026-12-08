import json
import re
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[1] / "plugins/milestone-flow/skills" / "think" / "page.py"
sys.path.insert(0, str(SCRIPT.parent))

import page  # noqa: E402

SPEC = {
    "title": "Pick a split",
    "options": [{"name": "By time", "for": ["no leakage"]}, {"name": "At random"}],
    "assumptions": [{"text": "Dev looks like real input", "check": "compare features"}],
}


class ThinkPageTest(unittest.TestCase):
    def test_render_embeds_spec_and_cannot_touch_the_script_tag(self):
        spec = dict(SPEC, title="</script><b>x <!--<script>")
        html = page.render(spec, "tok")
        self.assertIn("By time", html)
        self.assertNotIn("</script><b>", html)
        self.assertNotIn("<!--<script", html)
        self.assertEqual(html.count("</script>"), 1)

    def serve(self, spec):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        path = Path(self.tmp.name) / "choice.json"
        path.write_text(json.dumps(spec))
        server, answers = page.make_server(path, host="127.0.0.1")
        threading.Thread(target=server.serve_forever, daemon=True).start()

        def stop():
            server.shutdown()
            server.server_close()

        self.addCleanup(stop)
        return f"http://127.0.0.1:{server.server_address[1]}", answers

    def post(self, url, body):
        req = urllib.request.Request(url, data=body.encode(), method="POST")
        try:
            return urllib.request.urlopen(req).status
        except urllib.error.HTTPError as e:
            e.close()
            return e.code

    def test_spec_text_that_looks_like_a_placeholder_leaves_the_token_alone(self):
        html = page.render(dict(SPEC, title="__TOKEN__"), "tok")
        self.assertIn('const TOKEN = "tok";', html)
        self.assertIn('"title": "__TOKEN__"', html)

    def test_a_token_that_is_not_ascii_is_refused_not_a_crash(self):
        base, answers = self.serve(SPEC)
        self.assertEqual(self.post(base + "/answer?t=%C3%A9", "forged"), 403)
        self.assertFalse(answers.exists())

    def test_servers_take_different_ports_in_range(self):
        one, _ = self.serve(SPEC)
        two, _ = self.serve(SPEC)
        ports = {int(one.rsplit(":", 1)[1]), int(two.rsplit(":", 1)[1])}
        self.assertEqual(len(ports), 2)
        self.assertTrue(ports <= set(page.PORTS))

    def test_server_serves_page_and_saves_answer_with_the_pages_token(self):
        base, answers = self.serve(SPEC)
        html = urllib.request.urlopen(base + "/").read().decode()
        self.assertIn("Pick a split", html)
        token = re.search(r'const TOKEN = "([^"]+)"', html).group(1)
        self.assertEqual(self.post(f"{base}/answer?t={token}", "Chosen: By time"), 204)
        self.assertEqual(answers.read_text().strip(), "Chosen: By time")
        self.assertEqual(answers.name, "choice.answers.md")

    def test_a_post_without_the_token_is_refused_and_writes_nothing(self):
        base, answers = self.serve(SPEC)
        self.assertEqual(self.post(base + "/answer", "forged"), 403)
        self.assertEqual(self.post(base + "/answer?t=nope", "forged"), 403)
        self.assertFalse(answers.exists())

    def test_an_empty_or_huge_answer_is_refused(self):
        base, answers = self.serve(SPEC)
        token = re.search(r'const TOKEN = "([^"]+)"', urllib.request.urlopen(base + "/").read().decode()).group(1)
        self.assertEqual(self.post(f"{base}/answer?t={token}", ""), 400)
        self.assertEqual(self.post(f"{base}/answer?t={token}", "x" * (page.MAX_ANSWER + 1)), 400)
        self.assertFalse(answers.exists())

    def test_a_spec_the_page_cannot_show_is_refused(self):
        for bad in (
            {"title": "x"},
            {"title": "x", "options": []},
            {"title": "x", "options": [{"name": "a", "for": "not a list"}]},
            {"title": "x", "options": [{"name": "a"}], "assumptions": ["plain string"]},
        ):
            with self.assertRaises(SystemExit):
                page.check(bad, "spec")


if __name__ == "__main__":
    unittest.main()

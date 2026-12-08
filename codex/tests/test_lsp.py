import importlib.util
import json
import sys
import tempfile
import unittest
from pathlib import Path


SCRIPT = Path(__file__).resolve().parents[1] / "plugins/mason-lsp/scripts/lsp.py"
SPEC = importlib.util.spec_from_file_location("mason_lsp", SCRIPT)
LSP = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(LSP)

FAKE = r'''import json, sys
while True:
    headers = {}
    while line := sys.stdin.buffer.readline():
        if line == b"\r\n": break
        key, value = line.decode().strip().split(":", 1)
        headers[key.lower()] = value.strip()
    if not headers: break
    message = json.loads(sys.stdin.buffer.read(int(headers["content-length"])))
    if "id" not in message: continue
    method = message.get("method")
    result = [{"uri": "file:///tmp/example.py", "range": {"start": {"line": 2, "character": 4}}}] if method == "textDocument/definition" else None
    body = json.dumps({"jsonrpc": "2.0", "id": message["id"], "result": result}).encode()
    sys.stdout.buffer.write(b"Content-Length: " + str(len(body)).encode() + b"\r\n\r\n" + body)
    sys.stdout.buffer.flush()
    if method == "shutdown": break
'''


class LspTests(unittest.TestCase):
    def test_client_reads_framed_definition_response(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            fake = root / "server.py"
            fake.write_text(FAKE)
            client = LSP.Client([sys.executable, str(fake)], root, 3)
            try:
                client.request("initialize", {})
                result = client.request("textDocument/definition", {})
                self.assertEqual(LSP.locations(result), ["/tmp/example.py:3:5"])
            finally:
                client.close()

    def test_location_decodes_file_uri(self):
        item = {"targetUri": "file:///tmp/with%20space.py",
                "targetSelectionRange": {"start": {"line": 0, "character": 0}}}
        self.assertEqual(LSP.locations(item), ["/tmp/with space.py:1:1"])


if __name__ == "__main__":
    unittest.main()

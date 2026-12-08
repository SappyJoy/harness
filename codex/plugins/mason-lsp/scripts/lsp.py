#!/usr/bin/env python3
"""One-shot LSP symbol lookup through nvim's Mason servers."""

from __future__ import annotations

import argparse
import json
import os
import re
import selectors
import subprocess
import sys
import time
from pathlib import Path
from urllib.parse import unquote, urlparse

PLUGIN = Path(__file__).resolve().parents[1]
SERVERS = json.loads((PLUGIN / "servers.json").read_text())
HEADER = re.compile(rb"(?:^|\r\n)Content-Length: (\d+)", re.I)


def server_for(path: Path):
    for name, spec in SERVERS.items():
        language = spec["extensionToLanguage"].get(path.suffix)
        if language:
            return name, spec, language
    raise ValueError(f"no configured language server for {path.suffix or path.name}")


def project_root(path: Path) -> Path:
    run = subprocess.run(["git", "rev-parse", "--show-toplevel"], cwd=path.parent,
                         capture_output=True, text=True)
    return Path(run.stdout.strip()) if run.returncode == 0 else path.parent


def frame(message: dict) -> bytes:
    body = json.dumps(message, separators=(",", ":")).encode()
    return b"Content-Length: " + str(len(body)).encode() + b"\r\n\r\n" + body


def pop_message(buffer: bytearray):
    boundary = buffer.find(b"\r\n\r\n")
    if boundary < 0:
        return None
    header = bytes(buffer[:boundary])
    match = HEADER.search(header)
    if not match:
        raise RuntimeError("language server sent a message without Content-Length")
    size = int(match.group(1))
    end = boundary + 4 + size
    if len(buffer) < end:
        return None
    body = bytes(buffer[boundary + 4:end])
    del buffer[:end]
    return json.loads(body)


class Client:
    def __init__(self, command: list[str], root: Path, timeout: float):
        self.proc = subprocess.Popen(command, cwd=root, stdin=subprocess.PIPE,
                                     stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        self.selector = selectors.DefaultSelector()
        self.selector.register(self.proc.stdout, selectors.EVENT_READ, "out")
        self.selector.register(self.proc.stderr, selectors.EVENT_READ, "err")
        self.buffer = bytearray()
        self.errors = bytearray()
        self.timeout = timeout
        self.next_id = 0

    def send(self, message: dict):
        self.proc.stdin.write(frame(message))
        self.proc.stdin.flush()

    def notify(self, method: str, params: dict):
        self.send({"jsonrpc": "2.0", "method": method, "params": params})

    def request(self, method: str, params: dict):
        self.next_id += 1
        wanted = self.next_id
        self.send({"jsonrpc": "2.0", "id": wanted, "method": method,
                   "params": params})
        deadline = time.monotonic() + self.timeout
        while time.monotonic() < deadline:
            message = pop_message(self.buffer)
            if message is not None:
                if message.get("id") == wanted and "method" not in message:
                    if "error" in message:
                        raise RuntimeError(str(message["error"]))
                    return message.get("result")
                if "id" in message and "method" in message:
                    self._answer_server(message)
                continue
            if self.proc.poll() is not None:
                raise RuntimeError(self.errors.decode(errors="replace")[-1500:]
                                   or "language server exited")
            for key, _ in self.selector.select(max(0, deadline - time.monotonic())):
                data = os.read(key.fileobj.fileno(), 65536)
                if key.data == "out":
                    self.buffer.extend(data)
                else:
                    self.errors.extend(data)
        raise TimeoutError(f"language server did not answer {method} in {self.timeout:g}s")

    def _answer_server(self, message: dict):
        method = message["method"]
        if method == "workspace/configuration":
            result = [{} for _ in message.get("params", {}).get("items", [])]
        else:
            result = None
        self.send({"jsonrpc": "2.0", "id": message["id"], "result": result})

    def close(self):
        previous_timeout = self.timeout
        self.timeout = min(previous_timeout, 2)
        try:
            self.request("shutdown", {})
            self.notify("exit", {})
            self.proc.wait(timeout=2)
        except (BrokenPipeError, RuntimeError, TimeoutError, subprocess.TimeoutExpired):
            self.proc.terminate()
            try:
                self.proc.wait(timeout=2)
            except subprocess.TimeoutExpired:
                self.proc.kill()
                self.proc.wait()
        finally:
            self.timeout = previous_timeout
            self.selector.close()
            for stream in (self.proc.stdin, self.proc.stdout, self.proc.stderr):
                stream.close()


def locations(value):
    if value is None:
        return []
    items = value if isinstance(value, list) else [value]
    out = []
    for item in items:
        uri = item.get("uri") or item.get("targetUri")
        start = item.get("range", item.get("targetSelectionRange", {})).get("start", {})
        if uri:
            parsed = urlparse(uri)
            path = unquote(parsed.path) if parsed.scheme == "file" else uri
            out.append(f"{path}:{start.get('line', 0) + 1}:{start.get('character', 0) + 1}")
    return sorted(set(out))


def lookup(action: str, path: Path, line: int, column: int, timeout: float):
    name, spec, language = server_for(path)
    root = project_root(path)
    command = [str(PLUGIN / "libexec" / "mason"), *spec["args"]]
    client = Client(command, root, timeout)
    uri = path.as_uri()
    position = {"line": line - 1, "character": column - 1}
    try:
        client.request("initialize", {
            "processId": os.getpid(), "rootUri": root.as_uri(),
            "workspaceFolders": [{"uri": root.as_uri(), "name": root.name}],
            "capabilities": {"workspace": {"configuration": True},
                             "textDocument": {"definition": {"linkSupport": True}}},
        })
        client.notify("initialized", {})
        if name == "basedpyright":
            client.notify("workspace/didChangeConfiguration", {"settings": spec.get("settings", {})})
        client.notify("textDocument/didOpen", {"textDocument": {
            "uri": uri, "languageId": language, "version": 1, "text": path.read_text()}})
        params = {"textDocument": {"uri": uri}, "position": position}
        if action == "definition":
            return locations(client.request("textDocument/definition", params))
        if action == "references":
            time.sleep(1)
            params["context"] = {"includeDeclaration": True}
            return locations(client.request("textDocument/references", params))
        if action == "hover":
            return client.request("textDocument/hover", params)
        time.sleep(1)
        prepared = client.request("textDocument/prepareCallHierarchy", params) or []
        if not prepared:
            return []
        callers = client.request("callHierarchy/incomingCalls", {"item": prepared[0]}) or []
        return [{"name": item["from"].get("name"), "locations": locations({
            "uri": item["from"].get("uri"), "range": item["from"].get("selectionRange", {})})}
                for item in callers]
    finally:
        client.close()


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("definition", "references", "hover", "callers"))
    parser.add_argument("file", type=Path)
    parser.add_argument("line", type=int)
    parser.add_argument("column", type=int)
    parser.add_argument("--timeout", type=float, default=30)
    args = parser.parse_args(argv)
    path = args.file.resolve()
    if not path.is_file() or min(args.line, args.column) < 1:
        parser.error("file must exist and line/column must be positive")
    try:
        result = lookup(args.action, path, args.line, args.column, args.timeout)
    except (OSError, ValueError, RuntimeError, TimeoutError) as exc:
        print(f"mason-lsp: {exc}", file=sys.stderr)
        return 1
    print(json.dumps(result, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

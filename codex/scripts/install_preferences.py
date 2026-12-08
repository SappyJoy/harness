#!/usr/bin/env python3
"""Install the toolkit's user guidance and named agents in Codex home."""

import os
import re
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1] / "config"
START = "<!-- harness-codex toolkit start -->"
END = "<!-- harness-codex toolkit end -->"
MANAGED = "# Managed by harness-codex toolkit."


def write(path: Path, body: str) -> None:
    path = path.resolve()
    if path.exists() and path.read_text() == body:
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(mode="w", dir=path.parent, delete=False) as work:
        temp = Path(work.name)
        try:
            work.write(body)
            work.flush()
            if path.exists():
                temp.chmod(path.stat().st_mode & 0o777)
            temp.replace(path)
        finally:
            temp.unlink(missing_ok=True)


def install(codex_home: Path) -> None:
    guide = codex_home / "AGENTS.md"
    before = guide.read_text() if guide.exists() else ""
    block = f"{START}\n{(ROOT / 'preferences.md').read_text().rstrip()}\n{END}"
    pattern = re.compile(rf"^{re.escape(START)}\n.*?^{re.escape(END)}$", re.M | re.S)
    if START not in before and END not in before:
        prefix = before + ("" if not before or before.endswith("\n\n") else
                           "\n" if before.endswith("\n") else "\n\n")
        write(guide, prefix + block + "\n")
    elif before.count(START) == before.count(END) == 1 and pattern.search(before):
        write(guide, pattern.sub(lambda _: block, before))
    else:
        print(f"Existing {guide} has incomplete or duplicate toolkit markers. Left it in place.")

    override = codex_home / "AGENTS.override.md"
    if override.exists() and override.read_text().strip():
        print(f"{override} takes precedence over the toolkit guidance installed in {guide}.")

    for source in sorted((ROOT / "agents").glob("*.toml")):
        dest = codex_home / "agents" / source.name
        if dest.is_symlink() or (dest.exists() and not dest.read_text().startswith(MANAGED + "\n")):
            print(f"Existing {dest} left in place.")
            continue
        write(dest, source.read_text())


if __name__ == "__main__":
    install(Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex"))

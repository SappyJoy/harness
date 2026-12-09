#!/usr/bin/env python3
"""Install the toolkit's user guidance and named agents in Codex home."""
from __future__ import annotations

import os
from pathlib import Path
import re
import tempfile

ROOT = Path(__file__).resolve().parents[1] / "config"
START = "<!-- harness-codex toolkit start -->"
END = "<!-- harness-codex toolkit end -->"
MANAGED = "# Managed by harness-codex toolkit."


def write(path: Path, body: str) -> None:
    path = path.resolve()
    if path.exists() and path.read_text(encoding="utf-8") == body:
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False) as work:
        temp = Path(work.name)
        try:
            work.write(body)
            work.flush()
            if path.exists():
                temp.chmod(path.stat().st_mode & 0o777)
            temp.replace(path)
        finally:
            temp.unlink(missing_ok=True)


def install(codex_home: Path, config_root: Path = ROOT) -> list[str]:
    """Install managed `AGENTS.md` block and `config/agents/*.toml` into `codex_home`.

    Returns the list of installed agent names.
    """
    guide = codex_home / "AGENTS.md"
    before = guide.read_text(encoding="utf-8") if guide.exists() else ""
    block = f"{START}\n{(config_root / 'preferences.md').read_text(encoding='utf-8').rstrip()}\n{END}"
    pattern = re.compile(rf"^{re.escape(START)}\n.*?^{re.escape(END)}$", re.M | re.S)
    if START not in before and END not in before:
        prefix = before + (
            "" if not before or before.endswith("\n\n") else "\n" if before.endswith("\n") else "\n\n"
        )
        write(guide, prefix + block + "\n")
    elif before.count(START) == before.count(END) == 1 and pattern.search(before):
        write(guide, pattern.sub(lambda _: block, before))
    else:
        print(f"Existing {guide} has incomplete or duplicate toolkit markers. Left it in place.")

    override = codex_home / "AGENTS.override.md"
    if override.exists() and override.read_text(encoding="utf-8").strip():
        print(f"{override} takes precedence over the toolkit guidance installed in {guide}.")

    installed_agents: list[str] = []
    for source in sorted((config_root / "agents").glob("*.toml")):
        body = source.read_text(encoding="utf-8")
        if not body.startswith(MANAGED + "\n"):
            print(f"Source {source} is missing the managed header; skipped.")
            continue
        dest = codex_home / "agents" / source.name
        if dest.is_symlink() or (
            dest.exists() and not dest.read_text(encoding="utf-8").startswith(MANAGED + "\n")
        ):
            print(f"Existing {dest} left in place.")
            continue
        write(dest, body)
        installed_agents.append(source.stem)
    return installed_agents


if __name__ == "__main__":
    install(Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex"))

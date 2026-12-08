#!/usr/bin/env python3
"""Opens a stop of a guided tour in the user's nvim.

  open_stop.py FILE LINE [SYMBOL]

Prints "opened" (or "opened, but ..." when the line is not where the tour says), or,
when no nvim can be told, the line `:e +LINE FILE` for the user to type and the reason.
Always exits 0 for those; 2 for a file or line that does not exist.

Which nvim: the one Qwen runs inside ($NVIM), else the one that started this Qwen
($CLAUDE_CODE_SSE_PORT names its lock file in <config dir>/ide/), else the only nvim whose
lock file lists a folder around FILE. With two or more such nvims it does not guess.
A connected Qwen session cannot ask the editor to open a file through the IDE
connection: of the editor's tools it is given getDiagnostics only (probed with Qwen
Code 2.1.296 and claudecode.nvim), so the nvim server itself is used.
"""

import json
import os
import re
import subprocess
import sys
from pathlib import Path

LUA = Path(__file__).with_name("open_stop.lua")
TIMEOUT = 5


def config_dirs(env: dict, home: Path) -> list[Path]:
    """The config folders whose ide/ folder may hold nvim's lock files."""
    own = [Path(env[v]) for v in ("CLAUDE_CONFIG_DIR", "QWEN_CONFIG_DIR") if env.get(v)]
    return own + sorted(home.glob(".claude*")) + sorted(home.glob(".qwen*"))


def nvim_locks(env: dict, home: Path) -> dict[str, dict]:
    """The lock files nvim's claudecode.nvim writes: port -> {pid, folders}."""
    found = {}
    for folder in config_dirs(env, home):
        for path in (folder / "ide").glob("*.lock"):
            try:
                data = json.loads(path.read_text())
            except (OSError, ValueError):
                continue
            if not isinstance(data, dict) or data.get("ideName") != "Neovim":
                continue
            folders = data.get("workspaceFolders")
            if isinstance(data.get("pid"), int) and isinstance(folders, list):
                found[path.stem] = {
                    "pid": data["pid"],
                    "folders": [os.path.realpath(f) for f in folders if isinstance(f, str)],
                }
    return found


def server_of(pid: int, runtime: str) -> str | None:
    """nvim's default server address, if that nvim is still there."""
    address = Path(runtime) / f"nvim.{pid}.0"
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return None
    except PermissionError:
        pass
    return str(address) if address.exists() else None


def find_nvim(file: Path, env: dict, home: Path) -> tuple[list[str], str]:
    """The addresses to try, best first, and why there are none."""
    runtime = env.get("XDG_RUNTIME_DIR") or f"/run/user/{os.getuid()}"
    locks = nvim_locks(env, home)
    certain = [env["NVIM"]] if env.get("NVIM") else []
    mine = locks.get(env.get("CLAUDE_CODE_SSE_PORT", ""))
    if mine and (address := server_of(mine["pid"], runtime)):
        certain.append(address)
    if certain:
        return certain, ""
    around = [
        address
        for lock in locks.values()
        if any(file == Path(f) or Path(f) in file.parents for f in lock["folders"])
        and (address := server_of(lock["pid"], runtime))
    ]
    if len(around) == 1:
        return around, ""
    if not around:
        return [], "no nvim has this project open"
    return [], f"{len(around)} nvims have this project open and this session is not tied to one"


def vim_string(text: str) -> str:
    return "'" + text.replace("'", "''") + "'"


def remote(address: str, file: Path, line: int, symbol: str) -> tuple[bool, str]:
    """Asks the nvim at address to open the stop: (done, what it said)."""
    args = f"[{vim_string(str(LUA))}, {vim_string(str(file))}, {line}, {vim_string(symbol)}]"
    expr = f"luaeval('dofile(_A[1])(_A[2], _A[3], _A[4])', {args})"
    try:
        done = subprocess.run(
            ["nvim", "--server", address, "--remote-expr", expr],
            capture_output=True,
            text=True,
            timeout=TIMEOUT,
            stdin=subprocess.DEVNULL,
        )
    except (OSError, subprocess.TimeoutExpired) as problem:
        return False, f"nvim at {address} did not answer ({type(problem).__name__})"
    if done.returncode != 0:
        return False, f"nvim at {address} did not answer: {done.stderr.strip()[:200]}"
    return done.stdout.startswith("opened"), done.stdout.strip()


def main(argv: list[str], env: dict, home: Path) -> int:
    if len(argv) not in (2, 3) or not (argv[1].isascii() and argv[1].isdigit()) or int(argv[1]) < 1:
        print("usage: open_stop.py FILE LINE [SYMBOL]", file=sys.stderr)
        return 2
    file, line, symbol = Path(argv[0]).expanduser().resolve(), int(argv[1]), (argv + [""])[2]
    if not file.is_file():
        print(f"open_stop.py: {file} is not a file", file=sys.stderr)
        return 2
    addresses, why = find_nvim(file, env, home)
    for address in addresses:
        done, said = remote(address, file, line, symbol)
        if done:
            print(said)
            return 0
        why = said
    print(":e +" + str(line) + " " + re.sub(r"([ \t\\|\"'%#<>*?\[{`$!])", r"\\\1", str(file)))
    print(f"(not opened in nvim: {why})")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:], dict(os.environ), Path.home()))

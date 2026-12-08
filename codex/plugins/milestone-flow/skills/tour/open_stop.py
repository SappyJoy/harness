#!/usr/bin/env python3
"""Opens a stop of a guided tour in the user's nvim.

  open_stop.py FILE LINE [SYMBOL]

Prints "opened" (or "opened, but ..." when the line is not where the tour says), or,
when no nvim can be told, the line `:e +LINE FILE` for the user to type and the reason.
Always exits 0 for those; 2 for a file or line that does not exist.

Uses the Neovim server named by NVIM, as set inside a Neovim terminal.
"""

import os
import re
import subprocess
import sys
from pathlib import Path

LUA = Path(__file__).with_name("open_stop.lua")
TIMEOUT = 5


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


def main(argv: list[str]) -> int:
    if len(argv) not in (2, 3) or not (argv[1].isascii() and argv[1].isdigit()) or int(argv[1]) < 1:
        print("usage: open_stop.py FILE LINE [SYMBOL]", file=sys.stderr)
        return 2
    file, line, symbol = Path(argv[0]).expanduser().resolve(), int(argv[1]), (argv + [""])[2]
    if not file.is_file():
        print(f"open_stop.py: {file} is not a file", file=sys.stderr)
        return 2
    why = "NVIM is unset"
    if address := os.getenv("NVIM"):
        done, why = remote(address, file, line, symbol)
        if done:
            print(why)
            return 0
    print(":e +" + str(line) + " " + re.sub(r"([ \t\\|\"'%#<>*?\[{`$!])", r"\\\1", str(file)))
    print(f"(not opened in nvim: {why})")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

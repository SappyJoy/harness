#!/usr/bin/env python3
"""PreToolUse hook on Bash: refuses a copy (scp, rsync, sftp) to or from a host reached over
a way in fleet.toml that may not carry files (for example, a metered jump host), and names the ways that
may. A host counts as that way when it is its alias, resolves to the same address
(`ssh -G`), or jumps through it (ProxyJump, -J, a ProxyCommand naming it). Fails open: a
crash or an unreadable list lets the command through. Standard library only.

Input: the hook event as JSON on stdin. Output: a deny decision as hook JSON, or nothing.
"""
import functools
import json
import os
import re
import shlex
import shutil
import subprocess
import sys

COPIERS = {"scp", "rsync", "sftp"}
# Words before the program: assignments, wrappers and their options or numbers (`timeout 60`),
# and the shell's keywords (`for f in a; do scp …`).
WRAPPERS = {"sudo", "env", "nice", "nohup", "time", "timeout", "exec", "command", "heavy", "ionice", "stdbuf", "xargs",
            "if", "while", "until", "then", "do", "else", "elif", "{", "!"}
HEREDOC = re.compile(r"<<-?\s*(['\"]?)(\w+)\1")
LEAD = re.compile(r"^(\w+=.*|-.*|\d+[A-Za-z]?)$")
VALUED = {"-c", "-D", "-F", "-i", "-l", "-P", "-S", "-X", "-B", "-b", "-R", "-s"}  # scp and sftp
TARGET = re.compile(r"^(?:[^@/:\s]+@)?(\[[^\]]+\]|[^@/:\s\[\]]+):")
URL = re.compile(r"^(?:scp|sftp|rsync)://(?:[^@/]+@)?(\[[^\]]+\]|[^/:@]+)")
LOOPBACK = re.compile(r"^(localhost|127\.|::1$|\[::1\])")


def words(command: str) -> list:
    lexer = shlex.shlex(command, posix=True, punctuation_chars=True)
    lexer.whitespace_split = True
    return list(lexer)


def bare(host: str) -> str:
    """`user@host:port` -> host."""
    host = host.rsplit("@", 1)[-1]
    return host.strip("[]") if host.startswith("[") else host.split(":")[0]


def option(text: str) -> set:
    key, _, value = text.replace("=", " ", 1).partition(" ")
    key = key.lower()
    if key == "proxyjump":
        return jumps(value)
    if key == "proxycommand":
        return {bare(w) for w in value.split() if w}
    return set()


def jumps(text: str) -> set:
    return {bare(h) for h in text.split(",") if h.strip()}


def hosts_in(prog: str, args: list) -> set:
    """For scp, sftp and ssh (an rsync -e command): -J and -o take a value; for rsync, -e and
    --rsh do (its -J and -o are flags)."""
    out, positional, k = set(), [], 0
    rsync = prog == "rsync"
    while k < len(args):
        a, nxt = args[k], args[k + 1] if k + 1 < len(args) else ""
        if a in (("-e", "--rsh") if rsync else ("-J", "-o")) and nxt:
            out |= hosts_in("ssh", words(nxt)[1:]) if rsync else jumps(nxt) if a == "-J" else option(nxt)
            k += 2
            continue
        if rsync and a.startswith("--rsh="):
            out |= hosts_in("ssh", words(a[6:])[1:])
        elif not rsync and a[:2] in ("-J", "-o") and len(a) > 2:
            out |= jumps(a[2:]) if a.startswith("-J") else option(a[2:])
        elif not rsync and (a in VALUED or (prog == "ssh" and a == "-p")):
            k += 1
        elif not a.startswith("-"):
            positional.append(a)
        k += 1
    for a in positional:
        m = URL.match(a) or TARGET.match(a)
        if m:
            out.add(m.group(1).strip("[]"))
    if prog == "sftp" and positional:
        out.add(bare(positional[0]))
    return out


def without_heredocs(command: str) -> str:
    """The command with each here-document's body left out: it is text, not commands."""
    out, end = [], None
    for line in command.split("\n"):
        if end is not None:
            end = None if line.strip() == end else end
            continue
        out.append(line)
        m = HEREDOC.search(line)
        end = m.group(2) if m else None
    return "\n".join(out)


def copy_hosts(command: str) -> set:
    """The hosts a command copies to or from, or jumps through, with scp, rsync or sftp."""
    try:  # a line break ends a command, like `;` (a backslash before it doesn't)
        ws = words(without_heredocs(command).replace("\\\n", " ").replace("\n", " ; "))
    except ValueError:
        return set()
    segments = [[]]
    for w in ws:
        if w and set(w) <= set(";&|()<>"):
            segments.append([])
        else:
            segments[-1].append(w)
    out = set()
    for seg in segments:
        k = next((i for i, w in enumerate(seg) if not LEAD.match(w) and os.path.basename(w) not in WRAPPERS), None)
        if k and os.path.basename(seg[k]) not in COPIERS and seg[k - 1].startswith("-") and any(
                os.path.basename(w) in WRAPPERS for w in seg[:k]):
            # a wrapper's option value (`sudo -u me`, `timeout -s KILL 60`) isn't the program:
            # the copier word after it is
            k = next((i for i in range(k, len(seg)) if os.path.basename(seg[i]) in COPIERS), k)
        if k is not None and os.path.basename(seg[k]) in COPIERS:
            out |= hosts_in(os.path.basename(seg[k]), seg[k + 1:])
    return out


@functools.lru_cache(maxsize=None)
def resolved(host: str) -> dict:
    ssh = shutil.which("ssh")
    if not ssh:
        return {}
    try:
        p = subprocess.run([ssh, "-G", host], capture_output=True, text=True, timeout=5)
    except (OSError, subprocess.TimeoutExpired):
        return {}
    return dict(line.split(" ", 1) for line in p.stdout.splitlines() if " " in line)


def identity(host: str) -> str:
    """Where a host really is: its address, or for a loopback one, the port and the jump too."""
    g = resolved(host)
    name = g.get("hostname", host).lower()
    return f"{name}:{g.get('port', '22')}^{g.get('proxyjump', 'none')}" if LOOPBACK.match(name) else name


def names(host: str) -> list:
    """The host itself first, then what it jumps through."""
    g = resolved(host)
    hops = sorted({bare(h) for h in g.get("proxyjump", "none").split(",") if h != "none"}
                  | {bare(w) for w in g.get("proxycommand", "none").split() if g.get("proxycommand")})
    return [host, identity(host)] + hops + [identity(h) for h in hops]


def refusal(fleet, command: str):
    targets = copy_hosts(command)
    bad = {}
    for m in fleet.machines:
        for w in m.ways:
            if not w.files:
                bad[w.alias] = bad[identity(w.alias)] = (m, w)
    hit = next((bad[n] for t in sorted(targets) for n in names(t) if n in bad), None)
    if not hit:
        return None
    m, w = hit
    dests = [x for x in fleet.machines if any(v.alias in targets for v in x.ways)] or [m]
    instead = [f"copy to `{x.name}` over {' or '.join(f'`{v.ssh}`' for v in x.ways if v.files)}"
               for x in dests if any(v.files for v in x.ways)]
    return (f"fleet: this copy goes over `{w.ssh}` ({w.via or m.name}), a way for commands, never files. "
            + (f"Instead, {'; '.join(instead)}." if instead else f"No way to `{dests[0].name}` may carry files."))


def main() -> int:
    try:
        event = json.load(sys.stdin)
        tool_input = event.get("tool_input", {})
        command = tool_input.get("command", tool_input.get("cmd", ""))
        if not re.search(r"\b(scp|rsync|sftp)\b", command):
            return 0
        import fleet_list

        why = refusal(fleet_list.load(), command)
    except Exception:  # a guard that crashes lets the command through
        return 0
    if why:
        print(json.dumps({"hookSpecificOutput": {"hookEventName": "PreToolUse",
                                                 "permissionDecision": "deny",
                                                 "permissionDecisionReason": why}}))
    return 0


if __name__ == "__main__":
    sys.exit(main())

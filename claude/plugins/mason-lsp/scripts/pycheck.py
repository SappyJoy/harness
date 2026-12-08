"""Python: which files an edit can break, and basedpyright's errors on them.

`dependents` picks the changed files, the files that import them, and the files that
mention a name the edit took away or redefined (a renamed field, a function whose
signature changed). `errors` runs basedpyright on those files in a copy of the project.
"""

from __future__ import annotations

import ast
import json
import keyword
import re
import subprocess
from pathlib import Path, PurePosixPath

DEF = re.compile(r"^\s*(?:async\s+)?(?:def|class)\s+([A-Za-z_]\w*)")
# Names other files can use: attributes (`.name`), keyword arguments (`name=`), module
# globals (`NAME = ` at the margin) and annotated fields (`name: type`). Locals and
# parameters can't break another file, and their names are often common words.
MEMBER = re.compile(r"\.([A-Za-z_]\w*)|\b([A-Za-z_]\w*)=(?!=)|^([A-Za-z_]\w*)\s*=(?!=)|^\s*([A-Za-z_]\w*)\s*:(?!=)")
IMPORT = re.compile(r"^\s*(?:from|import)\s.*$", re.M)
SKIP_NAMES = set(keyword.kwlist) | {"self", "cls", "None", "True", "False", "return"}
MAX_FILES = 200
SUFFIXES = (".py", ".pyi")

# (line, rule, message) per file
Errors = dict[str, list[tuple[int, str, str]]]


def is_python(path: str) -> bool:
    return path.endswith(SUFFIXES)


def module_names(rel: str) -> set[str]:
    """How other files may import it: `odi.solvers.models.base` and `base`."""
    parts = list(PurePosixPath(rel).with_suffix("").parts)
    if parts and parts[-1] == "__init__":
        parts = parts[:-1]
    if len(parts) > 1 and parts[0] in ("src", "lib"):
        parts = parts[1:]
    if not parts:
        return set()
    return {parts[-1], ".".join(parts)}


def members(line: str) -> set[str]:
    return {next(g for g in m.groups() if g) for m in MEMBER.finditer(line)}


HUNK = re.compile(r"^@@ -(\d+)(?:,\d+)? \+(\d+)(?:,\d+)? @@")


def headers(text: str | None) -> list[tuple[int, int, str]]:
    """Each def's and class's header, as (first line, last line, name): from the `def`
    line to the line before its body, so a signature spread over lines is all in it."""
    if not text:
        return []
    try:
        tree = ast.parse(text)
    except (SyntaxError, ValueError):
        return []
    found = []
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)) and node.body:
            first = node.body[0]
            body = min([first.lineno, *(d.lineno for d in getattr(first, "decorator_list", []))])
            found.append((node.lineno, max(node.lineno, body - 1), node.name))
    return found


def _header_name(heads: list[tuple[int, int, str]], line: int) -> str | None:
    inside = [(first, name) for first, last, name in heads if first <= line <= last]
    return max(inside)[1] if inside else None  # the innermost


def changed_names(diff: str, old_text: str | None = None, new_text: str | None = None) -> set[str]:
    """From a unified diff (-U0) of one file and the file before and after it: the
    functions and classes whose header lines changed (a signature, even one spread over
    lines), and the members (see MEMBER) on other removed lines that no added line has."""
    heads = {"-": headers(old_text), "+": headers(new_text)}
    removed, added, defs = set(), set(), set()
    numbers = {"-": 0, "+": 0}
    in_hunk = False
    for line in diff.splitlines():
        m = HUNK.match(line)
        if m:
            numbers = {"-": int(m[1]), "+": int(m[2])}
            in_hunk = True
            continue
        if line.startswith("diff --git"):
            in_hunk = False
        if not in_hunk or line[:1] not in ("-", "+"):
            continue
        sign, body = line[0], line[1:]
        number = numbers[sign]
        numbers[sign] += 1
        name = _header_name(heads[sign], number)
        m = DEF.match(body)
        if name or m:
            defs.add(name or m[1])
            continue
        (removed if sign == "-" else added).update(members(body))
    return {n for n in (removed - added) | defs if n not in SKIP_NAMES and len(n) > 2}


def diffs_against_head(root: Path, rels: list[str]) -> dict[str, str]:
    """`git diff HEAD -U0` of each file, from one call."""
    if not rels:
        return {}
    done = subprocess.run(["git", "-C", str(root), "-c", "core.quotePath=false", "diff", "HEAD",
                           "-U0", "--no-color", "--no-ext-diff", "--no-renames", "--", *rels],
                          capture_output=True, text=True, timeout=20)
    if done.returncode != 0:
        return {}
    found: dict[str, str] = {}
    for chunk in re.split(r"^(?=diff --git )", done.stdout, flags=re.M):
        first = chunk.split("\n", 1)[0]
        for rel in rels:
            if first.endswith(f" b/{rel}"):
                found[rel] = chunk
                break
    return found


def head_texts(root: Path, rels: list[str]) -> dict[str, str]:
    """The files as the last commit has them; a file it doesn't have is left out."""
    if not rels:
        return {}
    done = subprocess.run(["git", "-C", str(root), "cat-file", "--batch"],
                          input="".join(f"HEAD:{rel}\n" for rel in rels).encode(),
                          capture_output=True, timeout=20)
    if done.returncode != 0:
        return {}
    out, pos, found = done.stdout, 0, {}
    for rel in rels:
        end = out.find(b"\n", pos)
        if end < 0:
            break
        header = out[pos:end].split()
        if len(header) < 3 or header[-1] == b"missing":
            pos = end + 1
            continue
        size = int(header[2])
        found[rel] = out[end + 1:end + 1 + size].decode(errors="replace")
        pos = end + 1 + size + 1
    return found


def dependents(texts: dict[str, str], changed: list[str], names: set[str]) -> list[str]:
    """The changed files, then the files importing them, then those mentioning `names`.
    `texts`: every Python file of the project by path."""
    modules = set().union(*(module_names(c) for c in changed)) if changed else set()
    imports = _any_word(modules)
    mentions = _any_word(names)
    importers, mentioners = [], []
    for path, text in texts.items():
        if path in changed:
            continue
        if imports and any(imports.search(line) for line in IMPORT.findall(text)):
            importers.append(path)
        elif mentions and mentions.search(text):
            mentioners.append(path)
    picked = [c for c in changed if c in texts] + sorted(importers) + sorted(mentioners)
    return picked[:MAX_FILES]


def _any_word(words: set[str]) -> re.Pattern | None:
    if not words:
        return None
    return re.compile(r"\b(?:" + "|".join(map(re.escape, sorted(words))) + r")\b")


def errors(tree: Path, files: list[str], launcher: Path, python: Path | None,
           timeout: float) -> Errors | None:
    """basedpyright's errors per file, run in `tree`; None when it couldn't run."""
    present = [f for f in files if (tree / f).is_file()]
    found: Errors = {f: [] for f in files}
    if not present:
        return found
    cmd = [str(launcher), "basedpyright", "--outputjson", "--level", "error"]
    if python:
        cmd += ["--pythonpath", str(python)]
    try:
        done = subprocess.run(cmd + present, cwd=tree, capture_output=True, text=True, timeout=timeout)
        report = json.loads(done.stdout)
    except (OSError, subprocess.SubprocessError, ValueError):
        return None
    prefix = str(tree.resolve()) + "/"
    for d in report.get("generalDiagnostics", []):
        if d.get("severity") != "error":
            continue
        path = str(Path(d.get("file", "")).resolve()).removeprefix(prefix)
        message = d.get("message", "").replace(prefix, "")
        found.setdefault(path, []).append(
            (d.get("range", {}).get("start", {}).get("line", 0) + 1, d.get("rule", ""), message))
    return found

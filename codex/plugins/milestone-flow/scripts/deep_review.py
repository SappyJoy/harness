#!/usr/bin/env python3
"""Deterministic bounded diff slicer & deduplicator for 3-lens Codex gate/audit review.

Subcommands (strictly read-only on `--repo`, zero LLM tokens, Python 3 stdlib only):
  prepare   Build noise-filtered bounded `-U6` diff chunks (`<=350L`, `<=4` files/chunk),
            ready-to-dispatch per-lens prompts for 3 parallel read-only `milestone-reviewer`
            subagents (`logic_state_edge_cases`, `live_env_io_integration`,
            `invariants_security_verification`), and `manifest.json`.
  dedupe    Validate raw slice JSON findings, deterministically cluster/deduplicate and
            prioritize by severity + corroboration, and render JSON + Markdown reports.
"""

from __future__ import annotations

import argparse
from dataclasses import dataclass
import fnmatch
import json
import os
from pathlib import Path
import re
import subprocess
import sys
from typing import Any

SCHEMA_VERSION = 1

DEFAULT_MODEL = "gpt-6.2-astra"
DEFAULT_REASONING_EFFORT = "high"
VALID_REASONING_EFFORTS = ("low", "medium", "high", "xhigh")
MODEL_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]*$")

DEFAULT_CONTEXT_LINES = 6
MIN_CONTEXT_LINES = 0
MAX_CONTEXT_LINES = 20

DEFAULT_MAX_CHUNK_LINES = 350
MIN_MAX_CHUNK_LINES = 60

DEFAULT_MAX_FILES_PER_CHUNK = 4
DEFAULT_MAX_CHUNKS = 4
DEFAULT_MAX_TOTAL_DIFF_LINES = 1400
DEFAULT_MAX_CONCURRENT_CHUNKS = 2
DEFAULT_MAX_FINDINGS_PER_SLICE = 5
DEFAULT_MAX_FINDINGS = 15

SEVERITY_ORDER = ("critical", "high", "medium", "low")
SEVERITY_RANK: dict[str, int] = {s: idx for idx, s in enumerate(SEVERITY_ORDER)}

FINDING_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "slice": {"type": "string"},
        "chunk_id": {"type": "integer"},
        "findings": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "file": {"type": "string"},
                    "lines": {"type": "string"},
                    "severity": {
                        "type": "string",
                        "enum": list(SEVERITY_ORDER),
                    },
                    "root_cause_key": {"type": "string"},
                    "summary": {"type": "string"},
                    "mechanism": {"type": "string"},
                    "evidence": {"type": "string"},
                },
                "required": [
                    "file",
                    "lines",
                    "severity",
                    "root_cause_key",
                    "summary",
                    "mechanism",
                ],
            },
        },
    },
    "required": ["findings"],
}

REVIEW_SLICES: tuple[dict[str, str], ...] = (
    {
        "id": "logic_state_edge_cases",
        "title": "Logic, State & Edge Cases",
        "focus": (
            "Focus strictly on algorithmic correctness, control-flow and state-transition bugs, "
            "off-by-one/boundary conditions, null/empty/NaN/Infinity/malformed inputs, type-coercion "
            "pitfalls (e.g. truthy string booleans, float truncation), parser/regex flaws, silent "
            "error swallowing, and unreachable or contradictory branches."
        ),
    },
    {
        "id": "live_env_io_integration",
        "title": "Live Environment, I/O & Integration",
        "focus": (
            "Focus strictly on OS/subprocess/signal/timeout lifecycle hazards (process-group teardown, "
            "inherited pipes, blocking waits), filesystem/locking/database transaction & read-only mount "
            "safety, HTTP/API/socket protocol, header-ordering, and serialization assumptions, hardcoded "
            "paths/environment/platform assumptions, and resource leaks or unbounded O(N^2) I/O loops."
        ),
    },
    {
        "id": "invariants_security_verification",
        "title": "Invariants, Security & Verification Gaps",
        "focus": (
            "Focus strictly on cross-module and backend/UI contract mismatches (schemas, units, enums, "
            "stale caches, filtering/truncation ordering bugs), security and input/path/command/XSS/injection "
            "validation bypasses, regressions in existing callers/hooks/configs, and acceptance-criteria "
            "(Result) claims or critical error paths that tests contradict or leave unverified."
        ),
    },
)

LOCKFILE_BASENAMES: frozenset[str] = frozenset(
    {
        "package-lock.json",
        "npm-shrinkwrap.json",
        "shrinkwrap.json",
        "yarn.lock",
        "pnpm-lock.yaml",
        "uv.lock",
        "poetry.lock",
        "cargo.lock",
        "gemfile.lock",
        "composer.lock",
        "go.sum",
        "podfile.lock",
        "flake.lock",
        "pipfile.lock",
        "bun.lock",
        "bun.lockb",
        "mix.lock",
        "packages.lock.json",
    }
)

GENERATED_FILENAME_PATTERNS: tuple[str, ...] = (
    "*.min.js",
    "*.min.css",
    "*.bundle.js",
    "*.chunk.js",
    "*.js.map",
    "*.css.map",
    "*.map",
    "*.pb.go",
    "*_pb2.py",
    "*_pb2_grpc.py",
    "*.generated.*",
    "*.gen.*",
    "*.g.dart",
    "*.freezed.dart",
    "*.snap",
    "*.pyc",
    "*.pyo",
)

BINARY_EXTENSIONS: frozenset[str] = frozenset(
    {
        ".png",
        ".jpg",
        ".jpeg",
        ".webp",
        ".gif",
        ".ico",
        ".bmp",
        ".pdf",
        ".zip",
        ".tar",
        ".gz",
        ".bz2",
        ".xz",
        ".7z",
        ".whl",
        ".onnx",
        ".om",
        ".omc",
        ".ms",
        ".pt",
        ".pth",
        ".ckpt",
        ".safetensors",
        ".bin",
        ".so",
        ".dll",
        ".dylib",
        ".a",
        ".o",
        ".class",
        ".jar",
        ".wasm",
        ".cast",
        ".mp4",
        ".mov",
        ".mp3",
        ".wav",
        ".woff",
        ".woff2",
        ".ttf",
        ".otf",
        ".eot",
        ".sqlite",
        ".sqlite3",
        ".db",
        ".parquet",
        ".arrow",
        ".npy",
        ".npz",
    }
)

ALWAYS_EXCLUDED_DIR_PARTS: frozenset[str] = frozenset(
    {
        "node_modules",
        "__pycache__",
        ".venv",
        ".mypy_cache",
        ".pytest_cache",
        ".tox",
        ".next",
        ".nuxt",
    }
)

TOP_LEVEL_BUILD_DIRS: frozenset[str] = frozenset(
    {
        "dist",
        "build",
        "vendor",
        "coverage",
        "venv",
    }
)

ARCHIVE_PREFIXES: tuple[str, ...] = (
    ".agent/archive/",
    ".agent/review/",
    ".agent/think/",
    "notes/assets/",
)

EXECUTABLE_DOC_RE = re.compile(
    r"(?:^|/)(?:SKILL\.md|AGENTS\.md|CLAUDE\.md)$|(?:^|/)(?:agents|rules)/[^/]+\.(?:md|toml)$"
)

TEST_PATH_RE = re.compile(
    r"(?:^|/)(?:tests?|__tests__|spec)/|(?:^|/)test_[^/]+\.py$|_test\.(?:py|go|rs|js|ts)$|\.(?:test|spec)\.[jt]sx?$"
)

DOC_EXTENSIONS: frozenset[str] = frozenset({".md", ".rst", ".txt", ".adoc"})

HUNK_HEADER_RE = re.compile(r"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@(.*)$")

GENERATED_MARKER_RE = re.compile(
    r"^\s*(?:#|//|/\*|--|;)\s*(?:code generated\b|do not edit\b|@generated\b|auto-generated\b|this file is automatically generated\b)",
    re.IGNORECASE,
)

FENCED_JSON_RE = re.compile(r"^\s*```(?:json)?\s*\n(.*?)\n```\s*$", re.DOTALL | re.IGNORECASE)

STOPWORDS: frozenset[str] = frozenset(
    {
        "the",
        "and",
        "for",
        "with",
        "when",
        "that",
        "this",
        "from",
        "into",
        "does",
        "not",
        "are",
        "was",
        "were",
        "been",
        "being",
        "have",
        "has",
        "had",
        "can",
        "could",
        "will",
        "would",
        "should",
        "may",
        "might",
        "must",
        "only",
        "also",
        "still",
        "even",
        "just",
        "very",
        "more",
        "most",
        "less",
        "than",
        "then",
        "because",
        "without",
        "within",
        "before",
        "after",
        "during",
        "while",
        "where",
        "which",
        "what",
        "who",
        "how",
        "any",
        "all",
        "each",
        "every",
        "some",
        "such",
        "same",
        "other",
        "both",
        "either",
        "neither",
        "line",
        "lines",
        "code",
        "file",
        "files",
        "bug",
        "bugs",
        "issue",
        "error",
        "errors",
        "function",
        "method",
        "class",
        "module",
        "value",
        "values",
        "input",
        "output",
        "result",
        "return",
        "returns",
        "returned",
        "call",
        "calls",
        "called",
        "caller",
        "using",
        "used",
        "uses",
        "causes",
        "cause",
        "causing",
        "leads",
        "lead",
        "fails",
        "fail",
        "failing",
        "failure",
        "check",
        "checks",
        "checked",
        "missing",
        "never",
        "always",
        "instead",
        "allows",
        "allow",
        "break",
        "breaks",
        "broken",
    }
)


@dataclass
class NumstatEntry:
    path: str
    added: int
    deleted: int
    is_binary: bool
    old_path: str | None = None


@dataclass
class DiffHunk:
    header: str
    old_start: int
    old_count: int
    new_start: int
    new_count: int
    lines: list[str]


@dataclass
class FileDiff:
    path: str
    header_lines: list[str]
    hunks: list[DiffHunk]
    added: int = 0
    deleted: int = 0
    priority: int = 0

    def total_lines(self) -> int:
        return len(self.header_lines) + sum(1 + len(h.lines) for h in self.hunks)


@dataclass
class DiffChunk:
    chunk_id: int
    files: list[str]
    file_parts: list[FileDiff]
    line_count: int
    diff_text: str
    annotated_diff_text: str


@dataclass
class PreparedDiff:
    repo: str
    diff_range: str
    context_lines: int
    max_chunk_lines: int
    max_files_per_chunk: int
    max_chunks: int
    max_total_diff_lines: int
    total_changed_files: int
    included_files: list[dict[str, Any]]
    excluded_files: list[dict[str, Any]]
    omitted_files: list[dict[str, Any]]
    chunks: list[DiffChunk]
    total_rendered_lines: int


def normalize_repo_path(raw: str) -> str:
    """Normalize a repository-relative path without stripping real top-level `a/` or `b/` dirs."""
    p = str(raw or "").strip().replace("\\", "/")
    while p.startswith("./"):
        p = p[2:]
    return p.strip("/")


def normalize_finding_path(raw: str, known_paths: set[str] | None = None) -> str:
    """Normalize a reviewer-emitted path, stripping diff `a/`/`b/` prefixes when not a real repo path."""
    p = normalize_repo_path(raw)
    if (p.startswith("a/") or p.startswith("b/")) and (not known_paths or p not in known_paths):
        candidate = p[2:]
        if not known_paths or candidate in known_paths:
            return candidate
    return p


def normalize_rel_path(raw: str) -> str:
    """Backwards-compatible alias for repo path normalization (preserves top-level `a/` and `b/`)."""
    return normalize_repo_path(raw)


def _normalize_str_list(val: Any) -> list[str]:
    if val is None:
        return []
    if isinstance(val, str):
        s = val.strip()
        return [s] if s else []
    if isinstance(val, (list, tuple, set)):
        items = [str(x).strip() for x in val if x is not None and str(x).strip()]
        return sorted(items) if isinstance(val, set) else items
    s = str(val).strip()
    return [s] if s else []


def validate_model(model: str) -> str:
    cleaned = str(model or "").strip()
    if not cleaned or not MODEL_NAME_RE.match(cleaned):
        raise ValueError(f"Invalid model {model!r}; expected non-empty identifier (e.g. {DEFAULT_MODEL!r})")
    return cleaned


def validate_reasoning_effort(effort: str) -> str:
    cleaned = str(effort or "").strip().lower()
    if cleaned not in VALID_REASONING_EFFORTS:
        raise ValueError(
            f"Invalid reasoning effort {effort!r}; expected one of {VALID_REASONING_EFFORTS}"
        )
    return cleaned


def classify_excluded_path(
    path: str,
    *,
    is_binary: bool = False,
    extra_excludes: list[str] | tuple[str, ...] = (),
) -> tuple[bool, str]:
    norm = normalize_rel_path(path)
    if not norm:
        return True, "empty_path"
    if is_binary:
        return True, "binary"
    if norm == "REVIEW.md" or any(norm.startswith(prefix) for prefix in ARCHIVE_PREFIXES):
        return True, "archive_or_review_noise"

    parts = norm.split("/")
    basename = parts[-1]
    lower_base = basename.lower()

    if lower_base in LOCKFILE_BASENAMES:
        return True, "lockfile"
    if len(parts) > 1 and parts[0] in TOP_LEVEL_BUILD_DIRS:
        return True, "generated_or_vendored_dir"
    if any(part in ALWAYS_EXCLUDED_DIR_PARTS for part in parts[:-1]):
        return True, "generated_or_vendored_dir"

    for pat in GENERATED_FILENAME_PATTERNS:
        if fnmatch.fnmatch(lower_base, pat):
            return True, "generated_or_minified"

    ext = Path(lower_base).suffix
    if ext in BINARY_EXTENSIONS:
        return True, "binary_extension"

    for pat in extra_excludes:
        if pat and (fnmatch.fnmatch(norm, pat) or fnmatch.fnmatch(basename, pat)):
            return True, "excluded_pattern"

    return False, ""


def file_priority(path: str) -> int:
    norm = normalize_rel_path(path)
    if EXECUTABLE_DOC_RE.search(norm):
        return 1
    if TEST_PATH_RE.search(norm):
        return 2
    ext = Path(norm.lower()).suffix
    if ext in DOC_EXTENSIONS or norm.startswith(".agent/milestones/") or norm in ("ROADMAP.md", "INBOX.md"):
        return 3
    return 0


def _validate_diff_range(diff_range: str) -> str:
    cleaned = str(diff_range or "").strip()
    if not cleaned:
        raise ValueError("diff_range must be non-empty")
    if cleaned.startswith("-"):
        raise ValueError(f"diff_range must not start with '-': {cleaned!r}")
    if any(ch.isspace() or ch == "\x00" for ch in cleaned):
        raise ValueError("diff_range must not contain whitespace or control characters")
    return cleaned


def _run_git(repo: Path, args: list[str], *, timeout: float = 60.0) -> str:
    env = dict(os.environ)
    env["GIT_TERMINAL_PROMPT"] = "0"
    try:
        proc = subprocess.run(
            ["git", "-C", str(repo), "-c", "core.quotepath=false", *args],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            env=env,
            timeout=timeout,
        )
    except subprocess.TimeoutExpired as exc:
        raise RuntimeError(f"git {' '.join(args[:4])} timed out after {timeout:.0f}s in {repo}") from exc
    stdout = proc.stdout.decode("utf-8", errors="replace")
    if proc.returncode != 0:
        stderr = proc.stderr.decode("utf-8", errors="replace").strip()
        msg = stderr or stdout.strip() or f"git exited {proc.returncode}"
        raise RuntimeError(f"git {' '.join(args[:4])} failed in {repo}: {msg}")
    return stdout


def _unquote_git_path(raw: str) -> str:
    """Decode a git C-quoted path token (e.g. `\"b/foo\\tbar.py\"`) into a UTF-8 string."""
    s = raw.strip()
    if len(s) >= 2 and s[0] == '"' and s[-1] == '"':
        inner = s[1:-1]
        out = bytearray()
        i = 0
        n = len(inner)
        simple = {"a": 7, "b": 8, "t": 9, "n": 10, "v": 11, "f": 12, "r": 13, '"': 34, "\\": 92}
        while i < n:
            ch = inner[i]
            if ch == "\\" and i + 1 < n:
                nxt = inner[i + 1]
                if nxt in simple:
                    out.append(simple[nxt])
                    i += 2
                    continue
                if "0" <= nxt <= "7":
                    j = i + 1
                    while j < min(n, i + 4) and "0" <= inner[j] <= "7":
                        j += 1
                    out.append(int(inner[i + 1 : j], 8) & 0xFF)
                    i = j
                    continue
            out.extend(ch.encode("utf-8"))
            i += 1
        return out.decode("utf-8", errors="replace")
    return s


def _parse_diff_git_header_dst(line: str) -> str | None:
    """Extract destination path from `diff --git a/... b/...` (supporting C-quoted and `' b/'` paths)."""
    rest = line[len("diff --git ") :]
    if not rest:
        return None

    # Case 1: destination is C-quoted at end of line (works for both quoted and unquoted source).
    if rest.endswith('"'):
        # Scan backward to matching unescaped opening quote preceded by space (or start).
        i = len(rest) - 2
        while i >= 0:
            if rest[i] == '"':
                bs = 0
                k = i - 1
                while k >= 0 and rest[k] == "\\":
                    bs += 1
                    k -= 1
                if bs % 2 == 0 and (i == 0 or rest[i - 1] == " "):
                    dst = _unquote_git_path(rest[i:])
                    return dst[2:] if dst.startswith("b/") else dst
            i -= 1

    # Case 2: source is C-quoted and destination is unquoted (may contain spaces).
    if rest.startswith('"'):
        i = 1
        n = len(rest)
        while i < n:
            if rest[i] == "\\" and i + 1 < n:
                i += 2
                continue
            if rest[i] == '"':
                i += 1
                break
            i += 1
        tail = rest[i:].lstrip(" ")
        if tail:
            return tail[2:] if tail.startswith("b/") else tail
        return None

    # Case 3: both unquoted — check exact symmetric `a/<p> b/<p>` first (handles `' b/'` in `<p>`).
    if rest.startswith("a/"):
        if len(rest) % 2 == 1:
            mid = len(rest) // 2
            if rest[mid] == " ":
                left = rest[:mid]
                right = rest[mid + 1 :]
                if left.startswith("a/") and right.startswith("b/") and left[2:] == right[2:]:
                    return right[2:]
        idx = rest.rfind(" b/")
        if idx != -1:
            return rest[idx + 3 :]
    return None


def parse_numstat_z(raw: str) -> list[NumstatEntry]:
    entries: list[NumstatEntry] = []
    tokens = raw.split("\x00")
    i = 0
    n = len(tokens)
    while i < n:
        tok = tokens[i]
        i += 1
        if not tok:
            continue
        parts = tok.split("\t", 2)
        if len(parts) != 3:
            continue
        add_s, del_s, path_s = parts
        old_path: str | None = None
        if path_s == "":
            # `git diff --numstat -z -M` rename format: "add\tdel\t\0old_path\0new_path\0"
            if i + 1 < n:
                old_path = tokens[i]
                path_s = tokens[i + 1]
                i += 2
            else:
                continue
        is_binary = add_s == "-" or del_s == "-"
        added = int(add_s) if add_s.isdigit() else 0
        deleted = int(del_s) if del_s.isdigit() else 0
        entries.append(
            NumstatEntry(
                path=normalize_repo_path(path_s),
                added=added,
                deleted=deleted,
                is_binary=is_binary,
                old_path=normalize_repo_path(old_path) if old_path else None,
            )
        )
    return entries


def parse_unified_diff(diff_text: str) -> list[FileDiff]:
    results: list[FileDiff] = []
    cur_header: list[str] = []
    cur_hunks: list[DiffHunk] = []
    cur_hunk: DiffHunk | None = None
    cur_path: str | None = None
    fallback_path: str | None = None
    is_binary_block = False

    def flush_hunk() -> None:
        nonlocal cur_hunk
        if cur_hunk is not None:
            cur_hunks.append(cur_hunk)
            cur_hunk = None

    def flush_file() -> None:
        nonlocal cur_header, cur_hunks, cur_path, fallback_path, is_binary_block
        flush_hunk()
        path = cur_path or fallback_path
        if path and not is_binary_block and cur_hunks:
            results.append(
                FileDiff(
                    path=normalize_repo_path(path),
                    header_lines=cur_header,
                    hunks=cur_hunks,
                )
            )
        cur_header = []
        cur_hunks = []
        cur_path = None
        fallback_path = None
        is_binary_block = False

    # Split strictly on LF so bare CR, form feeds, or Unicode line separators inside
    # diffed lines never fabricate bogus unprefixed lines or premature `diff --git` headers.
    raw_lines = diff_text.split("\n")
    if raw_lines and raw_lines[-1] == "":
        raw_lines.pop()

    for line in raw_lines:
        if line.startswith("diff --git "):
            flush_file()
            cur_header = [line]
            dst = _parse_diff_git_header_dst(line)
            if dst:
                fallback_path = dst
            continue

        if cur_hunk is None:
            if line.startswith("+++ "):
                cur_header.append(line)
                target = _unquote_git_path(line[4:].rstrip("\t"))
                if target != "/dev/null":
                    cur_path = target[2:] if target.startswith("b/") else target
                continue
            if line.startswith("--- "):
                cur_header.append(line)
                src = _unquote_git_path(line[4:].rstrip("\t"))
                if src != "/dev/null":
                    fallback_path = src[2:] if src.startswith("a/") else src
                continue
            if line.startswith("Binary files ") or line == "GIT binary patch":
                is_binary_block = True
                continue
            hm = HUNK_HEADER_RE.match(line)
            if hm:
                old_start = int(hm.group(1))
                old_count = int(hm.group(2)) if hm.group(2) is not None else 1
                new_start = int(hm.group(3))
                new_count = int(hm.group(4)) if hm.group(4) is not None else 1
                cur_hunk = DiffHunk(
                    header=line,
                    old_start=old_start,
                    old_count=old_count,
                    new_start=new_start,
                    new_count=new_count,
                    lines=[],
                )
                continue
            if cur_header:
                cur_header.append(line)
        else:
            hm = HUNK_HEADER_RE.match(line)
            if hm:
                flush_hunk()
                old_start = int(hm.group(1))
                old_count = int(hm.group(2)) if hm.group(2) is not None else 1
                new_start = int(hm.group(3))
                new_count = int(hm.group(4)) if hm.group(4) is not None else 1
                cur_hunk = DiffHunk(
                    header=line,
                    old_start=old_start,
                    old_count=old_count,
                    new_start=new_start,
                    new_count=new_count,
                    lines=[],
                )
                continue
            cur_hunk.lines.append(line)

    flush_file()
    return results


def classify_generated_diff_content(file_diff: FileDiff) -> str | None:
    ext = Path(file_diff.path.lower()).suffix
    changed_lengths: list[int] = []
    is_deleted = any(ln.startswith("+++ /dev/null") for ln in file_diff.header_lines)
    for hunk in file_diff.hunks:
        check_prefixes = ("-", " ") if is_deleted else ("+", " ")
        start_ln = hunk.old_start if is_deleted else hunk.new_start
        if start_ln <= 5:
            checked = 0
            for ln in hunk.lines:
                if ln.startswith(check_prefixes):
                    content = ln[1:]
                    checked += 1
                    if GENERATED_MARKER_RE.match(content):
                        return "generated_header"
                    if checked >= 5:
                        break
        content_prefix = "-" if is_deleted else "+"
        for ln in hunk.lines:
            if ln.startswith(content_prefix):
                changed_lengths.append(len(ln) - 1)
    # Never classify prose docs (e.g. unwrapped Markdown paragraphs) as minified code.
    if changed_lengths and ext not in DOC_EXTENSIONS:
        total_chars = sum(changed_lengths)
        max_len = max(changed_lengths)
        avg_len = total_chars / len(changed_lengths)
        if total_chars >= 4000 and max_len > 1500 and avg_len > 500:
            return "minified_content"
    return None


def _take_hunk_prefix(hunk: DiffHunk, max_body_lines: int) -> tuple[DiffHunk, DiffHunk | None]:
    """Slice one prefix sub-hunk of at most `max_body_lines` lines in O(max_body_lines)."""
    budget = max(10, max_body_lines)
    total = len(hunk.lines)
    if total <= budget:
        return hunk, None

    suffix = ""
    hm = HUNK_HEADER_RE.match(hunk.header)
    if hm:
        suffix = hm.group(5) or ""

    end = budget
    # Never detach `\ No newline at end of file` from its preceding line or emit a 0-line sub-hunk.
    if end < total and hunk.lines[end].startswith("\\") and end > 1:
        end -= 1

    seg = hunk.lines[:end]
    sub_old_count = 0
    sub_new_count = 0
    for ln in seg:
        if ln.startswith("+"):
            sub_new_count += 1
        elif ln.startswith("-"):
            sub_old_count += 1
        elif ln.startswith(" "):
            sub_old_count += 1
            sub_new_count += 1

    first = DiffHunk(
        header=f"@@ -{hunk.old_start},{sub_old_count} +{hunk.new_start},{sub_new_count} @@{suffix}",
        old_start=hunk.old_start,
        old_count=sub_old_count,
        new_start=hunk.new_start,
        new_count=sub_new_count,
        lines=seg,
    )
    rest_old_start = hunk.old_start + sub_old_count
    rest_new_start = hunk.new_start + sub_new_count
    rest_old_count = max(0, hunk.old_count - sub_old_count)
    rest_new_count = max(0, hunk.new_count - sub_new_count)
    rest = DiffHunk(
        header=f"@@ -{rest_old_start},{rest_old_count} +{rest_new_start},{rest_new_count} @@{suffix}",
        old_start=rest_old_start,
        old_count=rest_old_count,
        new_start=rest_new_start,
        new_count=rest_new_count,
        lines=hunk.lines[end:],
    )
    return first, rest


def _split_oversized_hunk(hunk: DiffHunk, max_body_lines: int) -> list[DiffHunk]:
    """Split a single giant hunk into valid sub-hunks preserving accurate line numbers."""
    budget = max(10, max_body_lines)
    if len(hunk.lines) <= budget:
        return [hunk]

    sub_hunks: list[DiffHunk] = []
    cur: DiffHunk | None = hunk
    while cur is not None:
        first, rest = _take_hunk_prefix(cur, budget)
        sub_hunks.append(first)
        cur = rest
    return sub_hunks


def _split_file_diff_to_fit(
    file_diff: FileDiff,
    max_chunk_lines: int,
    *,
    first_chunk_budget: int | None = None,
) -> list[FileDiff]:
    """Partition a FileDiff cleanly on hunk (and if necessary sub-hunk) boundaries in linear time."""
    header_len = len(file_diff.header_lines)
    if first_chunk_budget is None and file_diff.total_lines() <= max_chunk_lines:
        return [file_diff]

    parts: list[FileDiff] = []
    pending_hunks: list[DiffHunk] = list(file_diff.hunks)
    cur_hunks: list[DiffHunk] = []
    cur_lines = header_len
    capped_first = min(first_chunk_budget, max_chunk_lines) if first_chunk_budget is not None else None
    active_limit = (
        capped_first
        if (capped_first is not None and capped_first >= header_len + 15)
        else max_chunk_lines
    )

    def flush_part() -> None:
        nonlocal cur_hunks, cur_lines, active_limit
        if cur_hunks:
            parts.append(
                FileDiff(
                    path=file_diff.path,
                    header_lines=list(file_diff.header_lines),
                    hunks=cur_hunks,
                    added=file_diff.added,
                    deleted=file_diff.deleted,
                    priority=file_diff.priority,
                )
            )
            cur_hunks = []
            cur_lines = header_len
        active_limit = max_chunk_lines

    i = 0
    while i < len(pending_hunks):
        h = pending_hunks[i]
        h_cost = 1 + len(h.lines)
        avail = active_limit - cur_lines

        if h_cost <= avail:
            cur_hunks.append(h)
            cur_lines += h_cost
            i += 1
            continue

        if cur_hunks and h_cost <= max_chunk_lines - header_len:
            flush_part()
            continue

        if avail >= 15:
            first_sub, rest_hunk = _take_hunk_prefix(h, avail - 1)
            cur_hunks.append(first_sub)
            cur_lines += 1 + len(first_sub.lines)
            if rest_hunk is not None:
                pending_hunks[i] = rest_hunk
                flush_part()
            else:
                i += 1
            continue

        if cur_hunks or active_limit < max_chunk_lines:
            flush_part()
            continue

        first_sub, rest_hunk = _take_hunk_prefix(h, max(10, max_chunk_lines - header_len - 1))
        cur_hunks.append(first_sub)
        cur_lines += 1 + len(first_sub.lines)
        flush_part()
        if rest_hunk is not None:
            pending_hunks[i] = rest_hunk
        else:
            i += 1

    flush_part()
    return parts


def render_file_diff(fd: FileDiff, *, annotate_lines: bool = False) -> list[str]:
    out: list[str] = list(fd.header_lines)
    for h in fd.hunks:
        out.append(h.header)
        if not annotate_lines:
            out.extend(h.lines)
            continue
        new_ln = h.new_start
        for ln in h.lines:
            if ln.startswith(("+", " ")):
                out.append(f"{new_ln:>5} |{ln}")
                new_ln += 1
            else:
                out.append(f"      |{ln}")
    return out


def build_bounded_chunks(
    file_diffs: list[FileDiff],
    *,
    max_chunk_lines: int = DEFAULT_MAX_CHUNK_LINES,
    max_files_per_chunk: int = DEFAULT_MAX_FILES_PER_CHUNK,
    max_chunks: int = DEFAULT_MAX_CHUNKS,
    max_total_diff_lines: int = DEFAULT_MAX_TOTAL_DIFF_LINES,
) -> tuple[list[DiffChunk], list[dict[str, Any]]]:
    """Deterministically pack FileDiffs into bounded chunks respecting every cap."""
    max_chunk_lines = max(MIN_MAX_CHUNK_LINES, int(max_chunk_lines))
    max_files_per_chunk = max(1, int(max_files_per_chunk))
    max_chunks = max(1, int(max_chunks))
    max_total_diff_lines = max(max_chunk_lines, int(max_total_diff_lines))

    # Deterministic priority order: core code -> executable docs -> tests -> prose docs,
    # keeping sibling directory files adjacent.
    ordered = sorted(
        file_diffs,
        key=lambda fd: (
            fd.priority,
            str(Path(fd.path).parent),
            Path(fd.path).name,
            fd.path,
        ),
    )

    chunks: list[DiffChunk] = []
    omitted_by_path: dict[str, int] = {}
    cur_parts: list[FileDiff] = []
    cur_files: list[str] = []
    cur_lines = 0
    total_lines_used = 0

    def finalize_chunk() -> None:
        nonlocal cur_parts, cur_files, cur_lines, total_lines_used
        if not cur_parts:
            return
        raw_lines: list[str] = []
        ann_lines: list[str] = []
        for part in cur_parts:
            raw_lines.extend(render_file_diff(part, annotate_lines=False))
            ann_lines.extend(render_file_diff(part, annotate_lines=True))
        chunks.append(
            DiffChunk(
                chunk_id=len(chunks) + 1,
                files=list(cur_files),
                file_parts=list(cur_parts),
                line_count=len(raw_lines),
                diff_text="\n".join(raw_lines) + "\n",
                annotated_diff_text="\n".join(ann_lines) + "\n",
            )
        )
        total_lines_used += len(raw_lines)
        cur_parts = []
        cur_files = []
        cur_lines = 0

    for fd in ordered:
        remaining_total = max_total_diff_lines - (total_lines_used + cur_lines)
        # Short-circuit once chunk or total-line budget is completely exhausted.
        if len(chunks) >= max_chunks or remaining_total <= 0:
            omitted_by_path[fd.path] = omitted_by_path.get(fd.path, 0) + fd.total_lines()
            continue

        remaining = min(max_chunk_lines - cur_lines, remaining_total)
        can_share_chunk = (
            bool(cur_parts)
            and len(cur_files) < max_files_per_chunk
            and remaining >= len(fd.header_lines) + 25
            and fd.total_lines() > remaining
        )
        first_budget = (
            remaining
            if can_share_chunk
            else (
                remaining_total
                if (
                    not cur_parts
                    and remaining_total < max_chunk_lines
                    and fd.total_lines() > remaining_total >= len(fd.header_lines) + 15
                )
                else None
            )
        )
        units = _split_file_diff_to_fit(fd, max_chunk_lines, first_chunk_budget=first_budget)

        for unit in units:
            u_lines = unit.total_lines()
            is_new_file_in_chunk = unit.path not in cur_files
            need_new_chunk = bool(cur_parts) and (
                cur_lines + u_lines > max_chunk_lines
                or (is_new_file_in_chunk and len(cur_files) + 1 > max_files_per_chunk)
            )

            # Check budget BEFORE finalizing an open chunk so an oversized rejected unit never
            # seals the last chunk slot and locks out smaller subsequent files.
            if total_lines_used + cur_lines + u_lines > max_total_diff_lines:
                omitted_by_path[unit.path] = omitted_by_path.get(unit.path, 0) + u_lines
                continue
            if need_new_chunk:
                if len(chunks) + 1 >= max_chunks:
                    omitted_by_path[unit.path] = omitted_by_path.get(unit.path, 0) + u_lines
                    continue
                finalize_chunk()
            if len(chunks) >= max_chunks:
                omitted_by_path[unit.path] = omitted_by_path.get(unit.path, 0) + u_lines
                continue

            cur_parts.append(unit)
            if unit.path not in cur_files:
                cur_files.append(unit.path)
            cur_lines += u_lines

    if cur_parts and len(chunks) < max_chunks and total_lines_used + cur_lines <= max_total_diff_lines:
        finalize_chunk()
    elif cur_parts:
        for part in cur_parts:
            omitted_by_path[part.path] = omitted_by_path.get(part.path, 0) + part.total_lines()

    omitted_files = [
        {"path": p, "omitted_lines": cnt, "reason": "budget_cap"}
        for p, cnt in sorted(omitted_by_path.items())
    ]
    return chunks, omitted_files


def prepare_bounded_diff(
    repo: Path | str,
    diff_range: str,
    *,
    include_paths: list[str] | tuple[str, ...] | str = (),
    exclude_patterns: list[str] | tuple[str, ...] | str = (),
    context_lines: int = DEFAULT_CONTEXT_LINES,
    max_chunk_lines: int = DEFAULT_MAX_CHUNK_LINES,
    max_files_per_chunk: int = DEFAULT_MAX_FILES_PER_CHUNK,
    max_chunks: int = DEFAULT_MAX_CHUNKS,
    max_total_diff_lines: int = DEFAULT_MAX_TOTAL_DIFF_LINES,
) -> PreparedDiff:
    raw_repo = Path(repo).resolve()
    try:
        top = _run_git(raw_repo, ["rev-parse", "--show-toplevel"]).strip()
        repo_path = Path(top).resolve() if top else raw_repo
    except RuntimeError:
        repo_path = raw_repo
    clean_range = _validate_diff_range(diff_range)
    ctx = max(MIN_CONTEXT_LINES, min(MAX_CONTEXT_LINES, int(context_lines)))
    max_chunk_lines = max(MIN_MAX_CHUNK_LINES, int(max_chunk_lines))
    max_files_per_chunk = max(1, int(max_files_per_chunk))
    max_chunks = max(1, int(max_chunks))
    max_total_diff_lines = max(max_chunk_lines, int(max_total_diff_lines))

    inc = _normalize_str_list(include_paths)
    exc = _normalize_str_list(exclude_patterns)

    numstat_args = ["diff", "--numstat", "-z", "-M", clean_range]
    if inc:
        numstat_args.extend(["--", *inc])
    numstat_raw = _run_git(repo_path, numstat_args)
    entries = parse_numstat_z(numstat_raw)

    kept_entries: dict[str, NumstatEntry] = {}
    excluded_by_path: dict[str, dict[str, Any]] = {}
    distinct_paths: set[str] = set()

    for entry in entries:
        distinct_paths.add(entry.path)
        is_excl, reason = classify_excluded_path(
            entry.path,
            is_binary=entry.is_binary,
            extra_excludes=exc,
        )
        if is_excl:
            prev_ex = excluded_by_path.get(entry.path)
            if prev_ex is None:
                excluded_by_path[entry.path] = {
                    "path": entry.path,
                    "added": entry.added,
                    "deleted": entry.deleted,
                    "reason": reason,
                }
            else:
                prev_ex["added"] += entry.added
                prev_ex["deleted"] += entry.deleted
            continue
        prev = kept_entries.get(entry.path)
        if prev is None:
            kept_entries[entry.path] = entry
        else:
            # Accumulate counts across typechanges (delete + add for the same path).
            prev.added += entry.added
            prev.deleted += entry.deleted
            if entry.old_path and not prev.old_path:
                prev.old_path = entry.old_path

    excluded_files: list[dict[str, Any]] = list(excluded_by_path.values())

    file_diffs: list[FileDiff] = []
    seen_parsed_paths: set[str] = set()
    kept_paths = sorted(kept_entries.keys())
    batch_size = 100
    for start in range(0, len(kept_paths), batch_size):
        batch = kept_paths[start : start + batch_size]
        pathspec: list[str] = []
        seen_ps: set[str] = set()
        for p in batch:
            if p not in seen_ps:
                pathspec.append(f":(top,literal){p}")
                seen_ps.add(p)
            old_p = kept_entries[p].old_path
            if old_p and old_p not in seen_ps:
                pathspec.append(f":(top,literal){old_p}")
                seen_ps.add(old_p)
        diff_args = [
            "diff",
            "--no-color",
            "--no-ext-diff",
            "--no-textconv",
            "--src-prefix=a/",
            "--dst-prefix=b/",
            "-M",
            f"-U{ctx}",
            clean_range,
            "--",
            *pathspec,
        ]
        raw_diff = _run_git(repo_path, diff_args)
        # Preserve all blocks emitted for a path within this batch (e.g. git typechanges).
        batch_by_path: dict[str, list[FileDiff]] = {}
        for fd in parse_unified_diff(raw_diff):
            if fd.path in seen_parsed_paths:
                continue
            if fd.path not in kept_entries:
                continue
            batch_by_path.setdefault(fd.path, []).append(fd)

        for path_key, fds in batch_by_path.items():
            seen_parsed_paths.add(path_key)
            meta = kept_entries[path_key]
            # Filter generated/minified blocks; keep surviving blocks (both halves of typechange if present).
            kept_fds: list[FileDiff] = []
            content_reason: str | None = None
            for fd in fds:
                fd.added = meta.added
                fd.deleted = meta.deleted
                reason = classify_generated_diff_content(fd)
                if reason:
                    content_reason = reason
                else:
                    fd.priority = file_priority(fd.path)
                    kept_fds.append(fd)
            if not kept_fds and content_reason:
                excluded_files.append(
                    {
                        "path": path_key,
                        "added": meta.added,
                        "deleted": meta.deleted,
                        "reason": content_reason,
                    }
                )
                continue
            file_diffs.extend(kept_fds)

    chunks, omitted_files = build_bounded_chunks(
        file_diffs,
        max_chunk_lines=max_chunk_lines,
        max_files_per_chunk=max_files_per_chunk,
        max_chunks=max_chunks,
        max_total_diff_lines=max_total_diff_lines,
    )

    included_by_path: dict[str, dict[str, Any]] = {}
    for fd in file_diffs:
        cur = included_by_path.get(fd.path)
        if cur is None:
            included_by_path[fd.path] = {
                "path": fd.path,
                "added": fd.added,
                "deleted": fd.deleted,
                "diff_lines": fd.total_lines(),
                "priority": fd.priority,
            }
        else:
            cur["diff_lines"] += fd.total_lines()
    included_files = sorted(included_by_path.values(), key=lambda x: (x["priority"], x["path"]))
    excluded_files.sort(key=lambda x: (x["reason"], x["path"]))
    total_rendered_lines = sum(c.line_count for c in chunks)

    return PreparedDiff(
        repo=str(repo_path),
        diff_range=clean_range,
        context_lines=ctx,
        max_chunk_lines=max_chunk_lines,
        max_files_per_chunk=max_files_per_chunk,
        max_chunks=max_chunks,
        max_total_diff_lines=max_total_diff_lines,
        total_changed_files=len(distinct_paths),
        included_files=included_files,
        excluded_files=excluded_files,
        omitted_files=omitted_files,
        chunks=chunks,
        total_rendered_lines=total_rendered_lines,
    )


def extract_result_lines(repo: Path, milestone_file: str | None, explicit_lines: Any = None) -> list[str]:
    out: list[str] = []
    if isinstance(explicit_lines, str) and explicit_lines.strip():
        out.extend(ln.strip() for ln in explicit_lines.splitlines() if ln.strip())
    elif isinstance(explicit_lines, list):
        out.extend(str(ln).strip() for ln in explicit_lines if str(ln).strip())

    if milestone_file and not out:
        mf_path = Path(milestone_file)
        if not mf_path.is_absolute():
            mf_path = repo / mf_path
        if mf_path.is_file():
            text = mf_path.read_text(encoding="utf-8", errors="replace")
            in_result = False
            for line in text.splitlines():
                if re.match(r"^##\s+Result\b", line):
                    in_result = True
                    continue
                if in_result and re.match(r"^##\s+", line):
                    break
                if in_result and line.strip():
                    out.append(line.strip())
    return out[:25]


def build_overview_block(prepared: PreparedDiff, max_entries: int = 35) -> str:
    lines: list[str] = [
        f"Diff range: `{prepared.diff_range}` "
        f"({len(prepared.included_files)} reviewable files, {len(prepared.excluded_files)} noise files excluded, "
        f"{len(prepared.chunks)} bounded chunk(s), {prepared.total_rendered_lines} total diff lines at -U{prepared.context_lines})."
    ]
    for item in prepared.included_files[:max_entries]:
        lines.append(f"- `{item['path']}` (+{item['added']}/-{item['deleted']})")
    if len(prepared.included_files) > max_entries:
        lines.append(f"- ... and {len(prepared.included_files) - max_entries} more reviewable files")
    if prepared.omitted_files:
        omitted_preview = ", ".join(f"`{o['path']}`" for o in prepared.omitted_files[:8])
        lines.append(
            f"Note: {len(prepared.omitted_files)} file(s) omitted by diff budget cap: {omitted_preview}."
        )
    return "\n".join(lines)


def build_slice_prompt(
    slice_spec: dict[str, str],
    chunk: DiffChunk,
    prepared: PreparedDiff,
    *,
    result_lines: list[str] | None = None,
    max_findings_per_slice: int = DEFAULT_MAX_FINDINGS_PER_SLICE,
) -> str:
    """Build a self-contained read-only slice prompt for one Codex `milestone-reviewer` subagent."""
    overview = build_overview_block(prepared)
    chunk_files = ", ".join(f"`{f}`" for f in chunk.files)
    result_block = ""
    if result_lines:
        joined = "\n".join(f"  {ln}" for ln in result_lines)
        result_block = f"\nMilestone Result criteria to cross-check:\n{joined}\n"

    return (
        f"Slice ({slice_spec['title']} — `{slice_spec['id']}`, chunk {chunk.chunk_id}/{len(prepared.chunks)}).\n"
        f"You are a strictly READ-ONLY independent `milestone-reviewer` subagent. NEVER modify, create, "
        f"or delete files, never commit, and never run state-mutating commands.\n\n"
        f"{slice_spec['focus']}\n\n"
        f"Review scope & efficiency rules:\n"
        f"- The bounded diff chunk for files [{chunk_files}] ({chunk.line_count} lines) is embedded inline below, "
        f"with exact new-file line numbers on the left (`123 |+...` / `123 | ...`).\n"
        f"- Stay focused on this lens and chunk. If you need surrounding caller/callee context not already "
        f"visible in the diff, perform at most 2 targeted bounded read-only slices (`<=100` lines each) rather "
        f"than reading whole large files.\n"
        f"- Report ONLY verified, concrete defects (zero style nitpicks, zero speculative guesses). Keep each "
        f"finding concise: `file`, `lines`, `severity` (`critical|high|medium|low`), snake_case `root_cause_key`, "
        f"1-sentence `summary`, 1-2 sentence `mechanism`, and short exact `evidence`.\n"
        f"- Return ONLY a single valid JSON object (no prose outside JSON) with at most {max_findings_per_slice} "
        f"highest-severity concrete bugs:\n"
        f"  `{{\"slice\": \"{slice_spec['id']}\", \"chunk_id\": {chunk.chunk_id}, \"findings\": [...]}}` "
        f"(or `\"findings\": []` if none).\n\n"
        f"Changed-files overview:\n{overview}\n"
        f"{result_block}\n"
        f"Bounded diff chunk {chunk.chunk_id}/{len(prepared.chunks)}:\n"
        f"```diff\n{chunk.annotated_diff_text}```\n"
    )


def parse_line_ranges(lines_str: str) -> list[tuple[int, int]]:
    # Strip optional `:col` suffixes (e.g. `120:4` -> `120`, `10:2-20:8` -> `10-20`) before range parsing.
    cleaned = re.sub(r"(\d+):(\d+)", r"\1", str(lines_str or ""))
    ranges: list[tuple[int, int]] = []
    for m in re.finditer(r"(\d+)(?:\s*[-–—]\s*L?(\d+))?", cleaned):
        lo = int(m.group(1))
        hi = int(m.group(2)) if m.group(2) else lo
        if lo > hi:
            lo, hi = hi, lo
        ranges.append((lo, hi))
    if not ranges:
        return []
    ranges.sort()
    merged: list[tuple[int, int]] = [ranges[0]]
    for lo, hi in ranges[1:]:
        p_lo, p_hi = merged[-1]
        if lo <= p_hi + 1:
            merged[-1] = (p_lo, max(p_hi, hi))
        else:
            merged.append((lo, hi))
    return merged


def format_line_ranges(ranges: list[tuple[int, int]]) -> str:
    if not ranges:
        return ""
    merged = parse_line_ranges(", ".join(f"{lo}-{hi}" for lo, hi in ranges))
    parts = [f"{lo}" if lo == hi else f"{lo}-{hi}" for lo, hi in merged]
    return ", ".join(parts)


def _normalize_root_cause_key(raw: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", str(raw or "").strip().lower()).strip("_")


def _tokenize_finding(f: dict[str, Any]) -> tuple[set[str], set[str]]:
    text = " ".join(
        str(f.get(k) or "")
        for k in ("root_cause_key", "summary", "mechanism", "evidence")
    )
    ident_tokens: set[str] = set()
    for m in re.finditer(r"`([^`]+)`", text):
        inner = m.group(1)
        if not (3 <= len(inner) <= 60):
            continue
        for piece in re.findall(r"[A-Za-z_][A-Za-z0-9_]{2,}", inner):
            tok = piece.lower().strip("_")
            if len(tok) >= 3 and tok not in STOPWORDS:
                ident_tokens.add(tok)
    for m in re.finditer(r"\b(?:_[A-Za-z0-9_]{2,}|[a-z]+_[a-z0-9_]+|[a-z]+[A-Z][A-Za-z0-9]*)\b", text):
        tok = m.group(0).lower().strip("_")
        if len(tok) >= 3 and tok not in STOPWORDS:
            ident_tokens.add(tok)

    words: set[str] = set()
    for raw_tok in re.findall(r"[a-zA-Z0-9_]+", text.lower()):
        if len(raw_tok) >= 3 and not raw_tok.isdigit() and raw_tok not in STOPWORDS:
            words.add(raw_tok)
            if "_" in raw_tok:
                for sub in raw_tok.split("_"):
                    if len(sub) >= 3 and not sub.isdigit() and sub not in STOPWORDS:
                        words.add(sub)
    return words, ident_tokens


def _ranges_distance(a: list[tuple[int, int]], b: list[tuple[int, int]]) -> int | None:
    if not a or not b:
        return None
    best: int | None = None
    for a0, a1 in a:
        for b0, b1 in b:
            if a1 < b0:
                d = b0 - a1
            elif b1 < a0:
                d = a0 - b1
            else:
                d = 0
            if best is None or d < best:
                best = d
    return best


def validate_slice_result(
    payload: Any,
    *,
    slice_id: str,
    chunk_id: int = 1,
    known_paths: set[str] | None = None,
) -> tuple[list[dict[str, Any]], list[str]]:
    errors: list[str] = []
    if not isinstance(payload, dict):
        return [], [f"{slice_id}/chunk-{chunk_id}: payload is not a JSON object"]
    raw_findings = payload.get("findings")
    if not isinstance(raw_findings, list):
        return [], [f"{slice_id}/chunk-{chunk_id}: missing 'findings' array"]

    valid: list[dict[str, Any]] = []
    for idx, item in enumerate(raw_findings):
        if not isinstance(item, dict):
            errors.append(f"{slice_id}/chunk-{chunk_id}[{idx}]: finding is not an object")
            continue
        file_p = normalize_finding_path(str(item.get("file") or ""), known_paths=known_paths)
        lines_s = str(item.get("lines") or "").strip()
        sev = str(item.get("severity") or "").strip().lower()
        rck = _normalize_root_cause_key(str(item.get("root_cause_key") or ""))
        summary = str(item.get("summary") or "").strip()
        mechanism = str(item.get("mechanism") or "").strip()
        evidence = str(item.get("evidence") or "").strip()

        if not file_p or not summary or not mechanism:
            errors.append(f"{slice_id}/chunk-{chunk_id}[{idx}]: missing required file/summary/mechanism")
            continue
        if sev not in SEVERITY_RANK:
            errors.append(f"{slice_id}/chunk-{chunk_id}[{idx}]: invalid severity {sev!r}")
            continue
        valid.append(
            {
                "file": file_p,
                "lines": format_line_ranges(parse_line_ranges(lines_s)) or lines_s,
                "severity": sev,
                "root_cause_key": rck,
                "summary": summary,
                "mechanism": mechanism,
                "evidence": evidence,
                "slice": slice_id,
                "chunk_id": chunk_id,
            }
        )
    return valid, errors


def _should_merge_findings(
    a: dict[str, Any],
    a_ranges: list[tuple[int, int]],
    a_words: set[str],
    a_idents: set[str],
    b: dict[str, Any],
    b_ranges: list[tuple[int, int]],
    b_words: set[str],
    b_idents: set[str],
) -> bool:
    same_file = a["file"] == b["file"]
    same_slice_chunk = a.get("slice") == b.get("slice") and a.get("chunk_id") == b.get("chunk_id")
    key_a = a.get("root_cause_key") or ""
    key_b = b.get("root_cause_key") or ""
    same_key = bool(key_a and key_b and key_a == key_b)
    distinct_explicit_keys = bool(key_a and key_b and key_a != key_b)

    shared_words = a_words & b_words
    shared_idents = a_idents & b_idents
    union_words = a_words | b_words
    min_words = min(len(a_words), len(b_words))
    jaccard = (len(shared_words) / len(union_words)) if union_words else 0.0
    overlap = (len(shared_words) / min_words) if min_words else 0.0

    if same_file:
        if same_key:
            return True
        if same_slice_chunk and distinct_explicit_keys:
            return jaccard >= 0.55

        dist = _ranges_distance(a_ranges, b_ranges)
        if dist is not None and dist <= 10:
            if jaccard >= 0.26:
                return True
            if overlap >= 0.42 and len(shared_words) >= 4:
                return True
        if jaccard >= 0.34:
            return True
        if overlap >= 0.45 and len(shared_words) >= 5 and len(shared_idents) >= 2:
            return True
        return False

    if same_key and len(key_a) >= 8 and len(shared_words) >= 2:
        return True
    return False


def deduplicate_findings(
    raw_findings: list[dict[str, Any]],
    *,
    max_findings: int = DEFAULT_MAX_FINDINGS,
    known_paths: set[str] | None = None,
) -> tuple[list[dict[str, Any]], int]:
    """Deterministically cluster overlapping/split findings into prioritized unique bugs."""
    if not raw_findings:
        return [], 0

    normalized: list[dict[str, Any]] = []
    for item in raw_findings:
        sev = str(item.get("severity") or "medium").strip().lower()
        if sev not in SEVERITY_RANK:
            sev = "medium"
        file_p = normalize_finding_path(str(item.get("file") or ""), known_paths=known_paths)
        if not file_p:
            continue
        lines_s = (
            format_line_ranges(parse_line_ranges(str(item.get("lines") or "")))
            or str(item.get("lines") or "").strip()
        )
        normalized.append(
            {
                "file": file_p,
                "lines": lines_s,
                "severity": sev,
                "root_cause_key": _normalize_root_cause_key(str(item.get("root_cause_key") or "")),
                "summary": str(item.get("summary") or "").strip(),
                "mechanism": str(item.get("mechanism") or "").strip(),
                "evidence": str(item.get("evidence") or "").strip(),
                "slice": str(item.get("slice") or item.get("category") or "unknown").strip(),
                "chunk_id": int(item.get("chunk_id") or 1),
            }
        )

    normalized.sort(
        key=lambda f: (
            SEVERITY_RANK[f["severity"]],
            f["file"],
            (parse_line_ranges(f["lines"]) or [(0, 0)])[0][0],
            f["slice"],
            f["summary"],
        )
    )

    clusters: list[dict[str, Any]] = []
    for f in normalized:
        f_ranges = parse_line_ranges(f["lines"])
        f_words, f_idents = _tokenize_finding(f)

        matched_cluster: dict[str, Any] | None = None
        for cl in clusters:
            for member, m_ranges, m_words, m_idents in cl["members"]:
                if _should_merge_findings(
                    member,
                    m_ranges,
                    m_words,
                    m_idents,
                    f,
                    f_ranges,
                    f_words,
                    f_idents,
                ):
                    matched_cluster = cl
                    break
            if matched_cluster is not None:
                break

        if matched_cluster is None:
            clusters.append({"members": [(f, f_ranges, f_words, f_idents)]})
        else:
            matched_cluster["members"].append((f, f_ranges, f_words, f_idents))

    deduped: list[dict[str, Any]] = []
    for cl in clusters:
        members = [m[0] for m in cl["members"]]
        members.sort(
            key=lambda m: (
                SEVERITY_RANK[m["severity"]],
                -(len(m["mechanism"]) + len(m["summary"])),
                m["file"],
                m["lines"],
            )
        )
        primary = members[0]
        best_sev = min((m["severity"] for m in members), key=lambda s: SEVERITY_RANK[s])
        slices = sorted({m["slice"] for m in members if m["slice"]})
        chunks_hit = sorted({m["chunk_id"] for m in members})

        primary_ranges: list[tuple[int, int]] = []
        related_locs: list[str] = []
        for m in members:
            if m["file"] == primary["file"]:
                primary_ranges.extend(parse_line_ranges(m["lines"]))
            else:
                loc = f"{m['file']}:{m['lines']}" if m["lines"] else m["file"]
                if loc not in related_locs:
                    related_locs.append(loc)

        merged_lines = format_line_ranges(primary_ranges) or primary["lines"]

        extra_mechanisms: list[str] = []
        for m in members[1:]:
            mech = m["mechanism"]
            if mech and mech != primary["mechanism"] and mech not in extra_mechanisms:
                extra_mechanisms.append(mech)

        evidences: list[str] = []
        for m in members:
            ev = m["evidence"]
            if ev and ev not in evidences:
                evidences.append(ev)

        rck = next((m["root_cause_key"] for m in members if m["root_cause_key"]), "")

        entry: dict[str, Any] = {
            "file": primary["file"],
            "lines": merged_lines,
            "severity": best_sev,
            "root_cause_key": rck,
            "summary": primary["summary"],
            "mechanism": primary["mechanism"],
            "evidence": "; ".join(evidences[:3]),
            "slices": slices,
            "corroborations": len(slices),
            "merged_count": len(members),
            "chunk_ids": chunks_hit,
        }
        if related_locs:
            entry["related_locations"] = sorted(related_locs)
        if extra_mechanisms:
            entry["additional_mechanisms"] = extra_mechanisms[:2]
        deduped.append(entry)

    deduped.sort(
        key=lambda item: (
            SEVERITY_RANK[item["severity"]],
            -item["corroborations"],
            -item["merged_count"],
            item["file"],
            (parse_line_ranges(item["lines"]) or [(0, 0)])[0][0],
            item["summary"],
        )
    )

    merged_duplicates_count = max(0, len(normalized) - len(deduped))
    if max_findings > 0:
        deduped = deduped[:max_findings]
    return deduped, merged_duplicates_count


def render_markdown_report(report: dict[str, Any]) -> str:
    lines: list[str] = []
    diff_range = report.get("diff_range") or ""
    model = report.get("model") or DEFAULT_MODEL
    effort = report.get("reasoning_effort") or DEFAULT_REASONING_EFFORT
    status = report.get("status") or "ok"
    lines.append(f"# Deep 3-Lens Review (`{diff_range}`)")
    lines.append("")
    ds = report.get("diff_stats") or {}
    lines.append(
        f"- **Status:** `{status}` | **Reviewer:** `{model}` (`{effort}`) | "
        f"**Chunks:** `{ds.get('chunk_count', 0)}` (`{ds.get('total_rendered_lines', 0)}` lines at `-U{ds.get('context_lines', DEFAULT_CONTEXT_LINES)}`) | "
        f"**Noise excluded:** `{ds.get('excluded_file_count', 0)}` file(s)"
    )
    lines.append(
        f"- **Findings:** `{report.get('deduplicated_finding_count', 0)}` unique "
        f"(`{report.get('raw_finding_count', 0)}` raw across `{report.get('slices_executed', 0)}` slice runs, "
        f"`{report.get('merged_duplicates_count', 0)}` duplicates merged)"
    )

    omitted = report.get("omitted_files") or []
    if omitted:
        omitted_names = ", ".join(f"`{o['path']}` ({o['omitted_lines']}L)" for o in omitted[:10])
        lines.append(f"- **Budget-omitted files ({len(omitted)}):** {omitted_names}")

    timed_out_slices = report.get("timed_out_slices") or []
    if timed_out_slices:
        to_names = ", ".join(
            f"`{t['slice']}` (chunk {t['chunk_id']})" for t in timed_out_slices
        )
        lines.append(f"- **Timed-out slices ({len(timed_out_slices)}):** {to_names}")

    failed_slices = report.get("failed_slices") or []
    if failed_slices:
        f_names = ", ".join(
            f"`{t['slice']}` (chunk {t['chunk_id']}: {t['error']})" for t in failed_slices
        )
        lines.append(f"- **Failed slices ({len(failed_slices)}):** {f_names}")

    schema_errors = report.get("schema_errors") or []
    if schema_errors:
        lines.append(f"- **Schema warnings:** `{len(schema_errors)}`")

    lines.append("")
    findings = report.get("findings") or []
    if not findings:
        if status == "empty":
            lines.append("No reviewable code changes remained after noise filtering.")
        elif status == "error":
            lines.append(
                "Review failed: all slices timed out or errored (0 completed reviews); "
                "fall back to single-pass `milestone-reviewer`."
            )
        elif status == "partial":
            lines.append(
                "No bugs found in completed slices (incomplete coverage — see timed-out or failed slices above)."
            )
        else:
            lines.append("No bugs found.")
        return "\n".join(lines) + "\n"

    lines.append("## Prioritized Findings")
    lines.append("")
    for idx, f in enumerate(findings, start=1):
        sev = str(f.get("severity") or "medium").upper()
        loc = f"`{f['file']}:{f['lines']}`" if f.get("lines") else f"`{f['file']}`"
        slices = ", ".join(f.get("slices") or [])
        corr = f" ({f['corroborations']} slices: {slices})" if f.get("corroborations", 0) > 1 else f" ({slices})"
        lines.append(f"{idx}. **[{sev}]** {loc}{corr} — {f['summary']}")
        lines.append(f"   - **Mechanism:** {f['mechanism']}")
        for extra in f.get("additional_mechanisms") or []:
            lines.append(f"   - **Related mechanism:** {extra}")
        if f.get("evidence"):
            lines.append(f"   - **Evidence:** `{f['evidence']}`")
        if f.get("related_locations"):
            rel = ", ".join(f"`{r}`" for r in f["related_locations"])
            lines.append(f"   - **Related locations:** {rel}")
    return "\n".join(lines) + "\n"


def build_report_payload(
    *,
    status: str,
    model: str,
    reasoning_effort: str = DEFAULT_REASONING_EFFORT,
    prepared: PreparedDiff | None = None,
    diff_stats: dict[str, Any] | None = None,
    omitted_files: list[dict[str, Any]] | None = None,
    raw_findings: list[dict[str, Any]],
    deduped_findings: list[dict[str, Any]],
    merged_duplicates_count: int,
    slices_executed: int,
    slice_counts: dict[str, int],
    schema_errors: list[str],
    timed_out_slices: list[dict[str, Any]] | None = None,
    failed_slices: list[dict[str, Any]] | None = None,
    diff_range: str = "",
) -> dict[str, Any]:
    resolved_stats: dict[str, Any] = dict(diff_stats or {})
    resolved_omitted: list[dict[str, Any]] = list(omitted_files or [])
    if prepared is not None:
        diff_range = prepared.diff_range
        resolved_omitted = list(prepared.omitted_files)
        resolved_stats = {
            "repo": prepared.repo,
            "context_lines": prepared.context_lines,
            "max_chunk_lines": prepared.max_chunk_lines,
            "max_files_per_chunk": prepared.max_files_per_chunk,
            "max_chunks": prepared.max_chunks,
            "max_total_diff_lines": prepared.max_total_diff_lines,
            "total_changed_files": prepared.total_changed_files,
            "included_file_count": len(prepared.included_files),
            "excluded_file_count": len(prepared.excluded_files),
            "omitted_file_count": len(prepared.omitted_files),
            "chunk_count": len(prepared.chunks),
            "chunk_line_counts": [c.line_count for c in prepared.chunks],
            "chunk_file_counts": [len(c.files) for c in prepared.chunks],
            "total_rendered_lines": prepared.total_rendered_lines,
            "excluded_files": prepared.excluded_files,
        }

    severity_counts = {s: 0 for s in SEVERITY_ORDER}
    for f in deduped_findings:
        sev = f.get("severity", "medium")
        if sev in severity_counts:
            severity_counts[sev] += 1

    report: dict[str, Any] = {
        "schema_version": SCHEMA_VERSION,
        "status": status,
        "diff_range": diff_range,
        "model": model,
        "reasoning_effort": reasoning_effort,
        "slices_executed": slices_executed,
        "slice_raw_counts": slice_counts,
        "raw_finding_count": len(raw_findings),
        "deduplicated_finding_count": len(deduped_findings),
        "merged_duplicates_count": merged_duplicates_count,
        "severity_counts": severity_counts,
        "diff_stats": resolved_stats,
        "omitted_files": resolved_omitted,
        "timed_out_slices": list(timed_out_slices or []),
        "failed_slices": list(failed_slices or []),
        "schema_errors": schema_errors,
        "findings": deduped_findings,
    }
    report["markdown"] = render_markdown_report(report)
    return report


def _parse_json_text(raw_text: str) -> Any:
    stripped = raw_text.strip()
    try:
        return json.loads(stripped)
    except json.JSONDecodeError:
        m = FENCED_JSON_RE.match(stripped)
        if m:
            return json.loads(m.group(1))
        raise


def _cmd_prepare(args: argparse.Namespace) -> int:
    try:
        model = validate_model(args.model)
        effort = validate_reasoning_effort(args.reasoning_effort)
        repo_path = Path(args.repo).resolve()
        prepared = prepare_bounded_diff(
            repo_path,
            args.range,
            include_paths=args.include or [],
            exclude_patterns=args.exclude or [],
            context_lines=args.context_lines,
            max_chunk_lines=args.max_chunk_lines,
            max_files_per_chunk=args.max_files_per_chunk,
            max_chunks=args.max_chunks,
            max_total_diff_lines=args.max_total_diff_lines,
        )
    except (ValueError, RuntimeError) as exc:
        raise SystemExit(str(exc)) from exc

    result_lines = extract_result_lines(Path(prepared.repo), args.milestone_file, None)

    chunk_meta = [
        {
            "chunk_id": c.chunk_id,
            "files": c.files,
            "file_count": len(c.files),
            "line_count": c.line_count,
            "diff_file": f"chunks/chunk-{c.chunk_id:02d}.diff",
            "annotated_diff_file": f"chunks/chunk-{c.chunk_id:02d}.annotated.diff",
        }
        for c in prepared.chunks
    ]

    dispatches: list[dict[str, Any]] = []
    rendered_prompts: dict[str, str] = {}
    for c in prepared.chunks:
        for s in REVIEW_SLICES:
            rel_prompt = f"prompts/chunk-{c.chunk_id:02d}-{s['id']}.md"
            rendered_prompts[rel_prompt] = build_slice_prompt(
                s,
                c,
                prepared,
                result_lines=result_lines,
                max_findings_per_slice=max(1, int(args.max_findings_per_slice)),
            )
            dispatches.append(
                {
                    "chunk_id": c.chunk_id,
                    "slice_id": s["id"],
                    "slice_title": s["title"],
                    "agent": "milestone-reviewer",
                    "model": model,
                    "reasoning_effort": effort,
                    "prompt_file": rel_prompt,
                }
            )

    manifest: dict[str, Any] = {
        "schema_version": SCHEMA_VERSION,
        "status": "empty" if not prepared.chunks else "ready",
        "repo": prepared.repo,
        "diff_range": prepared.diff_range,
        "model": model,
        "reasoning_effort": effort,
        "slices": [{"id": s["id"], "title": s["title"]} for s in REVIEW_SLICES],
        "caps": {
            "context_lines": prepared.context_lines,
            "max_chunk_lines": prepared.max_chunk_lines,
            "max_files_per_chunk": prepared.max_files_per_chunk,
            "max_chunks": prepared.max_chunks,
            "max_total_diff_lines": prepared.max_total_diff_lines,
            "max_concurrent_chunks": DEFAULT_MAX_CONCURRENT_CHUNKS,
        },
        "total_changed_files": prepared.total_changed_files,
        "included_file_count": len(prepared.included_files),
        "excluded_file_count": len(prepared.excluded_files),
        "omitted_file_count": len(prepared.omitted_files),
        "chunk_count": len(prepared.chunks),
        "total_rendered_lines": prepared.total_rendered_lines,
        "result_lines_count": len(result_lines),
        "included_files": prepared.included_files,
        "excluded_files": prepared.excluded_files,
        "omitted_files": prepared.omitted_files,
        "chunks": chunk_meta,
        "dispatches": dispatches,
        "finding_schema": FINDING_SCHEMA,
    }

    if args.out:
        out_dir = Path(args.out).resolve()
        out_dir.mkdir(parents=True, exist_ok=True)
        chunks_dir = out_dir / "chunks"
        prompts_dir = out_dir / "prompts"
        chunks_dir.mkdir(parents=True, exist_ok=True)
        prompts_dir.mkdir(parents=True, exist_ok=True)
        for c in prepared.chunks:
            (chunks_dir / f"chunk-{c.chunk_id:02d}.diff").write_text(c.diff_text, encoding="utf-8")
            (chunks_dir / f"chunk-{c.chunk_id:02d}.annotated.diff").write_text(
                c.annotated_diff_text, encoding="utf-8"
            )
        for rel_prompt, text in rendered_prompts.items():
            (out_dir / rel_prompt).write_text(text, encoding="utf-8")
        (out_dir / "manifest.json").write_text(
            json.dumps(manifest, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
        )

    print(json.dumps(manifest, indent=2, ensure_ascii=False))
    return 0


def _load_manifest_context(manifest_path: str | None) -> tuple[set[str] | None, dict[str, Any], list[dict[str, Any]], str, str, str]:
    if not manifest_path:
        return None, {}, [], "", "", ""
    data = json.loads(Path(manifest_path).read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError("Manifest JSON must be an object")
    included = data.get("included_files") or []
    known_paths = {
        str(item["path"])
        for item in included
        if isinstance(item, dict) and item.get("path")
    } or None
    caps = data.get("caps") or {}
    chunks = data.get("chunks") or []
    diff_stats: dict[str, Any] = {
        "repo": data.get("repo", ""),
        "context_lines": caps.get("context_lines", DEFAULT_CONTEXT_LINES),
        "max_chunk_lines": caps.get("max_chunk_lines", DEFAULT_MAX_CHUNK_LINES),
        "max_files_per_chunk": caps.get("max_files_per_chunk", DEFAULT_MAX_FILES_PER_CHUNK),
        "max_chunks": caps.get("max_chunks", DEFAULT_MAX_CHUNKS),
        "max_total_diff_lines": caps.get("max_total_diff_lines", DEFAULT_MAX_TOTAL_DIFF_LINES),
        "total_changed_files": data.get("total_changed_files", 0),
        "included_file_count": data.get("included_file_count", len(included)),
        "excluded_file_count": data.get("excluded_file_count", 0),
        "omitted_file_count": data.get("omitted_file_count", 0),
        "chunk_count": data.get("chunk_count", len(chunks)),
        "chunk_line_counts": [c.get("line_count", 0) for c in chunks if isinstance(c, dict)],
        "chunk_file_counts": [c.get("file_count", 0) for c in chunks if isinstance(c, dict)],
        "total_rendered_lines": data.get("total_rendered_lines", 0),
        "excluded_files": data.get("excluded_files") or [],
    }
    omitted_files = list(data.get("omitted_files") or [])
    return (
        known_paths,
        diff_stats,
        omitted_files,
        str(data.get("diff_range") or ""),
        str(data.get("model") or ""),
        str(data.get("reasoning_effort") or ""),
    )


def _cmd_dedupe(args: argparse.Namespace) -> int:
    try:
        known_paths, diff_stats, omitted_files, mf_range, mf_model, mf_effort = _load_manifest_context(
            args.manifest
        )
        model = validate_model(args.model or mf_model or DEFAULT_MODEL)
        effort = validate_reasoning_effort(args.reasoning_effort or mf_effort or DEFAULT_REASONING_EFFORT)
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        raise SystemExit(str(exc)) from exc

    raw_findings: list[dict[str, Any]] = []
    schema_errors: list[str] = []
    timed_out_slices: list[dict[str, Any]] = []
    failed_slices: list[dict[str, Any]] = []
    slice_counts: dict[str, int] = {s["id"]: 0 for s in REVIEW_SLICES}
    slices_executed = 0

    def _safe_chunk_id(val: Any) -> int:
        try:
            return int(val) if val is not None else 1
        except (TypeError, ValueError):
            return 1

    def _ingest_slice_entry(entry: Any, fallback_label: str) -> None:
        nonlocal slices_executed
        slices_executed += 1
        if not isinstance(entry, dict):
            schema_errors.append(f"{fallback_label}: entry is not an object")
            return
        sid = str(entry.get("slice") or entry.get("slice_id") or fallback_label).strip() or fallback_label
        cid = _safe_chunk_id(entry.get("chunk_id"))
        if entry.get("timed_out"):
            timed_out_slices.append({"slice": sid, "chunk_id": cid})
            return
        if entry.get("error"):
            failed_slices.append({"slice": sid, "chunk_id": cid, "error": str(entry["error"])})
            return
        valid, errs = validate_slice_result(entry, slice_id=sid, chunk_id=cid, known_paths=known_paths)
        schema_errors.extend(errs)
        slice_counts[sid] = slice_counts.get(sid, 0) + len(valid)
        raw_findings.extend(valid)

    def _ingest_flat(items: list[Any], default_slice: str = "combined", default_chunk_id: int = 1) -> int:
        seen_pairs: set[tuple[str, int]] = set()
        for idx, raw_item in enumerate(items):
            if isinstance(raw_item, dict):
                sid = (
                    str(raw_item.get("slice") or raw_item.get("category") or default_slice).strip()
                    or default_slice
                )
                cid = _safe_chunk_id(raw_item.get("chunk_id") if raw_item.get("chunk_id") is not None else default_chunk_id)
            else:
                sid = default_slice
                cid = default_chunk_id
            valid, errs = validate_slice_result(
                {"findings": [raw_item]},
                slice_id=sid,
                chunk_id=cid,
                known_paths=known_paths,
            )
            schema_errors.extend(e.replace("[0]", f"[{idx}]") for e in errs)
            for item in valid:
                slice_counts[item["slice"]] = slice_counts.get(item["slice"], 0) + 1
                seen_pairs.add((item["slice"], item["chunk_id"]))
            raw_findings.extend(valid)
        return len(seen_pairs) or 1

    for input_idx, input_path in enumerate(args.input, start=1):
        try:
            raw_text = Path(input_path).read_text(encoding="utf-8")
            payload = _parse_json_text(raw_text)
        except (OSError, json.JSONDecodeError) as exc:
            raise SystemExit(f"Failed to read JSON from {input_path}: {exc}") from exc

        if isinstance(payload, dict) and isinstance(payload.get("slices"), list):
            for idx, entry in enumerate(payload["slices"], start=1):
                _ingest_slice_entry(entry, f"slice_{idx}")
        elif isinstance(payload, dict) and (payload.get("timed_out") or payload.get("error")):
            _ingest_slice_entry(payload, f"slice_{input_idx}")
        elif isinstance(payload, dict) and isinstance(payload.get("findings"), list):
            explicit_slice = str(payload.get("slice") or payload.get("slice_id") or "").strip()
            if explicit_slice:
                _ingest_slice_entry(payload, explicit_slice)
            else:
                slices_executed += _ingest_flat(
                    payload["findings"],
                    default_slice="combined",
                    default_chunk_id=_safe_chunk_id(payload.get("chunk_id")),
                )
        elif isinstance(payload, list):
            slices_executed += _ingest_flat(payload)
        else:
            raise SystemExit(
                f"{input_path}: input JSON must be an object with 'slices' or 'findings', or a list of findings"
            )

    deduped, merged_count = deduplicate_findings(
        raw_findings,
        max_findings=args.max_findings,
        known_paths=known_paths,
    )
    incomplete_count = len(timed_out_slices) + len(failed_slices)
    if slices_executed > 0 and incomplete_count >= slices_executed:
        status = "error"
    elif incomplete_count > 0:
        status = "partial"
    else:
        status = "ok"

    report = build_report_payload(
        status=status,
        model=model,
        reasoning_effort=effort,
        prepared=None,
        diff_stats=diff_stats,
        omitted_files=omitted_files,
        raw_findings=raw_findings,
        deduped_findings=deduped,
        merged_duplicates_count=merged_count,
        slices_executed=slices_executed,
        slice_counts=slice_counts,
        schema_errors=schema_errors,
        timed_out_slices=timed_out_slices,
        failed_slices=failed_slices,
        diff_range=args.diff_range or mf_range,
    )

    if args.out:
        out_dir = Path(args.out).resolve()
        out_dir.mkdir(parents=True, exist_ok=True)
        (out_dir / "deep-review.json").write_text(
            json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
        )
        (out_dir / "deep-review.md").write_text(report["markdown"], encoding="utf-8")

    if args.format == "markdown":
        print(report["markdown"], end="")
    else:
        print(json.dumps(report, indent=2, ensure_ascii=False))
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        description="Deterministic bounded diff slicer & deduplicator for 3-lens Codex milestone-reviewer."
    )
    sub = p.add_subparsers(dest="cmd", required=True)

    prep = sub.add_parser(
        "prepare",
        help="Pre-render noise-filtered bounded -U6 diff chunks and per-lens prompts (0 LLM tokens).",
    )
    prep.add_argument("--repo", default=".", help="Git repository root (read-only).")
    prep.add_argument("--range", default="HEAD~1..HEAD", help="Git diff range (e.g. <base>...<commit> or main...HEAD).")
    prep.add_argument("--milestone-file", default=None, help="Optional milestone file to extract ## Result criteria.")
    prep.add_argument("--include", action="append", default=[], help="Optional path/glob to include (repeatable).")
    prep.add_argument("--exclude", action="append", default=[], help="Optional extra glob to exclude (repeatable).")
    prep.add_argument("--context-lines", type=int, default=DEFAULT_CONTEXT_LINES)
    prep.add_argument("--max-chunk-lines", type=int, default=DEFAULT_MAX_CHUNK_LINES)
    prep.add_argument("--max-files-per-chunk", type=int, default=DEFAULT_MAX_FILES_PER_CHUNK)
    prep.add_argument("--max-chunks", type=int, default=DEFAULT_MAX_CHUNKS)
    prep.add_argument("--max-total-diff-lines", type=int, default=DEFAULT_MAX_TOTAL_DIFF_LINES)
    prep.add_argument("--model", default=DEFAULT_MODEL)
    prep.add_argument("--reasoning-effort", default=DEFAULT_REASONING_EFFORT, choices=VALID_REASONING_EFFORTS)
    prep.add_argument("--max-findings-per-slice", type=int, default=DEFAULT_MAX_FINDINGS_PER_SLICE)
    prep.add_argument("--out", default=None, help="Optional directory to write manifest.json, chunks/, and prompts/.")
    prep.set_defaults(func=_cmd_prepare)

    ded = sub.add_parser(
        "dedupe",
        help="Validate, deterministically deduplicate, and render raw 3-lens slice findings JSON.",
    )
    ded.add_argument(
        "--input",
        action="append",
        required=True,
        help="Path to raw slice findings JSON file (repeatable for per-slice files).",
    )
    ded.add_argument("--manifest", default=None, help="Optional prepare manifest.json for diff stats and known paths.")
    ded.add_argument("--out", default=None, help="Optional directory to write deep-review.json and deep-review.md.")
    ded.add_argument("--diff-range", default="", help="Optional diff range label for the report header.")
    ded.add_argument("--model", default=None, help=f"Optional reviewer model label (default: {DEFAULT_MODEL}).")
    ded.add_argument(
        "--reasoning-effort",
        default=None,
        choices=VALID_REASONING_EFFORTS,
        help=f"Optional reasoning effort label (default: {DEFAULT_REASONING_EFFORT}).",
    )
    ded.add_argument("--max-findings", type=int, default=DEFAULT_MAX_FINDINGS)
    ded.add_argument("--format", choices=("json", "markdown"), default="json")
    ded.set_defaults(func=_cmd_dedupe)

    return p


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return int(args.func(args))


if __name__ == "__main__":
    raise SystemExit(main())

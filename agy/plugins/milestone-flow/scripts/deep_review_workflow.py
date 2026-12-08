"""Deterministic multi-slice `run_workflow` deep review engine for `agy 1.5.22`.

Designed to run natively via:
    run_workflow(
        ScriptPath="<plugin_root>/scripts/deep_review_workflow.py",
        Args={"diff_range": "<base>...<commit>", "milestone_file": "...", "model": "inherit"},
        Description="3-slice deep gate review",
    )

Self-contained (Python 3 stdlib only, zero sibling imports) because `agy` `run_workflow`
executes scripts without `__file__` or local module paths on `sys.path`.
For zero-token CLI diff preparation, dry-run inspection, and offline deduplication, use
the companion CLI wrapper `deep_review.py` (which loads this file as single source of truth).
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
import fnmatch
import json
import os
from pathlib import Path
import re
import subprocess
from typing import Any, Awaitable, Callable

SCHEMA_VERSION = 1

DEFAULT_MODEL = "inherit"
VALID_MODEL_TIERS = ("inherit", "pro", "flash", "flash_lite")

DEFAULT_CONTEXT_LINES = 6
MIN_CONTEXT_LINES = 0
MAX_CONTEXT_LINES = 20

DEFAULT_MAX_CHUNK_LINES = 350
MIN_MAX_CHUNK_LINES = 60

DEFAULT_MAX_FILES_PER_CHUNK = 4
DEFAULT_MAX_CHUNKS = 4
DEFAULT_MAX_TOTAL_DIFF_LINES = 1400
DEFAULT_MAX_CONCURRENT_CHUNKS = 2
DEFAULT_SLICE_TIMEOUT_SEC = 420
DEFAULT_MAX_FINDINGS_PER_SLICE = 5
DEFAULT_MAX_FINDINGS = 15

SEVERITY_ORDER = ("critical", "high", "medium", "low")
SEVERITY_RANK: dict[str, int] = {s: idx for idx, s in enumerate(SEVERITY_ORDER)}

FINDING_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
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
        }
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
    "book/assets/",
    "notes/assets/",
)

EXECUTABLE_DOC_RE = re.compile(
    r"(?:^|/)(?:SKILL\.md|AGENTS\.md|GEMINI\.md|CLAUDE\.md)$|(?:^|/)(?:agents|rules)/[^/]+\.md$"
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
        "can",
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
    """Normalize an LLM-emitted finding path (stripping `a/`/`b/` diff prefixes when not a real repo path)."""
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
        return [str(x).strip() for x in val if str(x).strip()]
    s = str(val).strip()
    return [s] if s else []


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
    if "\n" in cleaned or "\r" in cleaned or "\x00" in cleaned:
        raise ValueError("diff_range contains control characters")
    return cleaned


def _run_git(repo: Path, args: list[str]) -> subprocess.CompletedProcess[str]:
    proc = subprocess.run(
        ["git", "-C", str(repo), "-c", "core.quotepath=false", *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    if proc.returncode != 0:
        msg = proc.stderr.strip() or proc.stdout.strip() or f"git exited {proc.returncode}"
        raise RuntimeError(f"git {' '.join(args[:4])} failed in {repo}: {msg}")
    return proc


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

    for line in diff_text.splitlines():
        if line.startswith("diff --git "):
            flush_file()
            cur_header = [line]
            m = re.match(r"^diff --git a/(.+?) b/(.+)$", line)
            if m:
                fallback_path = m.group(2)
            continue

        if cur_hunk is None:
            if line.startswith("+++ "):
                cur_header.append(line)
                target = line[4:].strip()
                if target != "/dev/null":
                    cur_path = target[2:] if target.startswith("b/") else target
                continue
            if line.startswith("--- "):
                cur_header.append(line)
                src = line[4:].strip()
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
    added_lengths: list[int] = []
    for hunk in file_diff.hunks:
        if hunk.new_start <= 5:
            checked = 0
            for ln in hunk.lines:
                if ln.startswith(("+", " ")):
                    content = ln[1:]
                    checked += 1
                    if GENERATED_MARKER_RE.match(content):
                        return "generated_header"
                    if checked >= 5:
                        break
        for ln in hunk.lines:
            if ln.startswith("+"):
                added_lengths.append(len(ln) - 1)
    # Never classify prose docs (e.g. unwrapped Markdown paragraphs) as minified code.
    if added_lengths and ext not in DOC_EXTENSIONS:
        total_chars = sum(added_lengths)
        max_len = max(added_lengths)
        avg_len = total_chars / len(added_lengths)
        if total_chars >= 4000 and max_len > 1500 and avg_len > 500:
            return "minified_content"
    return None


def _split_oversized_hunk(hunk: DiffHunk, max_body_lines: int) -> list[DiffHunk]:
    """Split a single giant hunk into valid sub-hunks preserving accurate line numbers."""
    budget = max(10, max_body_lines)
    if len(hunk.lines) <= budget:
        return [hunk]

    suffix = ""
    hm = HUNK_HEADER_RE.match(hunk.header)
    if hm:
        suffix = hm.group(5) or ""

    sub_hunks: list[DiffHunk] = []
    old_cursor = hunk.old_start
    new_cursor = hunk.new_start
    idx = 0
    total = len(hunk.lines)

    while idx < total:
        end = min(idx + budget, total)
        # Never detach `\ No newline at end of file` from its preceding line or emit a 0-line sub-hunk.
        if end < total and hunk.lines[end].startswith("\\") and (end - idx) > 1:
            end -= 1
        seg = hunk.lines[idx:end]
        sub_old_start = old_cursor
        sub_new_start = new_cursor
        sub_old_count = 0
        sub_new_count = 0
        for ln in seg:
            if ln.startswith("+"):
                sub_new_count += 1
                new_cursor += 1
            elif ln.startswith("-"):
                sub_old_count += 1
                old_cursor += 1
            elif ln.startswith(" "):
                sub_old_count += 1
                sub_new_count += 1
                old_cursor += 1
                new_cursor += 1
            # `\ No newline at end of file` advances neither cursor.
        header = f"@@ -{sub_old_start},{sub_old_count} +{sub_new_start},{sub_new_count} @@{suffix}"
        sub_hunks.append(
            DiffHunk(
                header=header,
                old_start=sub_old_start,
                old_count=sub_old_count,
                new_start=sub_new_start,
                new_count=sub_new_count,
                lines=seg,
            )
        )
        idx = end

    return sub_hunks


def _split_file_diff_to_fit(
    file_diff: FileDiff,
    max_chunk_lines: int,
    *,
    first_chunk_budget: int | None = None,
) -> list[FileDiff]:
    """Partition a FileDiff cleanly on hunk (and if necessary sub-hunk) boundaries.

    When `first_chunk_budget` is provided and smaller than `max_chunk_lines`, the first
    emitted part fits within `first_chunk_budget` so large files pack into remaining
    chunk capacity instead of wasting slots on tiny tail chunks.
    """
    header_len = len(file_diff.header_lines)
    if first_chunk_budget is None and file_diff.total_lines() <= max_chunk_lines:
        return [file_diff]

    parts: list[FileDiff] = []
    pending_hunks: list[DiffHunk] = list(file_diff.hunks)
    cur_hunks: list[DiffHunk] = []
    cur_lines = header_len
    active_limit = (
        first_chunk_budget
        if (first_chunk_budget is not None and first_chunk_budget >= header_len + 15)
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

        # If this hunk fits in a fresh `max_chunk_lines` part, flush current part and retry.
        if cur_hunks and h_cost <= max_chunk_lines - header_len:
            flush_part()
            continue

        # Single hunk exceeds `avail`: if we haven't started a part yet (or `avail` has
        # meaningful body room for sub-hunk packing), split the hunk cleanly on `avail`.
        if avail >= 15:
            max_body = avail - 1
            sub_hunks = _split_oversized_hunk(h, max_body)
            # Only take the first sub-hunk sized to `avail`; re-split remainder at `max_chunk_lines`
            # by keeping the tail lines in one synthetic hunk for the next iteration.
            first_sub = sub_hunks[0]
            cur_hunks.append(first_sub)
            cur_lines += 1 + len(first_sub.lines)
            if len(sub_hunks) > 1:
                tail_lines: list[str] = []
                for sh in sub_hunks[1:]:
                    tail_lines.extend(sh.lines)
                rest_hunk = DiffHunk(
                    header=sub_hunks[1].header,
                    old_start=sub_hunks[1].old_start,
                    old_count=sum(sh.old_count for sh in sub_hunks[1:]),
                    new_start=sub_hunks[1].new_start,
                    new_count=sum(sh.new_count for sh in sub_hunks[1:]),
                    lines=tail_lines,
                )
                suffix = ""
                hm = HUNK_HEADER_RE.match(h.header)
                if hm:
                    suffix = hm.group(5) or ""
                rest_hunk.header = (
                    f"@@ -{rest_hunk.old_start},{rest_hunk.old_count} "
                    f"+{rest_hunk.new_start},{rest_hunk.new_count} @@{suffix}"
                )
                pending_hunks[i] = rest_hunk
                flush_part()
            else:
                i += 1
            continue

        # Not enough room left in `active_limit`: flush and retry against full `max_chunk_lines`.
        if cur_hunks or active_limit < max_chunk_lines:
            flush_part()
            continue

        # Fallback (tiny `max_chunk_lines`): split using minimum body budget and guarantee forward progress.
        sub_hunks = _split_oversized_hunk(h, max(10, max_chunk_lines - header_len - 1))
        if len(sub_hunks) <= 1:
            cur_hunks.append(h)
            cur_lines += h_cost
            flush_part()
            i += 1
        else:
            pending_hunks[i : i + 1] = sub_hunks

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
            if ln.startswith("+"):
                out.append(f"{new_ln:>5} |{ln}")
                new_ln += 1
            elif ln.startswith(" "):
                out.append(f"{new_ln:>5} |{ln}")
                new_ln += 1
            elif ln.startswith("-"):
                out.append(f"      |{ln}")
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
        # Only split oversized files against remaining chunk capacity when the current chunk
        # has meaningful headroom (avoids wasting a chunk slot on a tiny prior-file tail).
        remaining = max_chunk_lines - cur_lines
        can_share_chunk = (
            bool(cur_parts)
            and len(cur_files) < max_files_per_chunk
            and remaining >= len(fd.header_lines) + 25
            and fd.total_lines() > max_chunk_lines
        )
        first_budget = remaining if can_share_chunk else None
        units = _split_file_diff_to_fit(fd, max_chunk_lines, first_chunk_budget=first_budget)

        for unit in units:
            u_lines = unit.total_lines()
            is_new_file_in_chunk = unit.path not in cur_files
            need_new_chunk = bool(cur_parts) and (
                cur_lines + u_lines > max_chunk_lines
                or (is_new_file_in_chunk and len(cur_files) + 1 > max_files_per_chunk)
            )

            if need_new_chunk:
                finalize_chunk()

            if len(chunks) >= max_chunks or (total_lines_used + cur_lines + u_lines > max_total_diff_lines):
                if cur_parts and len(chunks) < max_chunks and total_lines_used + cur_lines <= max_total_diff_lines:
                    finalize_chunk()
                if len(chunks) >= max_chunks or (total_lines_used + cur_lines + u_lines > max_total_diff_lines):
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
    include_paths: list[str] | tuple[str, ...] = (),
    exclude_patterns: list[str] | tuple[str, ...] = (),
    context_lines: int = DEFAULT_CONTEXT_LINES,
    max_chunk_lines: int = DEFAULT_MAX_CHUNK_LINES,
    max_files_per_chunk: int = DEFAULT_MAX_FILES_PER_CHUNK,
    max_chunks: int = DEFAULT_MAX_CHUNKS,
    max_total_diff_lines: int = DEFAULT_MAX_TOTAL_DIFF_LINES,
) -> PreparedDiff:
    repo_path = Path(repo).resolve()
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
    numstat_raw = _run_git(repo_path, numstat_args).stdout
    entries = parse_numstat_z(numstat_raw)

    kept_entries: dict[str, NumstatEntry] = {}
    excluded_files: list[dict[str, Any]] = []

    for entry in entries:
        is_excl, reason = classify_excluded_path(
            entry.path,
            is_binary=entry.is_binary,
            extra_excludes=exc,
        )
        if is_excl:
            excluded_files.append(
                {
                    "path": entry.path,
                    "added": entry.added,
                    "deleted": entry.deleted,
                    "reason": reason,
                }
            )
            continue
        kept_entries[entry.path] = entry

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
                pathspec.append(p)
                seen_ps.add(p)
            old_p = kept_entries[p].old_path
            if old_p and old_p not in seen_ps:
                pathspec.append(old_p)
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
        raw_diff = _run_git(repo_path, diff_args).stdout
        for fd in parse_unified_diff(raw_diff):
            if fd.path in seen_parsed_paths:
                continue
            meta = kept_entries.get(fd.path)
            if meta is None:
                continue
            seen_parsed_paths.add(fd.path)
            fd.added = meta.added
            fd.deleted = meta.deleted
            content_reason = classify_generated_diff_content(fd)
            if content_reason:
                excluded_files.append(
                    {
                        "path": fd.path,
                        "added": fd.added,
                        "deleted": fd.deleted,
                        "reason": content_reason,
                    }
                )
                continue
            fd.priority = file_priority(fd.path)
            file_diffs.append(fd)

    chunks, omitted_files = build_bounded_chunks(
        file_diffs,
        max_chunk_lines=max_chunk_lines,
        max_files_per_chunk=max_files_per_chunk,
        max_chunks=max_chunks,
        max_total_diff_lines=max_total_diff_lines,
    )

    included_files = [
        {
            "path": fd.path,
            "added": fd.added,
            "deleted": fd.deleted,
            "diff_lines": fd.total_lines(),
            "priority": fd.priority,
        }
        for fd in sorted(file_diffs, key=lambda x: (x.priority, x.path))
    ]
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
        total_changed_files=len(entries),
        included_files=included_files,
        excluded_files=excluded_files,
        omitted_files=omitted_files,
        chunks=chunks,
        total_rendered_lines=total_rendered_lines,
    )


def extract_result_lines(repo: Path, milestone_file: str | None, explicit_lines: Any) -> list[str]:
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
    overview = build_overview_block(prepared)
    chunk_files = ", ".join(f"`{f}`" for f in chunk.files)
    result_block = ""
    if result_lines:
        joined = "\n".join(f"  {ln}" for ln in result_lines)
        result_block = f"\nMilestone Result criteria to cross-check:\n{joined}\n"

    return (
        f"Slice ({slice_spec['title']} — `{slice_spec['id']}`, chunk {chunk.chunk_id}/{len(prepared.chunks)}).\n"
        f"You are a strictly READ-ONLY independent code reviewer. NEVER modify, create, or delete files, "
        f"never commit, and never run state-mutating commands.\n\n"
        f"{slice_spec['focus']}\n\n"
        f"Review scope & efficiency rules:\n"
        f"- The bounded diff chunk for files [{chunk_files}] ({chunk.line_count} lines) is embedded inline below, "
        f"with exact new-file line numbers on the left (`123 |+...` / `123 | ...`).\n"
        f"- STRICT TURN CAP (at most 1 read turn before `finish`): if you need surrounding caller/callee context "
        f"not already visible in the diff (such as teardown, locking, server, or UI consumers), batch at most 2 "
        f"targeted bounded `read_file(StartLine, EndLine)` calls (`<=100` lines each) IN PARALLEL in Turn 1, then "
        f"call `finish` immediately in Turn 2 (NEVER issue a second round of `read_file` calls, and NEVER read whole "
        f"large files). If the inline diff already proves your findings, call `finish` directly in Turn 1.\n"
        f"- Report ONLY verified, concrete defects (zero style nitpicks, zero speculative guesses). Keep each finding concise: "
        f"`file`, `lines`, `severity` (`critical|high|medium|low`), snake_case `root_cause_key`, 1-sentence `summary`, "
        f"1-2 sentence `mechanism`, and short exact `evidence`.\n"
        f"- Return at most {max_findings_per_slice} highest-severity concrete bugs via `finish` matching the JSON schema "
        f"(or `{{\"findings\": []}}` if none).\n\n"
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
    cleaned = re.sub(r"[^a-z0-9]+", "_", str(raw or "").strip().lower()).strip("_")
    return cleaned


def _tokenize_finding(f: dict[str, Any]) -> tuple[set[str], set[str]]:
    text = " ".join(
        str(f.get(k) or "")
        for k in ("root_cause_key", "summary", "mechanism", "evidence")
    )
    # Extract code-like identifiers (snake_case, dotted attrs, camelCase, backticked names).
    ident_tokens: set[str] = set()
    for m in re.finditer(r"`([^`]{3,60})`", text):
        for piece in re.findall(r"[A-Za-z_][A-Za-z0-9_]{2,}", m.group(1)):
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
        # A single slice emitting two findings with distinct explicit root_cause_keys
        # intentionally separated them — never collapse unless nearly identical.
        if same_slice_chunk and distinct_explicit_keys:
            return jaccard >= 0.55

        dist = _ranges_distance(a_ranges, b_ranges)
        if dist is not None and dist <= 10:
            if jaccard >= 0.26:
                return True
            if overlap >= 0.42 and len(shared_words) >= 4:
                return True
        # Cross-hunk same-file root cause across different slices (e.g. split leader teardown + selector loop hang).
        if jaccard >= 0.34:
            return True
        if overlap >= 0.45 and len(shared_words) >= 5 and len(shared_idents) >= 2:
            return True
        return False

    # Cross-file merge only on explicit matching specific root_cause_key + lexical corroboration.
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

    # Pre-sort raw findings deterministically so clustering is order-independent.
    normalized: list[dict[str, Any]] = []
    for item in raw_findings:
        sev = str(item.get("severity") or "medium").strip().lower()
        if sev not in SEVERITY_RANK:
            sev = "medium"
        file_p = normalize_finding_path(str(item.get("file") or ""), known_paths=known_paths)
        if not file_p:
            continue
        lines_s = format_line_ranges(parse_line_ranges(str(item.get("lines") or ""))) or str(item.get("lines") or "").strip()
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
        # Pick primary member: highest severity, then longest mechanism + summary.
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

        # Combine line ranges for primary file; capture secondary file locations cleanly.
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
    status = report.get("status") or "ok"
    lines.append(f"# Deep Multi-Slice Review (`{diff_range}`)")
    lines.append("")
    ds = report.get("diff_stats") or {}
    lines.append(
        f"- **Status:** `{status}` | **Model tier:** `{model}` | "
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
        to_names = ", ".join(f"`{t['slice']}` (chunk {t['chunk_id']}, {t['timeout_sec']}s)" for t in timed_out_slices)
        lines.append(f"- **Timed-out slices ({len(timed_out_slices)}):** {to_names}")

    failed_slices = report.get("failed_slices") or []
    if failed_slices:
        f_names = ", ".join(f"`{t['slice']}` (chunk {t['chunk_id']}: {t['error']})" for t in failed_slices)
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
    prepared: PreparedDiff | None,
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
    diff_stats: dict[str, Any] = {}
    omitted_files: list[dict[str, Any]] = []
    if prepared is not None:
        diff_range = prepared.diff_range
        omitted_files = list(prepared.omitted_files)
        diff_stats = {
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
        "slices_executed": slices_executed,
        "slice_raw_counts": slice_counts,
        "raw_finding_count": len(raw_findings),
        "deduplicated_finding_count": len(deduped_findings),
        "merged_duplicates_count": merged_duplicates_count,
        "severity_counts": severity_counts,
        "diff_stats": diff_stats,
        "omitted_files": omitted_files,
        "timed_out_slices": list(timed_out_slices or []),
        "failed_slices": list(failed_slices or []),
        "schema_errors": schema_errors,
        "findings": deduped_findings,
    }
    report["markdown"] = render_markdown_report(report)
    return report


async def execute_deep_review_workflow(
    *,
    wf_args: dict[str, Any],
    workspaces: tuple[str, ...],
    parallel_fn: Callable[[list[Any], Callable[[Any], Any]], Awaitable[list[Any]]],
    pipeline_fn: Callable[[list[Any], Callable[[Any], Any]], Awaitable[list[Any]]],
    agent_fn: Callable[..., Any],
    phase_fn: Callable[[str], Any],
    log_fn: Callable[..., Any],
) -> dict[str, Any]:
    repo_str = str(wf_args.get("repo") or (workspaces[0] if workspaces else os.getcwd()))
    repo_path = Path(repo_str).resolve()
    diff_range = str(wf_args.get("diff_range") or "HEAD~1..HEAD")
    model = str(wf_args.get("model") or DEFAULT_MODEL).strip()
    if model not in VALID_MODEL_TIERS:
        raise ValueError(f"Invalid model tier {model!r}; expected one of {VALID_MODEL_TIERS}")

    context_lines = int(wf_args.get("context_lines", DEFAULT_CONTEXT_LINES))
    max_chunk_lines = int(wf_args.get("max_chunk_lines", DEFAULT_MAX_CHUNK_LINES))
    max_files_per_chunk = int(wf_args.get("max_files_per_chunk", DEFAULT_MAX_FILES_PER_CHUNK))
    max_chunks = int(wf_args.get("max_chunks", DEFAULT_MAX_CHUNKS))
    max_total_diff_lines = int(wf_args.get("max_total_diff_lines", DEFAULT_MAX_TOTAL_DIFF_LINES))
    max_concurrent_chunks = max(1, int(wf_args.get("max_concurrent_chunks", DEFAULT_MAX_CONCURRENT_CHUNKS)))
    slice_timeout_sec = float(wf_args.get("slice_timeout_sec", DEFAULT_SLICE_TIMEOUT_SEC))
    max_findings_per_slice = max(1, int(wf_args.get("max_findings_per_slice", DEFAULT_MAX_FINDINGS_PER_SLICE)))
    max_findings = max(1, int(wf_args.get("max_findings", DEFAULT_MAX_FINDINGS)))
    include_paths = _normalize_str_list(wf_args.get("include_paths"))
    exclude_patterns = _normalize_str_list(wf_args.get("exclude_patterns"))
    milestone_file = wf_args.get("milestone_file")
    out_dir = wf_args.get("out_dir")

    phase_fn("Prepare bounded diff slices")
    prepared = prepare_bounded_diff(
        repo_path,
        diff_range,
        include_paths=include_paths,
        exclude_patterns=exclude_patterns,
        context_lines=context_lines,
        max_chunk_lines=max_chunk_lines,
        max_files_per_chunk=max_files_per_chunk,
        max_chunks=max_chunks,
        max_total_diff_lines=max_total_diff_lines,
    )
    result_lines = extract_result_lines(repo_path, milestone_file, wf_args.get("result_lines"))

    log_fn(
        f"Prepared {len(prepared.chunks)} bounded chunk(s) "
        f"({prepared.total_rendered_lines} lines across {len(prepared.included_files)} files; "
        f"{len(prepared.excluded_files)} noise excluded, {len(prepared.omitted_files)} budget-omitted)"
    )

    if not prepared.chunks:
        log_fn("No reviewable diff lines after filtering; skipping slice agents.")
        report = build_report_payload(
            status="empty",
            model=model,
            prepared=prepared,
            raw_findings=[],
            deduped_findings=[],
            merged_duplicates_count=0,
            slices_executed=0,
            slice_counts={s["id"]: 0 for s in REVIEW_SLICES},
            schema_errors=[],
        )
        _write_optional_outputs(report, out_dir)
        print(json.dumps(report, indent=2, ensure_ascii=False))
        return report

    phase_fn("Multi-slice parallel review")
    waves: list[list[dict[str, Any]]] = []
    for wave_start in range(0, len(prepared.chunks), max_concurrent_chunks):
        chunk_batch = prepared.chunks[wave_start : wave_start + max_concurrent_chunks]
        wave_tasks: list[dict[str, Any]] = []
        for chunk in chunk_batch:
            for idx, slice_spec in enumerate(REVIEW_SLICES, start=1):
                prompt = build_slice_prompt(
                    slice_spec,
                    chunk,
                    prepared,
                    result_lines=result_lines,
                    max_findings_per_slice=max_findings_per_slice,
                )
                wave_tasks.append(
                    {
                        "slice_id": slice_spec["id"],
                        "slice_title": slice_spec["title"],
                        "slice_index": idx,
                        "chunk_id": chunk.chunk_id,
                        "prompt": prompt,
                    }
                )
        waves.append(wave_tasks)

    async def _run_guarded_slice(task: dict[str, Any]) -> dict[str, Any]:
        role = f"Slice {task['slice_index']}/3: {task['slice_title']} (chunk {task['chunk_id']}/{len(prepared.chunks)})"
        try:
            coro = agent_fn(
                task["prompt"],
                schema=FINDING_SCHEMA,
                role=role,
                type_name="self",
                workspace="inherit",
                model=model,
            )
            if slice_timeout_sec > 0:
                payload = await asyncio.wait_for(coro, timeout=slice_timeout_sec)
            else:
                payload = await coro
            return {"ok": True, "timed_out": False, "error": None, "payload": payload}
        except asyncio.TimeoutError:
            log_fn(
                f"Slice {task['slice_id']} (chunk {task['chunk_id']}): "
                f"timed out after {slice_timeout_sec:.0f}s (preserving completed slices)"
            )
            return {"ok": False, "timed_out": True, "error": None, "payload": {"findings": []}}
        except Exception as exc:  # noqa: BLE001
            log_fn(
                f"Slice {task['slice_id']} (chunk {task['chunk_id']}): "
                f"failed with {type(exc).__name__}: {exc} (preserving completed slices)"
            )
            return {
                "ok": False,
                "timed_out": False,
                "error": f"{type(exc).__name__}: {exc}",
                "payload": {"findings": []},
            }

    all_tasks: list[dict[str, Any]] = []
    all_outputs: list[Any] = []
    if len(waves) == 1:
        all_tasks = waves[0]
        all_outputs = await parallel_fn(waves[0], _run_guarded_slice)
    else:
        wave_results = await pipeline_fn(
            waves,
            lambda wave: parallel_fn(wave, _run_guarded_slice),
        )
        for wave_tasks, wave_out in zip(waves, wave_results):
            all_tasks.extend(wave_tasks)
            all_outputs.extend(wave_out)

    phase_fn("Deterministic deduplication & synthesis")
    raw_findings: list[dict[str, Any]] = []
    schema_errors: list[str] = []
    timed_out_slices: list[dict[str, Any]] = []
    failed_slices: list[dict[str, Any]] = []
    slice_counts: dict[str, int] = {s["id"]: 0 for s in REVIEW_SLICES}
    known_paths = {f["path"] for f in prepared.included_files}

    for task, wrapped in zip(all_tasks, all_outputs):
        if isinstance(wrapped, dict) and wrapped.get("timed_out"):
            timed_out_slices.append(
                {
                    "slice": task["slice_id"],
                    "chunk_id": task["chunk_id"],
                    "timeout_sec": slice_timeout_sec,
                }
            )
            continue
        if isinstance(wrapped, dict) and wrapped.get("error"):
            failed_slices.append(
                {
                    "slice": task["slice_id"],
                    "chunk_id": task["chunk_id"],
                    "error": wrapped["error"],
                }
            )
            continue
        out_payload = wrapped.get("payload") if isinstance(wrapped, dict) and "payload" in wrapped else wrapped
        valid_items, errs = validate_slice_result(
            out_payload,
            slice_id=task["slice_id"],
            chunk_id=task["chunk_id"],
            known_paths=known_paths,
        )
        schema_errors.extend(errs)
        slice_counts[task["slice_id"]] = slice_counts.get(task["slice_id"], 0) + len(valid_items)
        raw_findings.extend(valid_items)
        log_fn(f"Slice {task['slice_id']} (chunk {task['chunk_id']}): {len(valid_items)} finding(s)")

    deduped, merged_count = deduplicate_findings(
        raw_findings, max_findings=max_findings, known_paths=known_paths
    )
    incomplete_count = len(timed_out_slices) + len(failed_slices)
    if incomplete_count == len(all_tasks):
        wf_status = "error"
    elif incomplete_count > 0:
        wf_status = "partial"
    else:
        wf_status = "ok"
    log_fn(
        f"Synthesis: {len(raw_findings)} raw -> {len(deduped)} prioritized unique finding(s) "
        f"({merged_count} duplicate(s) merged, {len(timed_out_slices)} slice timeout(s), "
        f"{len(failed_slices)} slice failure(s))"
    )

    report = build_report_payload(
        status=wf_status,
        model=model,
        prepared=prepared,
        raw_findings=raw_findings,
        deduped_findings=deduped,
        merged_duplicates_count=merged_count,
        slices_executed=len(all_tasks),
        slice_counts=slice_counts,
        schema_errors=schema_errors,
        timed_out_slices=timed_out_slices,
        failed_slices=failed_slices,
    )
    _write_optional_outputs(report, out_dir)
    print(json.dumps(report, indent=2, ensure_ascii=False))
    return report


def _write_optional_outputs(report: dict[str, Any], out_dir: Any) -> None:
    if not out_dir:
        return
    dst = Path(str(out_dir))
    dst.mkdir(parents=True, exist_ok=True)
    (dst / "deep-review.json").write_text(
        json.dumps(report, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    (dst / "deep-review.md").write_text(str(report.get("markdown") or ""), encoding="utf-8")


async def _run_workflow_entrypoint() -> dict[str, Any]:
    g = globals()
    wf_args = g.get("args") if isinstance(g.get("args"), dict) else {}
    workspaces = tuple(g.get("WORKSPACES") or ())
    return await execute_deep_review_workflow(
        wf_args=wf_args,
        workspaces=workspaces,
        parallel_fn=g["parallel"],
        pipeline_fn=g["pipeline"],
        agent_fn=g["agent"],
        phase_fn=g["phase"],
        log_fn=g["log"],
    )


# Native `agy run_workflow` entrypoint (executed with PyCF_ALLOW_TOP_LEVEL_AWAIT).
await _run_workflow_entrypoint()

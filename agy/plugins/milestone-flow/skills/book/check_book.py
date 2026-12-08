#!/usr/bin/env python3
"""Validate a repo's Project Book (`book/`) and optional `.agent/project.toml`.

Usage: check_book.py [REPO_OR_BOOK_DIR]   (default: .)
"""

from __future__ import annotations

import datetime as dt
import os
from pathlib import Path
import re
import sys
import tomllib
from typing import Any
from urllib.parse import urlparse



VALID_LANGS = frozenset({"ru", "en"})
VALID_STATUSES = frozenset({"active", "paused", "archived"})
VALID_HEADER_STYLES = frozenset({"broadsheet", "monograph", "dispatch", "atelier"})
PORT_RANGE_START = 10000
PORT_RANGE_END = 10100
ASSET_EXTENSIONS = frozenset({".png", ".jpg", ".jpeg", ".webp", ".gif", ".svg", ".avif", ".cast"})
COVER_EXTENSIONS = frozenset({".png", ".jpg", ".jpeg", ".webp", ".gif", ".avif"})
REPORT_EXTENSIONS = frozenset({".html", ".htm"})
BOOK_ALLOWED_ASSET_PREFIXES = ("book/assets/", "notes/assets/", "docs/", "reports/")
BUNDLED_COVER_PREFIXES = ("/static/covers/", "static/covers/", "covers/")

POST_NAME_RE = re.compile(r"^(\d{3})-([a-z0-9]+(?:-[a-z0-9]+)*)\.md$")
DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
MILESTONE_TOKEN_RE = re.compile(r"\bM\d{1,4}\b", re.IGNORECASE)
PURE_INT_RE = re.compile(r"^\d{1,4}$")
HEX_COLOR_RE = re.compile(r"^#[0-9A-Fa-f]{6}$")
CYRILLIC_RE = re.compile(r"[А-Яа-яЁё]")
FENCE_RE = re.compile(r"^ {0,3}(`{3,}|~{3,})(.*)")
MD_IMAGE_RE = re.compile(r"!\[[^\]]*\]\(([^)\n]+)\)")
OBSIDIAN_EMBED_RE = re.compile(r"!\[\[[^\]]+\]\]")
INLINE_CODE_RE = re.compile(r"`[^`]*`")
GLOSSARY_BULLET_OUTER_RE = re.compile(r"^\s*[-*+]\s+\*\*([^*]+?)\*\*(?:\s*[—–:]\s*|\s+-\s+)(.+?)\s*$")
GLOSSARY_BULLET_INNER_RE = re.compile(r"^\s*[-*+]\s+\*\*([^*]+?[:—–])\*\*\s+(.+?)\s*$")

ALLOWED_FM_KEYS = frozenset({"title", "date", "milestone", "summary", "cover", "tags", "lang"})
ALLOWED_GLOSSARY_FM_KEYS = frozenset({"title", "lang"})
ALLOWED_TOML_KEYS = frozenset({
    "name", "status", "group", "summary", "image", "cover", "narrative_book", "book_lang",
    "book", "apps", "reports", "links", "theme", "live_url", "port", "app_name",
})
ALLOWED_THEME_KEYS = frozenset({"preset", "accent", "accent_dark", "font_pair", "header_style", "tagline"})
ALLOWED_APP_KEYS = frozenset({"name", "url", "port", "health_url"})
ALLOWED_REPORT_KEYS = frozenset({"path", "file", "rel_path", "name", "title", "label"})

META_LINE_RE = re.compile(r"^\s*(?:(?:Status|Branch)\s*:|(?:After|Wait-for|Ready-to-land)\s*:\s*M\d+|Ceiling\s*:\s*(?:none|\d+x)\b)", re.IGNORECASE)
INLINE_META_RE = re.compile(r"\bStatus:\s*(?:planned|active|review|done)\b|\bBranch:\s*(?:feat|fix|chore|refactor)/", re.IGNORECASE)
PROCESS_HEADING_RE = re.compile(r"^ {0,3}#{1,6}\s+(?:Checks|Gate|Plan|Log|Result|Scoreboard|When you reply|Rulings you might overturn|Inbox notes I acted on)\s*#*\s*$", re.IGNORECASE)
RULING_RE = re.compile(r"\(ruling(?:\s*,[^)]*)?\)", re.IGNORECASE)
YOU_CHECKBOX_RE = re.compile(r"^\s*[-*+]\s+\[[ xX]\]\s+\(you\)(?:\s|$)", re.IGNORECASE)
PROCESS_TOKEN_RE = re.compile(r"\b(?:suites\.py|check_notes\.py|check_book\.py|orchestrator_guard(?:\.py)?|inbox_watch\.py|run_role\.py|skill_queue\.py|milestone-evaluator|milestone-reviewer|milestone-runner|invoke_subagent)\b")
AGENT_PATH_RE = re.compile(r"\.agent/(?:milestones|archive|review|think)/")


def resolve_paths(target: Path) -> tuple[Path, Path]:
    resolved = target.resolve()
    if resolved.name == "book" and (
        (resolved / "posts").is_dir() or (resolved / "glossary.md").is_file()
        or (resolved.parent / ".agent").is_dir() or (resolved.parent / "ROADMAP.md").is_file()
        or not (resolved / "book").is_dir()
    ):
        return resolved.parent, resolved
    return resolved, resolved / "book"


def _strip_yaml_comment(raw: str) -> str:
    quote_char: str | None = None
    escaped = False
    in_bracket = False
    at_token_start = True
    for idx, ch in enumerate(raw):
        if escaped:
            escaped = False
            continue
        if quote_char is not None:
            if ch == "\\" and quote_char == '"':
                escaped = True
            elif ch == quote_char:
                quote_char = None
                at_token_start = False
            continue
        if ch.isspace():
            continue
        if ch == "[" and at_token_start:
            in_bracket = True
            at_token_start = True
            continue
        if ch == "," and in_bracket:
            at_token_start = True
            continue
        if ch == "]" and in_bracket:
            in_bracket = False
            at_token_start = False
            continue
        if ch in ('"', "'") and at_token_start:
            quote_char = ch
            at_token_start = False
            continue
        if ch == "#" and (idx == 0 or raw[idx - 1].isspace()):
            return raw[:idx].strip()
        at_token_start = False
    return raw.strip()


def _unquote_yaml_scalar(raw: str) -> str:
    val = _strip_yaml_comment(raw)
    if len(val) >= 2 and val[0] == val[-1] and val[0] in ("'", '"'):
        return val[1:-1]
    return val


def _check_malformed_fm_lines(fm_lines: list[str]) -> list[str]:
    errs: list[str] = []
    in_block_list = False
    for offset, line in enumerate(fm_lines, 2):
        s = line.strip()
        if not s or s.startswith("#") or line[0].isspace():
            continue
        if in_block_list and (s.startswith("- ") or s == "-"):
            continue
        in_block_list = False
        if ":" not in line:
            errs.append(f"line {offset}: malformed YAML frontmatter line (missing ':')")
            continue
        _, _, raw = line.partition(":")
        if _strip_yaml_comment(raw) == "":
            in_block_list = True
    return errs


def _fallback_parse_fm(fm_lines: list[str]) -> dict[str, Any]:
    data: dict[str, Any] = {}
    i, n = 0, len(fm_lines)
    while i < n:
        line = fm_lines[i]
        s = line.strip()
        if not s or s.startswith("#") or line[0].isspace() or ":" not in line:
            i += 1
            continue
        k, _, raw = line.partition(":")
        key, val = k.strip().lower(), _strip_yaml_comment(raw)
        if val in {">", "|", ">-", "|-"}:
            fold, blk, i = val.startswith(">"), [], i + 1
            while i < n and (fm_lines[i].strip() == "" or fm_lines[i][0].isspace()):
                blk.append(fm_lines[i].strip())
                i += 1
            data[key] = (" ".join(x for x in blk if x) if fold else "\n".join(blk)).strip()
        elif val == "":
            items, i = [], i + 1
            while i < n and (not fm_lines[i].strip() or fm_lines[i].strip().startswith("#") or fm_lines[i][0].isspace() or fm_lines[i].strip().startswith("-")):
                ns = fm_lines[i].strip()
                if ns.startswith("- ") or ns == "-":
                    item = _unquote_yaml_scalar(ns[1:].strip())
                    if item:
                        items.append(item)
                i += 1
            data[key] = items if items else ""
        elif val.startswith("[") and val.endswith("]"):
            inner = val[1:-1].strip()
            data[key] = [_unquote_yaml_scalar(p) for p in inner.split(",") if _unquote_yaml_scalar(p)] if inner else []
            i += 1
        else:
            data[key] = _unquote_yaml_scalar(raw)
            i += 1
    return data


def parse_yaml_frontmatter(raw_text: str) -> tuple[dict[str, Any] | None, str, int, list[str]]:
    lines = raw_text.lstrip("\ufeff").splitlines()
    if not lines or lines[0].strip() != "---":
        return None, raw_text, 1, []
    end_idx = next((idx for idx in range(1, len(lines)) if lines[idx].strip() in {"---", "..."}), None)
    if end_idx is None:
        return None, raw_text, 1, ["unclosed YAML frontmatter (missing closing '---')"]
    body_idx = end_idx + 1
    while body_idx < len(lines) and lines[body_idx] == "":
        body_idx += 1
    body = "\n".join(lines[body_idx:])
    fm_lines = lines[1:end_idx]
    fm_errs = _check_malformed_fm_lines(fm_lines)
    data = _fallback_parse_fm(fm_lines)
    return data, body, body_idx + 1, fm_errs


def _toggle_fence(line: str, fence: str) -> tuple[str, bool]:
    m = FENCE_RE.match(line)
    mark, rest = m.groups() if m else ("", "")
    if mark and not fence and mark[0] not in rest:
        return mark, True
    if mark and fence and mark[0] == fence[0] and len(mark) >= len(fence) and not rest.strip():
        return "", True
    return fence, False


def _match_glossary_bullet(line: str) -> tuple[str, str] | None:
    for rx in (GLOSSARY_BULLET_OUTER_RE, GLOSSARY_BULLET_INNER_RE):
        if m := rx.match(line):
            term = m.group(1).rstrip(":—–").strip()
            defn = m.group(2).strip()
            if term and defn:
                return term, defn
    return None


def outside_fences(text: str, *, start_line: int = 1) -> list[tuple[int, str]]:
    kept, fence = [], ""
    for line_no, line in enumerate(text.splitlines(), start_line):
        fence, toggled = _toggle_fence(line, fence)
        if not toggled and not fence:
            kept.append((line_no, line))
    return kept


def _is_inside(candidate: Path, allowed_root: Path, repo_root: Path) -> Path | None:
    try:
        real_repo = Path(os.path.realpath(repo_root))
        real_allowed = Path(os.path.realpath(allowed_root))
        real_target = Path(os.path.realpath(candidate))
        rel_repo = real_target.relative_to(real_repo)
        real_target.relative_to(real_allowed)
    except (OSError, ValueError):
        return None
    if any(p == ".git" or p.startswith(".env") for p in rel_repo.parts):
        return None
    return real_target if real_target.is_file() else None


def _normalize_rel(raw: str) -> str:
    return "/".join(p for p in raw.strip().replace("\\", "/").split("/") if p and p != ".")


def resolve_book_asset(repo_root: Path, raw_ref: str, *, allow_cover_only: bool = False) -> tuple[Path | None, str | None]:
    raw = raw_ref.strip()
    if not raw:
        return None, "empty image path"
    if raw.startswith("<") and raw.endswith(">"):
        cleaned = raw[1:-1].strip()
    elif any(ch.isspace() for ch in raw):
        return None, f"image target '{raw}' contains whitespace or an optional Markdown title (put captions in ![alt](path) instead)"
    else:
        cleaned = raw
    if not cleaned or "\x00" in cleaned or "\\" in cleaned:
        return None, f"invalid path characters in '{cleaned}'"
    if cleaned.startswith(("file://", "data:")):
        return None, f"disallowed image scheme '{cleaned}'"
    if cleaned.startswith(("http://", "https://", "//")):
        return (None, f"cover '{cleaned}' must be a local repo image, not an external URL") if allow_cover_only else (None, None)

    stripped = cleaned.removeprefix("./")
    if stripped.startswith("../assets/"):
        sub = stripped[len("../assets/") :]
        cand = f"book/assets/{sub}" if sub and ".." not in sub.split("/") else ""
    elif stripped.startswith("assets/"):
        sub = stripped[len("assets/") :]
        cand = f"book/assets/{sub}" if sub and ".." not in sub.split("/") else ""
    elif "/" not in stripped and stripped not in {".", ".."}:
        cand = f"book/assets/{stripped}"
    elif ".." in stripped.split("/") or stripped.startswith("/"):
        return None, f"disallowed traversal or absolute path '{cleaned}'"
    else:
        cand = _normalize_rel(stripped)

    if not cand or ".." in cand.split("/"):
        return None, f"disallowed traversal path '{cleaned}'"
    if cand.startswith(".agent/"):
        return None, f"image '{cleaned}' references internal .agent/ path (copy into book/assets/ instead)"
    allowed_dir = next((repo_root / p.rstrip("/") for p in BOOK_ALLOWED_ASSET_PREFIXES if cand.startswith(p)), None)
    if allowed_dir is None:
        return None, f"image '{cleaned}' is outside allowlisted asset folders ({', '.join(BOOK_ALLOWED_ASSET_PREFIXES)})"

    allowed_exts = COVER_EXTENSIONS if allow_cover_only else ASSET_EXTENSIONS
    suffix = Path(cand).suffix.lower()
    if suffix not in allowed_exts:
        if allow_cover_only and suffix == ".svg":
            return None, f"cover '{cleaned}' uses .svg, which is rejected for covers (use png/jpg/webp/gif/avif)"
        return None, f"{'cover' if allow_cover_only else 'image'} '{cleaned}' has disallowed extension '{suffix or '(none)'}'"

    target = _is_inside(repo_root / cand, allowed_dir, repo_root)
    if target is None:
        if (repo_root / cand).exists() or (repo_root / cand).is_symlink():
            return None, f"image '{cleaned}' escapes allowed directory or targets forbidden file"
        return None, f"image '{cleaned}' does not exist (expected {cand})"
    if target.suffix.lower() not in allowed_exts:
        return None, f"resolved image '{cleaned}' has disallowed extension '{target.suffix.lower()}'"
    return target, None


def _validate_port(port: Any, label: str) -> tuple[int | None, str | None]:
    if isinstance(port, bool) or not isinstance(port, int):
        return None, f"{label}: port must be an integer, got {type(port).__name__}"
    if not (PORT_RANGE_START <= port <= PORT_RANGE_END):
        return None, f"{label}: port {port} is outside reserved range {PORT_RANGE_START}-{PORT_RANGE_END}"
    return port, None


def _validate_html_path(repo_root: Path, raw: Any, label: str, found: list[str]) -> None:
    if not isinstance(raw, str) or not raw.strip():
        found.append(f"{label}: path must be a non-empty string")
        return
    val = raw.strip()
    if "\x00" in val or "\\" in val or ".." in val.split("/") or val.startswith("/"):
        found.append(f"{label}: disallowed traversal or absolute path '{val}'")
        return
    if Path(val).suffix.lower() not in REPORT_EXTENSIONS:
        found.append(f"{label}: '{val}' must be an .html or .htm file")
        return
    real = _is_inside(repo_root / _normalize_rel(val), repo_root, repo_root)
    if real is None:
        found.append(f"{label}: '{val}' does not exist inside repository")
    elif real.suffix.lower() not in REPORT_EXTENSIONS:
        found.append(f"{label}: resolved '{val}' is not an .html or .htm file ({real.suffix.lower() or '(none)'})")


def _url_port(url: Any, label: str, found: list[str]) -> int | None:
    if not isinstance(url, str) or not url.startswith(("http://", "https://")):
        found.append(f"{label}: must be an http(s) URL")
        return None
    try:
        return urlparse(url).port
    except ValueError:
        found.append(f"{label}: invalid url '{url}'")
        return None


def validate_project_toml(repo_root: Path) -> tuple[str | None, list[str]]:
    toml_path, label = repo_root / ".agent" / "project.toml", ".agent/project.toml"
    if not (toml_path.exists() or toml_path.is_symlink()):
        return None, []
    if _is_inside(toml_path, repo_root / ".agent", repo_root) is None:
        return None, [f"{label}: broken symlink or escapes repository root"]
    try:
        data = tomllib.loads(toml_path.read_text(encoding="utf-8"))
    except (OSError, tomllib.TOMLDecodeError) as err:
        return None, [f"{label}: invalid TOML ({err})"]

    found = [f"{label}: unknown key '{k}'" for k in sorted(data) if k not in ALLOWED_TOML_KEYS]
    book_lang: str | None = None
    if (tl := data.get("book_lang")) is not None:
        if not isinstance(tl, str) or tl.strip() not in VALID_LANGS:
            found.append(f"{label}: book_lang must be 'ru' or 'en', got {tl!r}")
        else:
            book_lang = tl.strip()

    if isinstance(rb := data.get("book"), dict):
        found.extend(f"{label}: unknown [book] key '{bk}'" for bk in sorted(rb) if bk not in {"lang", "html"})
        if (sl := rb.get("lang")) is not None:
            if not isinstance(sl, str) or sl.strip() not in VALID_LANGS:
                found.append(f"{label}: [book].lang must be 'ru' or 'en', got {sl!r}")
            else:
                if book_lang and book_lang != sl.strip():
                    found.append(f"{label}: book_lang '{book_lang}' disagrees with [book].lang '{sl.strip()}'")
                book_lang = book_lang or sl.strip()
        if "html" in rb:
            _validate_html_path(repo_root, rb["html"], f"{label} [book].html", found)
    elif isinstance(rb, str):
        _validate_html_path(repo_root, rb, f"{label} book", found)
    elif rb is not None:
        found.append(f"{label}: book must be a table or HTML path string")

    for sk in ("name", "group", "summary", "app_name"):
        if (v := data.get(sk)) is not None and (not isinstance(v, str) or not v.strip()):
            found.append(f"{label}: {sk} must be a non-empty string")
    if (st := data.get("status")) is not None and (not isinstance(st, str) or st.strip() not in VALID_STATUSES):
        found.append(f"{label}: status must be one of {sorted(VALID_STATUSES)}, got {st!r}")

    img = data.get("image") if "image" in data else data.get("cover")
    if img is not None:
        if not isinstance(img, str) or not img.strip():
            found.append(f"{label}: image must be a non-empty path string")
        else:
            simg = img.strip()
            bundled = next((p for p in BUNDLED_COVER_PREFIXES if simg.startswith(p)), None)
            if bundled is not None:
                leaf = simg[len(bundled) :].strip("/")
                if not leaf or "/" in leaf or "\\" in leaf or ".." in leaf or Path(leaf).suffix.lower() not in COVER_EXTENSIONS:
                    found.append(f"{label}: invalid bundled cover image '{simg}'")
            elif ".." in simg.split("/") or "\\" in simg or simg.startswith("/"):
                found.append(f"{label}: image '{simg}' has disallowed path traversal")
            elif Path(simg).suffix.lower() not in COVER_EXTENSIONS:
                found.append(f"{label}: image '{simg}' must use a raster cover extension ({', '.join(sorted(COVER_EXTENSIONS))})")
            else:
                real = _is_inside(repo_root / _normalize_rel(simg), repo_root, repo_root)
                if real is None:
                    found.append(f"{label}: image '{simg}' not found inside repository")
                elif real.suffix.lower() not in COVER_EXTENSIONS:
                    found.append(f"{label}: resolved image '{simg}' has disallowed cover extension '{real.suffix.lower()}'")

    if "narrative_book" in data:
        _validate_html_path(repo_root, data["narrative_book"], f"{label} narrative_book", found)

    seen_ports: set[int] = set()
    shorthand_port: int | None = None
    if "port" in data:
        shorthand_port, err = _validate_port(data["port"], f"{label} port")
        if err:
            found.append(err)
        elif shorthand_port is not None:
            seen_ports.add(shorthand_port)
    if "live_url" in data:
        lu_port = _url_port(data["live_url"], f"{label} live_url", found)
        if lu_port is not None:
            if shorthand_port is not None and shorthand_port != lu_port:
                found.append(f"{label}: port {shorthand_port} disagrees with live_url port {lu_port}")
            elif shorthand_port is None:
                p_lu, err = _validate_port(lu_port, f"{label} live_url")
                if err:
                    found.append(err)
                elif p_lu is not None:
                    seen_ports.add(p_lu)

    if (apps := data.get("apps")) is not None:
        if not isinstance(apps, list):
            found.append(f"{label}: apps must be an array of tables ([[apps]])")
        else:
            for idx, item in enumerate(apps, 1):
                al = f"{label} apps[{idx}]"
                if not isinstance(item, dict):
                    found.append(f"{al}: entry must be a table")
                    continue
                found.extend(f"{al}: unknown key '{k}'" for k in sorted(item) if k not in ALLOWED_APP_KEYS)
                if "name" in item and (not isinstance(item["name"], str) or not item["name"].strip()):
                    found.append(f"{al}: name must be a non-empty string")
                uport = _url_port(item["url"], f"{al} url", found) if "url" in item else None
                if "health_url" in item:
                    _url_port(item["health_url"], f"{al} health_url", found)
                eport, err = _validate_port(item["port"], al) if "port" in item else (_validate_port(uport, al) if uport is not None else (None, None))
                if err:
                    found.append(err)
                if eport is not None and uport is not None and eport != uport:
                    found.append(f"{al}: port {eport} disagrees with url port {uport}")
                if eport is not None:
                    if eport in seen_ports:
                        found.append(f"{al}: duplicate port {eport}")
                    seen_ports.add(eport)
                if "port" not in item and not item.get("url"):
                    found.append(f"{al}: must specify 'port' or 'url'")

    if (reps := data.get("reports")) is not None:
        if not isinstance(reps, list):
            found.append(f"{label}: reports must be a list ([[reports]])")
        else:
            for idx, item in enumerate(reps, 1):
                rl = f"{label} reports[{idx}]"
                if isinstance(item, str):
                    _validate_html_path(repo_root, item, rl, found)
                elif isinstance(item, dict):
                    found.extend(f"{rl}: unknown key '{k}'" for k in sorted(item) if k not in ALLOWED_REPORT_KEYS)
                    rpath = item.get("path") or item.get("file") or item.get("rel_path")
                    if not rpath:
                        found.append(f"{rl}: missing 'path'")
                    else:
                        _validate_html_path(repo_root, rpath, rl, found)
                else:
                    found.append(f"{rl}: entry must be a string or table")

    if (theme := data.get("theme")) is not None:
        if not isinstance(theme, dict):
            found.append(f"{label}: [theme] must be a table")
        else:
            for tk, tv in sorted(theme.items()):
                if tk not in ALLOWED_THEME_KEYS:
                    found.append(f"{label}: unknown [theme] key '{tk}'")
                elif not isinstance(tv, str) or not tv.strip():
                    found.append(f"{label}: [theme].{tk} must be a non-empty string")
                elif tk in {"accent", "accent_dark"} and not HEX_COLOR_RE.match(tv.strip()):
                    found.append(f"{label}: [theme].{tk} must be #RRGGBB hex, got {tv!r}")
                elif tk == "header_style" and tv.strip() not in VALID_HEADER_STYLES:
                    found.append(f"{label}: [theme].header_style must be one of {sorted(VALID_HEADER_STYLES)}, got {tv!r}")

    if (links := data.get("links")) is not None:
        if isinstance(links, dict):
            for lk, lv in sorted(links.items()):
                if not isinstance(lv, str) or not lv.strip().startswith(("http://", "https://")):
                    found.append(f"{label}: links.{lk} must be an http(s) URL")
        elif isinstance(links, list):
            for idx, e in enumerate(links, 1):
                if not isinstance(e, dict) or not isinstance(e.get("url"), str) or not e["url"].strip().startswith(("http://", "https://")):
                    found.append(f"{label} links[{idx}]: must be a table with an http(s) 'url'")
        else:
            found.append(f"{label}: links must be a table or list of tables")
    return book_lang, found


def check_process_leaks(rel_label: str, text: str, *, start_line: int = 1) -> list[str]:
    found: list[str] = []
    for line_no, line in outside_fences(text, start_line=start_line):
        if META_LINE_RE.match(line):
            found.append(f"{rel_label}:{line_no}: agent-process metadata line '{line.strip()}'")
            continue
        if PROCESS_HEADING_RE.match(line):
            found.append(f"{rel_label}:{line_no}: agent-process heading '{line.strip()}'")
            continue
        if YOU_CHECKBOX_RE.match(line):
            found.append(f"{rel_label}:{line_no}: milestone '(you)' checklist leaked into book prose")
            continue
        for regex, label in (
            (INLINE_META_RE, "agent-process metadata"),
            (RULING_RE, "internal ruling marker"),
            (PROCESS_TOKEN_RE, "agent-process token"),
        ):
            if m := regex.search(line):
                found.append(f"{rel_label}:{line_no}: {label} '{m.group(0)}' leaked into book prose")
        if m := AGENT_PATH_RE.search(INLINE_CODE_RE.sub("", line)):
            found.append(f"{rel_label}:{line_no}: internal agent path '{m.group(0)}' leaked into book prose")
    return found


def _check_body_images(repo_root: Path, rel_label: str, body: str, *, start_line: int = 1) -> list[str]:
    found: list[str] = []
    for line_no, line in outside_fences(body, start_line=start_line):
        scrubbed = INLINE_CODE_RE.sub("", line)
        for m in OBSIDIAN_EMBED_RE.finditer(scrubbed):
            found.append(f"{rel_label}:{line_no}: Obsidian embed '{m.group(0)}' not allowed in book/ (use plain Markdown ![alt](../assets/<name>.png))")
        for m in MD_IMAGE_RE.finditer(scrubbed):
            _, err = resolve_book_asset(repo_root, m.group(1), allow_cover_only=False)
            if err:
                found.append(f"{rel_label}:{line_no}: {err}")
    return found


def _valid_milestone(raw: Any) -> bool:
    vals = raw if isinstance(raw, list) else ([raw] if isinstance(raw, str) else [])
    return bool(vals) and all(isinstance(x, str) and bool(PURE_INT_RE.match(x.strip()) or MILESTONE_TOKEN_RE.search(x)) for x in vals)


def validate_post(repo_root: Path, post_path: Path, expected_lang: str | None) -> list[str]:
    rel = post_path.relative_to(repo_root).as_posix()
    real = _is_inside(post_path, repo_root / "book" / "posts", repo_root)
    if real is None:
        return [f"{rel}: broken symlink or escapes book/posts/"]
    if real.suffix.lower() != ".md":
        return [f"{rel}: resolved target is not a .md file ({real.suffix.lower() or '(none)'})"]

    fm, body, body_start, fm_errs = parse_yaml_frontmatter(real.read_text(encoding="utf-8"))
    found = [f"{rel}: {e}" for e in fm_errs]
    if fm is None:
        return found or [f"{rel}: missing YAML frontmatter ('--- ... ---')"]
    found.extend(f"{rel}: unknown frontmatter key '{k}'" for k in sorted(fm) if k not in ALLOWED_FM_KEYS)

    title = fm.get("title")
    if not isinstance(title, str) or not title.strip():
        found.append(f"{rel}: missing required frontmatter key 'title'")
    else:
        found.extend(check_process_leaks(f"{rel} (title)", title))

    dv = fm.get("date")
    if not isinstance(dv, str) or not DATE_RE.match(dv.strip()):
        found.append(f"{rel}: frontmatter 'date' must be YYYY-MM-DD, got {dv!r}")
    else:
        try:
            dt.date.fromisoformat(dv.strip())
        except ValueError:
            found.append(f"{rel}: frontmatter 'date' is not a valid calendar date: {dv!r}")

    summary = fm.get("summary")
    if not isinstance(summary, str) or not summary.strip():
        found.append(f"{rel}: missing required frontmatter key 'summary'")
    else:
        found.extend(check_process_leaks(f"{rel} (summary)", summary))

    tags = fm.get("tags")
    tag_items = [str(t).strip() for t in tags if str(t).strip()] if isinstance(tags, list) else (
        [p.strip() for p in tags.split(",") if p.strip()] if isinstance(tags, str) else []
    )
    if not tag_items:
        found.append(f"{rel}: frontmatter 'tags' must be a non-empty list")

    lang, lang_clean = fm.get("lang"), None
    if not isinstance(lang, str) or lang.strip() not in VALID_LANGS:
        found.append(f"{rel}: frontmatter 'lang' must be 'ru' or 'en', got {lang!r}")
    else:
        lang_clean = lang.strip()
        if expected_lang and lang_clean != expected_lang:
            found.append(f"{rel}: frontmatter lang '{lang_clean}' does not match .agent/project.toml book_lang '{expected_lang}'")

    if fm.get("milestone") not in (None, "") and not _valid_milestone(fm["milestone"]):
        found.append(f"{rel}: frontmatter 'milestone' must name M<n> (got {fm['milestone']!r})")
    if (cover := fm.get("cover")) not in (None, ""):
        _, err = resolve_book_asset(repo_root, str(cover), allow_cover_only=True)
        if err:
            found.append(f"{rel}: {err}")

    if not body.strip():
        found.append(f"{rel}: post body is empty")
    else:
        found.extend(_check_body_images(repo_root, rel, body, start_line=body_start))
        found.extend(check_process_leaks(rel, body, start_line=body_start))
        if lang_clean == "ru":
            blob = f"{title or ''}\n{summary or ''}\n" + "\n".join(ln for _, ln in outside_fences(body))
            if not CYRILLIC_RE.search(blob):
                found.append(f"{rel}: frontmatter lang is 'ru' but post contains no Cyrillic text")
    return found


def validate_glossary(repo_root: Path, glossary_path: Path, expected_lang: str | None) -> tuple[int, list[str]]:
    rel = glossary_path.relative_to(repo_root).as_posix()
    real = _is_inside(glossary_path, repo_root / "book", repo_root)
    if real is None:
        return 0, [f"{rel}: broken symlink or escapes book/"]
    if real.suffix.lower() != ".md":
        return 0, [f"{rel}: resolved target is not a .md file ({real.suffix.lower() or '(none)'})"]

    fm, body, body_start, fm_errs = parse_yaml_frontmatter(real.read_text(encoding="utf-8"))
    found = [f"{rel}: {e}" for e in fm_errs]
    if fm is not None:
        found.extend(f"{rel}: unknown frontmatter key '{k}'" for k in sorted(fm) if k not in ALLOWED_GLOSSARY_FM_KEYS)
        if (gl := fm.get("lang")) not in (None, ""):
            if not isinstance(gl, str) or gl.strip() not in VALID_LANGS:
                found.append(f"{rel}: frontmatter 'lang' must be 'ru' or 'en', got {gl!r}")
            elif expected_lang and gl.strip() != expected_lang:
                found.append(f"{rel}: frontmatter lang '{gl.strip()}' does not match .agent/project.toml book_lang '{expected_lang}'")
    if not body.strip():
        return 0, found + [f"{rel}: glossary is empty"]

    # Partition H2 sections while preserving fenced code blocks inside definitions (standalone parser).
    preamble, sections, cur_h2, cur_lines, seen_h1, fence = [], [], None, [], False, ""
    for line in body.splitlines():
        fence, toggled = _toggle_fence(line, fence)
        if not toggled and not fence:
            s = line.strip()
            if s.startswith("# ") and not seen_h1 and cur_h2 is None:
                seen_h1 = True
                continue
            if s.startswith("## "):
                if cur_h2 is not None:
                    sections.append((cur_h2, cur_lines))
                cur_h2, cur_lines = s[3:].strip(), []
                continue
        (preamble if cur_h2 is None else cur_lines).append(line)
    if cur_h2 is not None:
        sections.append((cur_h2, cur_lines))

    terms: list[str] = []
    for _, ln in outside_fences("\n".join(preamble)):
        if bul := _match_glossary_bullet(ln):
            terms.append(bul[0])

    for heading, lines in sections:
        has_h3, first_nonempty, sec_fence = False, None, ""
        for ln in lines:
            sec_fence, toggled = _toggle_fence(ln, sec_fence)
            if toggled:
                if first_nonempty is None:
                    first_nonempty = ln
                continue
            if not sec_fence:
                st = ln.strip()
                if st and first_nonempty is None:
                    first_nonempty = ln
                if st.startswith("### "):
                    has_h3 = True

        starts_with_bold_bullet = (
            not has_h3 and first_nonempty is not None and _match_glossary_bullet(first_nonempty) is not None
        )
        if has_h3:
            cur_t, buf, sec_fence = None, [], ""
            for ln in lines:
                sec_fence, toggled = _toggle_fence(ln, sec_fence)
                if not toggled and not sec_fence and ln.strip().startswith("### "):
                    if cur_t is not None:
                        (terms.append(cur_t) if "\n".join(buf).strip() else found.append(f"{rel}: term '### {cur_t}' has an empty definition"))
                    cur_t, buf = ln.strip()[4:].strip(), []
                elif cur_t is not None:
                    buf.append(ln)
            if cur_t is not None:
                (terms.append(cur_t) if "\n".join(buf).strip() else found.append(f"{rel}: term '### {cur_t}' has an empty definition"))
        elif starts_with_bold_bullet:
            for _, ln in outside_fences("\n".join(lines)):
                if bul := _match_glossary_bullet(ln):
                    terms.append(bul[0])
        elif "\n".join(lines).strip():
            terms.append(heading)
        else:
            found.append(f"{rel}: section '## {heading}' has an empty definition")

    if not terms:
        found.append(f"{rel}: no parseable glossary entries found (use '## Term', '## Category' + '### Term', or '- **Term** — definition')")

    seen: set[str] = set()
    for t in terms:
        if t.lower() in seen:
            found.append(f"{rel}: duplicate glossary term '{t}'")
        seen.add(t.lower())

    found.extend(_check_body_images(repo_root, rel, body, start_line=body_start))
    found.extend(check_process_leaks(rel, body, start_line=body_start))
    return len(terms), found


def problems(target: Path) -> list[str]:
    repo_root, book_dir = resolve_paths(target)
    if not book_dir.is_dir():
        return [f"{book_dir}: no such folder"]
    expected_lang, found = validate_project_toml(repo_root)
    for child in sorted(book_dir.iterdir()):
        if not child.name.startswith(".") and child.is_file() and child.suffix.lower() == ".md" and child.name != "glossary.md":
            found.append(f"book/{child.name}: move posts into book/posts/NNN-<slug>.md (only glossary.md belongs directly under book/)")

    posts_dir = book_dir / "posts"
    if not posts_dir.is_dir():
        found.append("book/posts/: missing directory")
    else:
        entries = sorted(p for p in posts_dir.iterdir() if not p.name.startswith(".") and (p.is_file() or p.is_symlink()))
        if not entries:
            found.append("book/posts/: no posts found")
        seen_prefixes: dict[str, str] = {}
        for post in entries:
            m = POST_NAME_RE.match(post.name)
            if not m:
                found.append(f"book/posts/{post.name}: filename must match NNN-<lowercase-slug>.md (e.g. 001-overview.md)")
                continue
            if m.group(1) in seen_prefixes:
                found.append(f"book/posts/{post.name}: duplicate sequence prefix '{m.group(1)}' (already used by {seen_prefixes[m.group(1)]})")
            else:
                seen_prefixes[m.group(1)] = post.name
            found.extend(validate_post(repo_root, post, expected_lang))

    glossary = book_dir / "glossary.md"
    if glossary.exists() or glossary.is_symlink():
        _, g_errs = validate_glossary(repo_root, glossary, expected_lang)
        found.extend(g_errs)
    return found


def main(argv: list[str]) -> int:
    target = Path(argv[1] if len(argv) > 1 else ".")
    _, book_dir = resolve_paths(target)
    if not book_dir.is_dir():
        print(f"{book_dir}: no such folder")
        return 1
    found = problems(target)
    for line in found:
        print(line)
    if found:
        return 1
    post_count = sum(1 for p in (book_dir / "posts").iterdir() if p.is_file() and not p.name.startswith(".") and p.suffix == ".md")
    glossary = book_dir / "glossary.md"
    if glossary.is_file():
        term_count, _ = validate_glossary(resolve_paths(target)[0], glossary, None)
        print(f"{post_count} posts, {term_count} glossary entries, no problems")
    else:
        print(f"{post_count} posts, no problems")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))

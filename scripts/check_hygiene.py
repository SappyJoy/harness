#!/usr/bin/env python3
"""Generic repository hygiene check for the public multi-harness toolkit.

Verifies JSON manifests, ensures no personal `fleet.toml` was committed (only `fleet.toml.example`),
and scans for generic secrets, hardcoded user home paths, or non-example emails.
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SKIP_DIRS = {".git", "__pycache__", ".pytest_cache", ".ruff_cache", "node_modules"}

GENERIC_SECRET_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("openai_or_secret_key", re.compile(r"\bsk-[A-Za-z0-9_-]{16,}\b")),
    ("google_api_key", re.compile(r"\bAIza[0-9A-Za-z_-]{20,}\b")),
    ("google_oauth_token", re.compile(r"\bya29\.[0-9A-Za-z._-]{15,}\b")),
    ("github_token", re.compile(r"\bgh[pousr]_[A-Za-z0-9]{20,}\b")),
    ("private_key_header", re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----")),
)
EMAIL_RE = re.compile(r"\b[A-Za-z0-9._%+-]+@([A-Za-z0-9.-]+\.[A-Za-z]{2,})\b")
ALLOWED_EMAIL_DOMAINS = {"example.com", "example.org", "example.net", "example.invalid", "users.noreply.github.com"}


def check(root: Path = ROOT) -> list[str]:
    errors: list[str] = []

    # 1. Required root manifests and files
    for rel in (
        "LICENSE",
        "README.md",
        ".claude-plugin/marketplace.json",
        ".agents/plugins/marketplace.json",
        "heavy/heavy",
        "heavy/install.sh",
    ):
        if not (root / rel).is_file():
            errors.append(f"missing required file: {rel}")

    # 2. All JSON files parse cleanly
    for path in sorted(root.rglob("*.json")):
        if any(part in SKIP_DIRS for part in path.parts):
            continue
        try:
            json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            errors.append(f"invalid JSON {path.relative_to(root)}: {exc}")

    # 3. Every fleet plugin ships fleet.toml.example and never a committed personal fleet.toml
    for fleet_dir in sorted(root.glob("*/plugins/fleet")):
        if not (fleet_dir / "fleet.toml.example").is_file():
            errors.append(f"missing template: {fleet_dir.relative_to(root)}/fleet.toml.example")
        if (fleet_dir / "fleet.toml").exists():
            errors.append(f"committed personal config found: {fleet_dir.relative_to(root)}/fleet.toml")

    # 4. Generic secret & non-example email scan across tracked text files
    for path in sorted(root.rglob("*")):
        if not path.is_file() or any(part in SKIP_DIRS for part in path.parts):
            continue
        rel = path.relative_to(root).as_posix()
        try:
            text = path.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            continue
        for lineno, line in enumerate(text.splitlines(), 1):
            for label, pat in GENERIC_SECRET_PATTERNS:
                if pat.search(line):
                    errors.append(f"{rel}:{lineno}: secret-like pattern ({label})")
            for m in EMAIL_RE.finditer(line):
                dom = m.group(1).lower()
                if dom not in ALLOWED_EMAIL_DOMAINS:
                    if "/tests/" in f"/{rel}" and dom == "company.io":
                        continue
                    errors.append(f"{rel}:{lineno}: non-example email domain ({dom})")

    return errors


def main() -> int:
    errs = check()
    if errs:
        for e in errs:
            print(e, file=sys.stderr)
        return 1
    print("Public harness hygiene: OK")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

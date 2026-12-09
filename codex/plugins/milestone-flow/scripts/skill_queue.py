#!/usr/bin/env python3
"""Cross-repo skill & pitfall learning staging queue for codex/toolkit.

Sessions in other repos append durable coding/verification/tooling/workflow pitfalls
or tool/environment facts here — paired with concrete verifiable checks and optional SIM
edit rationale — without touching codex/toolkit's git state. Reviewing codex/toolkit
lists, dismisses, or promotes pending entries into toolkit skills/rules, runs
`scripts/install.sh`, and records post-promotion outcomes (`improved|neutral|regressed`).

Queue file resolution: `--queue` > `$CODEX_SKILL_QUEUE` >
`$XDG_STATE_HOME/codex-toolkit/skill-queue.jsonl` (`~/.local/state/...`).
"""
from __future__ import annotations

import argparse
import contextlib
import datetime as dt
import fcntl
import json
import os
from pathlib import Path
import subprocess
import sys
from typing import Iterator

ALLOWED_KINDS = ("fact", "pitfall", "verification", "workflow")
ALLOWED_LABELS = ("measured", "decompiled", "inferred", "open", "note")
ALLOWED_STATUSES = ("pending", "promoted", "dismissed")
ALLOWED_SOURCES = ("manual", "trace_miner")
ALLOWED_OUTCOMES = ("improved", "neutral", "regressed")
LEARNED_HEADING = "## Learned facts"


def queue_path(explicit: str | Path | None = None) -> Path:
    """Resolve the staging queue JSONL path outside any repository."""
    if explicit:
        return Path(explicit).expanduser()
    env_path = os.environ.get("CODEX_SKILL_QUEUE", "").strip()
    if env_path:
        return Path(env_path).expanduser()
    xdg = os.environ.get("XDG_STATE_HOME", "").strip()
    base = Path(xdg).expanduser() if xdg else Path.home() / ".local" / "state"
    return base / "codex-toolkit" / "skill-queue.jsonl"


def utc_now_iso() -> str:
    return dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def detect_repo(explicit: str | None = None) -> str:
    """Return the caller's repo path (git toplevel if available, else cwd)."""
    if explicit:
        return explicit
    try:
        res = subprocess.run(
            ["git", "rev-parse", "--show-toplevel"],
            capture_output=True,
            text=True,
            timeout=2,
            check=True,
        )
        top = res.stdout.strip()
        if top:
            return top
    except (OSError, subprocess.SubprocessError):
        pass
    return str(Path.cwd())


@contextlib.contextmanager
def locked_queue(qfile: Path) -> Iterator[None]:
    """Hold an exclusive advisory lock around queue reads/writes."""
    qfile.parent.mkdir(parents=True, exist_ok=True)
    lock_path = qfile.with_name(f"{qfile.name}.lock")
    with lock_path.open("a+", encoding="utf-8") as lock_fh:
        fcntl.flock(lock_fh.fileno(), fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(lock_fh.fileno(), fcntl.LOCK_UN)


def load_entries(qfile: Path) -> list[dict]:
    """Load all JSONL entries from `qfile`."""
    if not qfile.exists():
        return []
    entries: list[dict] = []
    for lineno, raw in enumerate(qfile.read_text(encoding="utf-8").splitlines(), 1):
        line = raw.strip()
        if not line:
            continue
        try:
            item = json.loads(line)
        except json.JSONDecodeError as err:
            raise ValueError(f"invalid JSON at {qfile}:{lineno}: {err}") from err
        if not isinstance(item, dict):
            raise ValueError(f"expected JSON object at {qfile}:{lineno}")
        entries.append(item)
    return entries


def write_entries(qfile: Path, entries: list[dict]) -> None:
    """Atomically rewrite `qfile` from `entries`."""
    qfile.parent.mkdir(parents=True, exist_ok=True)
    tmp = qfile.with_name(f"{qfile.name}.{os.getpid()}.tmp")
    body = "".join(json.dumps(e, ensure_ascii=False) + "\n" for e in entries)
    tmp.write_text(body, encoding="utf-8")
    os.replace(tmp, qfile)


def pending_count(explicit: str | Path | None = None) -> int:
    """Return number of pending queue entries (0 if queue does not exist)."""
    qfile = queue_path(explicit)
    if not qfile.exists():
        return 0
    try:
        return sum(1 for e in load_entries(qfile) if e.get("status") == "pending")
    except (OSError, ValueError):
        return 0


def validate_rel_target(rel_target: str, toolkit_root: Path | None = None) -> Path:
    """Validate that `rel_target` is a relative file path inside `toolkit_root`."""
    rel = Path(rel_target)
    if (
        not rel_target
        or rel_target.endswith("/")
        or rel.is_absolute()
        or ".." in rel.parts
        or rel == Path(".")
    ):
        raise ValueError(f"target path must be a relative file inside toolkit without '..': {rel_target!r}")
    if toolkit_root is not None:
        base = toolkit_root.resolve()
        resolved = (base / rel).resolve()
        if not resolved.is_relative_to(base) or resolved == base or resolved.is_dir():
            raise ValueError(f"target path must be a file inside toolkit root: {rel_target!r}")
        return resolved
    return rel


def next_entry_id(entries: list[dict], today: str | None = None) -> str:
    day = today or dt.date.today().strftime("%Y%m%d")
    prefix = f"q-{day}-"
    used = {
        int(e["id"][len(prefix):])
        for e in entries
        if isinstance(e.get("id"), str)
        and e["id"].startswith(prefix)
        and e["id"][len(prefix):].isdigit()
    }
    seq = 1
    while seq in used:
        seq += 1
    return f"{prefix}{seq:03d}"


def _is_toolkit_root(candidate: Path) -> bool:
    return (
        (candidate / "scripts" / "install.sh").is_file()
        and (candidate / ".agents" / "plugins" / "marketplace.json").is_file()
        and (candidate / "plugins" / "milestone-flow" / ".codex-plugin" / "plugin.json").is_file()
    )


def resolve_toolkit_root(explicit: str | Path | None = None) -> Path:
    """Resolve codex/toolkit root cleanly; refuse running promote outside it unless `--toolkit`."""
    if explicit:
        root = Path(explicit).expanduser().resolve()
        if not root.is_dir():
            raise ValueError(f"--toolkit directory does not exist: {root}")
        return root
    cur = Path.cwd().resolve()
    for candidate in (cur, *cur.parents):
        if _is_toolkit_root(candidate):
            return candidate
    raise ValueError("not inside codex/toolkit; run from codex/toolkit or pass --toolkit <path>")


def append_entry(
    *,
    skill: str,
    fact: str,
    check: str = "",
    kind: str = "fact",
    evidence: str = "",
    label: str = "measured",
    target: str = "",
    rationale: str = "",
    source: str = "manual",
    signature: str = "",
    occurrences: int = 1,
    repo: str | None = None,
    qfile: Path | None = None,
) -> tuple[dict, bool]:
    """Append one skill/pitfall learning to `qfile`. Returns `(entry, created)`."""
    skill_clean = skill.strip()
    fact_clean = " ".join(fact.split())
    check_clean = " ".join(check.split())
    rationale_clean = " ".join(rationale.split())
    signature_clean = signature.strip()
    if not skill_clean:
        raise ValueError("--skill must be non-empty")
    if not fact_clean:
        raise ValueError("--fact must be non-empty")
    if kind not in ALLOWED_KINDS:
        raise ValueError(f"--kind must be one of {', '.join(ALLOWED_KINDS)}")
    if label not in ALLOWED_LABELS:
        raise ValueError(f"--label must be one of {', '.join(ALLOWED_LABELS)}")
    if source not in ALLOWED_SOURCES:
        raise ValueError(f"--source must be one of {', '.join(ALLOWED_SOURCES)}")
    if occurrences < 1:
        raise ValueError("--occurrences must be >= 1")
    if target:
        validate_rel_target(target)

    dest = queue_path(qfile)
    repo_val = detect_repo(repo)
    with locked_queue(dest):
        entries = load_entries(dest)
        for existing in entries:
            if (
                existing.get("status") == "pending"
                and existing.get("skill") == skill_clean
                and " ".join(str(existing.get("fact", "")).split()) == fact_clean
            ):
                return existing, False
            if (
                signature_clean
                and existing.get("skill") == skill_clean
                and str(existing.get("signature") or "").strip() == signature_clean
            ):
                return existing, False
        entry = {
            "id": next_entry_id(entries),
            "created_at": utc_now_iso(),
            "status": "pending",
            "skill": skill_clean,
            "kind": kind,
            "source": source,
            "repo": repo_val,
            "label": label,
            "fact": fact_clean,
            "check": check_clean,
            "rationale": rationale_clean,
            "signature": signature_clean,
            "occurrences": int(occurrences),
            "evidence": evidence.strip(),
            "target": target.strip(),
            "promoted_at": None,
            "promoted_to": None,
            "promotion_rationale": None,
            "expected_impact": None,
            "outcome": None,
            "note": None,
        }
        entries.append(entry)
        write_entries(dest, entries)
        return entry, True


def list_entries(
    *,
    status: str = "pending",
    skill: str | None = None,
    kind: str | None = None,
    qfile: Path | None = None,
) -> list[dict]:
    """Return entries filtered by status ('all' or one of ALLOWED_STATUSES), skill, and optional kind."""
    if status != "all" and status not in ALLOWED_STATUSES:
        raise ValueError(f"--status must be 'all' or one of {', '.join(ALLOWED_STATUSES)}")
    if kind is not None and kind not in ALLOWED_KINDS:
        raise ValueError(f"--kind must be one of {', '.join(ALLOWED_KINDS)}")
    src = queue_path(qfile)
    entries = load_entries(src)
    return [
        e
        for e in entries
        if (status == "all" or e.get("status") == status)
        and (not skill or e.get("skill") == skill)
        and (not kind or (e.get("kind") or "fact") == kind)
    ]


def append_learned_bullet(target_file: Path, entry: dict) -> None:
    """Append a dated Markdown bullet for `entry` into `target_file`."""
    target_file.parent.mkdir(parents=True, exist_ok=True)
    day = str(entry.get("created_at") or utc_now_iso())[:10]
    repo_name = Path(str(entry.get("repo") or "unknown")).name or str(entry.get("repo"))
    kind = str(entry.get("kind") or "fact").strip()
    label = entry.get("label") or "note"
    tag = f"{kind}, {label}" if kind and kind != "fact" else str(label)
    fact = entry.get("fact") or ""
    check = str(entry.get("check") or "").strip()
    evidence = str(entry.get("evidence") or "").strip()
    bullet = f"- {day} [{tag}] ({repo_name}): {fact}"
    if check:
        bullet += f" — **Check:** {check}"
    if evidence:
        bullet += f" *(evidence: {evidence})*"

    existing = target_file.read_text(encoding="utf-8") if target_file.exists() else ""
    if not existing.strip():
        content = f"{LEARNED_HEADING}\n\n{bullet}\n"
    elif LEARNED_HEADING in existing.splitlines():
        content = existing.rstrip("\n") + "\n" + bullet + "\n"
    else:
        content = existing.rstrip("\n") + f"\n\n{LEARNED_HEADING}\n\n{bullet}\n"
    target_file.write_text(content, encoding="utf-8")


def promote_entries(
    ids: list[str],
    *,
    into: str = "",
    mark_only: bool = False,
    toolkit: str | Path | None = None,
    no_install: bool = False,
    note: str = "",
    rationale: str = "",
    expected_impact: str = "",
    qfile: Path | None = None,
) -> list[dict]:
    """Promote queued entries into `toolkit` and optionally run `scripts/install.sh`."""
    if not ids:
        raise ValueError("provide at least one queue entry ID")
    if len(set(ids)) != len(ids):
        raise ValueError("duplicate queue entry IDs provided")
    toolkit_root = resolve_toolkit_root(toolkit)
    install_sh = toolkit_root / "scripts" / "install.sh"
    if not no_install and not install_sh.is_file():
        raise FileNotFoundError(f"install script missing at {install_sh} (use --no-install in test roots)")
    src = queue_path(qfile)

    with locked_queue(src):
        entries = load_entries(src)
        by_id = {e.get("id"): e for e in entries}
        targets: list[tuple[dict, str, Path | None]] = []
        for entry_id in ids:
            entry = by_id.get(entry_id)
            if entry is None:
                raise KeyError(f"unknown queue entry: {entry_id}")
            if entry.get("status") == "promoted":
                raise ValueError(f"entry {entry_id} is already promoted")
            rel = (into or entry.get("target") or "").strip()
            if mark_only:
                targets.append((entry, rel or "manual", None))
            else:
                if not rel:
                    raise ValueError(f"entry {entry_id} has no target; pass --into <relpath> or --mark-only")
                resolved = validate_rel_target(rel, toolkit_root)
                targets.append((entry, rel, resolved))

        backups: dict[Path, str | None] = {}
        for _, _, resolved in targets:
            if resolved is not None and resolved not in backups:
                backups[resolved] = resolved.read_text(encoding="utf-8") if resolved.exists() else None

        try:
            for entry, _, resolved in targets:
                if resolved is not None:
                    append_learned_bullet(resolved, entry)
            if not no_install:
                subprocess.run(["sh", str(install_sh)], cwd=toolkit_root, check=True)
        except Exception:
            for resolved, old_text in backups.items():
                if old_text is None:
                    resolved.unlink(missing_ok=True)
                else:
                    resolved.write_text(old_text, encoding="utf-8")
            raise

        when = utc_now_iso()
        rationale_clean = " ".join(rationale.split())
        impact_clean = " ".join(expected_impact.split())
        promoted: list[dict] = []
        for entry, rel, _ in targets:
            entry["status"] = "promoted"
            entry["promoted_at"] = when
            entry["promoted_to"] = rel
            eff_rationale = rationale_clean or str(entry.get("rationale") or "").strip()
            if eff_rationale:
                entry["promotion_rationale"] = eff_rationale
            if impact_clean:
                entry["expected_impact"] = impact_clean
            if note:
                entry["note"] = note
            promoted.append(entry)
        write_entries(src, entries)
        return promoted


def record_outcome(
    entry_id: str,
    *,
    verdict: str,
    evidence: str = "",
    note: str = "",
    qfile: Path | None = None,
) -> dict:
    """Record post-promotion `SIM` outcome metadata (`improved|neutral|regressed`) on a promoted entry."""
    if verdict not in ALLOWED_OUTCOMES:
        raise ValueError(f"--verdict must be one of {', '.join(ALLOWED_OUTCOMES)}")
    src = queue_path(qfile)
    with locked_queue(src):
        entries = load_entries(src)
        by_id = {e.get("id"): e for e in entries}
        entry = by_id.get(entry_id)
        if entry is None:
            raise KeyError(f"unknown queue entry: {entry_id}")
        if entry.get("status") != "promoted":
            raise ValueError(f"entry {entry_id} must be promoted before recording an outcome (status={entry.get('status')})")
        entry["outcome"] = {
            "verdict": verdict,
            "recorded_at": utc_now_iso(),
            "evidence": evidence.strip(),
            "note": note.strip(),
        }
        write_entries(src, entries)
        return entry


def dismiss_entries(
    ids: list[str],
    *,
    reason: str = "",
    qfile: Path | None = None,
) -> list[dict]:
    """Mark queued entries as dismissed."""
    if not ids:
        raise ValueError("provide at least one queue entry ID")
    if len(set(ids)) != len(ids):
        raise ValueError("duplicate queue entry IDs provided")
    src = queue_path(qfile)
    with locked_queue(src):
        entries = load_entries(src)
        by_id = {e.get("id"): e for e in entries}
        for entry_id in ids:
            entry = by_id.get(entry_id)
            if entry is None:
                raise KeyError(f"unknown queue entry: {entry_id}")
            if entry.get("status") == "promoted":
                raise ValueError(f"entry {entry_id} is already promoted")
        when = utc_now_iso()
        out: list[dict] = []
        for entry_id in ids:
            entry = by_id[entry_id]
            entry["status"] = "dismissed"
            entry["dismissed_at"] = when
            if reason:
                entry["note"] = reason
            out.append(entry)
        write_entries(src, entries)
        return out


def format_entries(entries: list[dict], status: str, qfile: Path) -> str:
    if not entries:
        return f"No {status} skill learnings in {qfile}."
    lines = [f"Skill learning queue ({qfile}) — {len(entries)} {status}:"]
    for e in entries:
        repo_name = Path(str(e.get("repo") or "?")).name or e.get("repo")
        day = str(e.get("created_at") or "")[:10]
        kind = str(e.get("kind") or "fact")
        tag = f"{kind}, {e.get('label')}" if kind != "fact" else str(e.get("label"))
        lines.append(
            f"- [{e.get('id')}] ({e.get('status')}) {day} {e.get('skill')} [{tag}] ({repo_name}): {e.get('fact')}"
        )
        if e.get("check"):
            lines.append(f"  check: {e['check']}")
        rat = e.get("promotion_rationale") or e.get("rationale")
        if rat:
            lines.append(f"  rationale: {rat}")
        if e.get("expected_impact"):
            lines.append(f"  expected_impact: {e['expected_impact']}")
        if e.get("source") == "trace_miner" or int(e.get("occurrences") or 1) > 1:
            sig = f", sig={e['signature']}" if e.get("signature") else ""
            lines.append(f"  source: {e.get('source', 'manual')} (occurrences={e.get('occurrences', 1)}{sig})")
        if e.get("evidence"):
            lines.append(f"  evidence: {e['evidence']}")
        if e.get("target"):
            lines.append(f"  suggested target: {e['target']}")
        if e.get("promoted_to"):
            lines.append(f"  promoted_to: {e['promoted_to']}")
        if isinstance(e.get("outcome"), dict):
            oc = e["outcome"]
            oc_line = f"  outcome: {oc.get('verdict')} ({str(oc.get('recorded_at') or '')[:10]})"
            if oc.get("evidence"):
                oc_line += f" — {oc['evidence']}"
            if oc.get("note"):
                oc_line += f" [{oc['note']}]"
            lines.append(oc_line)
        if e.get("note"):
            lines.append(f"  note: {e['note']}")
    if any(e.get("status") == "pending" for e in entries):
        lines.append(
            "Next (from codex/toolkit): skill_queue.py promote <id> --into <relpath>  # or --mark-only / dismiss <id>"
        )
    return "\n".join(lines)


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(description="Cross-repo skill-learning staging queue for codex/toolkit.")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p_app = sub.add_parser("append", help="Append a durable skill/pitfall lesson to the staging queue.")
    p_app.add_argument(
        "--skill",
        required=True,
        help="Target skill/rule name (e.g. preferences, milestone, gate, fleet).",
    )
    p_app.add_argument(
        "--kind",
        default="fact",
        choices=ALLOWED_KINDS,
        help="Entry category: fact (default), pitfall, verification, or workflow.",
    )
    p_app.add_argument("--fact", required=True, help="Concise durable lesson or fact learned during the session.")
    p_app.add_argument(
        "--check",
        default="",
        help="Concrete verifiable check, command, or assertion that catches/prevents this issue.",
    )
    p_app.add_argument("--evidence", default="", help="Command, device, ROM, or file proving the fact.")
    p_app.add_argument("--label", default="measured", choices=ALLOWED_LABELS)
    p_app.add_argument("--target", default="", help="Suggested toolkit-relative path (optional).")
    p_app.add_argument("--rationale", default="", help="SIM edit rationale: why this lesson prevents a recurring failure.")
    p_app.add_argument("--source", default="manual", choices=ALLOWED_SOURCES, help="Entry origin (manual or trace_miner).")
    p_app.add_argument("--signature", default="", help="Stable deduplication signature for offline trace mining.")
    p_app.add_argument("--occurrences", type=int, default=1, help="Observed recurrence count across trajectories.")
    p_app.add_argument("--repo", default=None, help="Source repository path (defaults to git toplevel/cwd).")
    p_app.add_argument("--queue", default=None, help="Override staging queue JSONL file.")

    for cmd_name in ("list", "review"):
        p_ls = sub.add_parser(cmd_name, help="List queued skill/pitfall learnings.")
        p_ls.add_argument("--status", default="pending", choices=("all", *ALLOWED_STATUSES))
        p_ls.add_argument("--skill", default=None, help="Filter by skill/rule name.")
        p_ls.add_argument("--kind", default=None, choices=ALLOWED_KINDS, help="Filter by entry kind.")
        p_ls.add_argument("--json", action="store_true", help="Emit JSON.")
        p_ls.add_argument("--queue", default=None, help="Override staging queue JSONL file.")

    p_pro = sub.add_parser("promote", help="Promote queued entries into codex/toolkit and run install.")
    p_pro.add_argument("ids", nargs="+", help="Queue entry IDs (e.g. q-20261209-001).")
    p_pro.add_argument("--into", default="", help="Toolkit-relative Markdown file to append to.")
    p_pro.add_argument("--mark-only", action="store_true", help="Mark promoted after manual skill edit.")
    p_pro.add_argument("--toolkit", default=None, help="Override codex/toolkit root directory.")
    p_pro.add_argument("--no-install", action="store_true", help="Skip running scripts/install.sh.")
    p_pro.add_argument("--rationale", default="", help="SIM promotion rationale recorded on promoted entries.")
    p_pro.add_argument("--expected-impact", default="", help="Expected measurable impact after promotion.")
    p_pro.add_argument("--note", default="", help="Optional promotion note.")
    p_pro.add_argument("--queue", default=None, help="Override staging queue JSONL file.")

    p_out = sub.add_parser("outcome", help="Record post-promotion SIM outcome on a promoted entry.")
    p_out.add_argument("id", help="Promoted queue entry ID.")
    p_out.add_argument("--verdict", required=True, choices=ALLOWED_OUTCOMES, help="Measured post-promotion verdict.")
    p_out.add_argument("--evidence", default="", help="Measured delta or verification result supporting the verdict.")
    p_out.add_argument("--note", default="", help="Optional outcome note.")
    p_out.add_argument("--queue", default=None, help="Override staging queue JSONL file.")

    p_dis = sub.add_parser("dismiss", help="Dismiss stale or rejected queue entries.")
    p_dis.add_argument("ids", nargs="+", help="Queue entry IDs.")
    p_dis.add_argument("--reason", default="", help="Reason for dismissing.")
    p_dis.add_argument("--queue", default=None, help="Override staging queue JSONL file.")

    return ap


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    qfile = queue_path(args.queue)
    try:
        if args.cmd == "append":
            entry, created = append_entry(
                skill=args.skill,
                fact=args.fact,
                check=args.check,
                kind=args.kind,
                evidence=args.evidence,
                label=args.label,
                target=args.target,
                rationale=args.rationale,
                source=args.source,
                signature=args.signature,
                occurrences=args.occurrences,
                repo=args.repo,
                qfile=qfile,
            )
            verb = "queued" if created else "already queued"
            print(f"{verb}: {entry['id']} ({entry['skill']}) -> {qfile}")
            return 0

        if args.cmd in ("list", "review"):
            entries = list_entries(status=args.status, skill=args.skill, kind=args.kind, qfile=qfile)
            if args.json:
                print(json.dumps(entries, indent=2, ensure_ascii=False))
            else:
                print(format_entries(entries, args.status, qfile))
            return 0

        if args.cmd == "promote":
            promoted = promote_entries(
                args.ids,
                into=args.into,
                mark_only=args.mark_only,
                toolkit=args.toolkit,
                no_install=args.no_install,
                rationale=args.rationale,
                expected_impact=args.expected_impact,
                note=args.note,
                qfile=qfile,
            )
            for e in promoted:
                print(f"promoted: {e['id']} -> {e['promoted_to']}")
            return 0

        if args.cmd == "outcome":
            updated = record_outcome(
                args.id,
                verdict=args.verdict,
                evidence=args.evidence,
                note=args.note,
                qfile=qfile,
            )
            print(f"outcome: {updated['id']} -> {updated['outcome']['verdict']}")
            return 0

        if args.cmd == "dismiss":
            dismissed = dismiss_entries(args.ids, reason=args.reason, qfile=qfile)
            for e in dismissed:
                print(f"dismissed: {e['id']}")
            return 0
    except (ValueError, KeyError, FileNotFoundError, OSError, subprocess.CalledProcessError) as err:
        print(f"skill_queue: {err}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

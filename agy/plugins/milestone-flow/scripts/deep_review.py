#!/usr/bin/env python3
"""Zero-token CLI & module loader for `deep_review_workflow.py`.

Loads `deep_review_workflow.py` as the single source of truth (stripping only its
trailing top-level `await` entrypoint for standard Python import/CLI usage, or
compiling with `ast.PyCF_ALLOW_TOP_LEVEL_AWAIT` to test/run the real workflow script).

Subcommands (strictly read-only on `--repo`, zero LLM tokens):
  prepare       Pre-render noise-filtered bounded diff chunks + manifest + `run_workflow` args.
  dedupe        Validate raw slice JSON findings, deterministically deduplicate/prioritize, render report.
  check-script  Verify `deep_review_workflow.py` compiles with top-level await and uses stdlib-only imports.
"""

from __future__ import annotations

import argparse
import ast
import asyncio
import json
from pathlib import Path
import sys
from types import ModuleType
from typing import Any

WORKFLOW_SCRIPT_PATH = Path(__file__).resolve().parent / "deep_review_workflow.py"


def load_workflow_module(script_path: Path = WORKFLOW_SCRIPT_PATH) -> ModuleType:
    """Load `deep_review_workflow.py` definitions into a Python module without running its trailing `await`."""
    source = script_path.read_text(encoding="utf-8")
    tree = ast.parse(source, filename=str(script_path))
    stripped_body = [
        node
        for node in tree.body
        if not (isinstance(node, ast.Expr) and isinstance(node.value, ast.Await))
    ]
    mod_tree = ast.Module(body=stripped_body, type_ignores=[])
    ast.fix_missing_locations(mod_tree)
    code = compile(mod_tree, str(script_path), "exec")
    mod = ModuleType("deep_review_workflow_lib")
    mod.__file__ = str(script_path)
    # Register in sys.modules before exec so `@dataclass` with `from __future__ import annotations`
    # resolves module globals cleanly in Python 3.12+.
    sys.modules[mod.__name__] = mod
    exec(code, mod.__dict__)
    return mod


async def run_workflow_script_with_stubs(
    *,
    wf_args: dict[str, Any],
    workspaces: tuple[str, ...],
    parallel_fn: Any,
    pipeline_fn: Any,
    agent_fn: Any,
    phase_fn: Any,
    log_fn: Any,
    script_path: Path = WORKFLOW_SCRIPT_PATH,
) -> dict[str, Any]:
    """Execute the real unmodified `deep_review_workflow.py` source under `PyCF_ALLOW_TOP_LEVEL_AWAIT`."""
    source = script_path.read_text(encoding="utf-8")
    code = compile(source, "<workflow>", "exec", flags=ast.PyCF_ALLOW_TOP_LEVEL_AWAIT)
    ns: dict[str, Any] = {
        "__name__": "builtins",
        "args": wf_args,
        "WORKSPACES": workspaces,
        "CONVERSATION_ID": "test-conv",
        "STEP_INDEX": 0,
        "parallel": parallel_fn,
        "pipeline": pipeline_fn,
        "agent": agent_fn,
        "phase": phase_fn,
        "log": log_fn,
    }
    coro = eval(code, ns)
    if asyncio.iscoroutine(coro):
        await coro
    return ns


def check_workflow_script(script_path: Path = WORKFLOW_SCRIPT_PATH) -> dict[str, Any]:
    """Verify top-level await compilation, stdlib-only imports, 3 lenses, and `inherit` default."""
    source = script_path.read_text(encoding="utf-8")
    tree = ast.parse(source, filename=str(script_path))
    compile(source, "<workflow>", "exec", flags=ast.PyCF_ALLOW_TOP_LEVEL_AWAIT)

    stdlib = set(sys.stdlib_module_names) | {"__future__"}
    imports: list[str] = []
    non_stdlib: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                top = alias.name.split(".", 1)[0]
                imports.append(top)
                if top not in stdlib:
                    non_stdlib.append(top)
        elif isinstance(node, ast.ImportFrom):
            top = (node.module or "").split(".", 1)[0]
            if node.level > 0 or (top and top not in stdlib):
                non_stdlib.append(f"{'.' * node.level}{top}")
            elif top:
                imports.append(top)

    has_top_level_await = any(
        isinstance(n, ast.Expr) and isinstance(n.value, ast.Await) for n in tree.body
    )
    wf = load_workflow_module(script_path)
    return {
        "ok": (not non_stdlib) and has_top_level_await and len(wf.REVIEW_SLICES) == 3 and wf.DEFAULT_MODEL == "inherit",
        "script_path": str(script_path),
        "has_top_level_await": has_top_level_await,
        "non_stdlib_imports": sorted(set(non_stdlib)),
        "slice_ids": [s["id"] for s in wf.REVIEW_SLICES],
        "default_model": wf.DEFAULT_MODEL,
        "default_caps": {
            "context_lines": wf.DEFAULT_CONTEXT_LINES,
            "max_chunk_lines": wf.DEFAULT_MAX_CHUNK_LINES,
            "max_files_per_chunk": wf.DEFAULT_MAX_FILES_PER_CHUNK,
            "max_chunks": wf.DEFAULT_MAX_CHUNKS,
            "max_total_diff_lines": wf.DEFAULT_MAX_TOTAL_DIFF_LINES,
            "max_concurrent_chunks": wf.DEFAULT_MAX_CONCURRENT_CHUNKS,
            "slice_timeout_sec": wf.DEFAULT_SLICE_TIMEOUT_SEC,
        },
    }


def _cmd_prepare(args: argparse.Namespace) -> int:
    wf = load_workflow_module()
    repo_path = Path(args.repo).resolve()
    prepared = wf.prepare_bounded_diff(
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
    if args.model not in wf.VALID_MODEL_TIERS:
        raise SystemExit(f"Invalid --model {args.model!r}; expected one of {wf.VALID_MODEL_TIERS}")

    result_lines = wf.extract_result_lines(repo_path, args.milestone_file, None)

    run_args: dict[str, Any] = {
        "repo": str(repo_path),
        "diff_range": prepared.diff_range,
        "model": args.model,
        "context_lines": prepared.context_lines,
        "max_chunk_lines": prepared.max_chunk_lines,
        "max_files_per_chunk": prepared.max_files_per_chunk,
        "max_chunks": prepared.max_chunks,
        "max_total_diff_lines": prepared.max_total_diff_lines,
    }
    if args.milestone_file:
        run_args["milestone_file"] = str(args.milestone_file)
    if args.include:
        run_args["include_paths"] = list(args.include)
    if args.exclude:
        run_args["exclude_patterns"] = list(args.exclude)

    chunk_meta = [
        {
            "chunk_id": c.chunk_id,
            "files": c.files,
            "file_count": len(c.files),
            "line_count": c.line_count,
            "diff_file": f"chunks/chunk-{c.chunk_id:02d}.diff",
        }
        for c in prepared.chunks
    ]

    manifest: dict[str, Any] = {
        "schema_version": wf.SCHEMA_VERSION,
        "dry_run": True,
        "status": "empty" if not prepared.chunks else "ready",
        "repo": prepared.repo,
        "diff_range": prepared.diff_range,
        "workflow_script": str(WORKFLOW_SCRIPT_PATH),
        "model": args.model,
        "slices": [{"id": s["id"], "title": s["title"]} for s in wf.REVIEW_SLICES],
        "caps": {
            "context_lines": prepared.context_lines,
            "max_chunk_lines": prepared.max_chunk_lines,
            "max_files_per_chunk": prepared.max_files_per_chunk,
            "max_chunks": prepared.max_chunks,
            "max_total_diff_lines": prepared.max_total_diff_lines,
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
        "run_workflow_args": run_args,
    }

    if args.out:
        out_dir = Path(args.out).resolve()
        out_dir.mkdir(parents=True, exist_ok=True)
        chunks_dir = out_dir / "chunks"
        chunks_dir.mkdir(parents=True, exist_ok=True)
        for c in prepared.chunks:
            (chunks_dir / f"chunk-{c.chunk_id:02d}.diff").write_text(c.diff_text, encoding="utf-8")
            (chunks_dir / f"chunk-{c.chunk_id:02d}.annotated.diff").write_text(
                c.annotated_diff_text, encoding="utf-8"
            )
        (out_dir / "manifest.json").write_text(
            json.dumps(manifest, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
        )
        (out_dir / "run_args.json").write_text(
            json.dumps(run_args, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
        )
        if args.emit_script:
            # Copy standalone workflow script with pre-bound default args into out_dir for ad-hoc execution.
            script_src = WORKFLOW_SCRIPT_PATH.read_text(encoding="utf-8")
            (out_dir / "deep_review_workflow.py").write_text(script_src, encoding="utf-8")

    print(json.dumps(manifest, indent=2, ensure_ascii=False))
    return 0


def _cmd_dedupe(args: argparse.Namespace) -> int:
    wf = load_workflow_module()
    if args.model not in wf.VALID_MODEL_TIERS:
        raise SystemExit(f"Invalid --model {args.model!r}; expected one of {wf.VALID_MODEL_TIERS}")
    raw_text = Path(args.input).read_text(encoding="utf-8")
    payload = json.loads(raw_text)

    raw_findings: list[dict[str, Any]] = []
    schema_errors: list[str] = []
    slice_counts: dict[str, int] = {s["id"]: 0 for s in wf.REVIEW_SLICES}
    slices_executed = 0

    def _ingest_flat(items: list[Any]) -> int:
        seen_pairs: set[tuple[str, int]] = set()
        for idx, raw_item in enumerate(items):
            if isinstance(raw_item, dict):
                sid = str(raw_item.get("slice") or raw_item.get("category") or "combined").strip() or "combined"
                raw_cid = raw_item.get("chunk_id")
                try:
                    cid = int(raw_cid) if raw_cid is not None else 1
                except (TypeError, ValueError):
                    cid = 1
            else:
                sid = "combined"
                cid = 1
            valid, errs = wf.validate_slice_result({"findings": [raw_item]}, slice_id=sid, chunk_id=cid)
            schema_errors.extend(e.replace("[0]", f"[{idx}]") for e in errs)
            for item in valid:
                slice_counts[item["slice"]] = slice_counts.get(item["slice"], 0) + 1
                seen_pairs.add((item["slice"], item["chunk_id"]))
            raw_findings.extend(valid)
        return len(seen_pairs) or 1

    if isinstance(payload, dict) and isinstance(payload.get("slices"), list):
        for idx, entry in enumerate(payload["slices"], start=1):
            slices_executed += 1
            if not isinstance(entry, dict):
                schema_errors.append(f"slices[{idx - 1}]: entry is not an object")
                continue
            sid = str(entry.get("slice") or entry.get("slice_id") or f"slice_{idx}")
            raw_cid = entry.get("chunk_id")
            try:
                cid = int(raw_cid) if raw_cid is not None else 1
            except (TypeError, ValueError):
                cid = 1
            valid, errs = wf.validate_slice_result(entry, slice_id=sid, chunk_id=cid)
            schema_errors.extend(errs)
            slice_counts[sid] = slice_counts.get(sid, 0) + len(valid)
            raw_findings.extend(valid)
    elif isinstance(payload, dict) and isinstance(payload.get("findings"), list):
        slices_executed = _ingest_flat(payload["findings"])
    elif isinstance(payload, list):
        slices_executed = _ingest_flat(payload)
    else:
        raise SystemExit("Input JSON must be an object with 'slices' or 'findings', or a list of findings")

    deduped, merged_count = wf.deduplicate_findings(raw_findings, max_findings=args.max_findings)
    report = wf.build_report_payload(
        status="ok",
        model=args.model,
        prepared=None,
        raw_findings=raw_findings,
        deduped_findings=deduped,
        merged_duplicates_count=merged_count,
        slices_executed=slices_executed,
        slice_counts=slice_counts,
        schema_errors=schema_errors,
        diff_range=args.diff_range or "",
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


def _cmd_check_script(_args: argparse.Namespace) -> int:
    res = check_workflow_script()
    print(json.dumps(res, indent=2, ensure_ascii=False))
    return 0 if res["ok"] else 1


def build_parser() -> argparse.ArgumentParser:
    wf = load_workflow_module()
    p = argparse.ArgumentParser(
        description="Zero-token CLI helper for deep_review_workflow.py (prepare bounded diffs, dedupe/render, validate)."
    )
    sub = p.add_subparsers(dest="cmd", required=True)

    prep = sub.add_parser("prepare", help="Pre-render bounded, noise-filtered diff chunks (0 LLM tokens).")
    prep.add_argument("--repo", default=".", help="Git repository root (read-only).")
    prep.add_argument("--range", default="HEAD~1..HEAD", help="Git diff range (e.g. <base>...<commit> or HEAD~1..HEAD).")
    prep.add_argument("--milestone-file", default=None, help="Optional milestone file to extract ## Result criteria.")
    prep.add_argument("--include", action="append", default=[], help="Optional path/glob to include (repeatable).")
    prep.add_argument("--exclude", action="append", default=[], help="Optional extra glob to exclude (repeatable).")
    prep.add_argument("--context-lines", type=int, default=wf.DEFAULT_CONTEXT_LINES)
    prep.add_argument("--max-chunk-lines", type=int, default=wf.DEFAULT_MAX_CHUNK_LINES)
    prep.add_argument("--max-files-per-chunk", type=int, default=wf.DEFAULT_MAX_FILES_PER_CHUNK)
    prep.add_argument("--max-chunks", type=int, default=wf.DEFAULT_MAX_CHUNKS)
    prep.add_argument("--max-total-diff-lines", type=int, default=wf.DEFAULT_MAX_TOTAL_DIFF_LINES)
    prep.add_argument("--model", default=wf.DEFAULT_MODEL)
    prep.add_argument("--out", default=None, help="Optional directory to write manifest.json, run_args.json, and chunks/.")
    prep.add_argument("--emit-script", action="store_true", help="Also copy standalone deep_review_workflow.py into --out.")
    prep.set_defaults(func=_cmd_prepare)

    ded = sub.add_parser("dedupe", help="Validate, deterministically deduplicate, and render raw slice findings JSON.")
    ded.add_argument("--input", required=True, help="Path to raw slice findings JSON file.")
    ded.add_argument("--out", default=None, help="Optional directory to write deep-review.json and deep-review.md.")
    ded.add_argument("--diff-range", default="", help="Optional diff range label for the report header.")
    ded.add_argument("--model", default=wf.DEFAULT_MODEL)
    ded.add_argument("--max-findings", type=int, default=wf.DEFAULT_MAX_FINDINGS)
    ded.add_argument("--format", choices=("json", "markdown"), default="json")
    ded.set_defaults(func=_cmd_dedupe)

    chk = sub.add_parser("check-script", help="Verify deep_review_workflow.py compiles cleanly with stdlib-only imports.")
    chk.set_defaults(func=_cmd_check_script)

    return p


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return int(args.func(args))


if __name__ == "__main__":
    raise SystemExit(main())

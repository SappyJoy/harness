import ast
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS_DIR = ROOT / "plugins" / "milestone-flow" / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import deep_review  # noqa: E402


def git(root: Path, *args: str) -> str:
    proc = subprocess.run(
        ["git", "-C", str(root), "-c", "user.name=Test", "-c", "user.email=test@example.com", *args],
        check=True,
        capture_output=True,
        text=True,
    )
    return proc.stdout.strip()


def init_repo(root: Path) -> None:
    git(root, "init", "-q", "-b", "main")
    (root / "README.md").write_text("# Test Repo\n", encoding="utf-8")
    git(root, "add", "-A")
    git(root, "commit", "-qm", "init")


class DeepReviewIntegrityTest(unittest.TestCase):
    def test_script_is_stdlib_only_with_exact_three_lenses_and_defaults(self):
        script_path = SCRIPTS_DIR / "deep_review.py"
        source = script_path.read_text(encoding="utf-8")
        tree = ast.parse(source, filename=str(script_path))
        stdlib = set(sys.stdlib_module_names) | {"__future__"}
        non_stdlib: list[str] = []
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    top = alias.name.split(".", 1)[0]
                    if top not in stdlib:
                        non_stdlib.append(top)
            elif isinstance(node, ast.ImportFrom):
                top = (node.module or "").split(".", 1)[0]
                if node.level > 0 or (top and top not in stdlib):
                    non_stdlib.append(f"{'.' * node.level}{top}")

        self.assertEqual(non_stdlib, [])
        self.assertEqual(
            [s["id"] for s in deep_review.REVIEW_SLICES],
            [
                "logic_state_edge_cases",
                "live_env_io_integration",
                "invariants_security_verification",
            ],
        )
        self.assertEqual(deep_review.DEFAULT_CONTEXT_LINES, 6)
        self.assertEqual(deep_review.DEFAULT_MAX_CHUNK_LINES, 350)
        self.assertEqual(deep_review.DEFAULT_MAX_FILES_PER_CHUNK, 4)
        self.assertEqual(deep_review.DEFAULT_MODEL, "gpt-6.2-astra")
        self.assertEqual(deep_review.DEFAULT_REASONING_EFFORT, "high")


class NoiseFilteringAndChunkingTest(unittest.TestCase):
    def test_noise_filtering_excludes_lockfiles_generated_binary_and_archive_while_keeping_code_and_skills(self):
        excluded_cases = [
            ("package-lock.json", False, "lockfile"),
            ("sub/uv.lock", False, "lockfile"),
            ("yarn.lock", False, "lockfile"),
            ("Cargo.lock", False, "lockfile"),
            ("web/app.min.js", False, "generated_or_minified"),
            ("web/app.js.map", False, "generated_or_minified"),
            ("proto/service_pb2.py", False, "generated_or_minified"),
            ("dist/bundle.js", False, "generated_or_vendored_dir"),
            ("node_modules/pkg/index.js", False, "generated_or_vendored_dir"),
            ("assets/logo.png", False, "binary_extension"),
            ("models/net.onnx", False, "binary_extension"),
            ("src/data.custom", True, "binary"),
            (".agent/archive/M1-gate.md", False, "archive_or_review_noise"),
            (".agent/review/M2/demo.cast", False, "archive_or_review_noise"),
            (".agent/think/spec.json", False, "archive_or_review_noise"),
            ("REVIEW.md", False, "archive_or_review_noise"),
        ]
        for path, is_bin, expected_reason in excluded_cases:
            excl, reason = deep_review.classify_excluded_path(path, is_binary=is_bin)
            self.assertTrue(excl, f"expected {path} excluded")
            self.assertEqual(reason, expected_reason, path)

        kept_cases = [
            "src/app.py",
            "src/build/helper.py",
            "plugins/milestone-flow/skills/milestone/SKILL.md",
            "config/agents/milestone-reviewer.toml",
            "AGENTS.md",
            "plugins/milestone-flow/hooks/hooks.json",
        ]
        for path in kept_cases:
            excl, reason = deep_review.classify_excluded_path(path, is_binary=False)
            self.assertFalse(excl, f"expected {path} kept, got excluded ({reason})")

        # Agent TOMLs get executable-doc priority (1), ahead of tests (2) and plain docs (3).
        self.assertEqual(deep_review.file_priority("config/agents/milestone-reviewer.toml"), 1)
        self.assertEqual(deep_review.file_priority("plugins/milestone-flow/skills/gate/SKILL.md"), 1)
        self.assertEqual(deep_review.file_priority("tests/test_deep_review.py"), 2)
        self.assertEqual(deep_review.file_priority("docs/port.md"), 3)

    def test_content_filter_excludes_generated_header_and_minified_js_but_keeps_long_markdown(self):
        md_fd = deep_review.FileDiff(
            path="docs/long.md",
            header_lines=["diff --git a/docs/long.md b/docs/long.md"],
            hunks=[deep_review.DiffHunk("@@ -1,1 +1,1 @@", 1, 1, 1, 1, ["+" + ("word " * 400)])],
        )
        self.assertIsNone(deep_review.classify_generated_diff_content(md_fd))

        gen_fd = deep_review.FileDiff(
            path="pkg/schema.go",
            header_lines=["diff --git a/pkg/schema.go b/pkg/schema.go"],
            hunks=[
                deep_review.DiffHunk(
                    "@@ -0,0 +1,4 @@",
                    0,
                    0,
                    1,
                    4,
                    ["+// Code generated by protoc; DO NOT EDIT.", "+package pkg"],
                )
            ],
        )
        self.assertEqual(deep_review.classify_generated_diff_content(gen_fd), "generated_header")

        min_fd = deep_review.FileDiff(
            path="web/vendor_blob.js",
            header_lines=["diff --git a/web/vendor_blob.js b/web/vendor_blob.js"],
            hunks=[deep_review.DiffHunk("@@ -0,0 +1,2 @@", 0, 0, 1, 2, ["+" + ("a=1;" * 1500)])],
        )
        self.assertEqual(deep_review.classify_generated_diff_content(min_fd), "minified_content")

    def test_prepare_bounded_diff_filters_noise_handles_empty_spaces_renames_and_huge_diffs(self):
        with tempfile.TemporaryDirectory() as td:
            repo = Path(td)
            init_repo(repo)

            empty_prep = deep_review.prepare_bounded_diff(repo, "HEAD..HEAD")
            self.assertEqual(empty_prep.chunks, [])
            self.assertEqual(empty_prep.total_rendered_lines, 0)

            with self.assertRaises(ValueError):
                deep_review.prepare_bounded_diff(repo, "--output=/tmp/pwn")
            with self.assertRaises(ValueError):
                deep_review.prepare_bounded_diff(repo, "main HEAD")

            (repo / "src").mkdir()
            (repo / "src" / "old name.py").write_text("def greet():\n    return 'hi'\n", encoding="utf-8")
            git(repo, "add", "-A")
            git(repo, "commit", "-qm", "base source")

            # Noise-only commit -> 0 chunks.
            (repo / "package-lock.json").write_text('{"lockfileVersion": 3}\n', encoding="utf-8")
            (repo / "uv.lock").write_text("version = 1\n", encoding="utf-8")
            (repo / "web").mkdir()
            (repo / "web" / "app.min.js").write_text("var x=1;\n", encoding="utf-8")
            (repo / "assets").mkdir()
            (repo / "assets" / "pic.png").write_bytes(b"\x89PNG\r\n\x1a\n\x00\x00\x00\x00")
            (repo / ".agent" / "archive").mkdir(parents=True)
            (repo / ".agent" / "archive" / "M1.md").write_text("# M1\n", encoding="utf-8")
            (repo / "REVIEW.md").write_text("# Review: M1\n", encoding="utf-8")
            git(repo, "add", "-A")
            git(repo, "commit", "-qm", "noise only")

            noise_prep = deep_review.prepare_bounded_diff(repo, "HEAD~1..HEAD")
            self.assertEqual(noise_prep.chunks, [])
            self.assertEqual(len(noise_prep.excluded_files), 6)
            self.assertEqual(noise_prep.included_files, [])

            # Huge >3,000-line multi-file diff + rename with spaces + noise file mixed in.
            git(repo, "mv", "src/old name.py", "src/new name.py")
            (repo / "src" / "new name.py").write_text("def greet(name):\n    return f'hi {name}'\n", encoding="utf-8")
            for idx in range(1, 9):
                body = "\n".join(f"def fn_{idx}_{k}(x):\n    return x + {k}" for k in range(250)) + "\n"
                (repo / "src" / f"mod_{idx:02d}.py").write_text(body, encoding="utf-8")
            (repo / "tests").mkdir()
            (repo / "tests" / "test_all.py").write_text("def test_ok():\n    assert True\n", encoding="utf-8")
            (repo / "package-lock.json").write_text('{"lockfileVersion": 3, "v": 2}\n', encoding="utf-8")
            git(repo, "add", "-A")
            git(repo, "commit", "-qm", "huge multi-file diff")

            huge = deep_review.prepare_bounded_diff(repo, "HEAD~1..HEAD")
            self.assertEqual(huge.context_lines, 6)
            self.assertEqual(huge.max_chunk_lines, 350)
            self.assertEqual(huge.max_files_per_chunk, 4)
            self.assertGreater(len(huge.chunks), 0)
            self.assertLessEqual(len(huge.chunks), 4)
            self.assertLessEqual(huge.total_rendered_lines, 1400)
            self.assertTrue(len(huge.omitted_files) > 0)
            for c in huge.chunks:
                self.assertLessEqual(c.line_count, 350)
                self.assertLessEqual(len(c.files), 4)
                self.assertNotIn("package-lock.json", c.diff_text)
                self.assertIn("@@ ", c.diff_text)
                self.assertEqual(len(c.annotated_diff_text.splitlines()), c.line_count)
            included_paths = {f["path"] for f in huge.included_files}
            self.assertIn("src/new name.py", included_paths)
            self.assertNotIn("package-lock.json", included_paths)
            self.assertEqual(git(repo, "status", "--short"), "")


class SchemaAndDeduplicationTest(unittest.TestCase):
    def test_validate_slice_result_rejects_malformed_entries_and_normalizes_valid(self):
        payload = {
            "findings": [
                {
                    "file": "./src/app.py",
                    "lines": "L10:2-L20:8",
                    "severity": "HIGH",
                    "root_cause_key": "Null Input Crash!",
                    "summary": "Crashes on None input",
                    "mechanism": "Dereferences payload.get() result directly",
                    "evidence": "payload['x']",
                },
                {"file": "src/app.py", "lines": "5", "severity": "bogus", "summary": "bad", "mechanism": "bad"},
                {"file": "", "lines": "1", "severity": "low", "summary": "missing file", "mechanism": "m"},
                "not-a-dict",
            ]
        }
        valid, errs = deep_review.validate_slice_result(payload, slice_id="logic_state_edge_cases", chunk_id=1)
        self.assertEqual(len(valid), 1)
        self.assertEqual(len(errs), 3)
        self.assertEqual(valid[0]["file"], "src/app.py")
        self.assertEqual(valid[0]["lines"], "10-20")
        self.assertEqual(valid[0]["severity"], "high")
        self.assertEqual(valid[0]["root_cause_key"], "null_input_crash")

    def test_deduplication_merges_overlapping_and_split_root_causes_without_false_merges(self):
        raw = [
            {
                "file": "src/worker.py",
                "lines": "210-235",
                "severity": "high",
                "root_cause_key": "proc_group_pipe_hang",
                "summary": "_terminate_proc_group skips os.killpg after leader exit leaving child holding inherited pipe",
                "mechanism": "Returns early when proc.poll() is not None, so grandchild keeps inherited stdout pipe open and selector hangs",
                "evidence": "_terminate_proc_group / os.killpg / proc.poll()",
                "slice": "live_env_io_integration",
                "chunk_id": 1,
            },
            {
                "file": "b/src/worker.py",
                "lines": "390-420",
                "severity": "critical",
                "root_cause_key": "selector_loop_pipe_hang",
                "summary": "Selector loop hangs on inherited stdout pipe after _terminate_proc_group leader exit",
                "mechanism": "while sel.get_map() never checks proc.poll() while grandchild from skipped os.killpg holds inherited stdout pipe",
                "evidence": "while sel.get_map(): / proc.poll()",
                "slice": "logic_state_edge_cases",
                "chunk_id": 1,
            },
            {
                "file": "./src/data.py",
                "lines": "132-167",
                "severity": "medium",
                "root_cause_key": "blocking_flock",
                "summary": "Blocking fcntl.flock(LOCK_SH) in _db_connect stalls threads",
                "mechanism": "fcntl.flock called without LOCK_NB or timeout",
                "evidence": "fcntl.flock(lock_fh.fileno(), fcntl.LOCK_SH)",
                "slice": "live_env_io_integration",
                "chunk_id": 1,
            },
            {
                "file": "src/data.py",
                "lines": "137-140",
                "severity": "high",
                "root_cause_key": "unbounded_flock_lock_sh",
                "summary": "Unbounded fcntl.flock(LOCK_SH) blocks worker threads inside _db_connect",
                "mechanism": "Missing LOCK_NB on fcntl.flock causes indefinite hang",
                "evidence": "fcntl.flock",
                "slice": "invariants_security_verification",
                "chunk_id": 1,
            },
            # Two distinct bugs in same file (must not merge).
            {
                "file": "src/data.py",
                "lines": "927-935",
                "severity": "medium",
                "root_cause_key": "unordered_sql_limit",
                "summary": "collect_items uses SELECT * LIMIT 20 without ORDER BY",
                "mechanism": "SQLite returns arbitrary row order when ORDER BY is omitted",
                "evidence": "SELECT * FROM tbl LIMIT 20",
                "slice": "logic_state_edge_cases",
                "chunk_id": 1,
            },
            {
                "file": "src/data.py",
                "lines": "955-960",
                "severity": "medium",
                "root_cause_key": "truthy_string_bool_coercion",
                "summary": "collect_items coerces active_flag with bool('false') == True",
                "mechanism": "Non-empty JSON string 'false' evaluates truthy under Python bool()",
                "evidence": "bool(v)",
                "slice": "invariants_security_verification",
                "chunk_id": 1,
            },
        ]

        deduped, merged_cnt = deep_review.deduplicate_findings(raw)
        self.assertEqual(len(deduped), 4)
        self.assertEqual(merged_cnt, 2)
        self.assertEqual(deduped[0]["file"], "src/worker.py")
        self.assertEqual(deduped[0]["severity"], "critical")
        self.assertEqual(deduped[0]["lines"], "210-235, 390-420")
        self.assertEqual(deduped[0]["corroborations"], 2)
        self.assertEqual(deduped[1]["file"], "src/data.py")
        self.assertEqual(deduped[1]["severity"], "high")
        self.assertEqual(deduped[1]["corroborations"], 2)

        # Deterministic & order-independent.
        deduped_rev, merged_rev = deep_review.deduplicate_findings(list(reversed(raw)))
        self.assertEqual(deduped_rev, deduped)
        self.assertEqual(merged_rev, merged_cnt)

    def test_deduplication_never_overmerges_distinct_nearby_or_same_slice_bugs(self):
        raw = [
            {
                "file": "calc.py",
                "lines": "3-7",
                "severity": "high",
                "root_cause_key": "empty_list_zero_division",
                "summary": "mean_rate raises ZeroDivisionError on empty values list",
                "mechanism": "Divides total by len(values) without empty guard",
                "evidence": "return total / len(values)",
                "slice": "logic_state_edge_cases",
                "chunk_id": 1,
            },
            {
                "file": "calc.py",
                "lines": "5-7",
                "severity": "high",
                "root_cause_key": "nan_inputs_not_rejected",
                "summary": "mean_rate accepts NaN/Infinity values silently via float(v)",
                "mechanism": "Missing math.isnan/math.isfinite validation lets NaN propagate",
                "evidence": "total += float(v)",
                "slice": "invariants_security_verification",
                "chunk_id": 1,
            },
            {
                "file": "src/worker.py",
                "lines": "229-260",
                "severity": "high",
                "root_cause_key": "inherited_pipe_blocks_selector",
                "summary": "Selector loop hangs waiting for EOF on inherited child pipe",
                "mechanism": "while sel.get_map() never checks proc.poll()",
                "evidence": "while sel.get_map():",
                "slice": "live_env_io_integration",
                "chunk_id": 1,
            },
            {
                "file": "src/worker.py",
                "lines": "229-260",
                "severity": "medium",
                "root_cause_key": "quadratic_full_log_reread",
                "summary": "Full log file read from byte 0 every 200ms causes O(N^2) I/O",
                "mechanism": "log_path.read_text()[-8192:] re-reads entire log on every poll tick",
                "evidence": "log_path.read_text",
                "slice": "live_env_io_integration",
                "chunk_id": 1,
            },
        ]
        deduped, merged_cnt = deep_review.deduplicate_findings(raw)
        self.assertEqual(merged_cnt, 0)
        self.assertEqual(len(deduped), 4)

    def test_edge_cases_ab_dirs_no_newline_packing_cross_file_and_error_markdown(self):
        with tempfile.TemporaryDirectory() as td:
            repo = Path(td)
            init_repo(repo)
            (repo / "a").mkdir()
            (repo / "b").mkdir()
            (repo / "a" / "service.py").write_text("def run():\n    return 1\n", encoding="utf-8")
            (repo / "b" / "worker.py").write_text("def work():\n    return 2\n", encoding="utf-8")
            git(repo, "add", "-A")
            git(repo, "commit", "-qm", "add a/ and b/ dirs")

            prep = deep_review.prepare_bounded_diff(repo, "HEAD~1..HEAD")
            self.assertEqual({f["path"] for f in prep.included_files}, {"a/service.py", "b/worker.py"})
            prep_inc = deep_review.prepare_bounded_diff(repo, "HEAD~1..HEAD", include_paths="a/", exclude_patterns="*.md")
            self.assertEqual([f["path"] for f in prep_inc.included_files], ["a/service.py"])
            self.assertEqual(deep_review.normalize_finding_path("a/service.py", {"a/service.py"}), "a/service.py")
            self.assertEqual(deep_review.normalize_finding_path("b/src/foo.py", {"src/foo.py"}), "src/foo.py")

        # `\ No newline at end of file` never produces a 0-line sub-hunk.
        h_lines = [f"+line_{i}" for i in range(50)] + ["\\ No newline at end of file"]
        h_no_nl = deep_review.DiffHunk("@@ -0,0 +1,50 @@", 0, 0, 1, 50, h_lines)
        subs = deep_review._split_oversized_hunk(h_no_nl, 50)
        self.assertEqual(len(subs), 2)
        for sh in subs:
            self.assertGreater(sh.old_count + sh.new_count, 0)
            self.assertFalse(sh.lines[0].startswith("\\"))

        # Tight chunk packing after a large file tail.
        f1 = deep_review.FileDiff(
            path="src/a_first.py",
            header_lines=["diff --git a/src/a_first.py b/src/a_first.py", "--- a/src/a_first.py", "+++ b/src/a_first.py"],
            hunks=[deep_review.DiffHunk("@@ -0,0 +1,368 @@", 0, 0, 1, 368, [f"+a_{i}" for i in range(368)])],
        )
        f2 = deep_review.FileDiff(
            path="src/b_second.py",
            header_lines=["diff --git a/src/b_second.py b/src/b_second.py", "--- a/src/b_second.py", "+++ b/src/b_second.py"],
            hunks=[deep_review.DiffHunk("@@ -0,0 +1,700 @@", 0, 0, 1, 700, [f"+b_{i}" for i in range(700)])],
        )
        chunks, _ = deep_review.build_bounded_chunks(
            [f1, f2], max_chunk_lines=350, max_files_per_chunk=4, max_chunks=4, max_total_diff_lines=1400
        )
        self.assertEqual(len(chunks), 4)
        self.assertEqual(chunks[1].line_count, 350)
        self.assertEqual(chunks[1].files, ["src/a_first.py", "src/b_second.py"])

        # Cross-file merge on matching specific root_cause_key + lexical overlap.
        cross_raw = [
            {
                "file": "src/data.py",
                "lines": "137-143",
                "severity": "high",
                "root_cause_key": "nan_json_serialization_bypass",
                "summary": "action_pretrade accepts NaN float without math.isfinite check",
                "mechanism": "Unchecked float('nan') reaches json.dumps without allow_nan=False",
                "slice": "logic_state_edge_cases",
            },
            {
                "file": "src/server.py",
                "lines": "87",
                "severity": "high",
                "root_cause_key": "nan_json_serialization_bypass",
                "summary": "_send_json emits bare NaN because json.dumps lacks allow_nan=False",
                "mechanism": "NaN float from action_pretrade breaks browser JSON.parse()",
                "slice": "live_env_io_integration",
            },
        ]
        ded, merged = deep_review.deduplicate_findings(cross_raw)
        self.assertEqual(len(ded), 1)
        self.assertEqual(merged, 1)
        self.assertEqual(ded[0]["related_locations"], ["src/server.py:87"])

        # Error and partial reports never say "No bugs found.".
        err_rep = deep_review.build_report_payload(
            status="error",
            model="gpt-6.2-astra",
            raw_findings=[],
            deduped_findings=[],
            merged_duplicates_count=0,
            slices_executed=3,
            slice_counts={},
            schema_errors=[],
            failed_slices=[{"slice": "logic_state_edge_cases", "chunk_id": 1, "error": "boom"}],
            diff_range="HEAD~1..HEAD",
        )
        self.assertNotIn("No bugs found.", err_rep["markdown"])
        self.assertIn("Review failed:", err_rep["markdown"])

        part_rep = deep_review.build_report_payload(
            status="partial",
            model="gpt-6.2-astra",
            raw_findings=[],
            deduped_findings=[],
            merged_duplicates_count=0,
            slices_executed=3,
            slice_counts={},
            schema_errors=[],
            timed_out_slices=[{"slice": "live_env_io_integration", "chunk_id": 1}],
            diff_range="HEAD~1..HEAD",
        )
        self.assertIn("incomplete coverage", part_rep["markdown"])
        self.assertNotIn("\nNo bugs found.\n", part_rep["markdown"])

    def test_review_regressions_quoted_paths_typechange_crlf_pathspecs_deleted_generated_and_backticks(self):
        # 1. C-quoted git paths, mixed quoted/unquoted headers, and unquoted paths containing ' b/' parse cleanly.
        self.assertEqual(deep_review._unquote_git_path('"b/docs/a\\tb.md"'), "b/docs/a\tb.md")
        self.assertEqual(
            deep_review._parse_diff_git_header_dst("diff --git a/docs/foo b/bar.py b/docs/foo b/bar.py"),
            "docs/foo b/bar.py",
        )
        self.assertEqual(
            deep_review._parse_diff_git_header_dst('diff --git a/old.py "b/new\\tfile.py"'),
            "new\tfile.py",
        )
        self.assertEqual(
            deep_review._parse_diff_git_header_dst('diff --git "a/old\\tfile.py" b/my dir/new.py'),
            "my dir/new.py",
        )
        quoted_diff = (
            'diff --git "a/docs/na\\303\\257ve.md" "b/docs/na\\303\\257ve.md"\n'
            '--- "a/docs/na\\303\\257ve.md"\n'
            '+++ "b/docs/na\\303\\257ve.md"\n'
            "@@ -1,1 +1,1 @@\n"
            "-old\n"
            "+new\n"
        )
        parsed_q = deep_review.parse_unified_diff(quoted_diff)
        self.assertEqual(len(parsed_q), 1)
        self.assertEqual(parsed_q[0].path, "docs/naïve.md")
        self.assertIsNone(deep_review.classify_generated_diff_content(parsed_q[0]))

        # 2. Bare CR / form feed / Unicode line separator inside diff lines does not fabricate bogus headers.
        tricky_diff = (
            "diff --git a/src/sep.py b/src/sep.py\n"
            "--- a/src/sep.py\n"
            "+++ b/src/sep.py\n"
            "@@ -1,1 +1,2 @@\n"
            "+x = 'a\rdiff --git a/bogus b/bogus'\n"
            "+y = 'b\x0cc'\n"
        )
        parsed_sep = deep_review.parse_unified_diff(tricky_diff)
        self.assertEqual(len(parsed_sep), 1)
        self.assertEqual(parsed_sep[0].path, "src/sep.py")
        self.assertEqual(len(parsed_sep[0].hunks[0].lines), 2)

        # 3. Deleted generated/minified file is filtered out by classify_generated_diff_content.
        del_gen = deep_review.FileDiff(
            path="pkg/old_gen.go",
            header_lines=["diff --git a/pkg/old_gen.go b/pkg/old_gen.go", "--- a/pkg/old_gen.go", "+++ /dev/null"],
            hunks=[deep_review.DiffHunk("@@ -1,2 +0,0 @@", 1, 2, 0, 0, ["-// Code generated by protoc; DO NOT EDIT.", "-package pkg"])],
        )
        self.assertEqual(deep_review.classify_generated_diff_content(del_gen), "generated_header")

        # 4. Short backticked spans (`0`, `fd`) never invert backtick parity in _tokenize_finding.
        _, idents = deep_review._tokenize_finding(
            {"summary": "When `0` passed to `safe_divide` and `fd` is closed", "mechanism": "", "evidence": ""}
        )
        self.assertIn("safe_divide", idents)
        self.assertNotIn("passed", idents)

        # 5. _normalize_str_list ignores None elements and sorts sets deterministically.
        self.assertEqual(deep_review._normalize_str_list(["a", None, " ", "b"]), ["a", "b"])
        self.assertEqual(deep_review._normalize_str_list({"z", "a", None}), ["a", "z"])

        # 6. FINDING_SCHEMA declares optional slice & chunk_id properties matching milestone-reviewer.toml.
        self.assertIn("slice", deep_review.FINDING_SCHEMA["properties"])
        self.assertIn("chunk_id", deep_review.FINDING_SCHEMA["properties"])

        # 7. Glob-metacharacter paths (`app/[id]/page.py`), subdir runs, and symlink typechanges work cleanly.
        with tempfile.TemporaryDirectory() as td:
            repo = Path(td)
            init_repo(repo)
            (repo / "app" / "[id]").mkdir(parents=True)
            (repo / "app" / "[id]" / "page.py").write_text("x = 1\n", encoding="utf-8")
            (repo / "link.py").write_text("old = 1\n", encoding="utf-8")
            git(repo, "add", "-A")
            git(repo, "commit", "-qm", "base")

            (repo / "app" / "[id]" / "page.py").write_text("x = 2\n", encoding="utf-8")
            (repo / "link.py").unlink()
            (repo / "link.py").symlink_to("app/[id]/page.py")
            git(repo, "add", "-A")
            git(repo, "commit", "-qm", "glob path + typechange")

            # Invoke from subdirectory to verify `--show-toplevel` resolution (including CLI --milestone-file).
            (repo / ".agent" / "milestones").mkdir(parents=True)
            (repo / ".agent" / "milestones" / "M1.md").write_text(
                "# M1\n\n## Result\n\n- Subdir milestone resolved.\n", encoding="utf-8"
            )
            prep = deep_review.prepare_bounded_diff(repo / "app", "HEAD~1..HEAD")
            included = {f["path"] for f in prep.included_files}
            self.assertIn("app/[id]/page.py", included)
            self.assertIn("link.py", included)
            combined_diff = "\n".join(c.diff_text for c in prep.chunks)
            # Both old file deletion and new symlink target appear in diff.
            self.assertIn("app/[id]/page.py", combined_diff)
            self.assertIn("new file mode 120000", combined_diff)
            sub_proc = subprocess.run(
                [
                    sys.executable,
                    str(SCRIPTS_DIR / "deep_review.py"),
                    "prepare",
                    "--repo",
                    str(repo / "app"),
                    "--range",
                    "HEAD~1..HEAD",
                    "--milestone-file",
                    ".agent/milestones/M1.md",
                ],
                capture_output=True,
                text=True,
                check=True,
            )
            self.assertEqual(json.loads(sub_proc.stdout)["result_lines_count"], 1)

        # 8. First oversized file MUST respect max_chunk_lines (never emit a 1400L single chunk!),
        #    and an open last chunk is NOT prematurely sealed when an oversized file exceeds total budget.
        giant_first = deep_review.FileDiff(
            path="src/giant.py",
            header_lines=["diff --git a/src/giant.py b/src/giant.py", "--- a/src/giant.py", "+++ b/src/giant.py"],
            hunks=[deep_review.DiffHunk("@@ -0,0 +1,1500 @@", 0, 0, 1, 1500, [f"+g_{i}" for i in range(1500)])],
        )
        g_chunks, g_omitted = deep_review.build_bounded_chunks(
            [giant_first], max_chunk_lines=350, max_files_per_chunk=4, max_chunks=4, max_total_diff_lines=1400
        )
        self.assertEqual(len(g_chunks), 4)
        for gc in g_chunks:
            self.assertLessEqual(gc.line_count, 350)
        self.assertTrue(g_omitted)

        small_a = deep_review.FileDiff(
            path="src/a.py",
            header_lines=["diff --git a/src/a.py b/src/a.py", "--- a/src/a.py", "+++ b/src/a.py"],
            hunks=[deep_review.DiffHunk("@@ -0,0 +1,70 @@", 0, 0, 1, 70, [f"+a_{i}" for i in range(70)])],
        )
        big_b = deep_review.FileDiff(
            path="src/b.py",
            header_lines=["diff --git a/src/b.py b/src/b.py", "--- a/src/b.py", "+++ b/src/b.py"],
            hunks=[deep_review.DiffHunk("@@ -0,0 +1,60 @@", 0, 0, 1, 60, [f"+b_{i}" for i in range(60)])],
        )
        small_c = deep_review.FileDiff(
            path="src/c.py",
            header_lines=["diff --git a/src/c.py b/src/c.py", "--- a/src/c.py", "+++ b/src/c.py"],
            hunks=[deep_review.DiffHunk("@@ -0,0 +1,15 @@", 0, 0, 1, 15, [f"+c_{i}" for i in range(15)])],
        )
        chks, omitted = deep_review.build_bounded_chunks(
            [small_a, big_b, small_c],
            max_chunk_lines=100,
            max_files_per_chunk=4,
            max_chunks=1,
            max_total_diff_lines=100,
        )
        self.assertEqual(len(chks), 1)
        self.assertLessEqual(chks[0].line_count, 100)
        self.assertEqual(chks[0].files, ["src/a.py", "src/c.py"])
        self.assertEqual([o["path"] for o in omitted], ["src/b.py"])


class DeepReviewCLITest(unittest.TestCase):
    def test_cli_prepare_and_deterministic_dedupe_end_to_end(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            repo = root / "repo"
            out_prep = root / "prep_out"
            out_d1 = root / "d1"
            out_d2 = root / "d2"
            repo.mkdir()
            init_repo(repo)
            (repo / ".agent" / "milestones").mkdir(parents=True)
            (repo / ".agent" / "milestones" / "M1-demo.md").write_text(
                "# M1 🚦 Demo\n\n## Result\n\n- Reject division by zero cleanly.\n",
                encoding="utf-8",
            )
            (repo / "service.py").write_text("def run(v):\n    return 100 / v\n", encoding="utf-8")
            (repo / "uv.lock").write_text("version = 1\n", encoding="utf-8")
            git(repo, "add", "-A")
            git(repo, "commit", "-qm", "feat: add service")

            prep_proc = subprocess.run(
                [
                    sys.executable,
                    str(SCRIPTS_DIR / "deep_review.py"),
                    "prepare",
                    "--repo",
                    str(repo),
                    "--range",
                    "HEAD~1..HEAD",
                    "--milestone-file",
                    ".agent/milestones/M1-demo.md",
                    "--out",
                    str(out_prep),
                ],
                capture_output=True,
                text=True,
                check=True,
            )
            manifest = json.loads(prep_proc.stdout)
            self.assertEqual(manifest["status"], "ready")
            self.assertEqual(manifest["model"], "gpt-6.2-astra")
            self.assertEqual(manifest["reasoning_effort"], "high")
            self.assertEqual(manifest["caps"]["context_lines"], 6)
            self.assertEqual(manifest["caps"]["max_chunk_lines"], 350)
            self.assertEqual(manifest["caps"]["max_files_per_chunk"], 4)
            self.assertEqual(manifest["excluded_file_count"], 1)
            self.assertEqual(manifest["chunk_count"], 1)
            self.assertEqual(len(manifest["dispatches"]), 3)
            self.assertEqual(
                [s["id"] for s in manifest["slices"]],
                [
                    "logic_state_edge_cases",
                    "live_env_io_integration",
                    "invariants_security_verification",
                ],
            )
            self.assertTrue((out_prep / "manifest.json").is_file())
            self.assertTrue((out_prep / "chunks" / "chunk-01.diff").is_file())
            self.assertTrue((out_prep / "chunks" / "chunk-01.annotated.diff").is_file())
            for dispatch in manifest["dispatches"]:
                self.assertEqual(dispatch["agent"], "milestone-reviewer")
                pfile = out_prep / dispatch["prompt_file"]
                self.assertTrue(pfile.is_file())
                body = pfile.read_text(encoding="utf-8")
                self.assertIn("READ-ONLY", body)
                self.assertIn("Reject division by zero cleanly.", body)
                self.assertIn(dispatch["slice_id"], body)
            self.assertEqual(git(repo, "status", "--short"), "")

            raw_in = root / "raw_slices.json"
            raw_in.write_text(
                json.dumps(
                    {
                        "slices": [
                            {
                                "slice": "logic_state_edge_cases",
                                "chunk_id": 1,
                                "findings": [
                                    {
                                        "file": "service.py",
                                        "lines": "2",
                                        "severity": "high",
                                        "root_cause_key": "zero_division",
                                        "summary": "Division by zero when v == 0",
                                        "mechanism": "100 / v raises ZeroDivisionError",
                                        "evidence": "100 / v",
                                    }
                                ],
                            },
                            {
                                "slice": "live_env_io_integration",
                                "chunk_id": 1,
                                "findings": [],
                            },
                            {
                                "slice": "invariants_security_verification",
                                "chunk_id": 1,
                                "findings": [
                                    {
                                        "file": "service.py",
                                        "lines": "1-2",
                                        "severity": "critical",
                                        "root_cause_key": "zero_division",
                                        "summary": "Unguarded division by zero in run()",
                                        "mechanism": "Caller passing 0 crashes worker with ZeroDivisionError",
                                        "evidence": "return 100 / v",
                                    }
                                ],
                            },
                        ]
                    }
                ),
                encoding="utf-8",
            )
            for out_dir in (out_d1, out_d2):
                subprocess.run(
                    [
                        sys.executable,
                        str(SCRIPTS_DIR / "deep_review.py"),
                        "dedupe",
                        "--input",
                        str(raw_in),
                        "--manifest",
                        str(out_prep / "manifest.json"),
                        "--out",
                        str(out_dir),
                    ],
                    capture_output=True,
                    text=True,
                    check=True,
                )
            j1 = (out_d1 / "deep-review.json").read_text(encoding="utf-8")
            j2 = (out_d2 / "deep-review.json").read_text(encoding="utf-8")
            m1 = (out_d1 / "deep-review.md").read_text(encoding="utf-8")
            m2 = (out_d2 / "deep-review.md").read_text(encoding="utf-8")
            self.assertEqual(j1, j2)
            self.assertEqual(m1, m2)

            ded_report = json.loads(j1)
            self.assertEqual(ded_report["status"], "ok")
            self.assertEqual(ded_report["diff_range"], "HEAD~1..HEAD")
            self.assertEqual(ded_report["diff_stats"]["chunk_count"], 1)
            self.assertEqual(ded_report["slices_executed"], 3)
            self.assertEqual(ded_report["raw_finding_count"], 2)
            self.assertEqual(ded_report["deduplicated_finding_count"], 1)
            self.assertEqual(ded_report["merged_duplicates_count"], 1)
            self.assertEqual(ded_report["findings"][0]["severity"], "critical")
            self.assertEqual(ded_report["findings"][0]["corroborations"], 2)
            self.assertIn("division by zero", m1.lower())

    def test_cli_dedupe_supports_repeatable_inputs_fenced_json_partial_and_rejects_bad_model(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            s1 = root / "s1.json"
            s2 = root / "s2.json"
            s1.write_text(
                "```json\n"
                + json.dumps(
                    {
                        "slice": "logic_state_edge_cases",
                        "chunk_id": 1,
                        "findings": [
                            {
                                "file": "app.py",
                                "lines": "10",
                                "severity": "high",
                                "root_cause_key": "bug_a",
                                "summary": "Bug A",
                                "mechanism": "m1",
                            }
                        ],
                    }
                )
                + "\n```\n",
                encoding="utf-8",
            )
            s2.write_text(
                json.dumps({"slice": "live_env_io_integration", "chunk_id": 1, "timed_out": True}),
                encoding="utf-8",
            )
            proc = subprocess.run(
                [
                    sys.executable,
                    str(SCRIPTS_DIR / "deep_review.py"),
                    "dedupe",
                    "--input",
                    str(s1),
                    "--input",
                    str(s2),
                    "--format",
                    "json",
                ],
                capture_output=True,
                text=True,
                check=True,
            )
            rep = json.loads(proc.stdout)
            self.assertEqual(rep["status"], "partial")
            self.assertEqual(rep["slices_executed"], 2)
            self.assertEqual(len(rep["timed_out_slices"]), 1)
            self.assertEqual(rep["deduplicated_finding_count"], 1)

            bad = subprocess.run(
                [
                    sys.executable,
                    str(SCRIPTS_DIR / "deep_review.py"),
                    "dedupe",
                    "--input",
                    str(s1),
                    "--model",
                    "bad model with spaces",
                ],
                capture_output=True,
                text=True,
            )
            self.assertNotEqual(bad.returncode, 0)


if __name__ == "__main__":
    unittest.main()

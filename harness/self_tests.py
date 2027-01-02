"""Fault-injection self-tests for the Odin test harness itself.

Proves every gate genuinely catches regressions instead of silently passing.
Run with: `python3 harness/verify.py --self-test`
"""
from __future__ import annotations

import pathlib
import tempfile

from harness.bugs import render_bugs_markdown
from harness.png_diff import ImageRGBA, decode_png, diff_images, encode_png_rgba, write_diff_artifacts
from harness.ratchet import (
    compare_lint_findings,
    compare_metric,
    compare_passlist,
    promote_lint_baseline,
    promote_metric_baseline,
    promote_passlist,
)
from harness.registry import BugRecord, compute_memory_high, discover_suites
from harness.suites.s01_lint import evaluate_lint_payload
from harness.suites.s02_blood_unit import plan_workspace_chunks
from harness.suites.s03_kept_guard import check_persistence_tree
from harness.suites.s05_microbench import evaluate_microbench_entries
from harness.suites.s06_perf_memory import check_crawl_parity
from harness.suites.s07_agent_mcp import count_tokens_v1, evaluate_agent_metrics, word_recall_pct
from harness.suites.s08_conformance import evaluate_conformance, parse_html5lib_dat
from harness.suites.s11_sanitizers_fuzz import parse_sanitizer_bugs
from harness.suites.s14_devtools import evaluate_devtools_static


def _assert(cond: bool, msg: str) -> None:
    if not cond:
        raise AssertionError(msg)


def test_metric_ratchet() -> None:
    # lower_is_better
    _assert(compare_metric("rss", 110, 100, direction="lower_is_better", tol_pct=5).status == "FAIL", "rss +10% must FAIL")
    _assert(compare_metric("rss", 104, 100, direction="lower_is_better", tol_pct=5).status == "PASS", "rss +4% must PASS")
    _assert(compare_metric("rss", 90, 100, direction="lower_is_better", tol_pct=5, promote_margin_pct=2).status == "IMPROVED", "rss -10% must IMPROVE")

    # higher_is_better
    _assert(compare_metric("score", 90, 100, direction="higher_is_better", tol_pct=3).status == "FAIL", "score -10% must FAIL")
    _assert(compare_metric("score", 98, 100, direction="higher_is_better", tol_pct=3).status == "PASS", "score -2% must PASS")
    _assert(compare_metric("score", 105, 100, direction="higher_is_better", tol_pct=3, promote_margin_pct=2).status == "IMPROVED", "score +5% must IMPROVE")

    # zero baseline edge case
    _assert(compare_metric("errors", 1, 0, direction="lower_is_better", tol_pct=5).status == "FAIL", "0->1 error must FAIL")
    _assert(compare_metric("errors", 0, 0, direction="lower_is_better", tol_pct=5).status == "PASS", "0->0 error must PASS")

    # promote refuses regression
    bad = [compare_metric("rss", 150, 100, direction="lower_is_better", tol_pct=5)]
    refused = False
    try:
        promote_metric_baseline("__selftest_never_written__", bad)
    except RuntimeError:
        refused = True
    _assert(refused, "promote_metric_baseline must refuse regressed metrics")


def test_passlist_ratchet() -> None:
    base = {"a": "PASS", "b": "FAIL", "c": "CRASH", "d": "PASS"}
    # PASS -> FAIL, PASS -> CRASH, FAIL -> CRASH must all fail
    cmp1 = compare_passlist({"a": "FAIL", "b": "CRASH", "c": "FAIL", "d": "PASS"}, base)
    _assert(not cmp1.ok, "PASS->FAIL and FAIL->CRASH must fail")
    _assert(len(cmp1.regressions) == 2, f"expected 2 regressions, got {cmp1.regressions}")
    _assert(len(cmp1.improvements) == 1, f"expected 1 improvement (CRASH->FAIL), got {cmp1.improvements}")

    # FAIL -> PASS must be ok and improved
    cmp2 = compare_passlist({"a": "PASS", "b": "PASS", "c": "PASS", "d": "PASS"}, base)
    _assert(cmp2.ok and cmp2.improved, "all PASS must be ok and improved")
    _assert(len(cmp2.improvements) == 2, "expected 2 improvements")

    # New failing test must fail
    cmp3 = compare_passlist({**base, "e": "FAIL"}, base)
    _assert(not cmp3.ok and cmp3.new_failures == [("e", "FAIL")], "new FAIL must not silently pass")


def test_lint_ratchet() -> None:
    f1 = {"severity": "warning", "rule": "silent_catch", "def_name": "foo.bar", "span": {"file": "a.blood", "line": 10}, "message": "m"}
    f1_moved = {"severity": "warning", "rule": "silent_catch", "def_name": "foo.bar", "span": {"file": "a.blood", "line": 42}, "message": "m"}
    f2 = {"severity": "warning", "rule": "unsafe_text_push_byte", "def_name": "foo.baz", "span": {"file": "a.blood", "line": 15}, "message": "m"}
    f_err = {"severity": "error", "rule": "bad", "def_name": "foo.err", "span": {"file": "a.blood", "line": 1}, "message": "e"}

    base = {"counts": {"warning|silent_catch|a.blood|foo.bar": 1}}

    # Line number shift must PASS
    st, _, _, _, _, _ = evaluate_lint_payload({"errors": 0, "warnings": 1, "advice": 0, "findings": [f1_moved]}, baseline_override=base, use_disk_baseline=False)
    _assert(st == "PASS", f"line-shifted identical lint finding must PASS, got {st}")

    # One extra warning must FAIL
    st, _, _, _, bugs, _ = evaluate_lint_payload({"errors": 0, "warnings": 2, "advice": 0, "findings": [f1, f2]}, baseline_override=base, use_disk_baseline=False)
    _assert(st == "FAIL", "new warning must FAIL lint ratchet")
    _assert(any("UNSAFE_TEXT_PUSH_BYTE" in b.id for b in bugs), "high-risk warning must produce BugRecord")

    # Any error must FAIL even if finding count matches
    st, _, _, _, _, _ = evaluate_lint_payload({"errors": 1, "warnings": 0, "advice": 0, "findings": [f_err]}, baseline_override={"counts": {}}, use_disk_baseline=False)
    _assert(st == "FAIL", "lint error must FAIL")

    # Fewer warnings must PASS and report improvement
    st, _, _, imps, _, _ = evaluate_lint_payload({"errors": 0, "warnings": 0, "advice": 0, "findings": []}, baseline_override=base, use_disk_baseline=False)
    _assert(st == "PASS" and len(imps) >= 1, "removing warning must PASS with improvement")

    # Check-stage error payload without `findings` must FAIL loudly (never fake 904 -> 0 improvement).
    st_chk, _, _, _, _, _ = evaluate_lint_payload({"route": "query-v2", "stage": "check", "ok": False, "diagnostics": ["bad"]}, baseline_override=base, use_disk_baseline=False)
    _assert(st_chk == "FAIL", "check-failure JSON payload must FAIL s01_lint")


def test_kept_guard_catches_missing_type() -> None:
    with tempfile.TemporaryDirectory() as td:
        root = pathlib.Path(td)
        (root / "profile").mkdir()
        (root / "browser").mkdir()
        (root / "profile/kept_tests.blood").write_text(
            'assert is_read<Vec<(net.Cookie, i64)>>("00")\n'
            'assert is_read<Vec<(net.Cookie, i64, str)>>("00")\n'
            'assert (CACHE_FORMAT, DB_FORMAT, FILE_FORMAT, SERVICE_FORMAT) == (1, 1, 1, 3)\n',
            encoding="utf-8",
        )
        (root / "profile/profile.blood").write_text(
            "fn load() { let _ = unpack<BrandNewStruct>([]) }\n",
            encoding="utf-8",
        )
        (root / "profile/databases.blood").write_text("priv const DB_FORMAT: u32 = 1\n", encoding="utf-8")
        (root / "profile/caches.blood").write_text("priv const CACHE_FORMAT: u32 = 1\n", encoding="utf-8")
        (root / "profile/files.blood").write_text("priv const FILE_FORMAT: u32 = 1\n", encoding="utf-8")
        (root / "browser/service.blood").write_text("priv const SERVICE_FORMAT: u32 = 3\n", encoding="utf-8")
        ok, details, bugs, _ = check_persistence_tree(root)
        _assert(not ok, "s03_kept_guard must FAIL when BrandNewStruct is missing from kept_tests.blood")
        _assert(any("BrandNewStruct" in d for d in details), f"expected BrandNewStruct in details: {details}")
        _assert(any("BrandNewStruct" in b.title for b in bugs), "missing persisted type must emit BugRecord")


def test_bugs_markdown_dedup() -> None:
    b1 = BugRecord("B-1", "First", "Low", "sub", "a.blood:1", "cmd", "obs", "exp")
    b2 = BugRecord("B-1", "First updated", "Critical", "sub", "a.blood:1", "cmd", "obs", "exp")
    b3 = BugRecord("B-2", "Second", "High", "sub", "b.blood:2", "cmd", "obs", "exp")
    md = render_bugs_markdown([b1, b2, b3], sha="deadbeef", date_str="2026-12-28")
    _assert("First updated" in md and "**Total** | **2**" in md, "Bugs.md must deduplicate by id and keep latest")
    _assert(md.index("## Critical") < md.index("## High"), "Bugs.md must sort Critical before High")


def test_suite_discovery() -> None:
    suites = discover_suites()
    ids = {s.id for s in suites}
    for req in ("s01_lint", "s02_blood_unit", "s03_kept_guard", "s04_linux_e2e", "s05_microbench", "s06_perf_memory", "s07_agent_mcp", "s08_conformance", "s09_driver_compat", "s10_visual_reftest", "s11_sanitizers_fuzz", "s12_replay_corpus", "s14_devtools"):
        _assert(req in ids, f"missing expected suite {req} (found {ids})")


def test_microbench_evaluator() -> None:
    base = {
        "metrics": {
            "htm.bench_html_parse_doc.min_ns": {"value": 1000.0},
            "htm.bench_html_parse_doc.allocs": {"value": 10.0},
            "htm.bench_html_parse_doc.heap_bytes": {"value": 1000.0},
            "htm.bench_html_parse_doc.copies": {"value": 0.0},
        }
    }
    ok_entry = [{"name": "htm.bench_html_parse_doc", "stats": {"min_ns_per_iter": 1050.0, "allocs_per_iter": 10.0, "heap_bytes_per_iter": 1000.0, "buffer_copies_per_iter": 0.0}}]
    st, _, _, _, _, _ = evaluate_microbench_entries(ok_entry, base)
    _assert(st == "PASS", "small variance must PASS microbench")
    bad_ns = [{"name": "htm.bench_html_parse_doc", "stats": {"min_ns_per_iter": 1300.0, "allocs_per_iter": 10.0, "heap_bytes_per_iter": 1000.0, "buffer_copies_per_iter": 0.0}}]
    st2, _, _, _, bugs, _ = evaluate_microbench_entries(bad_ns, base)
    _assert(st2 == "FAIL" and bugs, "+30% ns regression must FAIL microbench")
    bad_heap = [{"name": "htm.bench_html_parse_doc", "stats": {"min_ns_per_iter": 1000.0, "allocs_per_iter": 10.0, "heap_bytes_per_iter": 1200.0, "buffer_copies_per_iter": 0.0}}]
    st_h, _, _, _, _, _ = evaluate_microbench_entries(bad_heap, base)
    _assert(st_h == "FAIL", "+20% heap_bytes regression must FAIL microbench")
    bad_copy = [{"name": "htm.bench_html_parse_doc", "stats": {"min_ns_per_iter": 1000.0, "allocs_per_iter": 10.0, "heap_bytes_per_iter": 1000.0, "buffer_copies_per_iter": 1.0}}]
    st3, _, _, _, _, _ = evaluate_microbench_entries(bad_copy, base)
    _assert(st3 == "FAIL", "0->1 buffer copy regression must FAIL microbench")
    # Hard SLA gates fail even when baseline is absent.
    sla_xp = [{"name": "page.bench_devtools_xpath_50k", "stats": {"min_ns_per_iter": 30_000_000.0, "allocs_per_iter": 1.0, "heap_bytes_per_iter": 16.0, "buffer_copies_per_iter": 0.0}}]
    st_sla1, _, _, _, bugs_sla1, _ = evaluate_microbench_entries(sla_xp, None)
    _assert(st_sla1 == "FAIL" and any("BENCH-SLA-" in b.id for b in bugs_sla1), "xpath 50k > 25ms must FAIL hard SLA")
    sla_ov = [{"name": "page.bench_devtools_overlay_paint", "stats": {"min_ns_per_iter": 600_000.0, "allocs_per_iter": 1.0, "heap_bytes_per_iter": 16.0, "buffer_copies_per_iter": 0.0}}]
    st_sla2, _, _, _, bugs_sla2, _ = evaluate_microbench_entries(sla_ov, None)
    _assert(st_sla2 == "FAIL" and any("BENCH-SLA-" in b.id for b in bugs_sla2), "overlay paint > 0.5ms must FAIL hard SLA")
    sla_st = [{"name": "page.bench_devtools_styles_500_rules", "stats": {"min_ns_per_iter": 4_500_000.0, "allocs_per_iter": 1.0, "heap_bytes_per_iter": 16.0, "buffer_copies_per_iter": 0.0}}]
    st_sla3, _, _, _, bugs_sla3, _ = evaluate_microbench_entries(sla_st, None)
    _assert(st_sla3 == "FAIL" and any("BENCH-SLA-" in b.id for b in bugs_sla3), "styles 500 rules > 4ms must FAIL hard SLA")
    sla_ly = [{"name": "page.bench_devtools_layout_overlay_paint", "stats": {"min_ns_per_iter": 700_000.0, "allocs_per_iter": 1.0, "heap_bytes_per_iter": 16.0, "buffer_copies_per_iter": 0.0}}]
    st_sla4, _, _, _, bugs_sla4, _ = evaluate_microbench_entries(sla_ly, None)
    _assert(st_sla4 == "FAIL" and any("BENCH-SLA-" in b.id for b in bugs_sla4), "layout overlay paint > 0.5ms must FAIL hard SLA")
    sla_ee = [{"name": "page.bench_devtools_eager_eval", "stats": {"min_ns_per_iter": 6_000_000.0, "allocs_per_iter": 1.0, "heap_bytes_per_iter": 16.0, "buffer_copies_per_iter": 0.0}}]
    st_sla5, _, _, _, bugs_sla5, _ = evaluate_microbench_entries(sla_ee, None)
    _assert(st_sla5 == "FAIL" and any(b.id == "BENCH-SLA-BENCH_DEVTOOLS_EAGER_EVAL" for b in bugs_sla5), "eager eval > 5ms must FAIL hard SLA")


def test_crawl_parity_and_agent_gates() -> None:
    mm = check_crawl_parity(
        {"a.html": ("Wrong", 3, 20)},
        {"a.html": ("Right", 3, 20)},
    )
    _assert(len(mm) == 1 and "a.html" in mm[0], f"crawl parity must catch title mismatch: {mm}")
    _assert(check_crawl_parity({"a.html": ("Right", 3, 25)}, {"a.html": ("Right", 3, 20)}) == [], "matching parity must pass")

    _assert(count_tokens_v1("hello, world! 123") >= 4, "tokenizer must split punctuation")
    _assert(word_recall_pct("Alpha Beta Gamma", "alpha gamma") == 66.67, "word recall calculation mismatch")

    base = {
        "metrics": {
            "mcp_tool_schema_tokens": {"value": 100},
            "mcp_tool_schema_bytes": {"value": 400},
            "look_20_pages_tokens": {"value": 1000},
            "look_20_pages_bytes": {"value": 4000},
            "look_uncapped_tokens": {"value": 800},
            "click_10_diff_tokens": {"value": 200},
            "click_10_diff_bytes": {"value": 800},
            "word_recall_pct": {"value": 95.0},
            "replay_total_tokens": {"value": 300},
            "replay_total_bytes": {"value": 1200},
            "replay_recall_pct": {"value": 100.0},
        }
    }
    good = {k: v["value"] for k, v in base["metrics"].items()}
    st_ok, _, _, _, _ = evaluate_agent_metrics(good, base)
    _assert(st_ok == "PASS", "identical agent metrics must PASS")
    bloated = {**good, "look_20_pages_tokens": 1300}
    st_bad, _, _, _, bugs = evaluate_agent_metrics(bloated, base)
    _assert(st_bad == "FAIL" and bugs, "token bloat must FAIL s07")
    low_rec = {**good, "word_recall_pct": 80.0}
    st_rec, _, _, _, _ = evaluate_agent_metrics(low_rec, base)
    _assert(st_rec == "FAIL", "word recall drop must FAIL s07")
    missed_q = {**good, "replay_recall_pct": 83.3}
    st_q, _, _, _, _ = evaluate_agent_metrics(missed_q, base)
    _assert(st_q == "FAIL", "missed replay quote must FAIL s07")


def test_conformance_and_html5lib_parser() -> None:
    sample = "#data\n<p>hi</p>\n#errors\n#document\n| <html>\n|   <body>\n|     <p>\n|       \"hi\"\n\n#data\n<b>x</b>\n#errors\n#document\n| <html>\n"
    cases = parse_html5lib_dat(sample)
    _assert(len(cases) == 2 and cases[0].data == "<p>hi</p>" and "<p>" in cases[0].expected_tree, f"bad dat parse: {cases}")
    base = {"results": {"ecmascript/a": "PASS", "wasm/b": "FAIL"}}
    st, _, _, _, _, _ = evaluate_conformance({"ecmascript/a": "FAIL", "wasm/b": "FAIL"}, {}, base)
    _assert(st == "FAIL", "PASS->FAIL must fail conformance")
    st2, _, _, _, _, _ = evaluate_conformance({"ecmascript/a": "PASS", "wasm/b": "CRASH"}, {}, base)
    _assert(st2 == "FAIL", "FAIL->CRASH must fail conformance")
    st3, _, _, imps, _, _ = evaluate_conformance({"ecmascript/a": "PASS", "wasm/b": "PASS"}, {}, base)
    _assert(st3 == "PASS" and imps, "FAIL->PASS must pass and report improvement")


def test_png_diff_and_sanitizer_parser() -> None:
    a = ImageRGBA(4, 4, bytes([10, 20, 30, 255]) * 16)
    png_a = encode_png_rgba(a)
    dec_a = decode_png(png_a)
    _assert(dec_a.sha256() == a.sha256(), "PNG encode/decode roundtrip mismatch")
    b_raw = bytearray(a.rgba)
    b_raw[0] = 200  # 1-pixel change
    b = ImageRGBA(4, 4, bytes(b_raw))
    diff, diff_img = diff_images(b, dec_a, channel_tolerance=2)
    _assert(diff.diff_pixels == 1 and diff.max_channel_delta == 190, f"1px diff failed: {diff}")
    with tempfile.TemporaryDirectory() as td:
        out_dir = pathlib.Path(td)
        write_diff_artifacts(out_dir, "t", encode_png_rgba(b), png_a, diff_img)
        _assert((out_dir / "t_diff.png").exists(), "diff PNG must be written")

    tok_bugs = parse_sanitizer_bugs("fuzz:engine/gl", "cmd", "fail replay bt1_abc123_XYZ=")
    _assert(tok_bugs and tok_bugs[0].severity == "Critical" and "bt1_abc123_XYZ=" in tok_bugs[0].repro, f"bt1 bug missing: {tok_bugs}")
    asan_bugs = parse_sanitizer_bugs("asan:wasm", "cmd", "==12==ERROR: AddressSanitizer: heap-buffer-overflow")
    _assert(asan_bugs and asan_bugs[0].severity == "Critical", f"ASan bug missing: {asan_bugs}")


def test_memory_cap_and_chunking() -> None:
    _assert(compute_memory_high("5G") == "4096M", f"expected 4096M, got {compute_memory_high('5G')}")
    _assert(compute_memory_high("4G") == "3276M", f"expected 3276M, got {compute_memory_high('4G')}")
    repo_root = pathlib.Path(__file__).resolve().parent.parent
    chunks = plan_workspace_chunks(repo_root)
    _assert(len(chunks) >= 20, f"expected >=20 memory-safe chunks, got {len(chunks)}")
    covered_dirs: set[str] = set()
    covered_files: set[str] = set()
    for label, targets, _is_heavy in chunks:
        _assert(len(targets) <= 12, f"chunk {label} too large: {len(targets)} explicit targets")
        for t in targets:
            p = repo_root / t
            if p.is_dir():
                covered_dirs.add(t)
            else:
                covered_files.add(t)
    for tf in repo_root.rglob("*_tests.blood"):
        if ".git" in tf.parts:
            continue
        rel = tf.relative_to(repo_root).as_posix()
        parent = tf.parent.relative_to(repo_root).as_posix()
        _assert(rel in covered_files or parent in covered_dirs, f"test file not covered by chunks: {rel}")
    _assert("devtools" in covered_dirs or "devtools/devtools_tests.blood" in covered_files, "devtools tests must be covered by plan_workspace_chunks")
    _assert("engine/page/devtools/router_tests.blood" in covered_files or "engine/page" in covered_dirs, "engine/page/devtools/router_tests.blood must be covered by plan_workspace_chunks")


def test_devtools_static_and_kept_fault_injection() -> None:
    def make_tree(
        root: pathlib.Path,
        core_js: str,
        elements_js: str,
        kept_has_dt: bool = True,
        styles_js: str = "const ok = 1;",
        layout_js: str = "const ok = 1;",
        css_editors_js: str = "const ok = 1;",
        console_js: str = "const ok = 1;",
        object_view_js: str = "const ok = 1;",
        include_overlay: bool = True,
        include_diagnose: bool = True,
        include_layout: bool = True,
        include_css_editors: bool = True,
        include_console_domain: bool = True,
        include_page_console: bool = True,
        devtools_format: int = 2,
        iface_txt: str = "// clean\n",
        shell_txt: str = "// clean\n",
    ) -> None:
        rels = [
            "devtools/registry.blood", "devtools/router.blood", "devtools/ui/parts.blood",
            "devtools/ui/settings.blood", "devtools/ui/network.blood",
            "engine/page/devtools/router.blood", "engine/page/devtools/dom.blood", "engine/page/devtools/styles.blood",
        ]
        if include_overlay:
            rels.append("engine/page/devtools/overlay.blood")
        if include_diagnose:
            rels.append("engine/css/diagnose.blood")
        if include_console_domain:
            rels.append("devtools/domains/console.blood")
        if include_page_console:
            rels.append("engine/page/devtools/console.blood")
        for rel in rels:
            p = root / rel
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text('const X: str = r##""##\n', encoding="utf-8")
        (root / "engine/package.blood").write_text("caps: []\n", encoding="utf-8")
        (root / "engine/page/protocol.blood").write_text("pub const TOOLS_PROTO_VER: u32 = 1\n", encoding="utf-8")
        (root / "devtools/prefs.blood").write_text(f"const DEVTOOLS_FORMAT: u8 = {devtools_format}\n", encoding="utf-8")
        (root / "devtools/ui/core.blood").write_text(f"<script>{core_js}</script>\n", encoding="utf-8")
        (root / "devtools/ui/elements.blood").write_text(f'const PART_ELEMENTS: str = r##"{elements_js}"##\n', encoding="utf-8")
        (root / "devtools/ui/styles.blood").write_text(f'const PART_STYLES: str = r##"{styles_js}"##\n', encoding="utf-8")
        (root / "devtools/ui/console.blood").write_text(f'const PART_CONSOLE: str = r##"{console_js}"##\n', encoding="utf-8")
        (root / "devtools/ui/object_view.blood").write_text(f'const PART_OBJECT_VIEW: str = r##"{object_view_js}"##\n', encoding="utf-8")
        if include_layout:
            (root / "devtools/ui/layout.blood").write_text(f'const PART_LAYOUT: str = r##"{layout_js}"##\n', encoding="utf-8")
        if include_css_editors:
            (root / "devtools/ui/css_editors.blood").write_text(f'const PART_CSS_EDITORS: str = r##"{css_editors_js}"##\n', encoding="utf-8")
        (root / "ui").mkdir(parents=True, exist_ok=True)
        (root / "ui/interface.blood").write_text(iface_txt, encoding="utf-8")
        (root / "ui/shell.blood").write_text(shell_txt, encoding="utf-8")
        (root / "profile").mkdir(parents=True, exist_ok=True)
        dt_line = f"assert DEVTOOLS_FORMAT == {devtools_format}\n" if kept_has_dt else ""
        (root / "profile/kept_tests.blood").write_text(
            'assert is_read<Vec<(net.Cookie, i64)>>("00")\n'
            'assert is_read<Vec<(net.Cookie, i64, str)>>("00")\n'
            'assert (CACHE_FORMAT, DB_FORMAT, FILE_FORMAT, SERVICE_FORMAT) == (1, 1, 1, 3)\n'
            + dt_line,
            encoding="utf-8",
        )

    with tempfile.TemporaryDirectory() as td:
        root = pathlib.Path(td)
        make_tree(root, "x" * 36_864, "const ok = 1;")
        ok, details, _bugs, _m = evaluate_devtools_static(root)
        _assert(not ok and any("35 KB" in d for d in details), f"36 KB core.blood must fail: {details}")

    with tempfile.TemporaryDirectory() as td:
        root = pathlib.Path(td)
        make_tree(root, "const ok = 1;", "x" * 29_000)
        ok, details, bugs, _m = evaluate_devtools_static(root)
        _assert(not ok and any(b.id == "DT-ELEMENTS-BUDGET" for b in bugs), f"29 KB elements.blood must fail: {details}")

    with tempfile.TemporaryDirectory() as td:
        root = pathlib.Path(td)
        make_tree(root, "const ok = 1;", "el.innerHTML = 'bad';")
        ok, details, _bugs, _m = evaluate_devtools_static(root)
        _assert(not ok and any("innerHTML" in d for d in details), f"innerHTML sink must fail: {details}")

    with tempfile.TemporaryDirectory() as td:
        root = pathlib.Path(td)
        make_tree(root, "const ok = 1;", "const ok = 1;", styles_js="x.innerHTML = 'bad';")
        ok, details, _bugs, _m = evaluate_devtools_static(root)
        _assert(not ok and any("innerHTML" in d for d in details), f"innerHTML sink in styles.blood must fail: {details}")

    with tempfile.TemporaryDirectory() as td:
        root = pathlib.Path(td)
        make_tree(root, "const ok = 1;", "const ok = 1;", include_overlay=False)
        ok, details, bugs, _m = evaluate_devtools_static(root)
        _assert(not ok and any(b.id == "DT-MISSING-FILE" for b in bugs), f"missing overlay.blood must fail: {details}")

    with tempfile.TemporaryDirectory() as td:
        root = pathlib.Path(td)
        make_tree(root, "const ok = 1;", "const ok = 1;", styles_js="x" * 33_000)
        ok, details, bugs, _m = evaluate_devtools_static(root)
        _assert(not ok and any(b.id == "DT-STYLES-BUDGET" for b in bugs), f"33 KB styles.blood must fail: {details}")

    with tempfile.TemporaryDirectory() as td:
        root = pathlib.Path(td)
        make_tree(root, "const ok = 1;", "const ok = 1;", layout_js="x" * 13_000)
        ok, details, bugs, _m = evaluate_devtools_static(root)
        _assert(not ok and any(b.id == "DT-LAYOUT-BUDGET" for b in bugs), f"13 KB layout.blood must fail: {details}")

    with tempfile.TemporaryDirectory() as td:
        root = pathlib.Path(td)
        make_tree(root, "const ok = 1;", "const ok = 1;", css_editors_js="x" * 29_000)
        ok, details, bugs, _m = evaluate_devtools_static(root)
        _assert(not ok and any(b.id == "DT-CSS-EDITORS-BUDGET" for b in bugs), f"29 KB css_editors.blood must fail: {details}")

    with tempfile.TemporaryDirectory() as td:
        root = pathlib.Path(td)
        make_tree(root, "const ok = 1;", "const ok = 1;", layout_js="el.innerHTML = 'bad';")
        ok, details, bugs, _m = evaluate_devtools_static(root)
        _assert(not ok and any(b.id == "DT-FORBIDDEN-SINK" for b in bugs), f"innerHTML in layout.blood must fail: {details}")

    with tempfile.TemporaryDirectory() as td:
        root = pathlib.Path(td)
        make_tree(root, "const ok = 1;", "const ok = 1;", css_editors_js="el.innerHTML = 'bad';")
        ok, details, bugs, _m = evaluate_devtools_static(root)
        _assert(not ok and any(b.id == "DT-FORBIDDEN-SINK" for b in bugs), f"innerHTML in css_editors.blood must fail: {details}")

    for flag in ("include_diagnose", "include_layout", "include_css_editors", "include_console_domain", "include_page_console"):
        with tempfile.TemporaryDirectory() as td:
            root = pathlib.Path(td)
            make_tree(root, "const ok = 1;", "const ok = 1;", **{flag: False})
            ok, details, bugs, _m = evaluate_devtools_static(root)
            _assert(not ok and any(b.id == "DT-MISSING-FILE" for b in bugs), f"missing {flag} must fail: {details}")

    with tempfile.TemporaryDirectory() as td:
        root = pathlib.Path(td)
        make_tree(root, "const ok = 1;", "const ok = 1;", console_js="x" * 25_000)
        ok, details, bugs, _m = evaluate_devtools_static(root)
        _assert(not ok and any(b.id == "DT-CONSOLE-BUDGET" for b in bugs), f"25 KB console.blood must fail: {details}")

    with tempfile.TemporaryDirectory() as td:
        root = pathlib.Path(td)
        make_tree(root, "const ok = 1;", "const ok = 1;", object_view_js="x" * 11_000)
        ok, details, bugs, _m = evaluate_devtools_static(root)
        _assert(not ok and any(b.id == "DT-OBJVIEW-BUDGET" for b in bugs), f"11 KB object_view.blood must fail: {details}")

    with tempfile.TemporaryDirectory() as td:
        root = pathlib.Path(td)
        make_tree(root, "const ok = 1;", "const ok = 1;", console_js="el.style.cssText = 'color:red';")
        ok, details, bugs, _m = evaluate_devtools_static(root)
        _assert(not ok and any(b.id == "DT-UNSAFE-STYLE" for b in bugs), f"cssText in console.blood must fail: {details}")

    with tempfile.TemporaryDirectory() as td:
        root = pathlib.Path(td)
        make_tree(root, "const ok = 1;", "const ok = 1;", object_view_js="el.style.cssText = 'color:red';")
        ok, details, bugs, _m = evaluate_devtools_static(root)
        _assert(not ok and any(b.id == "DT-UNSAFE-STYLE" for b in bugs), f"cssText in object_view.blood must fail: {details}")

    with tempfile.TemporaryDirectory() as td:
        root = pathlib.Path(td)
        make_tree(root, "const ok = 1;", "const ok = 1;", iface_txt="odin.on('tools_mark', ()=>{})\n", shell_txt=".ToolsMark => {}\n")
        ok, details, bugs, _m = evaluate_devtools_static(root)
        _assert(not ok and sum(1 for b in bugs if b.id == "DT-LEGACY-MARKS") >= 2, f"legacy marks must fail: {details}")

    with tempfile.TemporaryDirectory() as td:
        root = pathlib.Path(td)
        make_tree(root, "const ok = 1;", "const ok = 1;", kept_has_dt=False)
        ok, details, _bugs, _m = check_persistence_tree(root)
        _assert(not ok and any("DEVTOOLS_FORMAT" in d for d in details), f"missing DEVTOOLS_FORMAT in kept_tests.blood must fail: {details}")


def run_all_self_tests() -> int:
    tests = [
        ("metric_ratchet", test_metric_ratchet),
        ("passlist_ratchet", test_passlist_ratchet),
        ("lint_ratchet", test_lint_ratchet),
        ("kept_guard_catches_missing_type", test_kept_guard_catches_missing_type),
        ("bugs_markdown_dedup", test_bugs_markdown_dedup),
        ("suite_discovery", test_suite_discovery),
        ("microbench_evaluator", test_microbench_evaluator),
        ("memory_cap_and_chunking", test_memory_cap_and_chunking),
        ("crawl_parity_and_agent_gates", test_crawl_parity_and_agent_gates),
        ("conformance_and_html5lib_parser", test_conformance_and_html5lib_parser),
        ("png_diff_and_sanitizer_parser", test_png_diff_and_sanitizer_parser),
        ("devtools_static_and_kept_fault_injection", test_devtools_static_and_kept_fault_injection),
    ]
    failed = 0
    for name, fn in tests:
        try:
            fn()
            print(f"OK   self-test:{name}")
        except Exception as exc:
            failed += 1
            print(f"FAIL self-test:{name}: {exc}")
    print(f"\nHarness self-tests: {len(tests) - failed} passed, {failed} failed")
    return 0 if failed == 0 else 1


if __name__ == "__main__":
    raise SystemExit(run_all_self_tests())

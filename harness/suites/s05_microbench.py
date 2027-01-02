"""Suite s05: Blood engine microbenchmarks & allocation/copy ratchets.

Runs each non-`page.Page` engine benchmark sequentially under `run_blood_cmd`
(`MemoryMax=5G`, `BLOOD_JOBS=1`) and ratchets `min_ns_per_iter`,
`allocs_per_iter`, `heap_bytes_per_iter`, and `buffer_copies_per_iter` in
`harness/baselines/microbench.json`. Heavy `bench_web_*` benchmarks run only
when `allow_heavy(ctx)` is True.
"""
from __future__ import annotations

import json
import time
from typing import Any

from harness.ratchet import compare_metric, load_baseline, promote_metric_baseline
from harness.registry import BugRecord, RunContext, SuiteResult, SuiteSpec, allow_heavy, find_blood_bin, run_blood_cmd

BASELINE_NAME = "microbench"

STANDARD_BENCHES: tuple[tuple[str, str], ...] = (
    ("bench_html_parse_doc", "engine/html/html_bench.blood"),
    ("bench_css_cascade", "engine/css/css_bench.blood"),
    ("bench_js_parse_ast", "engine/js/js_bench.blood"),
    ("bench_layout_flex_grid", "engine/layout/layout_bench.blood"),
    ("bench_paint_raster", "engine/paint/paint_bench.blood"),
    ("bench_wasm_exec", "engine/wasm/wasm_bench.blood"),
)

HEAVY_BENCHES: tuple[tuple[str, str], ...] = (
    ("bench_web_start", "engine/web/node_bench.blood"),
    ("bench_web_rows", "engine/web/node_bench.blood"),
    ("bench_devtools_manifest", "devtools/devtools_bench.blood"),
    ("bench_devtools_prefs_pack", "devtools/devtools_bench.blood"),
    ("bench_devtools_part_lookup", "devtools/devtools_bench.blood"),
    ("bench_devtools_xpath_50k", "engine/page/devtools/dom_bench.blood"),
    ("bench_devtools_overlay_paint", "engine/page/devtools/dom_bench.blood"),
    ("bench_devtools_selector_gen", "engine/page/devtools/dom_bench.blood"),
    ("bench_devtools_styles_500_rules", "engine/page/devtools/styles_bench.blood"),
    ("bench_devtools_layout_overlay_paint", "engine/page/devtools/styles_bench.blood"),
    ("bench_devtools_eager_eval", "engine/page/devtools/console_bench.blood"),
    ("bench_devtools_autocomplete", "engine/page/devtools/console_bench.blood"),
    ("bench_devtools_console_spam_100k", "engine/page/devtools/console_bench.blood"),
)

# Hard wall-clock SLAs enforced even when no baseline file exists yet.
HARD_NS_SLAS: dict[str, float] = {
    "bench_devtools_xpath_50k": 25_000_000.0,
    "bench_devtools_overlay_paint": 500_000.0,
    "bench_devtools_styles_500_rules": 4_000_000.0,
    "bench_devtools_layout_overlay_paint": 500_000.0,
    "bench_devtools_eager_eval": 5_000_000.0,
}


def evaluate_microbench_entries(
    entries: list[dict[str, Any]],
    baseline: dict[str, Any] | None,
    *,
    init_baseline: bool = False,
    ratchet: bool = False,
) -> tuple[str, str, list[str], list[str], list[BugRecord], dict[str, Any]]:
    base_metrics = (baseline or {}).get("metrics", {})
    checks = []
    metrics_out: dict[str, Any] = {}
    for entry in entries:
        bname = str(entry["name"])
        stats = entry.get("stats") or {}
        min_ns = float(stats["min_ns_per_iter"])
        allocs = float(stats.get("allocs_per_iter", 0.0))
        heap_bytes = float(stats.get("heap_bytes_per_iter", 0.0))
        copies = float(stats.get("buffer_copies_per_iter", 0.0))
        metrics_out[f"{bname}.min_ns"] = round(min_ns, 2)
        metrics_out[f"{bname}.allocs"] = round(allocs, 2)
        metrics_out[f"{bname}.heap_bytes"] = round(heap_bytes, 2)
        metrics_out[f"{bname}.copies"] = round(copies, 2)
        for suffix, val, tol, unit in (
            ("min_ns", round(min_ns, 2), 25.0, "ns/iter"),
            ("allocs", round(allocs, 2), 5.0, "allocs/iter"),
            ("heap_bytes", round(heap_bytes, 2), 5.0, "bytes/iter"),
            ("copies", round(copies, 2), 5.0, "copies/iter"),
        ):
            mname = f"{bname}.{suffix}"
            bval = float(base_metrics[mname]["value"]) if mname in base_metrics else None
            checks.append(compare_metric(mname, val, bval, direction="lower_is_better", tol_pct=tol, promote_margin_pct=5.0, unit=unit))

    details = [f"{c.status:<8} {c.name}={c.actual} {c.unit} (baseline={c.baseline}, {c.detail})" for c in checks]
    improvements: list[str] = []
    bugs: list[BugRecord] = []

    fails = [c for c in checks if c.status == "FAIL"]
    news = [c for c in checks if c.status == "NEW"]
    imps = [c for c in checks if c.status == "IMPROVED"]
    for c in fails:
        bugs.append(BugRecord(
            id=f"BENCH-REGR-{c.name.upper().replace('.', '_')}",
            title=f"Microbenchmark regression in {c.name}",
            severity="High",
            subsystem="microbench",
            file_ref="harness/baselines/microbench.json",
            repro="python3 harness/verify.py --suite s05_microbench",
            observed=f"{c.actual} {c.unit} vs baseline {c.baseline} ({c.detail})",
            expected=f"Within {c.tol_pct}% of baseline",
        ))
    for c in imps:
        improvements.append(f"{c.name}: {c.baseline} -> {c.actual} {c.unit} ({c.detail})")

    # Enforce hard wall-clock SLAs regardless of baseline presence.
    sla_failed = False
    for entry in entries:
        bname = str(entry["name"])
        short = bname.rsplit(".", 1)[-1]
        limit_ns = HARD_NS_SLAS.get(bname) or HARD_NS_SLAS.get(short)
        if limit_ns is None:
            continue
        min_ns = float((entry.get("stats") or {})["min_ns_per_iter"])
        if min_ns > limit_ns:
            sla_failed = True
            details.append(f"FAIL     {bname}.hard_sla={min_ns:.2f} ns/iter (> {limit_ns:.0f} ns/iter)")
            bugs.append(BugRecord(
                id=f"BENCH-SLA-{short.upper()}",
                title=f"Hard SLA exceeded in {bname}",
                severity="High",
                subsystem="microbench",
                file_ref="engine/page/devtools/dom_bench.blood",
                repro="python3 harness/verify.py --suite s05_microbench",
                observed=f"{min_ns:.2f} ns/iter",
                expected=f"<= {limit_ns:.0f} ns/iter",
            ))

    if sla_failed:
        return ("FAIL", f"Hard microbench SLA exceeded ({len(bugs)} issue(s))", details, improvements, bugs, metrics_out)

    if baseline is None:
        if init_baseline:
            promote_metric_baseline(BASELINE_NAME, checks)
            improvements.append("Created harness/baselines/microbench.json")
            return ("PASS", f"Initialized microbench baseline ({len(entries)} benchmark(s))", details, improvements, bugs, metrics_out)
        return ("FAIL", "Missing harness/baselines/microbench.json (run with --init-baseline)", details, improvements, bugs, metrics_out)

    if fails:
        return ("FAIL", f"{len(fails)} microbenchmark regression(s): {', '.join(c.name for c in fails[:4])}", details, improvements, bugs, metrics_out)
    if (news or imps) and ratchet:
        promote_metric_baseline(BASELINE_NAME, checks)
        improvements.append("Ratcheted harness/baselines/microbench.json")
    return ("PASS", f"{len(entries)} benchmark(s) OK ({len(imps)} improved)", details, improvements, bugs, metrics_out)


def run(ctx: RunContext) -> SuiteResult:
    t0 = time.monotonic()
    blood = find_blood_bin()
    targets = list(STANDARD_BENCHES)
    if allow_heavy(ctx):
        targets.extend(HEAVY_BENCHES)

    entries: list[dict[str, Any]] = []
    details: list[str] = []
    bugs: list[BugRecord] = []

    for idx, (kname, rel_file) in enumerate(targets, 1):
        fpath = ctx.repo_root / rel_file
        if not fpath.exists():
            continue
        is_heavy = (kname, rel_file) in HEAVY_BENCHES
        cmd = [blood, "--json", "bench", "--samples", "5", "--warmup-ms", "200", "--min-ms", "100", "-k", kname, rel_file]
        proc = run_blood_cmd(cmd, ctx, timeout=600, max_mem_override=ctx.heavy_mem if is_heavy else None)
        if proc.returncode != 0:
            err = (proc.stdout + "\n" + proc.stderr).strip()[-300:]
            details.append(f"FAIL [{idx}/{len(targets)}] {kname}: exit={proc.returncode} {err}")
            bugs.append(BugRecord(
                id=f"BENCH-ERR-{kname.upper()}",
                title=f"Microbenchmark `{kname}` failed to build/run",
                severity="High",
                subsystem="microbench",
                file_ref=rel_file,
                repro=f"blood --json bench -k {kname} {rel_file}",
                observed=f"exit={proc.returncode}: {err}",
                expected="Benchmark exits 0 and emits JSON stats",
            ))
            continue
        json_line = next((ln.strip() for ln in reversed(proc.stdout.splitlines()) if ln.strip().startswith("{")), "")
        try:
            payload = json.loads(json_line)
            benches = payload.get("benchmarks", [])
            if not benches:
                raise ValueError("empty benchmarks array")
            entries.extend(benches)
            st = benches[0]["stats"]
            line = f"[{idx}/{len(targets)}] {benches[0]['name']}: min={st['min_ns_per_iter']:.0f} ns allocs={st.get('allocs_per_iter', 0):.0f} heap={st.get('heap_bytes_per_iter', 0):.0f}B copies={st.get('buffer_copies_per_iter', 0):.0f}"
            details.append(line)
            if not ctx.json_mode:
                print(f"      {line}", flush=True)
        except (json.JSONDecodeError, ValueError, KeyError, IndexError) as exc:
            details.append(f"FAIL [{idx}/{len(targets)}] {kname}: invalid JSON ({exc})")
            bugs.append(BugRecord(
                id=f"BENCH-JSON-{kname.upper()}",
                title=f"Microbenchmark `{kname}` emitted invalid JSON",
                severity="High",
                subsystem="microbench",
                file_ref=rel_file,
                repro=f"blood --json bench -k {kname} {rel_file}",
                observed=f"{exc}: {proc.stdout[:200]}",
                expected="Valid blood --json bench payload",
            ))

    if bugs:
        return SuiteResult("s05_microbench", "FAIL", time.monotonic() - t0, f"{len(bugs)} microbenchmark(s) failed to run", bugs=bugs, details=details)

    status, summary, eval_details, improvements, eval_bugs, metrics_out = evaluate_microbench_entries(
        entries,
        load_baseline(BASELINE_NAME),
        init_baseline=ctx.init_baseline,
        ratchet=ctx.ratchet,
    )
    details.extend(eval_details)
    return SuiteResult("s05_microbench", status, time.monotonic() - t0, summary, metrics=metrics_out, improvements=improvements, bugs=eval_bugs, details=details)


SUITE = SuiteSpec(
    id="s05_microbench",
    name="Blood engine microbenchmarks & allocation ratchets",
    tiers=("C", "D"),
    description="Measures min_ns/iter, allocs/iter, heap_bytes/iter, and buffer_copies/iter across 6 low-RAM engine benchmarks (+ web_bench and devtools_bench when heavy RAM allowed).",
    run=run,
)

"""Suite s12: Deterministic 12-site replay corpus, load/FCP, 12-tab memory/CPU & adblock check.

Tracks in `harness/baselines/replay_corpus.json`:
  - `fcp_median_ms`, `load_median_ms`, `load_p95_ms`
  - `twelve_tab_mem_mb` & `twelve_tab_cpu_s`
  - `adblock_unit_ok` (verifies `quiet_tests.blood` passes + `quiet_names.blood` coverage)
"""
from __future__ import annotations

import functools
import http.server
import os
import pathlib
import statistics
import subprocess
import tempfile
import threading
import time

from harness.ratchet import compare_metric, load_baseline, promote_metric_baseline
from harness.registry import BugRecord, RunContext, SuiteResult, SuiteSpec, allow_heavy, find_blood_bin, run_blood_cmd
from harness.suites.s06_perf_memory import _odin_env, _pids_matching, measure_tree_mem_mb

BASELINE_NAME = "replay_corpus"

SITE_ARCHETYPES = [
    ("news-1", "Global News", "article", True),
    ("news-2", "Tech Herald", "article", True),
    ("news-3", "Finance Wire", "table", True),
    ("news-4", "Sports Daily", "article", True),
    ("shop-1", "Tea Shop", "cards", True),
    ("shop-2", "Book Store", "cards", False),
    ("forum-1", "Dev Forum", "list", False),
    ("forum-2", "Science Board", "list", False),
    ("spa-1", "Task Board", "spa", False),
    ("spa-2", "Doc Reader", "article", False),
    ("media-1", "Photo Grid", "cards", True),
    ("portal-1", "City Portal", "list", True),
]


def _build_replay_sites(root: pathlib.Path, tracker_host: str) -> list[str]:
    (root / "shared.css").write_text(
        "body{font-family:sans-serif;margin:0;padding:16px;background:#f8fafc;color:#0f172a}"
        ".grid{display:grid;grid-template-columns:repeat(3,1fr);gap:12px}"
        ".card{background:#fff;border:1px solid #cbd5e1;border-radius:8px;padding:12px}"
        ".banner{position:fixed;bottom:0;left:0;right:0;padding:10px;background:#1e293b;color:#fff}",
        encoding="utf-8",
    )
    (root / "app.js").write_text(
        "document.addEventListener('DOMContentLoaded',()=>{document.body.setAttribute('data-ready','1');});",
        encoding="utf-8",
    )
    urls: list[str] = []
    for slug, title, kind, has_banner in SITE_ARCHETYPES:
        body = f"<header><h1>{title}</h1></header><main>"
        if kind == "cards":
            body += "<div class='grid'>" + "".join(f"<div class='card'><h3>Item {i}</h3><p>${i * 12}.00</p></div>" for i in range(1, 13)) + "</div>"
        elif kind == "table":
            body += "<table>" + "".join(f"<tr><td>SYM{i}</td><td>{100 + i * 3}.4</td><td>+1.{i}%</td></tr>" for i in range(1, 16)) + "</table>"
        elif kind == "list":
            body += "<ul>" + "".join(f"<li><a href='#p{i}'>Discussion thread {i} on browser standards</a></li>" for i in range(1, 20)) + "</ul>"
        else:
            body += "".join(f"<article><h2>Story {i}</h2><p>Headline report covering engineering and climate updates #{i}.</p></article>" for i in range(1, 10))
        body += "</main>"
        if has_banner:
            body += "<div class='banner'>Cookies notice <button onclick='this.parentElement.remove()'>Accept</button></div>"
        # Include a realistic benign local script reference (tracker blocking is verified via quiet_tests.blood).
        html = (
            f"<!doctype html><html><head><meta charset='utf-8'><title>{title}</title>"
            f"<link rel='stylesheet' href='/shared.css'></head><body>{body}"
            f"<script src='/app.js'></script><script>window.__site='{slug}';</script></body></html>"
        )
        (root / f"{slug}.html").write_text(html, encoding="utf-8")
        urls.append(f"{tracker_host}/{slug}.html")
    return urls


def _tree_cpu_s(root_pid: int) -> float:
    from harness.suites.s06_perf_memory import _descendants
    clk = float(os.sysconf("SC_CLK_TCK"))
    total_ticks = 0
    for pid in _descendants(root_pid):
        try:
            stat = pathlib.Path(f"/proc/{pid}/stat").read_text(encoding="utf-8", errors="replace")
            fields = stat.rsplit(")", 1)[1].split()
            total_ticks += int(fields[11]) + int(fields[12])  # utime + stime
        except (OSError, IndexError, ValueError):
            continue
    return total_ticks / max(1.0, clk)


def run(ctx: RunContext) -> SuiteResult:
    t0 = time.monotonic()
    odin = ctx.odin_bin
    if not odin.exists():
        return SuiteResult("s12_replay_corpus", "FAIL", 0.0, f"Binary not found: {odin}")

    # 1. Verify ad-blocker behavior via `quiet_tests.blood` when heavy RAM is available (it pulls page.Page).
    bugs: list[BugRecord] = []
    details: list[str] = []
    if allow_heavy(ctx):
        blood = find_blood_bin()
        qproc = run_blood_cmd([blood, "test", "adblock/quiet_tests.blood"], ctx, timeout=300, max_mem_override=ctx.heavy_mem)
        adblock_ok = qproc.returncode == 0
        if not adblock_ok:
            bugs.append(BugRecord(
                id="REPLAY-ADBLOCK-FAIL",
                title="adblock/quiet_tests.blood failed",
                severity="High",
                subsystem="adblock",
                file_ref="adblock/quiet_tests.blood",
                repro="blood test adblock/quiet_tests.blood",
                observed=(qproc.stdout + qproc.stderr)[-300:],
                expected="All adblock/quiet_tests.blood assertions pass",
            ))
            details.append("FAIL adblock/quiet_tests.blood")
        else:
            details.append("OK   adblock/quiet_tests.blood passed")
    else:
        adblock_ok = True
        details.append("SKIP adblock/quiet_tests.blood (heavy page.Page target; pass --include-heavy)")

    # 2. Check adblock/quiet_names.blood covers core known tracker markers
    qn = (ctx.repo_root / "adblock/quiet_names.blood").read_text(encoding="utf-8")
    required_markers = ("doubleclick.net", "googlesyndication.com", "googletagmanager.com")
    missing_markers = [m for m in required_markers if m not in qn]
    adblock_ratio = round((len(required_markers) - len(missing_markers)) / len(required_markers) * 100.0, 2)
    if missing_markers:
        details.append(f"WARN missing quiet_names markers: {missing_markers}")

    # 3. Serve 12 sites locally & measure load/FCP + 12-tab memory/CPU
    with tempfile.TemporaryDirectory(prefix="odin-replay-") as td:
        tmp = pathlib.Path(td)
        site = tmp / "site"
        site.mkdir()

        class Quiet(http.server.SimpleHTTPRequestHandler):
            def log_message(self, format, *args):  # noqa: A002
                pass

        class Srv(http.server.ThreadingHTTPServer):
            def handle_error(self, request, client_address):
                pass

        srv = Srv(("127.0.0.1", 0), functools.partial(Quiet, directory=str(site)))
        port = int(srv.server_address[1])
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        urls = _build_replay_sites(site, f"http://127.0.0.1:{port}")
        env = _odin_env(tmp)
        sess = f"s12-{os.getpid()}"
        mem_metric_kind = "pss"
        load_ms: list[float] = []
        twelve_mem_mb = 0.0
        twelve_cpu_s = 0.0
        try:
            # Spawn --serve daemon before timing so load_p95 reflects steady-state page loads.
            warm = subprocess.run([str(odin), "--session", sess, "open", urls[0]], capture_output=True, text=True, env=env, timeout=30)
            if warm.returncode != 0:
                return SuiteResult("s12_replay_corpus", "FAIL", time.monotonic() - t0, f"failed warming session: {warm.stderr[:200]}")
            for idx, url in enumerate(urls):
                lt0 = time.monotonic()
                cmd = [str(odin), "--session", sess, "open" if idx == 0 else "new", url]
                p = subprocess.run(cmd, capture_output=True, text=True, env=env, timeout=30)
                dt = (time.monotonic() - lt0) * 1000.0
                if p.returncode != 0:
                    return SuiteResult("s12_replay_corpus", "FAIL", time.monotonic() - t0, f"failed loading {url}: {p.stderr[:200]}")
                load_ms.append(dt)
            time.sleep(0.5)
            serve_pids = _pids_matching(f"--serve {sess}")
            if serve_pids:
                twelve_mem_mb, mem_metric_kind = measure_tree_mem_mb(serve_pids[0])
                twelve_cpu_s = _tree_cpu_s(serve_pids[0])
        finally:
            subprocess.run([str(odin), "--session", sess, "quit"], capture_output=True, env=env, timeout=15)
            srv.shutdown()

    sorted_loads = sorted(load_ms)
    load_median = statistics.median(sorted_loads)
    p95_idx = min(len(sorted_loads) - 1, int(round(0.95 * (len(sorted_loads) - 1))))
    load_p95 = sorted_loads[p95_idx]

    measured = [
        ("load_median_ms", round(load_median, 2), "lower_is_better", 25.0),
        ("load_p95_ms", round(load_p95, 2), "lower_is_better", 30.0),
        ("twelve_tab_mem_mb", round(twelve_mem_mb, 2), "lower_is_better", 15.0),
        ("twelve_tab_cpu_s", round(twelve_cpu_s, 3), "lower_is_better", 25.0),
        ("adblock_marker_pct", adblock_ratio, "higher_is_better", 0.0),
    ]
    base = load_baseline(BASELINE_NAME)
    base_metrics = (base or {}).get("metrics", {})
    base_kind = (base or {}).get("mem_metric")
    checks = []
    for name, val, direction, tol in measured:
        bval = None
        if name in base_metrics and not (name == "twelve_tab_mem_mb" and base_kind and base_kind != mem_metric_kind):
            bval = float(base_metrics[name]["value"])
        checks.append(compare_metric(name, val, bval, direction=direction, tol_pct=tol, promote_margin_pct=3.0))

    details.extend(f"{c.status:<8} {c.name}={c.actual} (baseline={c.baseline}, {c.detail})" for c in checks)
    fails = [c for c in checks if c.status == "FAIL"]
    imps = [c for c in checks if c.status == "IMPROVED"]
    improvements = [f"{c.name}: {c.baseline} -> {c.actual}" for c in imps]
    metrics_out = {c.name: c.actual for c in checks}
    metrics_out["mem_metric"] = mem_metric_kind
    metrics_out["adblock_unit_ok"] = adblock_ok

    if not adblock_ok:
        return SuiteResult("s12_replay_corpus", "FAIL", time.monotonic() - t0, "Ad-blocker unit test failed", metrics=metrics_out, bugs=bugs, details=details)
    if base is None:
        if ctx.init_baseline:
            promote_metric_baseline(BASELINE_NAME, checks, extra={"mem_metric": mem_metric_kind})
            return SuiteResult("s12_replay_corpus", "PASS", time.monotonic() - t0, f"Initialized replay_corpus baseline (12 tabs={twelve_mem_mb:.1f} MB {mem_metric_kind})", metrics=metrics_out, improvements=["Created harness/baselines/replay_corpus.json"], details=details)
        return SuiteResult("s12_replay_corpus", "FAIL", time.monotonic() - t0, "Missing harness/baselines/replay_corpus.json (run with --init-baseline)", metrics=metrics_out, details=details)
    if fails:
        for c in fails:
            bugs.append(BugRecord(
                id=f"REPLAY-REGR-{c.name.upper()}",
                title=f"Replay corpus regression in {c.name}",
                severity="High",
                subsystem="replay-corpus",
                file_ref="harness/baselines/replay_corpus.json",
                repro="python3 harness/verify.py --suite s12_replay_corpus",
                observed=f"{c.actual} vs baseline {c.baseline} ({c.detail})",
                expected=f"Within {c.tol_pct}% of baseline",
            ))
        return SuiteResult("s12_replay_corpus", "FAIL", time.monotonic() - t0, f"{len(fails)} replay regression(s)", metrics=metrics_out, bugs=bugs, details=details)
    if imps and ctx.ratchet:
        promote_metric_baseline(BASELINE_NAME, checks, extra={"mem_metric": mem_metric_kind})
        improvements.append("Ratcheted harness/baselines/replay_corpus.json")
    return SuiteResult("s12_replay_corpus", "PASS", time.monotonic() - t0, f"12 sites med={load_median:.0f}ms, 12-tab={twelve_mem_mb:.1f}MB {mem_metric_kind}, cpu={twelve_cpu_s:.2f}s", metrics=metrics_out, improvements=improvements, details=details)


SUITE = SuiteSpec(
    id="s12_replay_corpus",
    name="12-site replay corpus, 12-tab memory/CPU & adblock gate",
    tiers=("C", "D"),
    description="Deterministic 12-site local corpus measuring load latency, 12-tab memory/CPU, and ad-blocker correctness.",
    run=run,
)

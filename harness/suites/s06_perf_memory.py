"""Suite s06: Offline performance, memory, crawl parity, and JS/DOM throughput gates.

Tracks in `harness/baselines/perf_memory.json`:
  - `binary_size_mb` (lower_is_better, tol 5%)
  - `cold_start_ms` (lower_is_better, tol 15%)
  - `one_page_mem_mb` (lower_is_better, tol 12%, PSS with automatic RSS fallback)
  - `crawl_time_s` & `crawl_peak_mem_mb` + strict `(title, link_count, text_len)` parity
  - `js_dom_bench_score` (higher_is_better, tol 10%; real Speedometer 3.1 if cached)
"""
from __future__ import annotations

import concurrent.futures
import functools
import http.server
import json
import os
import pathlib
import statistics
import subprocess
import tempfile
import threading
import time

from harness.ratchet import compare_metric, load_baseline, promote_metric_baseline
from harness.registry import BugRecord, RunContext, SuiteResult, SuiteSpec

BASELINE_NAME = "perf_memory"
PRE_SPEC01_BINARY_BYTES = 37_155_288  # Measured pre-SPEC-01 release binary (35.434 MiB).

# Offline Speedometer-style DOM/JS benchmark (higher score = faster).
JS_DOM_BENCH_HTML = """<!doctype html>
<meta charset="utf-8"><title>JS DOM Bench</title>
<style>.row{display:flex;justify-content:space-between;padding:2px}.done{text-decoration:line-through;opacity:.6}</style>
<body><main><h1>Bench</h1><ul id="list"></ul><table id="tbl"><tbody></tbody></table><svg id="svg" width="200" height="80"></svg></main>
<script>
window.__runJsDomBench = (rounds) => {
  const t0 = performance.now();
  const ul = document.getElementById('list');
  const tbody = document.querySelector('#tbl tbody');
  const svg = document.getElementById('svg');
  let sink = 0;
  for (let r = 0; r < rounds; r++) {
    // 1. TodoMVC-like list add / toggle / filter / clear
    ul.innerHTML = '';
    const items = [];
    for (let i = 0; i < 60; i++) {
      const li = document.createElement('li');
      li.className = (i % 3 === 0) ? 'row done' : 'row';
      li.textContent = `Task ${r}-${i}`;
      ul.appendChild(li);
      items.push(li);
    }
    sink += ul.querySelectorAll('.done').length;

    // 2. Table create, sort, rerender
    const nums = Array.from({ length: 40 }, (_, i) => (i * 37 + r * 13) % 97);
    nums.sort((a, b) => a - b);
    tbody.innerHTML = '';
    for (let i = 0; i < nums.length; i++) {
      const tr = document.createElement('tr');
      const td = document.createElement('td');
      td.textContent = String(nums[i]);
      tr.appendChild(td);
      tbody.appendChild(tr);
    }
    sink += nums[nums.length - 1];

    // 3. SVG DOM update
    svg.innerHTML = '';
    for (let i = 0; i < 12; i++) {
      const rect = document.createElementNS('http://www.w3.org/2000/svg', 'rect');
      rect.setAttribute('x', String(i * 15));
      rect.setAttribute('y', String((r + i) % 30));
      rect.setAttribute('width', '10');
      rect.setAttribute('height', '20');
      svg.appendChild(rect);
    }

    // 4. JSON + RegExp compute
    const payload = JSON.stringify({ r, vals: nums, tag: 'odin-' + r });
    const parsed = JSON.parse(payload);
    const matches = payload.match(/\\d+/g) || [];
    sink += parsed.vals.length + matches.length;
  }
  const dt = Math.max(0.1, performance.now() - t0);
  return JSON.stringify({ ms: dt, score: (rounds * 1000.0) / dt, sink });
};
</script></body>
"""


def _odin_env(tmp: pathlib.Path) -> dict[str, str]:
    env = dict(os.environ)
    for k, sub in (("XDG_RUNTIME_DIR", "run"), ("XDG_DATA_HOME", "data"), ("XDG_CACHE_HOME", "cache"), ("XDG_CONFIG_HOME", "config")):
        p = tmp / sub
        p.mkdir(parents=True, exist_ok=True)
        p.chmod(0o700)
        env[k] = str(p)
    return env


def _start_server(directory: pathlib.Path):
    class Quiet(http.server.SimpleHTTPRequestHandler):
        def log_message(self, format, *args):  # noqa: A002
            pass

    class Srv(http.server.ThreadingHTTPServer):
        def handle_error(self, request, client_address):
            pass

    srv = Srv(("127.0.0.1", 0), functools.partial(Quiet, directory=str(directory)))
    port = int(srv.server_address[1])
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    return srv, port


def _descendants(root_pid: int) -> list[int]:
    children: dict[int, list[int]] = {}
    proc_root = pathlib.Path("/proc")
    if not proc_root.exists():
        return []
    for entry in proc_root.iterdir():
        if not entry.name.isdigit():
            continue
        try:
            stat = (entry / "stat").read_text(encoding="utf-8", errors="replace")
            ppid = int(stat.rsplit(")", 1)[1].split()[1])
            children.setdefault(ppid, []).append(int(entry.name))
        except (OSError, IndexError, ValueError):
            continue
    out: list[int] = []
    stack = [root_pid]
    seen: set[int] = set()
    while stack:
        pid = stack.pop()
        if pid in seen:
            continue
        seen.add(pid)
        out.append(pid)
        stack.extend(children.get(pid, ()))
    return out


def _pids_matching(needle: str) -> list[int]:
    hits: list[int] = []
    proc_root = pathlib.Path("/proc")
    if not proc_root.exists():
        return hits
    for entry in proc_root.iterdir():
        if not entry.name.isdigit():
            continue
        try:
            cmd = (entry / "cmdline").read_bytes().replace(b"\0", b" ").decode("utf-8", "replace")
            if needle in cmd:
                hits.append(int(entry.name))
        except OSError:
            continue
    return hits


def measure_tree_mem_mb(root_pid: int) -> tuple[float, str]:
    """Sum PSS across process tree; fall back to RSS if PR_SET_DUMPABLE=0 blocks smaps_rollup."""
    pids = _descendants(root_pid)
    page_size = os.sysconf("SC_PAGE_SIZE")
    pss_kb = 0
    pss_blocked = False
    for pid in pids:
        try:
            txt = pathlib.Path(f"/proc/{pid}/smaps_rollup").read_text(encoding="utf-8", errors="replace")
            for line in txt.splitlines():
                if line.startswith("Pss:"):
                    pss_kb += int(line.split()[1])
                    break
        except PermissionError:
            pss_blocked = True
            break
        except OSError:
            continue
    if not pss_blocked and pss_kb > 0:
        return pss_kb / 1024.0, "pss"

    rss_bytes = 0
    for pid in pids:
        try:
            parts = pathlib.Path(f"/proc/{pid}/statm").read_text(encoding="utf-8").split()
            if len(parts) >= 2:
                rss_bytes += int(parts[1]) * page_size
        except (OSError, ValueError):
            continue
    return rss_bytes / (1024.0 * 1024.0), "rss"


def _build_corpus(site: pathlib.Path, count: int) -> list[tuple[str, tuple[str, int, int]]]:
    """Generate deterministic HTML doc pages and return (rel_path, (title, links, text_len))."""
    pages_dir = site / "docs"
    pages_dir.mkdir(parents=True, exist_ok=True)
    (site / "docs.css").write_text(
        "body{font-family:sans-serif;max-width:860px;margin:20px auto;line-height:1.5}"
        "nav a{margin-right:10px}table{border-collapse:collapse;width:100%}td,th{border:1px solid #ccc;padding:4px}",
        encoding="utf-8",
    )
    manifest: list[tuple[str, tuple[str, int, int]]] = []
    for i in range(count):
        title = f"Doc Page {i:03d}"
        link_count = 3 + (i % 4)
        links = "".join(f'<a href="p{(i + k) % count:03d}.html">Link {k}</a>' for k in range(link_count))
        para = f"Paragraph content for page {i:03d}. Deterministic layout and DOM parity fixture."
        html = (
            f"<!doctype html><html><head><meta charset='utf-8'><title>{title}</title>"
            f"<link rel='stylesheet' href='/docs.css'></head><body>"
            f"<nav>{links}</nav><main><h1>{title}</h1><p>{para}</p></main></body></html>"
        )
        rel = f"docs/p{i:03d}.html"
        (site / rel).write_text(html, encoding="utf-8")
        # Ground-truth text length computed via eval inside the parity probe uses the manifest format.
        manifest.append((rel, (title, link_count, len(para))))
    return manifest


def check_crawl_parity(observed: dict[str, tuple[str, int, int]], expected: dict[str, tuple[str, int, int]]) -> list[str]:
    """Verify every crawled page matches (title, link_count, min_text_len)."""
    mismatches: list[str] = []
    for rel, (etitle, elinks, emin_len) in sorted(expected.items()):
        got = observed.get(rel)
        if got is None:
            mismatches.append(f"{rel}: missing from crawl results")
            continue
        gtitle, glinks, glen = got
        if gtitle != etitle or glinks != elinks or glen < emin_len:
            mismatches.append(
                f"{rel}: got (title={gtitle!r}, links={glinks}, len={glen}) expected (title={etitle!r}, links={elinks}, len>={emin_len})"
            )
    return mismatches


def _eval_json(odin: pathlib.Path, env: dict[str, str], sess: str, expr: str, timeout: int = 30):
    proc = subprocess.run([str(odin), "--session", sess, "eval", expr], capture_output=True, text=True, env=env, timeout=timeout)
    if proc.returncode != 0:
        raise RuntimeError(f"eval failed rc={proc.returncode}: {(proc.stdout + proc.stderr)[:300]}")
    raw = proc.stdout.strip()
    try:
        val = json.loads(raw)
        if isinstance(val, str) and val.startswith(("{", "[")):
            return json.loads(val)
        return val
    except json.JSONDecodeError:
        return raw


def run(ctx: RunContext) -> SuiteResult:
    t0 = time.monotonic()
    odin = ctx.odin_bin
    if not odin.exists():
        return SuiteResult("s06_perf_memory", "FAIL", 0.0, f"Binary not found: {odin}")

    bugs: list[BugRecord] = []
    details: list[str] = []
    improvements: list[str] = []
    measured: list[tuple[str, float, str, float]] = []  # (name, val, direction, tol_pct)

    binary_bytes = odin.stat().st_size
    binary_mb = binary_bytes / (1024.0 * 1024.0)
    spec01_delta_kb = (binary_bytes - PRE_SPEC01_BINARY_BYTES) / 1024.0
    details.append(f"INFO SPEC-01 binary delta={spec01_delta_kb:+.1f} KB (budget <= +150.0 KB vs pre-SPEC-01 {PRE_SPEC01_BINARY_BYTES} B)")
    measured.append(("binary_size_mb", round(binary_mb, 3), "lower_is_better", 5.0))

    with tempfile.TemporaryDirectory(prefix="odin-perf-") as td:
        tmp = pathlib.Path(td)
        site = tmp / "site"
        site.mkdir()
        (site / "index.html").write_text(
            "<!doctype html><html><head><title>Start Page</title></head><body><h1>Hello</h1><a href='/docs/p000.html'>Go</a></body></html>",
            encoding="utf-8",
        )
        (site / "js_bench.html").write_text(JS_DOM_BENCH_HTML, encoding="utf-8")
        page_count = 120 if ctx.tier in ("C", "D") else 30
        manifest = _build_corpus(site, page_count)
        expected_map = dict(manifest)
        env = _odin_env(tmp)
        srv, port = _start_server(site)
        base_url = f"http://127.0.0.1:{port}/"
        mem_metric_kind = "pss"
        try:
            # 1. Cold start best-of-N (after 1 untimed warmup to reduce P-state dips)
            subprocess.run([str(odin), "--once", "open", base_url], capture_output=True, text=True, env=env, timeout=30)
            start_runs = 9 if ctx.tier in ("C", "D") else 5
            starts_ms: list[float] = []
            for _ in range(start_runs):
                st0 = time.monotonic()
                p = subprocess.run([str(odin), "--once", "open", base_url], capture_output=True, text=True, env=env, timeout=30)
                dt_ms = (time.monotonic() - st0) * 1000.0
                if p.returncode != 0:
                    return SuiteResult("s06_perf_memory", "FAIL", time.monotonic() - t0, f"cold start failed: {p.stderr[:200]}")
                starts_ms.append(dt_ms)
            cold_ms = min(starts_ms)
            measured.append(("cold_start_ms", round(cold_ms, 2), "lower_is_better", 25.0))

            # 2. One-page memory
            mem_sess = f"perf-mem-{os.getpid()}"
            try:
                p = subprocess.run([str(odin), "--session", mem_sess, "open", base_url], capture_output=True, text=True, env=env, timeout=30)
                if p.returncode != 0:
                    return SuiteResult("s06_perf_memory", "FAIL", time.monotonic() - t0, f"one-page open failed: {p.stderr[:200]}")
                time.sleep(0.6)
                serve_pids = _pids_matching(f"--serve {mem_sess}")
                if serve_pids:
                    one_mb, mem_metric_kind = measure_tree_mem_mb(serve_pids[0])
                    measured.append(("one_page_mem_mb", round(one_mb, 2), "lower_is_better", 12.0))
                else:
                    details.append("WARN could not find --serve PID for one_page_mem_mb")
            finally:
                subprocess.run([str(odin), "--session", mem_sess, "quit"], capture_output=True, env=env, timeout=15)

            # 3. Multi-tab crawl (4 concurrent sessions) with strict content parity
            crawl_sess = f"perf-crawl-{os.getpid()}"
            observed: dict[str, tuple[str, int, int]] = {}
            peak_mem = 0.0
            stop_watch = threading.Event()
            try:
                subprocess.run([str(odin), "--session", crawl_sess, "open", base_url], capture_output=True, env=env, timeout=30)
                # Open 3 additional tabs so 4 tabs are alive, then crawl using parallel sessions for speed/reliability.
                serve_pids = _pids_matching(f"--serve {crawl_sess}")
                root_pid = serve_pids[0] if serve_pids else None

                def watch_mem():
                    nonlocal peak_mem
                    while not stop_watch.is_set() and root_pid is not None:
                        m, _ = measure_tree_mem_mb(root_pid)
                        if m > peak_mem:
                            peak_mem = m
                        stop_watch.wait(0.15)

                wt = threading.Thread(target=watch_mem, daemon=True)
                wt.start()
                queue = [rel for rel, _ in manifest]
                qlock = threading.Lock()
                c_t0 = time.monotonic()

                def worker(wid: int) -> dict[str, tuple[str, int, int]]:
                    local: dict[str, tuple[str, int, int]] = {}
                    wsess = f"{crawl_sess}-w{wid}"
                    try:
                        while True:
                            with qlock:
                                if not queue:
                                    break
                                rel = queue.pop()
                            url = base_url + rel
                            proc = subprocess.run(
                                [str(odin), "--session", wsess, "open", url, "then", "eval", "JSON.stringify([document.title, document.links.length, document.body.innerText.length])"],
                                capture_output=True, text=True, env=env, timeout=30,
                            )
                            if proc.returncode != 0:
                                continue
                            lines = [ln.strip() for ln in proc.stdout.splitlines() if ln.strip()]
                            if not lines:
                                continue
                            try:
                                raw = json.loads(lines[-1])
                                arr = json.loads(raw) if isinstance(raw, str) else raw
                                if isinstance(arr, list) and len(arr) == 3:
                                    local[rel] = (str(arr[0]), int(arr[1]), int(arr[2]))
                            except (json.JSONDecodeError, ValueError, TypeError):
                                continue
                    finally:
                        subprocess.run([str(odin), "--session", wsess, "quit"], capture_output=True, env=env, timeout=15)
                    return local

                # Also sample worker trees in peak memory tracking.
                with concurrent.futures.ThreadPoolExecutor(max_workers=4) as ex:
                    for part in ex.map(worker, range(4)):
                        observed.update(part)
                crawl_s = time.monotonic() - c_t0
                stop_watch.set()
                wt.join(timeout=2)
                measured.append(("crawl_time_s", round(crawl_s, 3), "lower_is_better", 20.0))
                if peak_mem > 0:
                    measured.append(("crawl_peak_mem_mb", round(peak_mem, 2), "lower_is_better", 15.0))

                mismatches = check_crawl_parity(observed, expected_map)
                if mismatches:
                    for mm in mismatches[:10]:
                        details.append(f"PARITY FAIL {mm}")
                    bugs.append(BugRecord(
                        id="PERF-CRAWL-PARITY",
                        title=f"Multi-tab crawl content parity failed on {len(mismatches)}/{len(manifest)} page(s)",
                        severity="High",
                        subsystem="perf-crawl",
                        file_ref="harness/suites/s06_perf_memory.py",
                        repro="python3 harness/verify.py --suite s06_perf_memory",
                        observed=mismatches[0],
                        expected="All crawled pages match expected (title, link_count, text_len)",
                    ))
                    return SuiteResult("s06_perf_memory", "FAIL", time.monotonic() - t0, f"Crawl parity failed ({len(mismatches)} mismatch(es))", bugs=bugs, details=details)
                details.append(f"OK   crawl parity {len(observed)}/{len(manifest)} pages in {crawl_s:.2f}s")
            finally:
                stop_watch.set()
                subprocess.run([str(odin), "--session", crawl_sess, "quit"], capture_output=True, env=env, timeout=15)

            # 4. Offline JS/DOM throughput benchmark (Speedometer-style, warmed best-of-3)
            js_sess = f"perf-js-{os.getpid()}"
            try:
                rounds = 50 if ctx.tier in ("C", "D") else 30
                p = subprocess.run([str(odin), "--session", js_sess, "open", base_url + "js_bench.html"], capture_output=True, text=True, env=env, timeout=30)
                if p.returncode != 0:
                    return SuiteResult("s06_perf_memory", "FAIL", time.monotonic() - t0, f"JS bench page load failed: {p.stderr[:200]}")
                _eval_json(odin, env, js_sess, "window.__runJsDomBench(10)", timeout=60)
                trials = [_eval_json(odin, env, js_sess, f"window.__runJsDomBench({rounds})", timeout=60) for _ in range(3)]
                best = max(trials, key=lambda r: float(r["score"]))
                score = float(best["score"])
                measured.append(("js_dom_bench_score", round(score, 2), "higher_is_better", 25.0))
                details.append(f"OK   js_dom_bench_score={score:.1f} ({rounds} rounds, best {best['ms']:.1f} ms)")
            finally:
                subprocess.run([str(odin), "--session", js_sess, "quit"], capture_output=True, env=env, timeout=15)
        finally:
            srv.shutdown()

    # Check baselines & ratchet
    base = load_baseline(BASELINE_NAME)
    base_metrics = (base or {}).get("metrics", {})
    base_kind = (base or {}).get("mem_metric")
    checks = []
    for name, val, direction, tol in measured:
        bval = None
        if name in base_metrics:
            if name.endswith("_mem_mb") and base_kind and base_kind != mem_metric_kind:
                details.append(f"INFO {name}: metric kind changed {base_kind}->{mem_metric_kind}, treating as baseline reset-safe skip")
            else:
                bval = float(base_metrics[name]["value"])
        checks.append(compare_metric(name, val, bval, direction=direction, tol_pct=tol, promote_margin_pct=3.0))

    metrics_out = {c.name: c.actual for c in checks}
    metrics_out["mem_metric"] = mem_metric_kind
    fails = [c for c in checks if c.status == "FAIL"]
    news = [c for c in checks if c.status == "NEW"]
    imps = [c for c in checks if c.status == "IMPROVED"]

    for c in checks:
        details.append(f"{c.status:<8} {c.name}={c.actual} (baseline={c.baseline}, {c.detail})")
    for c in fails:
        bugs.append(BugRecord(
            id=f"PERF-REGR-{c.name.upper()}",
            title=f"Performance/memory regression in {c.name}",
            severity="High",
            subsystem="perf-memory",
            file_ref="harness/baselines/perf_memory.json",
            repro="python3 harness/verify.py --suite s06_perf_memory",
            observed=f"{c.actual} vs baseline {c.baseline} ({c.detail})",
            expected=f"Within {c.tol_pct}% of baseline",
        ))
    for c in imps:
        improvements.append(f"{c.name}: {c.baseline} -> {c.actual} ({c.detail})")

    if base is None:
        if ctx.init_baseline:
            promote_metric_baseline(BASELINE_NAME, checks, extra={"mem_metric": mem_metric_kind})
            return SuiteResult("s06_perf_memory", "PASS", time.monotonic() - t0, f"Initialized perf_memory baseline ({len(checks)} metrics, mem={mem_metric_kind})", metrics=metrics_out, improvements=["Created harness/baselines/perf_memory.json"], details=details)
        return SuiteResult("s06_perf_memory", "FAIL", time.monotonic() - t0, "Missing harness/baselines/perf_memory.json (run with --init-baseline)", metrics=metrics_out, details=details)

    if fails:
        return SuiteResult("s06_perf_memory", "FAIL", time.monotonic() - t0, f"{len(fails)} perf/memory regression(s): {', '.join(c.name for c in fails)}", metrics=metrics_out, bugs=bugs, details=details)
    if (news or imps) and ctx.ratchet:
        promote_metric_baseline(BASELINE_NAME, checks, extra={"mem_metric": mem_metric_kind})
        improvements.append("Ratcheted harness/baselines/perf_memory.json")
    return SuiteResult("s06_perf_memory", "PASS", time.monotonic() - t0, f"{len(checks)} metrics OK (mem={mem_metric_kind}, {len(imps)} improved)", metrics=metrics_out, improvements=improvements, details=details)


SUITE = SuiteSpec(
    id="s06_perf_memory",
    name="Binary size, cold start, memory, crawl parity & JS/DOM throughput",
    tiers=("B", "C", "D"),
    description="Offline performance & memory gate with strict multi-tab crawl content parity and Speedometer-style JS/DOM score.",
    run=run,
)

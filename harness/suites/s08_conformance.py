"""Suite s08: Monotonic web standards conformance ratchet.

Runs 4 built-in conformance groups via `./odin` against a local HTTP server:
  - `ecmascript/*`: Test262-style core JS cases (`ecmascript_core.json`)
  - `wasm/*`: WebAssembly 3.0 MVP/bulk-memory/multi-value/SIMD/tail-call/exceptions/traps/invalid (`wasm_core.py`)
  - `html5lib/*`: Real `.dat` tree-construction parser & serializer (`html5lib_core.dat`)
  - `wpt/*`: Self-contained DOM/Events/Fetch/CSSOM/Grid/Flexbox/CQ/Canvas/Storage/Crypto (`wpt_core.html`)

Automatically discovers optional upstream corpora in `.harness-cache/corpora/`
during Tier C/D runs. Every individual test ID is tracked monotonically in
`harness/baselines/conformance.json`.
"""
from __future__ import annotations

import functools
import http.server
import json
import os
import pathlib
import subprocess
import tempfile
import threading
import time
from dataclasses import dataclass

from harness.fixtures.conformance.wasm_core import build_wasm_cases
from harness.ratchet import compare_passlist, load_baseline, promote_passlist
from harness.registry import BugRecord, RunContext, SuiteResult, SuiteSpec

BASELINE_NAME = "conformance"
FIXTURES_DIR = pathlib.Path(__file__).resolve().parent.parent / "fixtures" / "conformance"

# Serializes the current DOM in canonical html5lib tree-dump format.
HTML5LIB_SERIALIZER_JS = r"""
(() => {
  function serNode(node, depth, out) {
    const pad = '  '.repeat(depth);
    if (node.nodeType === 10) {
      out.push(`| ${pad}<!DOCTYPE ${node.name}>`);
      return;
    }
    if (node.nodeType === 8) {
      out.push(`| ${pad}<!-- ${node.nodeValue} -->`);
      return;
    }
    if (node.nodeType === 3) {
      out.push(`| ${pad}"${node.nodeValue}"`);
      return;
    }
    if (node.nodeType === 1) {
      const ns = node.namespaceURI || '';
      const tag = ns.includes('svg') ? `svg ${node.tagName}` :
                  ns.includes('MathML') ? `math ${node.tagName.toLowerCase()}` :
                  node.tagName.toLowerCase();
      out.push(`| ${pad}<${tag}>`);
      const attrs = Array.from(node.attributes || []).sort((a, b) => a.name.localeCompare(b.name));
      for (const a of attrs) {
        out.push(`| ${pad}  ${a.name}="${a.value}"`);
      }
      if (tag === 'template' && node.content) {
        out.push(`| ${pad}  content`);
        for (const ch of node.content.childNodes) serNode(ch, depth + 2, out);
        return;
      }
      for (const ch of node.childNodes) serNode(ch, depth + 1, out);
    }
  }
  const out = [];
  for (const ch of document.childNodes) serNode(ch, 0, out);
  return out.join('\n');
})()
"""


@dataclass(frozen=True)
class Html5libCase:
    index: int
    data: str
    expected_tree: str
    fragment_context: str | None = None


def parse_html5lib_dat(text: str) -> list[Html5libCase]:
    """Parse html5lib-tests `.dat` tree-construction format."""
    cases: list[Html5libCase] = []
    blocks = text.split("\n#data\n")
    for raw in blocks:
        chunk = raw
        if chunk.startswith("#data\n"):
            chunk = chunk[len("#data\n"):]
        if not chunk.strip():
            continue
        sections: dict[str, list[str]] = {}
        cur_key = "data"
        sections[cur_key] = []
        for line in chunk.splitlines():
            if line in ("#errors", "#new-errors", "#document", "#document-fragment", "#script-on", "#script-off"):
                cur_key = line[1:]
                sections.setdefault(cur_key, [])
                continue
            sections.setdefault(cur_key, []).append(line)
        data = "\n".join(sections.get("data", []))
        doc_lines = [ln for ln in sections.get("document", []) if ln.strip() != ""]
        if not doc_lines:
            continue
        frag_ctx = "\n".join(sections.get("document-fragment", [])).strip() or None
        cases.append(Html5libCase(index=len(cases) + 1, data=data, expected_tree="\n".join(doc_lines), fragment_context=frag_ctx))
    return cases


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


def _eval_raw(odin: pathlib.Path, env: dict[str, str], sess: str, expr: str, timeout: int = 30) -> tuple[str, str]:
    try:
        proc = subprocess.run([str(odin), "--session", sess, "eval", expr], capture_output=True, text=True, env=env, timeout=timeout)
    except subprocess.TimeoutExpired:
        return ("TIMEOUT", "timed out")
    if proc.returncode != 0:
        return ("CRASH", (proc.stdout + proc.stderr).strip()[:240])
    return ("OK", proc.stdout.strip())


def _decode_eval_json(raw: str):
    val = json.loads(raw)
    if isinstance(val, str) and val.startswith(("{", "[")):
        return json.loads(val)
    return val


def _run_ecmascript(odin: pathlib.Path, env: dict[str, str], sess: str, base_url: str, results: dict[str, str], notes: dict[str, str]) -> None:
    cases = json.loads((FIXTURES_DIR / "ecmascript_core.json").read_text(encoding="utf-8"))
    runner_js = (
        "(async () => {"
        f"  const cases = {json.dumps(cases)};"
        "  const out = [];"
        "  for (const c of cases) {"
        "    try {"
        "      let v = eval(c.expr);"
        "      if (c.async && v && typeof v.then === 'function') v = await v;"
        "      const ok = JSON.stringify(v) === JSON.stringify(c.expect);"
        "      out.push({ id: c.id, status: ok ? 'PASS' : 'FAIL', detail: ok ? '' : `got ${JSON.stringify(v)} expected ${JSON.stringify(c.expect)}` });"
        "    } catch (e) {"
        "      out.push({ id: c.id, status: 'FAIL', detail: (e && e.name ? e.name + ': ' : '') + (e && e.message ? e.message : String(e)) });"
        "    }"
        "  }"
        "  return JSON.stringify(out);"
        "})()"
    )
    subprocess.run([str(odin), "--session", sess, "open", base_url + "blank.html"], capture_output=True, env=env, timeout=30)
    st, raw = _eval_raw(odin, env, sess, runner_js, timeout=60)
    if st != "OK":
        for c in cases:
            tid = f"ecmascript/{c['id']}"
            results[tid] = st
            notes[tid] = raw
        return
    try:
        items = _decode_eval_json(raw)
        for it in items:
            tid = f"ecmascript/{it['id']}"
            results[tid] = it["status"]
            if it.get("detail"):
                notes[tid] = it["detail"]
    except (json.JSONDecodeError, TypeError, KeyError) as exc:
        for c in cases:
            results[f"ecmascript/{c['id']}"] = "FAIL"
            notes[f"ecmascript/{c['id']}"] = f"bad runner output: {exc} raw={raw[:160]}"


def _run_wasm(odin: pathlib.Path, env: dict[str, str], sess: str, base_url: str, results: dict[str, str], notes: dict[str, str]) -> None:
    cases = build_wasm_cases()
    payload = [
        {"id": c.id, "kind": c.kind, "b64": c.wasm_b64, "export": c.export, "args": list(c.args), "expect": c.expect}
        for c in cases
    ]
    runner_js = (
        "(async () => {"
        f"  const cases = {json.dumps(payload)};"
        "  const b2u = s => Uint8Array.from(atob(s), ch => ch.charCodeAt(0));"
        "  const out = [];"
        "  for (const c of cases) {"
        "    try {"
        "      const bytes = b2u(c.b64);"
        "      if (c.kind === 'invalid') {"
        "        const valid = WebAssembly.validate(bytes);"
        "        out.push({ id: c.id, status: !valid ? 'PASS' : 'FAIL', detail: valid ? 'accepted invalid module' : '' });"
        "        continue;"
        "      }"
        "      const mod = await WebAssembly.instantiate(bytes, {});"
        "      const fn = mod.instance.exports[c.export];"
        "      if (c.kind === 'trap') {"
        "        let trapped = false;"
        "        try { fn(...c.args); } catch (e) { trapped = true; }"
        "        out.push({ id: c.id, status: trapped ? 'PASS' : 'FAIL', detail: trapped ? '' : 'expected trap' });"
        "      } else {"
        "        const got = fn(...c.args);"
        "        const ok = JSON.stringify(got) === JSON.stringify(c.expect);"
        "        out.push({ id: c.id, status: ok ? 'PASS' : 'FAIL', detail: ok ? '' : `got ${JSON.stringify(got)} expected ${JSON.stringify(c.expect)}` });"
        "      }"
        "    } catch (e) {"
        "      out.push({ id: c.id, status: 'FAIL', detail: String(e) });"
        "    }"
        "  }"
        "  return JSON.stringify(out);"
        "})()"
    )
    subprocess.run([str(odin), "--session", sess, "open", base_url + "blank.html"], capture_output=True, env=env, timeout=30)
    st, raw = _eval_raw(odin, env, sess, runner_js, timeout=60)
    if st != "OK":
        for c in cases:
            results[f"wasm/{c.id}"] = st
            notes[f"wasm/{c.id}"] = raw
        return
    try:
        items = _decode_eval_json(raw)
        for it in items:
            tid = f"wasm/{it['id']}"
            results[tid] = it["status"]
            if it.get("detail"):
                notes[tid] = it["detail"]
    except (json.JSONDecodeError, TypeError, KeyError) as exc:
        for c in cases:
            results[f"wasm/{c.id}"] = "FAIL"
            notes[f"wasm/{c.id}"] = f"bad runner output: {exc} raw={raw[:160]}"


def _run_html5lib(
    odin: pathlib.Path,
    env: dict[str, str],
    sess: str,
    site: pathlib.Path,
    base_url: str,
    results: dict[str, str],
    notes: dict[str, str],
    *,
    max_cases: int | None = None,
) -> None:
    dat_files = [FIXTURES_DIR / "html5lib_core.dat"]
    ext_dir = pathlib.Path(__file__).resolve().parent.parent.parent / ".harness-cache" / "corpora" / "html5lib-tests" / "tree-construction"
    if ext_dir.is_dir():
        dat_files.extend(sorted(ext_dir.glob("*.dat"))[:4])

    hdir = site / "h5"
    hdir.mkdir(exist_ok=True)
    for dat_path in dat_files:
        prefix = "html5lib/core" if dat_path.parent == FIXTURES_DIR else f"html5lib/{dat_path.stem}"
        cases = parse_html5lib_dat(dat_path.read_text(encoding="utf-8", errors="replace"))
        if max_cases is not None:
            cases = cases[:max_cases]
        for c in cases:
            if c.fragment_context:
                continue
            tid = f"{prefix}/{c.index:03d}"
            fname = f"{dat_path.stem}_{c.index:03d}.html"
            (hdir / fname).write_text(c.data, encoding="utf-8")
            proc = subprocess.run([str(odin), "--session", sess, "open", f"{base_url}h5/{fname}"], capture_output=True, text=True, env=env, timeout=15)
            if proc.returncode != 0:
                results[tid] = "CRASH"
                notes[tid] = (proc.stdout + proc.stderr).strip()[:200]
                continue
            st, raw = _eval_raw(odin, env, sess, HTML5LIB_SERIALIZER_JS, timeout=15)
            if st != "OK":
                results[tid] = st
                notes[tid] = raw
                continue
            try:
                got_tree = _decode_eval_json(raw) if raw.startswith('"') else raw
            except json.JSONDecodeError:
                got_tree = raw
            if got_tree.strip() == c.expected_tree.strip():
                results[tid] = "PASS"
            else:
                results[tid] = "FAIL"
                notes[tid] = f"got={got_tree.splitlines()[:4]} want={c.expected_tree.splitlines()[:4]}"


def _run_wpt(odin: pathlib.Path, env: dict[str, str], sess: str, base_url: str, results: dict[str, str], notes: dict[str, str]) -> None:
    subprocess.run([str(odin), "--session", sess, "open", base_url + "wpt_core.html"], capture_output=True, env=env, timeout=30)
    st, raw = _eval_raw(odin, env, sess, "window.__runWptCore()", timeout=60)
    if st != "OK":
        results["wpt/core_runner"] = st
        notes["wpt/core_runner"] = raw
        return
    try:
        items = _decode_eval_json(raw)
        for it in items:
            tid = f"wpt/{it['id']}"
            results[tid] = it["status"]
            if it.get("detail"):
                notes[tid] = it["detail"]
    except (json.JSONDecodeError, TypeError, KeyError) as exc:
        results["wpt/core_runner"] = "FAIL"
        notes["wpt/core_runner"] = f"bad runner output: {exc} raw={raw[:160]}"


def evaluate_conformance(
    actual: dict[str, str],
    notes: dict[str, str],
    baseline: dict | None,
    *,
    init_baseline: bool = False,
    ratchet: bool = False,
) -> tuple[str, str, list[str], list[str], list[BugRecord], dict[str, int]]:
    passed = sum(1 for v in actual.values() if v == "PASS")
    failed = sum(1 for v in actual.values() if v == "FAIL")
    crashed = sum(1 for v in actual.values() if v in ("CRASH", "TIMEOUT"))
    metrics = {"total": len(actual), "passed": passed, "failed": failed, "crashed": crashed}
    details: list[str] = []
    improvements: list[str] = []
    bugs: list[BugRecord] = []

    for tid, st in sorted(actual.items()):
        if st != "PASS":
            sev = "Critical" if st in ("CRASH", "TIMEOUT") else "Medium"
            sub = tid.split("/")[0]
            bugs.append(BugRecord(
                id=f"CONF-{tid.upper().replace('/', '-').replace('_', '-')}",
                title=f"Conformance {st}: {tid}",
                severity=sev,
                subsystem=f"conformance/{sub}",
                file_ref="harness/baselines/conformance.json",
                repro="python3 harness/verify.py --suite s08_conformance",
                observed=f"{st}: {notes.get(tid, '')[:240]}",
                expected="PASS",
            ))

    if baseline is None:
        if init_baseline:
            promote_passlist(BASELINE_NAME, actual, None)
            improvements.append(f"Initialized harness/baselines/conformance.json ({passed}/{len(actual)} PASS)")
            return ("PASS", f"Initialized conformance baseline: {passed}/{len(actual)} PASS ({failed} fail, {crashed} crash)", details, improvements, bugs, metrics)
        return ("FAIL", "Missing harness/baselines/conformance.json (run with --init-baseline)", details, improvements, bugs, metrics)

    base_results = dict(baseline.get("results", {}))
    cmp = compare_passlist(actual, base_results)
    for tid, was, now in cmp.regressions[:30]:
        details.append(f"REGRESSION {tid}: {was} -> {now} ({notes.get(tid, '')[:120]})")
    for tid, now in cmp.new_failures[:20]:
        details.append(f"NEW FAIL   {tid}: {now} ({notes.get(tid, '')[:120]})")
    for tid, was, now in cmp.improvements[:20]:
        improvements.append(f"{tid}: {was} -> {now}")
    for tid in cmp.new_passes[:20]:
        improvements.append(f"NEW PASS {tid}")

    if not cmp.ok:
        return ("FAIL", f"Conformance regressed: {len(cmp.regressions)} regression(s), {len(cmp.new_failures)} new failure(s) ({passed}/{len(actual)} PASS)", details, improvements, bugs, metrics)
    if cmp.improved and ratchet:
        promote_passlist(BASELINE_NAME, actual, base_results)
        improvements.append("Ratcheted harness/baselines/conformance.json forward")
    return ("PASS", f"{passed}/{len(actual)} PASS ({failed} known fail, {crashed} known crash, {len(cmp.improvements) + len(cmp.new_passes)} improved)", details, improvements, bugs, metrics)


def run(ctx: RunContext) -> SuiteResult:
    t0 = time.monotonic()
    odin = ctx.odin_bin
    if not odin.exists():
        return SuiteResult("s08_conformance", "FAIL", 0.0, f"Binary not found: {odin}")

    results: dict[str, str] = {}
    notes: dict[str, str] = {}
    with tempfile.TemporaryDirectory(prefix="odin-conf-") as td:
        tmp = pathlib.Path(td)
        site = tmp / "site"
        site.mkdir()
        (site / "blank.html").write_text("<!doctype html><title>Conf</title><body></body>", encoding="utf-8")
        (site / "wpt_core.html").write_text((FIXTURES_DIR / "wpt_core.html").read_text(encoding="utf-8"), encoding="utf-8")
        env = _odin_env(tmp)
        srv, port = _start_server(site)
        base_url = f"http://127.0.0.1:{port}/"
        sess = f"s08-{os.getpid()}"
        try:
            _run_ecmascript(odin, env, sess, base_url, results, notes)
            _run_wasm(odin, env, sess, base_url, results, notes)
            _run_wpt(odin, env, sess, base_url, results, notes)
            _run_html5lib(odin, env, sess, site, base_url, results, notes, max_cases=None if ctx.tier in ("C", "D") else 30)
        finally:
            subprocess.run([str(odin), "--session", sess, "quit"], capture_output=True, env=env, timeout=15)
            srv.shutdown()

    status, summary, details, improvements, bugs, metrics = evaluate_conformance(
        results,
        notes,
        load_baseline(BASELINE_NAME),
        init_baseline=ctx.init_baseline,
        ratchet=ctx.ratchet,
    )
    return SuiteResult("s08_conformance", status, time.monotonic() - t0, summary, metrics=metrics, improvements=improvements, bugs=bugs, details=details)


SUITE = SuiteSpec(
    id="s08_conformance",
    name="Standards conformance ratchet (ECMAScript, Wasm 3.0, html5lib, WPT)",
    tiers=("B", "C", "D"),
    description="Monotonic per-test passlist across built-in JS, Wasm 3.0, html5lib, and WPT core suites plus cached external corpora.",
    run=run,
)

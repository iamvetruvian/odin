"""Suite s09: WebDriver Classic + BiDi capability conformance ratchet.

Exercises real `odin driver` across multi-context lifecycle, nested iframes,
shadow DOM, pointer/keyboard actions, network interception, cookies, event
subscriptions, preload scripts, user prompts, viewport/timezone emulation,
print-to-PDF, and element screenshots. Monotonic baseline in
`harness/baselines/driver_compat.json`.
"""
from __future__ import annotations

import base64
import functools
import http.server
import json
import os
import pathlib
import re
import subprocess
import tempfile
import threading
import time

from harness.ratchet import compare_passlist, load_baseline, promote_passlist
from harness.registry import BugRecord, RunContext, SuiteResult, SuiteSpec
from harness.suites.s04_linux_e2e import _SimpleWS, _free_port, _odin_env, _http_raw

BASELINE_NAME = "driver_compat"

DRIVER_HTML = """<!doctype html><meta charset="utf-8"><title>Driver Compat</title>
<body>
  <input id="inp" type="text">
  <button id="btn" onclick="document.getElementById('out').textContent='clicked:' + document.getElementById('inp').value">Go</button>
  <button id="lblbtn" aria-label="Save file">S</button>
  <table id="tbl"><caption>Scores</caption><tr><th id="hdr" scope="col">Team</th></tr></table>
  <div id="dblbox" style="width:60px;height:30px">dbl</div>
  <p id="out">idle</p>
  <div id="shost"></div>
  <iframe id="sub" src="/frame.html"></iframe>
  <script>
    const sr = document.getElementById('shost').attachShadow({ mode: 'open' });
    sr.innerHTML = '<span id="sval">shadow-ok</span>';
    window.__dbl = 0;
    document.getElementById('dblbox').addEventListener('dblclick', () => { window.__dbl++; });
  </script>
</body>
"""
FRAME_HTML = "<!doctype html><meta charset='utf-8'><title>SubFrame</title><body><p id='fmsg'>inside-frame</p></body>"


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


def run(ctx: RunContext) -> SuiteResult:
    t0 = time.monotonic()
    odin = ctx.odin_bin
    if not odin.exists():
        return SuiteResult("s09_driver_compat", "FAIL", 0.0, f"Binary not found: {odin}")

    results: dict[str, str] = {}
    notes: dict[str, str] = {}

    def check(cap_id: str, fn) -> None:
        try:
            fn()
            results[cap_id] = "PASS"
        except Exception as exc:
            results[cap_id] = "FAIL"
            notes[cap_id] = str(exc)[:240]

    with tempfile.TemporaryDirectory(prefix="odin-drv-compat-") as td:
        tmp = pathlib.Path(td)
        site = tmp / "site"
        site.mkdir()
        (site / "index.html").write_text(DRIVER_HTML, encoding="utf-8")
        (site / "frame.html").write_text(FRAME_HTML, encoding="utf-8")
        (site / "api.json").write_text('{"ok":true}', encoding="utf-8")
        srv, port = _start_server(site)
        base_url = f"http://127.0.0.1:{port}/"
        env = _odin_env(tmp)
        want_port = _free_port()
        drv = subprocess.Popen([str(odin), "driver", str(want_port)], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, env=env)
        try:
            assert drv.stdout is not None
            banner = drv.stdout.readline().strip()
            m = re.search(r"http://127\.0\.0\.1:(\d+)", banner)
            if not m:
                return SuiteResult("s09_driver_compat", "FAIL", time.monotonic() - t0, f"Unexpected driver banner: {banner!r}")
            dport = int(m.group(1))

            ws = _SimpleWS(dport, "/session")
            try:
                ws.call("session.new", {"capabilities": {"alwaysMatch": {"unhandledPromptBehavior": {"alert": "ignore"}}}})
                tree = ws.call("browsingContext.getTree")
                ctx_id = tree["contexts"][0]["context"]

                # Preload script before navigation
                check("bidi/script.addPreloadScript", lambda: (
                    ws.call("script.addPreloadScript", {"functionDeclaration": "() => { window.__preloaded = 123; }"}),
                ))

                # Event subscription
                check("bidi/session.subscribe", lambda: (
                    ws.call("session.subscribe", {"events": ["log.entryAdded", "browsingContext.load"]}),
                ))

                # Viewport + timezone emulation
                check("bidi/browsingContext.setViewport", lambda: (
                    ws.call("browsingContext.setViewport", {"context": ctx_id, "viewport": {"width": 900, "height": 640}}),
                ))
                check("bidi/emulation.setTimezoneOverride", lambda: (
                    ws.call("emulation.setTimezoneOverride", {"timezone": "America/New_York", "contexts": [ctx_id]}),
                ))

                # Navigate & verify preload ran
                ws.call("browsingContext.navigate", {"context": ctx_id, "url": base_url, "wait": "complete"})
                check("bidi/preload.executed", lambda: (
                    _must_eq(ws.call("script.evaluate", {"expression": "window.__preloaded", "target": {"context": ctx_id}, "awaitPromise": False})["result"]["value"], 123),
                ))

                # Nested iframe traversal
                def _check_iframe():
                    t = ws.call("browsingContext.getTree", {"root": ctx_id})
                    kids = t["contexts"][0].get("children") or []
                    assert len(kids) >= 1, "no child iframe context"
                    fc = kids[0]["context"]
                    ev = ws.call("script.evaluate", {"expression": "document.getElementById('fmsg').textContent", "target": {"context": fc}, "awaitPromise": False})
                    _must_eq(ev["result"]["value"], "inside-frame")
                check("bidi/iframe.nested_eval", _check_iframe)

                # Cookies CRUD
                def _check_cookies():
                    ws.call("storage.setCookie", {"cookie": {"name": "drv_k", "value": {"type": "string", "value": "drv_v"}, "domain": "127.0.0.1", "path": "/"}})
                    got = ws.call("storage.getCookies", {"filter": {"name": "drv_k"}})
                    assert any(c["name"] == "drv_k" and c["value"]["value"] == "drv_v" for c in got.get("cookies", []))
                    ws.call("storage.deleteCookies", {"filter": {"name": "drv_k"}})
                check("bidi/storage.cookies_crud", _check_cookies)

                # Print to PDF
                def _check_print():
                    pr = ws.call("browsingContext.print", {"context": ctx_id})
                    pdf = base64.b64decode(pr["data"])
                    assert pdf.startswith(b"%PDF-1.")
                check("bidi/browsingContext.print", _check_print)

                # Keyboard/pointer release actions
                check("bidi/input.releaseActions", lambda: ws.call("input.releaseActions", {"context": ctx_id}))

                # Network intercept add/remove
                def _check_intercept():
                    res = ws.call("network.addIntercept", {"phases": ["beforeRequestSent"], "urlPatterns": [{"type": "pattern", "hostname": "127.0.0.1"}]})
                    iid = res["intercept"]
                    ws.call("network.removeIntercept", {"intercept": iid})
                check("bidi/network.intercept_lifecycle", _check_intercept)

                # Multi-context create / activate / close
                def _check_tabs():
                    created = ws.call("browsingContext.create", {"type": "tab"})
                    c2 = created["context"]
                    ws.call("browsingContext.activate", {"context": c2})
                    ws.call("browsingContext.close", {"context": c2})
                check("bidi/browsingContext.tab_lifecycle", _check_tabs)

                # User prompt handling
                def _check_prompt():
                    ws.send_json("script.evaluate", {"expression": "alert('hi')", "target": {"context": ctx_id}, "awaitPromise": False})
                    time.sleep(0.2)
                    ws.call("browsingContext.handleUserPrompt", {"context": ctx_id, "accept": True})
                check("bidi/browsingContext.handleUserPrompt", _check_prompt)

                ws.call("session.end")
            finally:
                ws.close()

            # Classic Shadow DOM + element screenshot + actions
            st, body = _http_raw(dport, "POST", "/session", {}, json.dumps({"capabilities": {"alwaysMatch": {"browserName": "odin"}}}))
            if st == 200:
                sid = json.loads(body)["value"]["sessionId"]
                try:
                    _http_raw(dport, "POST", f"/session/{sid}/url", {}, json.dumps({"url": base_url}))

                    def _check_shadow():
                        s1, b1 = _http_raw(dport, "POST", f"/session/{sid}/element", {}, json.dumps({"using": "css selector", "value": "#shost"}))
                        assert s1 == 200
                        eid = next(iter(json.loads(b1)["value"].values()))
                        s2, b2 = _http_raw(dport, "GET", f"/session/{sid}/element/{eid}/shadow", {})
                        assert s2 == 200
                        shid = next(iter(json.loads(b2)["value"].values()))
                        s3, b3 = _http_raw(dport, "POST", f"/session/{sid}/shadow/{shid}/element", {}, json.dumps({"using": "css selector", "value": "#sval"}))
                        assert s3 == 200
                        veid = next(iter(json.loads(b3)["value"].values()))
                        s4, b4 = _http_raw(dport, "GET", f"/session/{sid}/element/{veid}/text", {})
                        assert s4 == 200 and json.loads(b4)["value"] == "shadow-ok"
                    check("classic/shadow_dom_text", _check_shadow)

                    def _check_el_shot():
                        s1, b1 = _http_raw(dport, "POST", f"/session/{sid}/element", {}, json.dumps({"using": "css selector", "value": "#btn"}))
                        assert s1 == 200
                        eid = next(iter(json.loads(b1)["value"].values()))
                        s2, b2 = _http_raw(dport, "GET", f"/session/{sid}/element/{eid}/screenshot", {})
                        assert s2 == 200 and base64.b64decode(json.loads(b2)["value"]).startswith(b"\x89PNG\r\n\x1a\n")
                    check("classic/element_screenshot", _check_el_shot)

                    def _check_actions():
                        acts = {
                            "actions": [{
                                "type": "key", "id": "kb",
                                "actions": [{"type": "keyDown", "value": "a"}, {"type": "keyUp", "value": "a"}],
                            }]
                        }
                        s1, _ = _http_raw(dport, "POST", f"/session/{sid}/actions", {}, json.dumps(acts))
                        assert s1 == 200
                        s2, _ = _http_raw(dport, "DELETE", f"/session/{sid}/actions", {})
                        assert s2 == 200
                    check("classic/actions_key", _check_actions)

                    def _check_role_label():
                        s1, b1 = _http_raw(dport, "POST", f"/session/{sid}/element", {}, json.dumps({"using": "css selector", "value": "#lblbtn"}))
                        assert s1 == 200
                        btn_id = next(iter(json.loads(b1)["value"].values()))
                        sr1, br1 = _http_raw(dport, "GET", f"/session/{sid}/element/{btn_id}/computedrole", {})
                        sl1, bl1 = _http_raw(dport, "GET", f"/session/{sid}/element/{btn_id}/computedlabel", {})
                        assert sr1 == 200 and json.loads(br1)["value"] == "button", f"btn role={br1}"
                        assert sl1 == 200 and json.loads(bl1)["value"] == "Save file", f"btn label={bl1}"
                        s2, b2 = _http_raw(dport, "POST", f"/session/{sid}/element", {}, json.dumps({"using": "css selector", "value": "#hdr"}))
                        assert s2 == 200
                        hdr_id = next(iter(json.loads(b2)["value"].values()))
                        sr2, br2 = _http_raw(dport, "GET", f"/session/{sid}/element/{hdr_id}/computedrole", {})
                        assert sr2 == 200 and json.loads(br2)["value"] == "columnheader", f"hdr role={br2}"
                        s3, b3 = _http_raw(dport, "POST", f"/session/{sid}/element", {}, json.dumps({"using": "css selector", "value": "#tbl"}))
                        assert s3 == 200
                        tbl_id = next(iter(json.loads(b3)["value"].values()))
                        sl3, bl3 = _http_raw(dport, "GET", f"/session/{sid}/element/{tbl_id}/computedlabel", {})
                        assert sl3 == 200 and json.loads(bl3)["value"] == "Scores", f"tbl label={bl3}"
                    check("classic/computed_role_and_label", _check_role_label)

                    def _check_double_click():
                        s0, b0 = _http_raw(dport, "POST", f"/session/{sid}/execute/sync", {}, json.dumps({"script": "window.__dbl = 0; const r = document.getElementById('dblbox').getBoundingClientRect(); return [Math.round(r.left + r.width / 2), Math.round(r.top + r.height / 2)];", "args": []}))
                        assert s0 == 200
                        cx, cy = json.loads(b0)["value"]
                        click_acts = {"actions": [{"type": "pointer", "id": "m1", "actions": [
                            {"type": "pointerMove", "x": cx, "y": cy},
                            {"type": "pointerDown", "button": 0},
                            {"type": "pointerUp", "button": 0},
                        ]}]}
                        s1, _ = _http_raw(dport, "POST", f"/session/{sid}/actions", {}, json.dumps(click_acts))
                        s2, _ = _http_raw(dport, "POST", f"/session/{sid}/actions", {}, json.dumps(click_acts))
                        assert s1 == 200 and s2 == 200
                        s3, b3 = _http_raw(dport, "POST", f"/session/{sid}/execute/sync", {}, json.dumps({"script": "return window.__dbl", "args": []}))
                        assert s3 == 200 and json.loads(b3)["value"] >= 1, f"dbl={b3}"
                    check("classic/double_click_separate_commands", _check_double_click)

                    def _check_touch_action():
                        s0, b0 = _http_raw(dport, "POST", f"/session/{sid}/execute/sync", {}, json.dumps({"script": "const r = document.getElementById('dblbox').getBoundingClientRect(); return [Math.round(r.left + 10), Math.round(r.top + 10)];", "args": []}))
                        assert s0 == 200
                        tx, ty = json.loads(b0)["value"]
                        acts = {"actions": [{"type": "pointer", "id": "f1", "parameters": {"pointerType": "touch"}, "actions": [
                            {"type": "pointerMove", "x": tx, "y": ty},
                            {"type": "pointerDown", "button": 0},
                            {"type": "pointerUp", "button": 0},
                        ]}]}
                        s1, b1 = _http_raw(dport, "POST", f"/session/{sid}/actions", {}, json.dumps(acts))
                        assert s1 == 200, f"touch action status={s1} body={b1}"
                        _http_raw(dport, "DELETE", f"/session/{sid}/actions", {})
                    check("classic/touch_pointer_action", _check_touch_action)
                finally:
                    _http_raw(dport, "DELETE", f"/session/{sid}", {})
        finally:
            drv.terminate()
            try:
                drv.wait(timeout=10)
            except subprocess.TimeoutExpired:
                drv.kill()
                drv.wait(timeout=5)
            srv.shutdown()

    passed = sum(1 for v in results.values() if v == "PASS")
    bugs = [
        BugRecord(
            id=f"DRV-{tid.upper().replace('/', '-').replace('.', '-')}",
            title=f"WebDriver capability {tid} failed",
            severity="Medium",
            subsystem="driver",
            file_ref="driver/",
            repro="python3 harness/verify.py --suite s09_driver_compat",
            observed=notes.get(tid, "FAIL"),
            expected="PASS",
        )
        for tid, st in sorted(results.items()) if st != "PASS"
    ]
    baseline = load_baseline(BASELINE_NAME)
    details = [f"{st:<5} {tid}" + (f" ({notes[tid]})" if tid in notes else "") for tid, st in sorted(results.items())]
    improvements: list[str] = []

    if baseline is None:
        if ctx.init_baseline:
            promote_passlist(BASELINE_NAME, results, None)
            return SuiteResult("s09_driver_compat", "PASS", time.monotonic() - t0, f"Initialized driver_compat baseline ({passed}/{len(results)} PASS)", metrics={"passed": passed, "total": len(results)}, improvements=["Created harness/baselines/driver_compat.json"], bugs=bugs, details=details)
        return SuiteResult("s09_driver_compat", "FAIL", time.monotonic() - t0, "Missing harness/baselines/driver_compat.json (run with --init-baseline)", bugs=bugs, details=details)

    base_results = dict(baseline.get("results", {}))
    cmp = compare_passlist(results, base_results)
    if not cmp.ok:
        return SuiteResult("s09_driver_compat", "FAIL", time.monotonic() - t0, f"Driver compat regressed: {len(cmp.regressions)} regression(s), {len(cmp.new_failures)} new failure(s)", metrics={"passed": passed, "total": len(results)}, bugs=bugs, details=details)
    if cmp.improved and ctx.ratchet:
        promote_passlist(BASELINE_NAME, results, base_results)
        improvements.append("Ratcheted harness/baselines/driver_compat.json forward")
    return SuiteResult("s09_driver_compat", "PASS", time.monotonic() - t0, f"{passed}/{len(results)} driver capabilities PASS", metrics={"passed": passed, "total": len(results)}, improvements=improvements, bugs=bugs, details=details)


def _must_eq(got, want) -> None:
    if got != want:
        raise AssertionError(f"got {got!r}, expected {want!r}")


SUITE = SuiteSpec(
    id="s09_driver_compat",
    name="WebDriver Classic + BiDi capability conformance ratchet",
    tiers=("B", "C", "D"),
    description="Tests real `odin driver` across iframes, shadow DOM, actions, intercepts, cookies, preloads, prompts, emulation, print, and tabs.",
    run=run,
)

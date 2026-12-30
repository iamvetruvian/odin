"""Suite s10: Bundled-font visual reftests & pixel golden suite (320x240).

Uses our spec-built `OdinTestFont` (`ahem_minimal.ttf`) served via `@font-face`
and our pure-Python PNG diff engine (`harness/png_diff.py`) so visual checks
are 100% OS-font-independent and catch 1-pixel regressions.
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

from harness.fixtures.visual.cases import build_goldens, build_reftests
from harness.png_diff import decode_png, diff_images, write_diff_artifacts
from harness.registry import BugRecord, RunContext, SuiteResult, SuiteSpec

REPO_ROOT = pathlib.Path(__file__).resolve().parent.parent.parent
FONT_PATH = pathlib.Path(__file__).resolve().parent.parent / "fixtures" / "visual" / "ahem_minimal.ttf"
GOLDEN_DIR = pathlib.Path(__file__).resolve().parent.parent / "baselines" / "visual_goldens"
GOLDEN_MANIFEST = pathlib.Path(__file__).resolve().parent.parent / "baselines" / "visual_goldens.json"
OUT_DIR = pathlib.Path(__file__).resolve().parent.parent / "out" / "visual"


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


def _render_png(odin: pathlib.Path, env: dict[str, str], sess: str, url: str, out_png: pathlib.Path) -> bytes:
    proc = subprocess.run(
        [str(odin), "--session", sess, "open", url, "then", "screenshot", str(out_png)],
        capture_output=True, text=True, env=env, timeout=30,
    )
    if proc.returncode != 0 or not out_png.exists():
        raise RuntimeError(f"screenshot failed rc={proc.returncode}: {(proc.stdout + proc.stderr)[:240]}")
    return out_png.read_bytes()


def run(ctx: RunContext) -> SuiteResult:
    t0 = time.monotonic()
    odin = ctx.odin_bin
    if not odin.exists():
        return SuiteResult("s10_visual_reftest", "FAIL", 0.0, f"Binary not found: {odin}")
    if not FONT_PATH.exists():
        return SuiteResult("s10_visual_reftest", "FAIL", 0.0, f"Missing bundled test font: {FONT_PATH} (run make_test_font.py)")

    reftests = build_reftests()
    goldens = build_goldens()
    manifest = json.loads(GOLDEN_MANIFEST.read_text(encoding="utf-8")) if GOLDEN_MANIFEST.exists() else None
    new_hashes: dict[str, str] = dict((manifest or {}).get("hashes", {}))

    passed = 0
    failed = 0
    details: list[str] = []
    improvements: list[str] = []
    bugs: list[BugRecord] = []

    with tempfile.TemporaryDirectory(prefix="odin-vis-") as td:
        tmp = pathlib.Path(td)
        site = tmp / "site"
        (site / "fonts").mkdir(parents=True)
        (site / "fonts" / "ahem_minimal.ttf").write_bytes(FONT_PATH.read_bytes())
        for rc in reftests:
            (site / f"rt_{rc.name}_test.html").write_text(rc.test_html, encoding="utf-8")
            (site / f"rt_{rc.name}_ref.html").write_text(rc.ref_html, encoding="utf-8")
        for gc in goldens:
            (site / f"g_{gc.name}.html").write_text(gc.html, encoding="utf-8")

        env = _odin_env(tmp)
        srv, port = _start_server(site)
        base_url = f"http://127.0.0.1:{port}/"
        light_sess = f"s10-l-{os.getpid()}"
        dark_sess = f"s10-d-{os.getpid()}"
        try:
            subprocess.run([str(odin), "--session", light_sess, "--size", "320x240", "open", base_url + "rt_flex_align_gap_ref.html"], capture_output=True, env=env, timeout=30)
            subprocess.run([str(odin), "--session", dark_sess, "--size", "320x240", "--dark", "open", base_url + "g_golden_dark_scheme.html"], capture_output=True, env=env, timeout=30)

            # 1. WPT-style reftests (test vs ref)
            for rc in reftests:
                t_png = _render_png(odin, env, light_sess, f"{base_url}rt_{rc.name}_test.html", tmp / f"{rc.name}_t.png")
                r_png = _render_png(odin, env, light_sess, f"{base_url}rt_{rc.name}_ref.html", tmp / f"{rc.name}_r.png")
                t_img, r_img = decode_png(t_png), decode_png(r_png)
                diff, diff_img = diff_images(t_img, r_img, channel_tolerance=rc.channel_tolerance)
                if diff.size_mismatch or diff.diff_pixels > rc.max_diff_pixels:
                    failed += 1
                    write_diff_artifacts(OUT_DIR, f"rt_{rc.name}", t_png, r_png, diff_img)
                    msg = f"diff_px={diff.diff_pixels} (limit {rc.max_diff_pixels}), max_delta={diff.max_channel_delta}, mae={diff.mean_abs_error:.3f}"
                    details.append(f"FAIL reftest/{rc.name}: {msg}")
                    bugs.append(BugRecord(
                        id=f"VIS-REFTEST-{rc.name.upper()}",
                        title=f"Visual reftest `{rc.name}` mismatch",
                        severity="Medium",
                        subsystem="layout-paint",
                        file_ref=f"harness/out/visual/rt_{rc.name}_diff.png",
                        repro="python3 harness/verify.py --suite s10_visual_reftest",
                        observed=msg,
                        expected=f"<= {rc.max_diff_pixels} pixels differing by > {rc.channel_tolerance}",
                    ))
                else:
                    passed += 1
                    details.append(f"OK   reftest/{rc.name} (diff_px={diff.diff_pixels}, max_delta={diff.max_channel_delta})")

            # 2. Pixel golden scenes
            for gc in goldens:
                sess = dark_sess if gc.dark else light_sess
                a_png = _render_png(odin, env, sess, f"{base_url}g_{gc.name}.html", tmp / f"{gc.name}.png")
                a_img = decode_png(a_png)
                g_path = GOLDEN_DIR / f"{gc.name}.png"
                if not g_path.exists():
                    if ctx.init_baseline:
                        GOLDEN_DIR.mkdir(parents=True, exist_ok=True)
                        g_path.write_bytes(a_png)
                        new_hashes[gc.name] = a_img.sha256()
                        passed += 1
                        improvements.append(f"Saved golden {g_path.name}")
                        details.append(f"NEW  golden/{gc.name}")
                    else:
                        failed += 1
                        details.append(f"FAIL golden/{gc.name}: missing baseline PNG (run with --init-baseline)")
                    continue
                e_png = g_path.read_bytes()
                e_img = decode_png(e_png)
                diff, diff_img = diff_images(a_img, e_img, channel_tolerance=gc.channel_tolerance)
                if diff.size_mismatch or diff.diff_pixels > gc.max_diff_pixels:
                    failed += 1
                    write_diff_artifacts(OUT_DIR, gc.name, a_png, e_png, diff_img)
                    msg = f"diff_px={diff.diff_pixels} (limit {gc.max_diff_pixels}), max_delta={diff.max_channel_delta}, mae={diff.mean_abs_error:.3f}"
                    details.append(f"FAIL golden/{gc.name}: {msg}")
                    bugs.append(BugRecord(
                        id=f"VIS-GOLDEN-{gc.name.upper()}",
                        title=f"Visual golden `{gc.name}` regressed",
                        severity="High",
                        subsystem="layout-paint",
                        file_ref=f"harness/out/visual/{gc.name}_diff.png",
                        repro="python3 harness/verify.py --suite s10_visual_reftest",
                        observed=msg,
                        expected=f"Pixel match with {g_path.relative_to(REPO_ROOT).as_posix()}",
                    ))
                else:
                    passed += 1
                    details.append(f"OK   golden/{gc.name} (diff_px={diff.diff_pixels})")
        finally:
            subprocess.run([str(odin), "--session", light_sess, "quit"], capture_output=True, env=env, timeout=15)
            subprocess.run([str(odin), "--session", dark_sess, "quit"], capture_output=True, env=env, timeout=15)
            srv.shutdown()

    if ctx.init_baseline and (not GOLDEN_MANIFEST.exists() or len(new_hashes) != len((manifest or {}).get("hashes", {}))):
        GOLDEN_MANIFEST.parent.mkdir(parents=True, exist_ok=True)
        GOLDEN_MANIFEST.write_text(json.dumps({"schema_version": 1, "size": "320x240", "hashes": dict(sorted(new_hashes.items()))}, indent=2) + "\n", encoding="utf-8")

    status = "PASS" if failed == 0 else "FAIL"
    return SuiteResult("s10_visual_reftest", status, time.monotonic() - t0, f"{passed} passed, {failed} failed ({len(reftests)} reftests, {len(goldens)} goldens)", metrics={"passed": passed, "failed": failed}, improvements=improvements, bugs=bugs, details=details)


SUITE = SuiteSpec(
    id="s10_visual_reftest",
    name="Bundled-font visual reftests & pixel goldens",
    tiers=("B", "C", "D"),
    description="Renders 14 WPT-style reftests and 6 golden scenes with bundled OdinTestFont and pure-Python PNG diff.",
    run=run,
)

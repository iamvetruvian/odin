"""Suite s14: SPEC-01 DevTools architecture, security, payload budgets, and Xvfb lifecycle gates."""
from __future__ import annotations

import os
import pathlib
import re
import shutil
import subprocess
import tempfile
import time

from harness.registry import BugRecord, RunContext, SuiteResult, SuiteSpec

CORE_JS_BUDGET_BYTES = 35 * 1024       # 35,840 B
ELEMENTS_JS_BUDGET_BYTES = 28 * 1024   # 28,672 B
STYLES_JS_BUDGET_BYTES = 32 * 1024     # 32,768 B
LAYOUT_JS_BUDGET_BYTES = 12 * 1024     # 12,288 B
CSS_EDITORS_JS_BUDGET_BYTES = 28 * 1024  # 28,672 B
CONSOLE_JS_BUDGET_BYTES = 24 * 1024        # 24,576 B
OBJECT_VIEW_JS_BUDGET_BYTES = 10 * 1024    # 10,240 B
RESIDENT_JS_BUDGET_BYTES = 150 * 1024      # 153,600 B
COLD_OPEN_BUDGET_MS = 35.0
WARM_OPEN_BUDGET_MS = 15.0

REQUIRED_FILES = (
    "devtools/registry.blood",
    "devtools/prefs.blood",
    "devtools/router.blood",
    "devtools/domains/console.blood",
    "devtools/ui/core.blood",
    "devtools/ui/parts.blood",
    "devtools/ui/settings.blood",
    "devtools/ui/elements.blood",
    "devtools/ui/styles.blood",
    "devtools/ui/layout.blood",
    "devtools/ui/css_editors.blood",
    "devtools/ui/console.blood",
    "devtools/ui/object_view.blood",
    "devtools/ui/network.blood",
    "engine/css/diagnose.blood",
    "engine/page/devtools/router.blood",
    "engine/page/devtools/dom.blood",
    "engine/page/devtools/styles.blood",
    "engine/page/devtools/overlay.blood",
    "engine/page/devtools/console.blood",
)
RETIRED_FILES = (
    "ui/tools.blood",
    "browser/tools.blood",
    "engine/page/tools.blood",
)
FORBIDDEN_SINKS = (
    ("innerHTML", re.compile(r"\binnerHTML\b")),
    ("outerHTML", re.compile(r"\bouterHTML\b")),
    ("insertAdjacentHTML", re.compile(r"\binsertAdjacentHTML\b")),
    ("document.write", re.compile(r"\bdocument\.write\s*\(")),
    ("eval(", re.compile(r"(?<![.\w])eval\s*\(")),
)
FORBIDDEN_STYLE_SINKS = (
    ("cssText", re.compile(r"\.cssText\b")),
    ("insertRule", re.compile(r"\binsertRule\s*\(")),
)
SCRIPT_RE = re.compile(r"<script>(.*?)</script>", re.DOTALL)
RAW_STR_RE = re.compile(r'r##"(.*?)"##', re.DOTALL)
NEW_FN_RE = re.compile(r"\bnew\s+Function\s*\(")
ALLOWED_LOADER = "new Function('ctx', code)"
CAPS_EMPTY_RE = re.compile(r"\bcaps\s*:\s*\[\s*\]")
PROTO_VER_RE = re.compile(r"\bconst\s+TOOLS_PROTO_VER\s*:\s*u32\s*=\s*(\d+)")
DEVTOOLS_FMT_RE = re.compile(r"\bconst\s+DEVTOOLS_FORMAT\s*:\s*u8\s*=\s*(\d+)")
TIMING_RE = re.compile(r"devtools_open_ms=(cold|warm):([0-9]+(?:\.[0-9]+)?)")


def _extract_embedded_payload(rel: str, text: str) -> str:
    if rel.endswith("core.blood"):
        m = SCRIPT_RE.search(text)
        return m.group(1) if m else ""
    m = RAW_STR_RE.search(text)
    return m.group(1) if m else ""


def evaluate_devtools_static(repo_root: pathlib.Path) -> tuple[bool, list[str], list[BugRecord], dict[str, int]]:
    """Validate 2-root layout, caps: [], payload budgets, sink hygiene, and version constants."""
    details: list[str] = []
    errors: list[str] = []
    bugs: list[BugRecord] = []

    def fail(bug_id: str, title: str, file_ref: str, observed: str, expected: str) -> None:
        errors.append(f"{title}: {observed}")
        bugs.append(BugRecord(
            id=bug_id,
            title=title,
            severity="High",
            subsystem="devtools",
            file_ref=file_ref,
            repro="python3 harness/verify.py --suite s14_devtools",
            observed=observed,
            expected=expected,
        ))

    # 1. Two-root compliance & retired file removal
    for rel in REQUIRED_FILES:
        if not (repo_root / rel).is_file():
            fail("DT-MISSING-FILE", f"Missing required DevTools file {rel}", rel, "file absent", "file exists")
    for rel in RETIRED_FILES:
        if (repo_root / rel).exists():
            fail("DT-RETIRED-FILE", f"Retired monolithic file still exists: {rel}", rel, "file exists", "removed")

    # 2. Engine capability isolation
    pkg_path = repo_root / "engine/package.blood"
    if pkg_path.is_file():
        if not CAPS_EMPTY_RE.search(pkg_path.read_text(encoding="utf-8", errors="replace")):
            fail("DT-ENGINE-CAPS", "engine/package.blood must keep caps: []", "engine/package.blood", "caps != []", "caps: []")
    else:
        fail("DT-ENGINE-PKG", "Missing engine/package.blood", "engine/package.blood", "file absent", "caps: []")

    # 3. Payload budgets & 4. Forbidden DOM/XSS sinks across devtools/ui/*.blood
    core_js_bytes = 0
    elements_js_bytes = 0
    styles_js_bytes = 0
    layout_js_bytes = 0
    css_editors_js_bytes = 0
    console_js_bytes = 0
    object_view_js_bytes = 0
    resident_js_bytes = 0
    ui_dir = repo_root / "devtools/ui"
    if ui_dir.is_dir():
        for fpath in sorted(ui_dir.glob("*.blood")):
            rel = fpath.relative_to(repo_root).as_posix()
            text = fpath.read_text(encoding="utf-8", errors="replace")
            payload = _extract_embedded_payload(rel, text)
            pbytes = len(payload.encode("utf-8"))
            if rel == "devtools/ui/core.blood":
                core_js_bytes = pbytes
                resident_js_bytes += pbytes
            elif rel == "devtools/ui/elements.blood":
                elements_js_bytes = pbytes
                resident_js_bytes += pbytes
            elif rel == "devtools/ui/styles.blood":
                styles_js_bytes = pbytes
                resident_js_bytes += pbytes
            elif rel == "devtools/ui/layout.blood":
                layout_js_bytes = pbytes
            elif rel == "devtools/ui/css_editors.blood":
                css_editors_js_bytes = pbytes
            elif rel == "devtools/ui/console.blood":
                console_js_bytes = pbytes
                resident_js_bytes += pbytes
            elif rel == "devtools/ui/object_view.blood":
                object_view_js_bytes = pbytes
                resident_js_bytes += pbytes
            elif rel == "devtools/ui/network.blood":
                resident_js_bytes += pbytes
            for sink_name, pat in FORBIDDEN_SINKS:
                if pat.search(payload):
                    fail("DT-FORBIDDEN-SINK", f"Forbidden sink `{sink_name}` in {rel}", rel, f"matched {sink_name}", "textContent/createElementNS only")
            if rel in ("devtools/ui/console.blood", "devtools/ui/object_view.blood"):
                for sink_name, pat in FORBIDDEN_STYLE_SINKS:
                    if pat.search(payload):
                        fail("DT-UNSAFE-STYLE", f"Unsafe style sink `{sink_name}` in {rel}", rel, f"matched {sink_name}", "allowlisted style.setProperty only")
            fn_hits = NEW_FN_RE.findall(payload)
            if rel == "devtools/ui/core.blood":
                if len(fn_hits) > 1 or (fn_hits and ALLOWED_LOADER not in payload):
                    fail("DT-NEW-FUNCTION", "Unexpected `new Function` usage in core.blood", rel, f"{len(fn_hits)} hit(s)", f"single `{ALLOWED_LOADER}` loader")
            elif fn_hits:
                fail("DT-NEW-FUNCTION", f"Disallowed `new Function` in {rel}", rel, f"{len(fn_hits)} hit(s)", "no dynamic code execution")

    if core_js_bytes == 0 or core_js_bytes > CORE_JS_BUDGET_BYTES:
        fail("DT-CORE-BUDGET", "Core shell JS exceeds 35 KB budget", "devtools/ui/core.blood", f"{core_js_bytes} B", f"1..={CORE_JS_BUDGET_BYTES} B")
    if elements_js_bytes == 0 or elements_js_bytes > ELEMENTS_JS_BUDGET_BYTES:
        fail("DT-ELEMENTS-BUDGET", "Elements module JS exceeds 28 KB budget", "devtools/ui/elements.blood", f"{elements_js_bytes} B", f"1..={ELEMENTS_JS_BUDGET_BYTES} B")
    if styles_js_bytes == 0 or styles_js_bytes > STYLES_JS_BUDGET_BYTES:
        fail("DT-STYLES-BUDGET", "Styles module JS exceeds 32 KB budget", "devtools/ui/styles.blood", f"{styles_js_bytes} B", f"1..={STYLES_JS_BUDGET_BYTES} B")
    if layout_js_bytes == 0 or layout_js_bytes > LAYOUT_JS_BUDGET_BYTES:
        fail("DT-LAYOUT-BUDGET", "Layout module JS exceeds 12 KB budget", "devtools/ui/layout.blood", f"{layout_js_bytes} B", f"1..={LAYOUT_JS_BUDGET_BYTES} B")
    if css_editors_js_bytes == 0 or css_editors_js_bytes > CSS_EDITORS_JS_BUDGET_BYTES:
        fail("DT-CSS-EDITORS-BUDGET", "CSS editors module JS exceeds 28 KB budget", "devtools/ui/css_editors.blood", f"{css_editors_js_bytes} B", f"1..={CSS_EDITORS_JS_BUDGET_BYTES} B")
    if console_js_bytes == 0 or console_js_bytes > CONSOLE_JS_BUDGET_BYTES:
        fail("DT-CONSOLE-BUDGET", "Console module JS exceeds 24 KB budget", "devtools/ui/console.blood", f"{console_js_bytes} B", f"1..={CONSOLE_JS_BUDGET_BYTES} B")
    if object_view_js_bytes == 0 or object_view_js_bytes > OBJECT_VIEW_JS_BUDGET_BYTES:
        fail("DT-OBJVIEW-BUDGET", "Object view module JS exceeds 10 KB budget", "devtools/ui/object_view.blood", f"{object_view_js_bytes} B", f"1..={OBJECT_VIEW_JS_BUDGET_BYTES} B")
    if resident_js_bytes > RESIDENT_JS_BUDGET_BYTES:
        fail("DT-RESIDENT-BUDGET", "Everyday resident JS exceeds 150 KB budget", "devtools/ui/", f"{resident_js_bytes} B", f"<= {RESIDENT_JS_BUDGET_BYTES} B")

    # 4b. Legacy #marks / ToolsMark overlay path must stay retired
    iface_path = repo_root / "ui/interface.blood"
    if iface_path.is_file():
        iface_txt = iface_path.read_text(encoding="utf-8", errors="replace")
        for tok in ("tools_mark", "set_marks"):
            if tok in iface_txt:
                fail("DT-LEGACY-MARKS", f"Legacy overlay token `{tok}` found in ui/interface.blood", "ui/interface.blood", tok, "removed")
    shell_path = repo_root / "ui/shell.blood"
    if shell_path.is_file():
        shell_txt = shell_path.read_text(encoding="utf-8", errors="replace")
        if "ToolsMark" in shell_txt:
            fail("DT-LEGACY-MARKS", "Legacy overlay event `ToolsMark` found in ui/shell.blood", "ui/shell.blood", "ToolsMark", "removed")

    # 5. Version constants declared & matched
    proto_path = repo_root / "engine/page/protocol.blood"
    proto_ver = 0
    if proto_path.is_file():
        m = PROTO_VER_RE.search(proto_path.read_text(encoding="utf-8", errors="replace"))
        if m:
            proto_ver = int(m.group(1))
    if proto_ver <= 0:
        fail("DT-PROTO-VER", "TOOLS_PROTO_VER missing in engine/page/protocol.blood", "engine/page/protocol.blood", "missing", "const TOOLS_PROTO_VER: u32 = 1")

    prefs_path = repo_root / "devtools/prefs.blood"
    dt_fmt = 0
    if prefs_path.is_file():
        m = DEVTOOLS_FMT_RE.search(prefs_path.read_text(encoding="utf-8", errors="replace"))
        if m:
            dt_fmt = int(m.group(1))
    if dt_fmt <= 0:
        fail("DT-FMT-VER", "DEVTOOLS_FORMAT missing in devtools/prefs.blood", "devtools/prefs.blood", "missing", "const DEVTOOLS_FORMAT: u8 = 1")

    kept_path = repo_root / "profile/kept_tests.blood"
    if dt_fmt > 0 and kept_path.is_file():
        km = re.search(r"\bDEVTOOLS_FORMAT\s*==\s*(\d+)", kept_path.read_text(encoding="utf-8", errors="replace"))
        if not km or int(km.group(1)) != dt_fmt:
            fail("DT-FMT-KEPT", "DEVTOOLS_FORMAT mismatch or missing in profile/kept_tests.blood", "profile/kept_tests.blood", km.group(1) if km else "missing", f"DEVTOOLS_FORMAT == {dt_fmt}")

    details.append(
        f"core={core_js_bytes}/{CORE_JS_BUDGET_BYTES}, elements={elements_js_bytes}/{ELEMENTS_JS_BUDGET_BYTES}, "
        f"styles={styles_js_bytes}/{STYLES_JS_BUDGET_BYTES}, layout={layout_js_bytes}/{LAYOUT_JS_BUDGET_BYTES}, "
        f"css_editors={css_editors_js_bytes}/{CSS_EDITORS_JS_BUDGET_BYTES}, console={console_js_bytes}/{CONSOLE_JS_BUDGET_BYTES}, "
        f"object_view={object_view_js_bytes}/{OBJECT_VIEW_JS_BUDGET_BYTES}, resident={resident_js_bytes}/{RESIDENT_JS_BUDGET_BYTES}"
    )
    details.append(f"TOOLS_PROTO_VER={proto_ver}, DEVTOOLS_FORMAT={dt_fmt}")
    details.extend(errors)
    metrics = {
        "core_js_bytes": core_js_bytes,
        "elements_js_bytes": elements_js_bytes,
        "styles_js_bytes": styles_js_bytes,
        "layout_js_bytes": layout_js_bytes,
        "css_editors_js_bytes": css_editors_js_bytes,
        "console_js_bytes": console_js_bytes,
        "object_view_js_bytes": object_view_js_bytes,
        "resident_js_bytes": resident_js_bytes,
        "tools_proto_ver": proto_ver,
        "devtools_format": dt_fmt,
    }
    return (len(errors) == 0, details, bugs, metrics)


def _find_free_display() -> str:
    for n in range(95, 195):
        if not pathlib.Path(f"/tmp/.X{n}-lock").exists():
            return f":{n}"
    return ":199"


def _run_xvfb_lifecycle(ctx: RunContext) -> tuple[bool, list[str], list[BugRecord], dict[str, float]]:
    details: list[str] = []
    bugs: list[BugRecord] = []
    metrics: dict[str, float] = {}
    disp = _find_free_display()
    xvfb = subprocess.Popen(["Xvfb", disp, "-screen", "0", "1280x800x24", "-nolisten", "tcp"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        time.sleep(0.3)
        with tempfile.TemporaryDirectory(prefix="odin-dt-xvfb-") as td:
            tmp = pathlib.Path(td)
            env = dict(os.environ)
            env["DISPLAY"] = disp
            for k, sub in (("XDG_RUNTIME_DIR", "run"), ("XDG_DATA_HOME", "data"), ("XDG_CACHE_HOME", "cache"), ("XDG_CONFIG_HOME", "config")):
                p = tmp / sub
                p.mkdir(parents=True, exist_ok=True)
                p.chmod(0o700)
                env[k] = str(p)
            env["ODIN_DEVTOOLS_TIMING"] = "1"
            env["ODIN_DEVTOOLS_SELFTEST"] = "1"
            sess = f"dt-self-{os.getpid()}"
            proc = subprocess.run(
                [str(ctx.odin_bin), "--open-devtools", "--session", sess, "about:blank"],
                capture_output=True,
                text=True,
                env=env,
                timeout=30,
            )
            stderr = proc.stderr or ""
            for step in ("closed", "cold_open", "closed_after", "warm_open", "styles_inspect", "overlay_paint", "layout_overlay_paint", "console_eager", "console_eval", "overlay_clear", "teardown_done"):
                if f"devtools_selftest={step}" not in stderr:
                    bugs.append(BugRecord(
                        id=f"DT-SELFTEST-{step.upper()}",
                        title=f"DevTools Xvfb selftest missing step `{step}`",
                        severity="High",
                        subsystem="devtools",
                        file_ref="ui/shell.blood",
                        repro="ODIN_DEVTOOLS_TIMING=1 ODIN_DEVTOOLS_SELFTEST=1 ./odin --open-devtools about:blank",
                        observed=stderr[-300:] or f"exit={proc.returncode}",
                        expected=f"devtools_selftest={step} emitted on stderr",
                    ))
                    details.append(f"FAIL missing devtools_selftest={step}")
            for kind, ms_str in TIMING_RE.findall(stderr):
                ms = float(ms_str)
                metrics[f"devtools_{kind}_open_ms"] = round(ms, 2)
                budget = COLD_OPEN_BUDGET_MS if kind == "cold" else WARM_OPEN_BUDGET_MS
                details.append(f"INFO devtools_{kind}_open_ms={ms:.2f} (budget <= {budget:.1f} ms)")
            # Ensure zero orphan --page processes remain for this session
            time.sleep(0.2)
            orphans = 0
            for entry in pathlib.Path("/proc").iterdir():
                if not entry.name.isdigit():
                    continue
                try:
                    cmd = (entry / "cmdline").read_bytes().replace(b"\0", b" ").decode("utf-8", "replace")
                    if "--page" in cmd and sess in cmd:
                        orphans += 1
                except OSError:
                    continue
            metrics["devtools_orphan_pages"] = float(orphans)
            if orphans:
                bugs.append(BugRecord(
                    id="DT-ORPHAN-PAGES",
                    title=f"{orphans} orphan --page process(es) left after DevTools teardown",
                    severity="High",
                    subsystem="devtools",
                    file_ref="devtools/router.blood",
                    repro="python3 harness/verify.py --suite s14_devtools",
                    observed=f"{orphans} orphan(s)",
                    expected="0 orphan --page processes",
                ))
    finally:
        xvfb.terminate()
        try:
            xvfb.wait(timeout=5)
        except subprocess.TimeoutExpired:
            xvfb.kill()
    return (not bugs, details, bugs, metrics)


def run(ctx: RunContext) -> SuiteResult:
    t0 = time.monotonic()
    ok, details, bugs, metrics = evaluate_devtools_static(ctx.repo_root)
    extra_metrics: dict[str, float | int] = dict(metrics)
    if ok and ctx.tier in ("B", "C", "D") and shutil.which("Xvfb") and ctx.odin_bin.exists():
        x_ok, x_details, x_bugs, x_metrics = _run_xvfb_lifecycle(ctx)
        ok = ok and x_ok
        details.extend(x_details)
        bugs.extend(x_bugs)
        extra_metrics.update(x_metrics)
    elif ctx.tier in ("B", "C", "D"):
        details.append("SKIP Xvfb lifecycle gate (Xvfb or ./odin binary unavailable)")
    dur = time.monotonic() - t0
    summary = (
        f"core={metrics.get('core_js_bytes', 0)}B, "
        f"elements={metrics.get('elements_js_bytes', 0)}B, "
        f"resident={metrics.get('resident_js_bytes', 0)}B, "
        f"{len(bugs)} issue(s)"
    )
    return SuiteResult("s14_devtools", "PASS" if ok else "FAIL", dur, summary, metrics=extra_metrics, bugs=bugs, details=details)


SUITE = SuiteSpec(
    id="s14_devtools",
    name="DevTools architecture, security, payload & lifecycle gates",
    tiers=("A", "B", "C", "D"),
    description="Enforces 2-root layout, caps: [], core/resident JS budgets, textContent-only sinks, version constants, and Xvfb lifecycle.",
    run=run,
)

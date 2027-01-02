"""Suite s02: Blood typecheck and memory-safe chunked unit/integration/fuzz test suite."""
from __future__ import annotations

import pathlib
import re
import time

from harness.registry import BugRecord, RunContext, SuiteResult, SuiteSpec, allow_heavy, available_mem_gb, find_blood_bin, run_blood_cmd

OK_RE = re.compile(
    r"ok\s+listed=(\d+)\s+picked=(\d+)\s+executed=(\d+)\s+passed=(\d+)\s+failed=(\d+)\s+skipped=(\d+)\s+refused=(\d+)"
)
TEST_DECL_RE = re.compile(r'^test\s+"', re.MULTILINE)
PAGE_REF_RE = re.compile(r"\b(page\.Page|Page\.new|eval_text)\b")

NON_ENGINE_DIRS = ("access", "adblock", "agent", "browser", "desk", "devtools", "driver", "fido", "net", "plugin", "processes", "profile", "sound", "system", "ui", "user32", "vulkan", "window")

# Subsystems whose Blood tests reach `page.Page.new()` / `odin` (~10-12 GiB in Blood 0.0.25 `dispatch`).
HEAVY_DIRS = {"engine/web", "engine/page", "ui", "desk", "sound", "user32"}
HEAVY_INLINE_DIRS = {"engine/paint", "window"}
HEAVY_INLINE_FILES = {"net/local.blood", "net/login.blood", "net/net.blood"}
HEAVY_ROOT_TESTS = {"profile/databases_tests.blood", "profile/files_tests.blood", "profile/private_tests.blood", "adblock/quiet_tests.blood"}
LIGHT_JS_FILES = {
    "engine/js/parser_tests.blood",
    "engine/js/unicode_tests.blood",
    "engine/js/builtins_tests.blood",
    "engine/js/sort.blood",
}
SPLIT_SMALL_DIRS = {"engine/layout", "engine/paint", "engine/css", "engine/font", "net", "window"}

# Fuzz-bearing directories/files swept with extended seeds in Tier C (batched 4 at a time).
FUZZ_TARGETS = [
    "processes/sandbox_tests.blood",
    "driver/driver_tests.blood",
    "agent/session.blood",
    "access/access_tests.blood",
    "net/hostile_tests.blood",
    "net/http2_tests.blood",
    "net/newer_tests.blood",
    "net/older_tests.blood",
    "window/bus_tests.blood",
    "window/window_tests.blood",
    "window/wayland_tests.blood",
    "window/cocoa_tests.blood",
    "window/methods_tests.blood",
    "engine/css/token_tests.blood",
    "engine/font/hint_tests.blood",
    "engine/font/hvgl_tests.blood",
    "engine/font/letters_tests.blood",
    "engine/font/woff_tests.blood",
    "engine/html/html_tests.blood",
    "engine/js/parser_tests.blood",
    "engine/layout/breaks_tests.blood",
    "engine/paint/files_tests.blood",
    "engine/paint/svg_tests.blood",
    "engine/pdf/pdf_tests.blood",
    "engine/pdf/form_tests.blood",
    "engine/rtc",
    "engine/spell",
    "engine/url",
    "engine/wasm",
]


def _has_tests(path: pathlib.Path) -> bool:
    if path.name.endswith("_tests.blood"):
        return True
    try:
        return bool(TEST_DECL_RE.search(path.read_text(encoding="utf-8", errors="replace")))
    except OSError:
        return False


def _batched(items: list[str], size: int) -> list[list[str]]:
    return [items[i:i + size] for i in range(0, len(items), size)]


def _plan_dir_chunks(repo_root: pathlib.Path, rel_dir: str) -> list[tuple[str, list[str], bool]]:
    dpath = repo_root / rel_dir
    if not dpath.is_dir():
        return []
    blood_files = sorted(p for p in dpath.rglob("*.blood") if _has_tests(p))
    if not blood_files:
        return []
    test_files = [p.relative_to(repo_root).as_posix() for p in blood_files if p.name.endswith("_tests.blood")]
    inline_files = [p.relative_to(repo_root).as_posix() for p in blood_files if not p.name.endswith("_tests.blood")]

    if rel_dir in HEAVY_DIRS:
        chunks: list[tuple[str, list[str], bool]] = []
        for idx, batch in enumerate(_batched(test_files, 8), 1):
            chunks.append((f"{rel_dir}#t{idx}", batch, True))
        for idx, batch in enumerate(_batched(inline_files, 6), 1):
            chunks.append((f"{rel_dir}#i{idx}", batch, True))
        return chunks

    if rel_dir == "engine/js":
        light = [f for f in test_files + inline_files if f in LIGHT_JS_FILES]
        heavy = [f for f in test_files + inline_files if f not in LIGHT_JS_FILES]
        chunks = []
        for idx, batch in enumerate(_batched(light, 4), 1):
            chunks.append((f"engine/js#light{idx}", batch, False))
        for idx, batch in enumerate(_batched(heavy, 8), 1):
            chunks.append((f"engine/js#heavy{idx}", batch, True))
        return chunks

    if rel_dir in SPLIT_SMALL_DIRS or len(test_files) > 12 or len(inline_files) > 8:
        chunks = []
        for idx, batch in enumerate(_batched(test_files, 8), 1):
            chunks.append((f"{rel_dir}#t{idx}", batch, False))
        if rel_dir in HEAVY_INLINE_DIRS:
            for idx, batch in enumerate(_batched(inline_files, 6), 1):
                chunks.append((f"{rel_dir}#i{idx}", batch, True))
        elif rel_dir == "net":
            light_in = [f for f in inline_files if f not in HEAVY_INLINE_FILES]
            heavy_in = [f for f in inline_files if f in HEAVY_INLINE_FILES]
            for idx, batch in enumerate(_batched(light_in, 6), 1):
                chunks.append((f"{rel_dir}#i{idx}", batch, False))
            for idx, batch in enumerate(_batched(heavy_in, 6), 1):
                chunks.append((f"{rel_dir}#hi{idx}", batch, True))
        else:
            for idx, batch in enumerate(_batched(inline_files, 6), 1):
                chunks.append((f"{rel_dir}#i{idx}", batch, False))
        return chunks
    return [(rel_dir, [rel_dir], False)]


def plan_workspace_chunks(repo_root: pathlib.Path) -> list[tuple[str, list[str], bool]]:
    """Partition workspace tests into (label, targets, is_heavy) chunks."""
    chunks: list[tuple[str, list[str], bool]] = []
    engine_dir = repo_root / "engine"
    if engine_dir.is_dir():
        for sub in sorted(engine_dir.iterdir()):
            if sub.is_dir():
                chunks.extend(_plan_dir_chunks(repo_root, f"engine/{sub.name}"))
    for rel_dir in NON_ENGINE_DIRS:
        chunks.extend(_plan_dir_chunks(repo_root, rel_dir))
    root_files = sorted(p for p in repo_root.glob("*.blood") if _has_tests(p))
    root_tests = [p.name for p in root_files if p.name.endswith("_tests.blood")]
    root_inline = [p.name for p in root_files if not p.name.endswith("_tests.blood")]
    if "browser_tests.blood" in root_tests:
        chunks.append(("root#browser_tests", ["browser_tests.blood"], False))
        root_tests = [f for f in root_tests if f != "browser_tests.blood"]
    heavy_root_tests = [f for f in root_tests if f in HEAVY_ROOT_TESTS]
    light_root_tests = [f for f in root_tests if f not in HEAVY_ROOT_TESTS]
    for f in light_root_tests:
        chunks.append((f"root#{f}", [f], False))
    for f in heavy_root_tests:
        chunks.append((f"root#{f}", [f], True))
    for idx, batch in enumerate(_batched(root_inline, 6), 1):
        chunks.append((f"root#i{idx}", batch, True))
    return chunks


def _extract_bugs(output: str, cmd_str: str, subsystem: str = "blood-test", id_prefix: str = "TEST-FAIL") -> list[BugRecord]:
    bugs: list[BugRecord] = []
    seen: set[str] = set()
    for line in output.splitlines():
        s = line.strip()
        if s.startswith(("fail ", "FAIL ", "error:", "timeout ", "blood trap:")):
            key = s[:120]
            if key in seen:
                continue
            seen.add(key)
            idx = len(bugs) + 1
            safe_sub = re.sub(r"[^A-Za-z0-9]+", "_", subsystem).strip("_")
            bugs.append(BugRecord(
                id=f"{id_prefix}-{safe_sub}-{idx:03d}",
                title=f"[{subsystem}] {s[:90]}",
                severity="High",
                subsystem=subsystem,
                file_ref="(see command output)",
                repro=cmd_str,
                observed=s[:300],
                expected="Test passes with exit code 0",
            ))
            if len(bugs) >= 20:
                break
    return bugs


def run(ctx: RunContext) -> SuiteResult:
    t0 = time.monotonic()
    details: list[str] = []
    metrics: dict[str, int] = {}
    bugs: list[BugRecord] = []
    blood = find_blood_bin()

    if ctx.tier == "A":
        target = ctx.target or "engine/url"
        cmd = [blood, "test", target]
        proc = run_blood_cmd(cmd, ctx, timeout=300)
        combined = proc.stdout + "\n" + proc.stderr
        m = OK_RE.search(combined)
        if m:
            picked, passed, failed, skipped, refused = int(m.group(2)), int(m.group(4)), int(m.group(5)), int(m.group(6)), int(m.group(7))
            metrics.update(picked=picked, passed=passed, failed=failed, skipped=skipped, refused=refused)
        if proc.returncode != 0:
            bugs = _extract_bugs(combined, " ".join(cmd), target)
            details.extend([l for l in combined.splitlines() if l.strip()][-40:])
            return SuiteResult("s02_blood_unit", "FAIL", time.monotonic() - t0, f"`{' '.join(cmd)}` failed (exit {proc.returncode})", metrics=metrics, bugs=bugs, details=details)
        summary = f"Tier A `{target}`: {metrics.get('passed', '?')}/{metrics.get('picked', '?')} passed"
        return SuiteResult("s02_blood_unit", "PASS", time.monotonic() - t0, summary, metrics=metrics)

    # Tier B / C / D: full workspace check first (memory-capped, bounded jobs).
    chk = run_blood_cmd([blood, "check"], ctx, timeout=600)
    if chk.returncode != 0:
        out = chk.stdout + "\n" + chk.stderr
        bugs = _extract_bugs(out, "blood check", "workspace")
        return SuiteResult("s02_blood_unit", "FAIL", time.monotonic() - t0, f"`blood check` failed (exit {chk.returncode})", bugs=bugs, details=out.splitlines()[-50:])

    timeout_s = "180" if ctx.tier in ("C", "D") else "90"
    chunks = plan_workspace_chunks(ctx.repo_root)
    run_heavy = allow_heavy(ctx)
    totals = {"listed": 0, "picked": 0, "executed": 0, "passed": 0, "failed": 0, "skipped": 0, "refused": 0}
    failed_chunks: list[str] = []
    skipped_heavy = 0

    for idx, (label, targets, is_heavy) in enumerate(chunks, 1):
        if is_heavy and not run_heavy:
            skipped_heavy += 1
            line = f"[{idx}/{len(chunks)}] {label}: SKIP heavy (MemAvailable={available_mem_gb():.1f}G < 12G; pass --include-heavy)"
            details.append(line)
            if not ctx.json_mode:
                print(f"      {line}", flush=True)
            continue

        cmd = [blood, "test", "--timeout", timeout_s, *targets]
        proc = run_blood_cmd(cmd, ctx, timeout=900, max_mem_override=ctx.heavy_mem if is_heavy else None)
        combined = proc.stdout + "\n" + proc.stderr
        m = OK_RE.search(combined)
        c_pass = c_fail = c_pick = 0
        if m:
            listed, picked, executed, passed, failed, skipped, refused = (int(m.group(i)) for i in range(1, 8))
            totals["listed"] += listed
            totals["picked"] += picked
            totals["executed"] += executed
            totals["passed"] += passed
            totals["failed"] += failed
            totals["skipped"] += skipped
            totals["refused"] += refused
            c_pick, c_pass, c_fail = picked, passed, failed
        status_tok = "OK" if proc.returncode == 0 else f"FAIL(exit={proc.returncode})"
        line = f"[{idx}/{len(chunks)}] {label}: {status_tok} passed={c_pass}/{c_pick} failed={c_fail}"
        details.append(line)
        if not ctx.json_mode:
            print(f"      {line}", flush=True)
        if proc.returncode != 0:
            failed_chunks.append(label)
            chunk_bugs = _extract_bugs(combined, " ".join(["blood", "test", "--timeout", timeout_s, *targets]), label)
            if not chunk_bugs:
                reason = "OOM/killed (exit 137 or -9)" if proc.returncode in (137, -9) else f"exit {proc.returncode}"
                tail = " | ".join(l.strip() for l in combined.splitlines() if l.strip())[-240:]
                chunk_bugs = [BugRecord(
                    id=f"TEST-CHUNK-{re.sub(r'[^A-Za-z0-9]+', '_', label).strip('_')}",
                    title=f"Test chunk {label} failed ({reason})",
                    severity="High",
                    subsystem=label,
                    file_ref=targets[0],
                    repro=" ".join(["blood", "test", "--timeout", timeout_s, *targets]),
                    observed=f"{reason}: {tail}",
                    expected="Chunk exits 0 with all tests passing",
                )]
            bugs.extend(chunk_bugs)
            details.extend([f"  ! {l}" for l in combined.splitlines() if l.strip()][-15:])

    metrics.update(totals)
    metrics["chunks_total"] = len(chunks)
    metrics["chunks_failed"] = len(failed_chunks)
    metrics["skipped_heavy_chunks"] = skipped_heavy

    if failed_chunks:
        return SuiteResult(
            "s02_blood_unit",
            "FAIL",
            time.monotonic() - t0,
            f"{len(failed_chunks)}/{len(chunks) - skipped_heavy} chunk(s) failed ({totals['passed']}/{totals['picked']} passed): {', '.join(failed_chunks[:6])}",
            metrics=metrics,
            bugs=bugs,
            details=details,
        )

    if ctx.tier in ("C", "D"):
        existing = [t for t in FUZZ_TARGETS if (ctx.repo_root / t).exists()]
        fuzz_passed = 0
        fuzz_failed = 0
        for fidx, fbatch in enumerate(_batched(existing, 4), 1):
            fuzz_cmd = [blood, "test", "--seeds", "0:25", *fbatch]
            fproc = run_blood_cmd(fuzz_cmd, ctx, timeout=1200)
            fcomb = fproc.stdout + "\n" + fproc.stderr
            fm = OK_RE.search(fcomb)
            if fm:
                fuzz_passed += int(fm.group(4))
                fuzz_failed += int(fm.group(5))
            if not ctx.json_mode:
                print(f"      [fuzz {fidx}] {'OK' if fproc.returncode == 0 else f'FAIL({fproc.returncode})'} {' '.join(fbatch)}", flush=True)
            if fproc.returncode != 0:
                bugs.extend(_extract_bugs(fcomb, " ".join(fuzz_cmd), f"fuzz#{fidx}", id_prefix="FUZZ-FAIL"))
                details.extend([l for l in fcomb.splitlines() if l.strip()][-30:])
                metrics["fuzz_passed"] = fuzz_passed
                metrics["fuzz_failed"] = fuzz_failed
                return SuiteResult("s02_blood_unit", "FAIL", time.monotonic() - t0, f"Extended fuzz batch {fidx} failed (exit {fproc.returncode})", metrics=metrics, bugs=bugs, details=details)
        metrics["fuzz_passed"] = fuzz_passed
        metrics["fuzz_failed"] = fuzz_failed

    summary = (
        f"blood check OK; {totals['passed']}/{totals['picked']} tests passed across {len(chunks) - skipped_heavy} chunk(s)"
        f" (skipped_heavy={skipped_heavy}, skipped={totals['skipped']}, refused={totals['refused']})"
    )
    if "fuzz_passed" in metrics:
        summary += f"; fuzz sweep {metrics['fuzz_passed']} passed"
    return SuiteResult("s02_blood_unit", "PASS", time.monotonic() - t0, summary, metrics=metrics, details=details)


SUITE = SuiteSpec(
    id="s02_blood_unit",
    name="Blood check & chunked unit/integration/fuzz tests",
    tiers=("A", "B", "C", "D"),
    description="Runs memory-capped `blood check` + chunked `blood test` (auto-skips 10-12G page.Page chunks unless --include-heavy or >=12G free).",
    run=run,
)

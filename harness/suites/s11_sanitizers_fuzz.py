"""Suite s11: Memory-capped sanitizer matrix (--asan/--ubsan/--guard/--tsan) & fuzzers.

Runs every target sequentially inside `run_blood_cmd` so peak RAM stays well
under `--max-mem` (default 5G). Extracts sanitizer stacks and `bt1_` replay
tokens as `Critical` `BugRecord`s.
"""
from __future__ import annotations

import re
import time

from harness.registry import BugRecord, RunContext, SuiteResult, SuiteSpec, allow_heavy, find_blood_bin, run_blood_cmd

BT_TOKEN_RE = re.compile(r"\bbt1_[A-Za-z0-9_=-]+")

# Targeted sanitizer passes matching each tool's strengths (see `blood guide testing`).
ASAN_TARGETS = (
    "driver/driver_tests.blood",
    "net/hostile_tests.blood",
    "engine/font/hint_tests.blood",
    "engine/font/hvgl_tests.blood",
    "engine/wasm/wasm_tests.blood",
    "engine/paint/files_tests.blood",
    "engine/pdf/pdf_tests.blood",
)
UBSAN_TARGETS = (
    "processes/sandbox_tests.blood",
)
GUARD_TARGETS = (
    "engine/font/hint_tests.blood",
    "engine/font/hvgl_tests.blood",
    "engine/paint/files_tests.blood",
    "engine/wasm/wasm_tests.blood",
)
TSAN_TARGETS = (
    "browser/peers_tests.blood",
)
HEAVY_SAN_TARGETS = (
    ("ubsan", "processes/sheet.blood"),
    ("tsan", "processes/sheet.blood"),
)

# 5 low-RAM Blood VM structure-aware std.Tape fuzz suites (no page.Page, caps: []).
TAPE_FUZZ_FILES = (
    "engine/gl/fuzz_tests.blood",
    "engine/audio/fuzz_tests.blood",
    "engine/crypto/fuzz_tests.blood",
    "engine/dom/fuzz_tests.blood",
    "engine/css/fuzz_tests.blood",
)

# 3 low-RAM native (seed: u64) PRNG fuzz suites (avoid Blood VM host-effect / buf_filled limits).
NATIVE_FUZZ_FILES = (
    "engine/html/fuzz_tests.blood",
    "engine/js/parser_fuzz_tests.blood",
    "engine/wasm/exec_fuzz_tests.blood",
)


def parse_sanitizer_bugs(label: str, cmd_str: str, output: str) -> list[BugRecord]:
    """Extract Critical BugRecords (including bt1_ replay tokens and ASan/TSan/UBSan markers)."""
    tokens = BT_TOKEN_RE.findall(output)
    bugs: list[BugRecord] = []
    if tokens:
        for idx, tok in enumerate(sorted(set(tokens))[:10], 1):
            bugs.append(BugRecord(
                id=f"FUZZ-TOKEN-{re.sub(r'[^A-Za-z0-9]+', '_', label).upper()}-{idx}",
                title=f"Fuzzer failure in {label} (replay token captured)",
                severity="Critical",
                subsystem=label,
                file_ref=label,
                repro=f"blood test --replay {tok}",
                observed=f"bt1 token: {tok}",
                expected="All fuzz candidates satisfy invariants with zero traps",
            ))
        return bugs

    lines = [ln.strip() for ln in output.splitlines() if ln.strip()]
    markers = ("ERROR: AddressSanitizer", "WARNING: ThreadSanitizer", "runtime error:", "SUMMARY:", "blood trap:", "fail ", "FAIL ", "timeout ")
    hits = [ln for ln in lines if any(m in ln for m in markers)]
    summary = " | ".join((hits[:3] or lines[-3:]))[:280]
    bugs.append(BugRecord(
        id=f"SAN-{re.sub(r'[^A-Za-z0-9]+', '_', label).upper()}",
        title=f"Sanitizer/fuzz check failed: {label}",
        severity="Critical",
        subsystem=label,
        file_ref=label,
        repro=cmd_str,
        observed=summary,
        expected="Exit code 0 with zero sanitizer or fuzzer findings",
    ))
    return bugs


def run(ctx: RunContext) -> SuiteResult:
    t0 = time.monotonic()
    blood = find_blood_bin()
    details: list[str] = []
    bugs: list[BugRecord] = []
    passed = 0
    failed = 0

    jobs: list[tuple[str, list[str]]] = []
    for t in ASAN_TARGETS:
        if (ctx.repo_root / t).exists():
            jobs.append((f"asan:{t}", [blood, "test", "--release", "--asan", "--timeout", "120", t]))
    for t in UBSAN_TARGETS:
        if (ctx.repo_root / t).exists():
            jobs.append((f"ubsan:{t}", [blood, "test", "--release", "--ubsan", "--timeout", "120", t]))
    for t in GUARD_TARGETS:
        if (ctx.repo_root / t).exists():
            jobs.append((f"guard:{t}", [blood, "test", "--release", "--guard", "--timeout", "120", t]))
    for t in TSAN_TARGETS:
        if (ctx.repo_root / t).exists():
            jobs.append((f"tsan:{t}", [blood, "test", "--release", "--tsan", "--timeout", "120", t]))
    if allow_heavy(ctx):
        for flag, t in HEAVY_SAN_TARGETS:
            if (ctx.repo_root / t).exists():
                jobs.append((f"{flag}:{t}", [blood, "test", "--release", f"--{flag}", "--timeout", "120", t]))

    fuzz_budget = "100" if ctx.tier == "D" else "20"
    for f in TAPE_FUZZ_FILES:
        if (ctx.repo_root / f).exists():
            jobs.append((f"fuzz:{f}", [blood, "test", "--engine", "vm", "--fuzz", fuzz_budget, f]))
    seed_range = "0:100" if ctx.tier == "D" else "0:25"
    for f in NATIVE_FUZZ_FILES:
        if (ctx.repo_root / f).exists():
            jobs.append((f"fuzz:{f}", [blood, "test", "--engine", "native", "--seeds", seed_range, f]))

    for idx, (label, cmd) in enumerate(jobs, 1):
        proc = run_blood_cmd(cmd, ctx, timeout=600)
        combined = proc.stdout + "\n" + proc.stderr
        ok = proc.returncode == 0
        line = f"[{idx}/{len(jobs)}] {label}: {'OK' if ok else f'FAIL(exit={proc.returncode})'}"
        details.append(line)
        if not ctx.json_mode:
            print(f"      {line}", flush=True)
        if ok:
            passed += 1
        else:
            failed += 1
            bugs.extend(parse_sanitizer_bugs(label, " ".join(cmd), combined))
            details.extend([f"  ! {ln}" for ln in combined.splitlines() if ln.strip()][-12:])

    status = "PASS" if failed == 0 else "FAIL"
    return SuiteResult(
        "s11_sanitizers_fuzz",
        status,
        time.monotonic() - t0,
        f"{passed}/{len(jobs)} sanitizer & fuzz checks passed ({failed} failed)",
        metrics={"passed": passed, "failed": failed, "total": len(jobs)},
        bugs=bugs,
        details=details,
    )


SUITE = SuiteSpec(
    id="s11_sanitizers_fuzz",
    name="Sanitizer matrix (ASan/UBSan/Guard/TSan) & fuzzers",
    tiers=("C", "D"),
    description="Sequential memory-capped sanitizer runs, 5 Blood VM std.Tape fuzzers, and 3 native (seed: u64) PRNG fuzzers.",
    run=run,
)

"""Suite s01: Blood lint ratchet (zero errors, zero new warnings or advice)."""
from __future__ import annotations

import json
import time
from typing import Any

from harness.ratchet import compare_lint_findings, load_baseline, promote_lint_baseline
from harness.registry import BugRecord, RunContext, SuiteResult, SuiteSpec, find_blood_bin, run_blood_cmd

BASELINE_NAME = "lint"
HIGH_RISK_RULES = {
    "unsafe_text_push_byte": ("Medium", "UTF-8 byte passed to push_byte without <128 proof can trap at runtime"),
    "conditional_assert": ("Medium", "Test checks sit inside branches some runs can skip"),
    "assertless_test": ("Medium", "Test performs no assertion"),
    "silent_catch": ("Low", "Catch-all arm drops failure silently"),
}


def evaluate_lint_payload(
    payload: dict[str, Any],
    *,
    init_baseline: bool = False,
    ratchet: bool = False,
    baseline_override: dict[str, Any] | None = None,
    use_disk_baseline: bool = True,
) -> tuple[str, str, list[str], list[str], list[BugRecord], dict[str, Any]]:
    """Pure evaluator (used by both the suite and fault-injection self-tests)."""
    if payload.get("ok") is False or "findings" not in payload:
        diags = [str(d)[:300] for d in payload.get("diagnostics", [])][:20]
        return ("FAIL", f"blood lint did not complete cleanly (stage={payload.get('stage', '?')}, ok={payload.get('ok')})", diags, [], [], {"errors": len(diags) or 1, "warnings": 0, "advice": 0, "total": 0})
    findings: list[dict[str, Any]] = list(payload.get("findings", []))
    errors = int(payload.get("errors", 0))
    warnings = int(payload.get("warnings", 0))
    advice = int(payload.get("advice", 0))
    metrics = {"errors": errors, "warnings": warnings, "advice": advice, "total": len(findings)}
    details: list[str] = []
    improvements: list[str] = []
    bugs: list[BugRecord] = []

    # Group high-risk lint warnings into Bugs.md entries (one per rule+file).
    grouped: dict[tuple[str, str], list[dict[str, Any]]] = {}
    for f in findings:
        rule = str(f.get("rule", ""))
        if rule in HIGH_RISK_RULES and f.get("severity") == "warning":
            fpath = str((f.get("span") or {}).get("file", "unknown"))
            grouped.setdefault((rule, fpath), []).append(f)
    for (rule, fpath), items in sorted(grouped.items()):
        sev, desc = HIGH_RISK_RULES[rule]
        lines = sorted({str((it.get("span") or {}).get("line", "?")) for it in items})
        sub = fpath.split("/")[0] if "/" in fpath else "root"
        if sub == "engine" and "/" in fpath:
            sub = "/".join(fpath.split("/")[:2])
        bugs.append(BugRecord(
            id=f"LINT-{rule.upper()}-{fpath.replace('/', '_').replace('.', '_')}",
            title=f"{rule} warning ({len(items)} site{'s' if len(items) != 1 else ''}) in {fpath}",
            severity=sev,
            subsystem=sub,
            file_ref=f"{fpath}:{','.join(lines[:8])}",
            repro=f"blood lint {fpath}",
            observed=f"{len(items)} warning(s): {items[0].get('message', desc)}",
            expected="0 warnings of this class",
        ))

    baseline = baseline_override if not use_disk_baseline else load_baseline(BASELINE_NAME)
    if baseline is None:
        if init_baseline and use_disk_baseline:
            if errors > 0:
                return ("FAIL", f"Cannot initialize baseline with {errors} lint error(s)", details, improvements, bugs, metrics)
            p = promote_lint_baseline(BASELINE_NAME, findings, None, error_count=errors)
            improvements.append(f"Initialized baseline at {p.name} ({metrics['total']} findings: {warnings} warnings, {advice} advice)")
            return ("PASS", f"Initialized lint baseline ({warnings} warnings, {advice} advice)", details, improvements, bugs, metrics)
        details.append("Missing harness/baselines/lint.json — run with --init-baseline once.")
        return ("FAIL", "Missing lint baseline", details, improvements, bugs, metrics)

    base_counts = dict(baseline.get("counts", {}))
    cmp = compare_lint_findings(findings, base_counts, error_count=errors)
    metrics["baseline_total"] = cmp.total_baseline

    if cmp.errors > 0:
        details.append(f"blood lint reported {cmp.errors} error(s)")
    for fp, was, now in cmp.regressions[:40]:
        details.append(f"REGRESSION [{fp}]: {was} -> {now}")
    if len(cmp.regressions) > 40:
        details.append(f"... and {len(cmp.regressions) - 40} more lint regression(s)")

    if cmp.improvements:
        removed = sum(was - now for _, was, now in cmp.improvements)
        improvements.append(f"{removed} fewer lint finding(s) than baseline ({cmp.total_baseline} -> {cmp.total_actual})")
        for fp, was, now in cmp.improvements[:10]:
            improvements.append(f"reduced [{fp}]: {was} -> {now}")
        if ratchet and use_disk_baseline and cmp.ok:
            promote_lint_baseline(BASELINE_NAME, findings, base_counts, error_count=errors)
            improvements.append("Ratcheted harness/baselines/lint.json downward")

    if not cmp.ok:
        return ("FAIL", f"Lint regressed: {cmp.errors} errors, {len(cmp.regressions)} new/increased finding(s)", details, improvements, bugs, metrics)
    return ("PASS", f"0 errors, {warnings} warnings, {advice} advice (baseline total {cmp.total_baseline})", details, improvements, bugs, metrics)


def run(ctx: RunContext) -> SuiteResult:
    t0 = time.monotonic()
    proc = run_blood_cmd([find_blood_bin(), "--json", "lint"], ctx, timeout=300)
    dur = time.monotonic() - t0
    if proc.returncode != 0 and not proc.stdout.strip().startswith("{"):
        return SuiteResult("s01_lint", "FAIL", dur, f"blood lint failed (exit {proc.returncode})", details=[proc.stderr.strip()[:1000]])
    try:
        payload = json.loads(proc.stdout)
    except json.JSONDecodeError as exc:
        return SuiteResult("s01_lint", "FAIL", dur, f"Invalid JSON from blood lint: {exc}", details=[proc.stdout[:500], proc.stderr[:500]])
    if payload.get("ok") is False or "findings" not in payload:
        diags = [str(d)[:300] for d in payload.get("diagnostics", [])][:20]
        return SuiteResult(
            "s01_lint",
            "FAIL",
            dur,
            f"blood lint did not complete cleanly (exit {proc.returncode}, stage={payload.get('stage', '?')}, ok={payload.get('ok')})",
            details=diags or [proc.stdout[:500], proc.stderr[:500]],
        )

    status, summary, details, improvements, bugs, metrics = evaluate_lint_payload(
        payload,
        init_baseline=ctx.init_baseline,
        ratchet=ctx.ratchet,
    )
    return SuiteResult("s01_lint", status, dur, summary, metrics=metrics, improvements=improvements, bugs=bugs, details=details)


SUITE = SuiteSpec(
    id="s01_lint",
    name="Blood lint monotonic ratchet",
    tiers=("B", "C", "D"),
    description="Runs `blood --json lint` and fails on any error or any new/increased warning/advice vs baseline.",
    run=run,
)

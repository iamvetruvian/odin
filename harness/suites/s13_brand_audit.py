"""Suite s13: Odin brand-leak audit & cross-file rebrand invariant guard."""
from __future__ import annotations

import time

from harness.registry import BugRecord, RunContext, SuiteResult, SuiteSpec
from tools.rebrand_check import check_repo


def run(ctx: RunContext) -> SuiteResult:
    t0 = time.monotonic()
    leaks, invariants = check_repo(ctx.repo_root)
    dur = time.monotonic() - t0

    details: list[str] = []
    bugs: list[BugRecord] = []

    for idx, leak in enumerate(leaks[:50], 1):
        details.append(f"LEAK: {leak}")
        file_ref = leak.split(":", 2)[0].replace("FILENAME ", "")
        bugs.append(BugRecord(
            id=f"BRAND-LEAK-{idx}",
            title=f"Unallowlisted legacy brand token in {file_ref}",
            severity="Medium",
            subsystem="branding",
            file_ref=file_ref,
            repro="python3 tools/rebrand_check.py",
            observed=leak[:200],
            expected="Rebranded to Odin (or explicitly allowlisted upstream attribution)",
        ))
    if len(leaks) > 50:
        details.append(f"... and {len(leaks) - 50} more leak(s)")

    for idx, inv in enumerate(invariants, 1):
        details.append(f"INVARIANT: {inv}")
        file_ref = inv.split(":", 1)[0]
        bugs.append(BugRecord(
            id=f"BRAND-INV-{idx}",
            title=f"Brand invariant failed in {file_ref}",
            severity="High",
            subsystem="branding",
            file_ref=file_ref,
            repro="python3 tools/rebrand_check.py",
            observed=inv,
            expected="Cross-file Odin branding invariant holds",
        ))

    ok = not leaks and not invariants
    metrics = {"leaks": len(leaks), "invariant_failures": len(invariants)}
    summary = (
        "0 brand leaks, all 6 invariants passed"
        if ok
        else f"{len(leaks)} brand leak(s), {len(invariants)} invariant failure(s)"
    )
    return SuiteResult("s13_brand_audit", "PASS" if ok else "FAIL", dur, summary, metrics=metrics, bugs=bugs, details=details)


SUITE = SuiteSpec(
    id="s13_brand_audit",
    name="Odin brand-leak audit & invariant guard",
    tiers=("A", "B", "C", "D"),
    description="Ensures zero unallowlisted Hemoglobin/hemo traces remain and cross-file Odin invariants hold.",
    run=run,
)

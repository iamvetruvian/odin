"""Monotonic high-water-mark ratcheting for Odin's test harness.

Baselines live under `harness/baselines/<name>.json`. Every metric, passlist,
or lint baseline only moves strictly forward: regressions fail loudly, and
`promote_baseline` refuses to overwrite a baseline when any regression exists.
"""
from __future__ import annotations

import datetime
import json
import pathlib
import platform
import subprocess
from dataclasses import dataclass, field
from typing import Any

REPO_ROOT = pathlib.Path(__file__).resolve().parent.parent
BASELINES_DIR = pathlib.Path(__file__).resolve().parent / "baselines"


@dataclass
class MetricCheck:
    name: str
    direction: str  # "lower_is_better" | "higher_is_better"
    actual: float
    baseline: float | None
    tol_pct: float
    status: str  # "PASS" | "FAIL" | "IMPROVED" | "NEW"
    unit: str = ""
    detail: str = ""


@dataclass
class PasslistComparison:
    regressions: list[tuple[str, str, str]] = field(default_factory=list)  # (id, was, now)
    improvements: list[tuple[str, str, str]] = field(default_factory=list)
    new_passes: list[str] = field(default_factory=list)
    new_failures: list[tuple[str, str]] = field(default_factory=list)
    unchanged_pass: int = 0
    unchanged_fail: int = 0

    @property
    def ok(self) -> bool:
        return not self.regressions and not self.new_failures

    @property
    def improved(self) -> bool:
        return self.ok and bool(self.improvements or self.new_passes)


@dataclass
class LintComparison:
    errors: int = 0
    total_actual: int = 0
    total_baseline: int = 0
    regressions: list[tuple[str, int, int]] = field(default_factory=list)  # (fp, was, now)
    improvements: list[tuple[str, int, int]] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return self.errors == 0 and not self.regressions

    @property
    def improved(self) -> bool:
        return self.ok and bool(self.improvements)


def git_sha() -> str:
    try:
        out = subprocess.run(
            ["git", "rev-parse", "--short=12", "HEAD"],
            cwd=REPO_ROOT,
            capture_output=True,
            text=True,
            check=True,
        )
        return out.stdout.strip()
    except (OSError, subprocess.CalledProcessError):
        return "unknown"


def machine_tag() -> str:
    return f"{platform.system().lower()}-{platform.machine().lower()}"


def baseline_path(name: str) -> pathlib.Path:
    return BASELINES_DIR / f"{name}.json"


def load_baseline(name: str) -> dict[str, Any] | None:
    p = baseline_path(name)
    if not p.exists():
        return None
    return json.loads(p.read_text(encoding="utf-8"))


def save_baseline(name: str, payload: dict[str, Any], *, overwrite: bool = True) -> pathlib.Path:
    BASELINES_DIR.mkdir(parents=True, exist_ok=True)
    p = baseline_path(name)
    if p.exists() and not overwrite:
        raise FileExistsError(f"Baseline already exists: {p}")
    wrapped = {
        "schema_version": 1,
        "git_sha": git_sha(),
        "updated_at": datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds"),
        "machine": machine_tag(),
        **payload,
    }
    tmp = p.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(wrapped, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    tmp.replace(p)
    return p


def compare_metric(
    name: str,
    actual: float,
    baseline: float | None,
    *,
    direction: str,
    tol_pct: float = 5.0,
    promote_margin_pct: float = 2.0,
    unit: str = "",
) -> MetricCheck:
    if direction not in ("lower_is_better", "higher_is_better"):
        raise ValueError(f"Unknown direction: {direction}")
    if baseline is None:
        return MetricCheck(name, direction, actual, None, tol_pct, "NEW", unit, "no baseline yet")

    if baseline == 0:
        if direction == "lower_is_better":
            if actual > 0:
                return MetricCheck(name, direction, actual, baseline, tol_pct, "FAIL", unit, f"{actual} > 0")
            return MetricCheck(name, direction, actual, baseline, tol_pct, "PASS", unit, "0 == 0")
        else:
            if actual < 0:
                return MetricCheck(name, direction, actual, baseline, tol_pct, "FAIL", unit, f"{actual} < 0")
            if actual > 0:
                return MetricCheck(name, direction, actual, baseline, tol_pct, "IMPROVED", unit, f"{actual} > 0")
            return MetricCheck(name, direction, actual, baseline, tol_pct, "PASS", unit, "0 == 0")

    if direction == "lower_is_better":
        limit = baseline * (1.0 + tol_pct / 100.0)
        better = baseline * (1.0 - promote_margin_pct / 100.0)
        if actual > limit:
            pct = (actual - baseline) / baseline * 100.0
            return MetricCheck(name, direction, actual, baseline, tol_pct, "FAIL", unit, f"+{pct:.2f}% worse (limit +{tol_pct:.1f}%)")
        if actual < better:
            pct = (baseline - actual) / baseline * 100.0
            return MetricCheck(name, direction, actual, baseline, tol_pct, "IMPROVED", unit, f"-{pct:.2f}% better")
        return MetricCheck(name, direction, actual, baseline, tol_pct, "PASS", unit, "within tolerance")
    else:
        limit = baseline * (1.0 - tol_pct / 100.0)
        better = baseline * (1.0 + promote_margin_pct / 100.0)
        if actual < limit:
            pct = (baseline - actual) / baseline * 100.0
            return MetricCheck(name, direction, actual, baseline, tol_pct, "FAIL", unit, f"-{pct:.2f}% worse (limit -{tol_pct:.1f}%)")
        if actual > better:
            pct = (actual - baseline) / baseline * 100.0
            return MetricCheck(name, direction, actual, baseline, tol_pct, "IMPROVED", unit, f"+{pct:.2f}% better")
        return MetricCheck(name, direction, actual, baseline, tol_pct, "PASS", unit, "within tolerance")


def promote_metric_baseline(name: str, checks: list[MetricCheck], extra: dict[str, Any] | None = None) -> pathlib.Path:
    if any(c.status == "FAIL" for c in checks):
        bad = [c.name for c in checks if c.status == "FAIL"]
        raise RuntimeError(f"Refusing to promote baseline '{name}' with regressions: {bad}")
    existing = load_baseline(name) or {}
    metrics = dict(existing.get("metrics", {}))
    for c in checks:
        prev = metrics.get(c.name)
        if prev is None or c.status == "IMPROVED":
            metrics[c.name] = {
                "value": c.actual,
                "direction": c.direction,
                "tol_pct": c.tol_pct,
                "unit": c.unit,
            }
    payload: dict[str, Any] = {"kind": "metrics", "metrics": metrics}
    if extra:
        payload.update(extra)
    return save_baseline(name, payload, overwrite=True)


def compare_passlist(actual: dict[str, str], baseline: dict[str, str]) -> PasslistComparison:
    """Compare monotonic conformance/reftest expectations.

    Allowed states: PASS, FAIL, CRASH, TIMEOUT, SKIP.
    Regressions:
      - PASS -> anything other than PASS
      - FAIL/SKIP -> CRASH or TIMEOUT
      - new test with CRASH or TIMEOUT (or FAIL unless explicitly allowed via separate policy)
    """
    cmp = PasslistComparison()
    for tid, now in sorted(actual.items()):
        if tid not in baseline:
            if now == "PASS":
                cmp.new_passes.append(tid)
            elif now != "SKIP":
                cmp.new_failures.append((tid, now))
            continue
        was = baseline[tid]
        if was == "PASS":
            if now == "PASS":
                cmp.unchanged_pass += 1
            else:
                cmp.regressions.append((tid, was, now))
        elif was in ("FAIL", "SKIP"):
            if now == "PASS":
                cmp.improvements.append((tid, was, now))
            elif now in ("CRASH", "TIMEOUT"):
                cmp.regressions.append((tid, was, now))
            else:
                cmp.unchanged_fail += 1
        else:  # was CRASH/TIMEOUT
            if now == "PASS":
                cmp.improvements.append((tid, was, now))
            elif now == "FAIL":
                cmp.improvements.append((tid, was, now))
            else:
                cmp.unchanged_fail += 1
    return cmp


def promote_passlist(name: str, actual: dict[str, str], baseline: dict[str, str] | None, *, allow_new_fails: bool = False) -> pathlib.Path:
    if baseline is not None:
        cmp = compare_passlist(actual, baseline)
        if cmp.regressions:
            raise RuntimeError(f"Refusing to promote passlist '{name}' with {len(cmp.regressions)} regressions")
        if cmp.new_failures and not allow_new_fails:
            raise RuntimeError(f"Refusing to promote passlist '{name}' with {len(cmp.new_failures)} new failures")
        merged = dict(baseline)
        for tid, now in actual.items():
            prev = merged.get(tid)
            if prev is None:
                merged[tid] = now
            elif now == "PASS":
                merged[tid] = "PASS"
            elif prev in ("CRASH", "TIMEOUT") and now == "FAIL":
                merged[tid] = "FAIL"
    else:
        merged = dict(sorted(actual.items()))
    return save_baseline(name, {"kind": "passlist", "results": merged}, overwrite=True)


def lint_fingerprint(finding: dict[str, Any]) -> str:
    """Stable line-number-independent key for a `blood --json lint` finding."""
    sev = str(finding.get("severity", "unknown"))
    rule = str(finding.get("rule", "unknown"))
    span = finding.get("span") or {}
    fpath = str(span.get("file", ""))
    def_name = str(finding.get("def_name", ""))
    return f"{sev}|{rule}|{fpath}|{def_name}"


def count_lint_findings(findings: list[dict[str, Any]]) -> dict[str, int]:
    counts: dict[str, int] = {}
    for f in findings:
        fp = lint_fingerprint(f)
        counts[fp] = counts.get(fp, 0) + 1
    return dict(sorted(counts.items()))


def compare_lint_findings(findings: list[dict[str, Any]], baseline_counts: dict[str, int], *, error_count: int | None = None) -> LintComparison:
    actual = count_lint_findings(findings)
    if error_count is None:
        error_count = sum(1 for f in findings if f.get("severity") == "error")
    cmp = LintComparison(
        errors=error_count,
        total_actual=sum(actual.values()),
        total_baseline=sum(baseline_counts.values()),
    )
    for fp, now in sorted(actual.items()):
        was = baseline_counts.get(fp, 0)
        if now > was:
            cmp.regressions.append((fp, was, now))
    for fp, was in sorted(baseline_counts.items()):
        now = actual.get(fp, 0)
        if now < was:
            cmp.improvements.append((fp, was, now))
    return cmp


def promote_lint_baseline(name: str, findings: list[dict[str, Any]], baseline_counts: dict[str, int] | None, *, error_count: int = 0) -> pathlib.Path:
    actual = count_lint_findings(findings)
    if baseline_counts is not None:
        cmp = compare_lint_findings(findings, baseline_counts, error_count=error_count)
        if not cmp.ok:
            raise RuntimeError(f"Refusing to promote lint baseline '{name}': errors={cmp.errors}, regressions={len(cmp.regressions)}")
        next_counts = {fp: min(baseline_counts[fp], actual.get(fp, 0)) for fp in baseline_counts if actual.get(fp, 0) > 0}
    else:
        next_counts = actual
    return save_baseline(name, {"kind": "lint", "total": sum(next_counts.values()), "counts": next_counts}, overwrite=True)

"""Plugin-style suite registry for Odin's test harness.

Any file named `harness/suites/s*.py` exporting `SUITE: SuiteSpec` is
auto-discovered in sorted order. Adding a new test suite, conformance runner,
visual reftest, or benchmark gate requires only adding one file there.
"""
from __future__ import annotations

import importlib
import os
import pathlib
import re
import shutil
import subprocess
from dataclasses import dataclass, field
from typing import Any, Callable

SUITES_DIR = pathlib.Path(__file__).resolve().parent / "suites"
_SYSTEMD_MEM_CAP_OK: bool | None = None


def find_blood_bin() -> str:
    """Locate the `blood` compiler binary across non-interactive PATHs."""
    env_bin = os.environ.get("BLOOD_BIN")
    if env_bin:
        return env_bin
    found = shutil.which("blood")
    if found:
        return found
    home = pathlib.Path.home()
    local_bin = home / ".local" / "bin" / "blood"
    if local_bin.exists():
        return str(local_bin)
    candidates = sorted(home.glob(".blood/*/bin/blood"))
    if candidates:
        return str(candidates[-1])
    return "blood"


def compute_memory_high(max_mem: str) -> str:
    """Return ~80% of a systemd memory spec (e.g. '5G' -> '4096M') for MemoryHigh."""
    m = re.fullmatch(r"\s*(\d+(?:\.\d+)?)\s*([KMGT])B?\s*", max_mem, re.IGNORECASE)
    if not m:
        return max_mem
    val = float(m.group(1))
    unit = m.group(2).upper()
    scale_to_m = {"K": 1 / 1024.0, "M": 1.0, "G": 1024.0, "T": 1024.0 * 1024.0}
    mb = max(64, int(val * scale_to_m[unit] * 0.8))
    return f"{mb}M"


def systemd_mem_cap_available() -> bool:
    """Probe once whether `systemd-run --user --scope` works in this session."""
    global _SYSTEMD_MEM_CAP_OK
    if _SYSTEMD_MEM_CAP_OK is not None:
        return _SYSTEMD_MEM_CAP_OK
    if not shutil.which("systemd-run"):
        _SYSTEMD_MEM_CAP_OK = False
        return False
    try:
        proc = subprocess.run(
            ["systemd-run", "--user", "--scope", "-q", "-p", "MemoryMax=5G", "--", "true"],
            capture_output=True,
            text=True,
            timeout=10,
        )
        _SYSTEMD_MEM_CAP_OK = proc.returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        _SYSTEMD_MEM_CAP_OK = False
    return _SYSTEMD_MEM_CAP_OK


def available_mem_gb() -> float:
    """Return host MemAvailable in GiB from /proc/meminfo (or 0.0 if unreadable)."""
    try:
        for line in pathlib.Path("/proc/meminfo").read_text(encoding="utf-8").splitlines():
            if line.startswith("MemAvailable:"):
                kb = int(line.split()[1])
                return kb / (1024.0 * 1024.0)
    except (OSError, ValueError, IndexError):
        pass
    return 0.0


def allow_heavy(ctx: "RunContext") -> bool:
    """Heavy Blood compile targets (reaching page.Page.new()) need ~10-12 GiB RAM."""
    return ctx.include_heavy or available_mem_gb() >= 12.0


def build_blood_env(ctx: "RunContext") -> dict[str, str]:
    env = dict(os.environ)
    env["BLOOD_JOBS"] = str(max(1, ctx.jobs))
    env["BLOOD_THREADS"] = str(max(1, ctx.threads))
    return env


def run_blood_cmd(
    cmd: list[str],
    ctx: "RunContext",
    *,
    timeout: int = 900,
    use_mem_cap: bool = True,
    max_mem_override: str | None = None,
) -> subprocess.CompletedProcess[str]:
    """Run a `blood` command with bounded parallelism and optional cgroup RAM cap."""
    full_cmd = list(cmd)
    cap = max_mem_override or ctx.max_mem
    if use_mem_cap and cap and cap.lower() != "none" and systemd_mem_cap_available():
        high = compute_memory_high(cap)
        full_cmd = [
            "systemd-run", "--user", "--scope", "-q",
            "-p", f"MemoryMax={cap}",
            "-p", f"MemoryHigh={high}",
            "-p", "MemorySwapMax=1G",
            "--",
            *full_cmd,
        ]
    return subprocess.run(
        full_cmd,
        cwd=ctx.repo_root,
        env=build_blood_env(ctx),
        capture_output=True,
        text=True,
        timeout=timeout,
        close_fds=True,
    )


@dataclass
class BugRecord:
    id: str
    title: str
    severity: str  # "Critical" | "High" | "Medium" | "Low"
    subsystem: str
    file_ref: str
    repro: str
    observed: str
    expected: str


@dataclass
class RunContext:
    repo_root: pathlib.Path
    odin_bin: pathlib.Path
    tier: str
    target: str | None = None
    init_baseline: bool = False
    ratchet: bool = False
    verbose: bool = False
    max_mem: str = "5G"
    jobs: int = 1
    threads: int = 2
    include_heavy: bool = False
    heavy_mem: str = "11G"
    json_mode: bool = False


@dataclass
class SuiteResult:
    suite_id: str
    status: str  # "PASS" | "FAIL" | "SKIP"
    duration_s: float
    summary: str
    metrics: dict[str, Any] = field(default_factory=dict)
    improvements: list[str] = field(default_factory=list)
    bugs: list[BugRecord] = field(default_factory=list)
    details: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class SuiteSpec:
    id: str
    name: str
    tiers: tuple[str, ...]
    description: str
    run: Callable[[RunContext], SuiteResult]


def discover_suites() -> list[SuiteSpec]:
    suites: list[SuiteSpec] = []
    for path in sorted(SUITES_DIR.glob("s*.py")):
        if path.name.startswith("__"):
            continue
        mod = importlib.import_module(f"harness.suites.{path.stem}")
        spec = getattr(mod, "SUITE", None)
        if not isinstance(spec, SuiteSpec):
            raise TypeError(f"{path.name} must export SUITE: SuiteSpec")
        suites.append(spec)
    return suites

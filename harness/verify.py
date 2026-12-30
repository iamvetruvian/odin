#!/usr/bin/env python3
"""Unified verification CLI for Odin.

Examples:
    python3 harness/verify.py --list
    python3 harness/verify.py --self-test
    python3 harness/verify.py --tier A --target engine/url
    python3 harness/verify.py --tier B --write-bugs
    python3 harness/verify.py --tier B --ratchet
"""
from __future__ import annotations

import argparse
import json
import os
import pathlib
import sys
import time
from dataclasses import asdict

REPO_ROOT = pathlib.Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from harness.bugs import write_bugs_file
from harness.registry import BugRecord, RunContext, SuiteResult, discover_suites


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Odin zero-regression testing harness")
    ap.add_argument("--tier", choices=("A", "B", "C", "D"), default="B", help="Execution cadence tier")
    ap.add_argument("--suite", nargs="*", default=None, help="Run only suites matching these ids or substrings")
    ap.add_argument("--target", default=None, help="Optional scoped Blood target (used by Tier A s02_blood_unit)")
    ap.add_argument("--odin", default=str(REPO_ROOT / "odin"), help="Path to compiled odin binary")
    ap.add_argument("--init-baseline", action="store_true", help="Create missing baselines (never overwrites existing)")
    ap.add_argument("--ratchet", action="store_true", help="Promote strict improvements to baselines if zero regressions")
    ap.add_argument("--self-test", action="store_true", help="Run fault-injection self-tests on the harness itself")
    ap.add_argument("--write-bugs", action="store_true", help="Write discovered bugs to Bugs.md")
    ap.add_argument("--bugs-file", default=str(REPO_ROOT / "Bugs.md"), help="Output path for --write-bugs")
    ap.add_argument("--list", action="store_true", help="List discovered suites and tiers")
    ap.add_argument("--json", action="store_true", help="Emit JSON summary")
    ap.add_argument("--max-mem", default=os.environ.get("ODIN_HARNESS_MAX_MEM", "5G"), help="systemd MemoryMax cap for blood commands (e.g. 5G, or 'none')")
    ap.add_argument("--jobs", type=int, default=int(os.environ.get("ODIN_HARNESS_JOBS", "1")), help="BLOOD_JOBS worker limit")
    ap.add_argument("--threads", type=int, default=int(os.environ.get("ODIN_HARNESS_THREADS", "2")), help="BLOOD_THREADS runtime worker limit")
    ap.add_argument("--include-heavy", action="store_true", help="Run page.Page.new()-reaching Blood test/bench chunks (~10-12 GiB RAM)")
    ap.add_argument("--heavy-mem", default=os.environ.get("ODIN_HARNESS_HEAVY_MEM", "11G"), help="MemoryMax cap for heavy Blood chunks when enabled")
    ap.add_argument("-v", "--verbose", action="store_true", help="Print detailed per-suite output")
    args = ap.parse_args(argv)

    if args.self_test:
        from harness.self_tests import run_all_self_tests
        return run_all_self_tests()

    all_suites = discover_suites()
    if args.list:
        for s in all_suites:
            tiers = ",".join(s.tiers)
            print(f"{s.id:<20} [{tiers:<7}]  {s.description}")
        return 0

    if args.suite:
        selected = [s for s in all_suites if any(pat == s.id or pat in s.id for pat in args.suite)]
        if not selected:
            print(f"No suites matched: {args.suite}", file=sys.stderr)
            return 2
    else:
        selected = [s for s in all_suites if args.tier in s.tiers]

    ctx = RunContext(
        repo_root=REPO_ROOT,
        odin_bin=pathlib.Path(args.odin).resolve(),
        tier=args.tier,
        target=args.target,
        init_baseline=args.init_baseline,
        ratchet=args.ratchet,
        verbose=args.verbose,
        max_mem=args.max_mem,
        jobs=args.jobs,
        threads=args.threads,
        include_heavy=args.include_heavy,
        heavy_mem=args.heavy_mem,
        json_mode=args.json,
    )

    results: list[SuiteResult] = []
    all_bugs: list[BugRecord] = []
    started = time.monotonic()

    for s in selected:
        if not args.json:
            print(f"==> [{s.id}] {s.name} ...", flush=True)
        t0 = time.monotonic()
        try:
            res = s.run(ctx)
        except Exception as exc:  # harness errors must fail loudly, never pass
            res = SuiteResult(
                suite_id=s.id,
                status="FAIL",
                duration_s=time.monotonic() - t0,
                summary=f"Suite crashed: {type(exc).__name__}: {exc}",
            )
        results.append(res)
        all_bugs.extend(res.bugs)
        if not args.json:
            mark = {"PASS": "PASS", "FAIL": "FAIL", "SKIP": "SKIP"}[res.status]
            print(f"    {mark} ({res.duration_s:.1f}s) — {res.summary}", flush=True)
            if args.verbose or res.status == "FAIL":
                for line in res.details[:60]:
                    print(f"      {line}")
            for imp in res.improvements[:10]:
                print(f"      + {imp}")

    total_s = time.monotonic() - started
    ok = all(r.status in ("PASS", "SKIP") for r in results)

    if args.write_bugs:
        bugs_path = write_bugs_file(pathlib.Path(args.bugs_file), all_bugs)
        if not args.json:
            print(f"Wrote {len(all_bugs)} findings to {bugs_path}")

    if args.json:
        print(json.dumps({
            "ok": ok,
            "tier": args.tier,
            "duration_s": round(total_s, 3),
            "results": [asdict(r) for r in results],
            "bug_count": len(all_bugs),
        }, indent=2))
    else:
        passed = sum(1 for r in results if r.status == "PASS")
        failed = sum(1 for r in results if r.status == "FAIL")
        skipped = sum(1 for r in results if r.status == "SKIP")
        print(f"\nSummary (tier {args.tier}): {passed} passed, {failed} failed, {skipped} skipped in {total_s:.1f}s")

    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())

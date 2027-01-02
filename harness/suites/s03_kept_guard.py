"""Suite s03: Persistence format guardrail (`profile/kept_tests.blood`) + masked-test shortcut scanner."""
from __future__ import annotations

import pathlib
import re
import time

from harness.registry import BugRecord, RunContext, SuiteResult, SuiteSpec

PERSISTENCE_FILES = (
    "profile/profile.blood",
    "profile/databases.blood",
    "profile/caches.blood",
    "profile/files.blood",
    "browser/service.blood",
    "profile/logins.blood",
    "profile/own_keys.blood",
    "profile/cards.blood",
    "profile/past.blood",
    "profile/unfinished.blood",
    "net/cookies.blood",
    "devtools/prefs.blood",
)

# Rebuildable caches intentionally outside kept_tests.blood (losing them causes only a re-fetch/rescan).
REBUILDABLE_ALLOWLIST: set[str] = {
    "net.Stored",
    "FontFiles",
}

UNPACK_RE = re.compile(r"\bunpack<(.+?)>\(")
PACK_TYPE_RE = re.compile(r"\bpack\(\s*([A-Z][A-Za-z0-9_]*)\s*\{")
IS_READ_RE = re.compile(r"\bis_read<(.+?)>\(")
PAST_CHECK_RE = re.compile(r"\b(PastTabs|FourthTabs|ThirdTabs|SecondTabs|FirstTabs)\b")
SHORTCUT_RE = re.compile(r"//\s*shortcut:\s*(.+)")
FORMAT_CONST_RE = re.compile(r"const\s+(CACHE_FORMAT|DB_FORMAT|FILE_FORMAT|SERVICE_FORMAT|PAST_FORMAT|DOWNLOAD_FORMAT|COOKIE_FILE|GUEST_FILE|DEVTOOLS_FORMAT)\s*:\s*\w+\s*=\s*(\d+)")


def check_persistence_tree(repo_root: pathlib.Path) -> tuple[bool, list[str], list[BugRecord], dict[str, int]]:
    kept_path = repo_root / "profile/kept_tests.blood"
    pins_path = repo_root / "profile/pins_tests.blood"
    if not kept_path.exists():
        return (False, ["Missing profile/kept_tests.blood"], [], {})

    kept_text = kept_path.read_text(encoding="utf-8")
    pins_text = pins_path.read_text(encoding="utf-8") if pins_path.exists() else ""

    covered: set[str] = {m.group(1).strip() for m in IS_READ_RE.finditer(kept_text)}
    covered |= {m.group(1).strip() for m in PAST_CHECK_RE.finditer(pins_text)}
    if "past_in(" in pins_text and "0102" in pins_text and "0202" in pins_text:
        # pins_tests.blood verifies v1/v2/v3/v4/v5 PastTabs hex payloads directly through past_in().
        covered |= {"FirstTabs", "SecondTabs"}
        if "0302" in pins_text:
            covered.add("ThirdTabs")
        if "0402" in pins_text:
            covered.add("FourthTabs")
        if "0502" in pins_text or "PastTabs {" in pins_text:
            covered.add("PastTabs")
    # net/cookies.blood packs Vec<(Cookie, i64)> and Vec<(Cookie, i64, str)> directly without pack()/unpack().
    # Verify both are present in kept_tests.blood explicitly.
    details: list[str] = []
    missing: list[str] = []
    bugs: list[BugRecord] = []

    persisted: dict[str, str] = {}
    formats: dict[str, str] = {}
    for rel in PERSISTENCE_FILES:
        fpath = repo_root / rel
        if not fpath.exists():
            continue
        text = fpath.read_text(encoding="utf-8")
        for m in UNPACK_RE.finditer(text):
            tname = m.group(1).strip()
            persisted.setdefault(tname, rel)
        for m in PACK_TYPE_RE.finditer(text):
            tname = m.group(1).strip()
            persisted.setdefault(tname, rel)
        for m in FORMAT_CONST_RE.finditer(text):
            formats[m.group(1)] = m.group(2)

    for tname, rel in sorted(persisted.items()):
        if tname in REBUILDABLE_ALLOWLIST:
            continue
        if tname not in covered:
            missing.append(f"{tname} (used in {rel}) has no golden roundtrip check in kept_tests.blood / pins_tests.blood")
            bugs.append(BugRecord(
                id=f"KEPT-MISSING-{tname.replace('.', '_').replace(' ', '_')}",
                title=f"Persisted type `{tname}` lacks golden-byte test in kept_tests.blood",
                severity="High",
                subsystem="persistence",
                file_ref=rel,
                repro="python3 harness/verify.py --suite s03_kept_guard",
                observed=f"`{tname}` is packed/unpacked in {rel} without an `is_read<{tname}>` entry",
                expected="Golden hex roundtrip bytes verified in kept_tests.blood (or pins_tests.blood)",
            ))

    for required in ("Vec<(net.Cookie, i64)>", "Vec<(net.Cookie, i64, str)>"):
        if required not in covered:
            missing.append(f"{required} (net/cookies.blood) missing from kept_tests.blood")

    # Verify format constants mentioned in kept_tests.blood match declarations.
    kept_fmt_match = re.search(
        r"\(CACHE_FORMAT,\s*DB_FORMAT,\s*FILE_FORMAT,\s*SERVICE_FORMAT\)\s*==\s*\((\d+),\s*(\d+),\s*(\d+),\s*(\d+)\)",
        kept_text,
    )
    if kept_fmt_match:
        expected_fmts = {
            "CACHE_FORMAT": kept_fmt_match.group(1),
            "DB_FORMAT": kept_fmt_match.group(2),
            "FILE_FORMAT": kept_fmt_match.group(3),
            "SERVICE_FORMAT": kept_fmt_match.group(4),
        }
        for k, v in expected_fmts.items():
            if formats.get(k) != v:
                missing.append(f"Format constant mismatch: {k} declared={formats.get(k)} kept_tests={v}")

    if "DEVTOOLS_FORMAT" in formats:
        dt_fmt_match = re.search(r"\bDEVTOOLS_FORMAT\s*==\s*(\d+)", kept_text)
        if not dt_fmt_match:
            missing.append("DEVTOOLS_FORMAT is declared in devtools/prefs.blood but missing assertion in profile/kept_tests.blood")
        elif formats["DEVTOOLS_FORMAT"] != dt_fmt_match.group(1):
            missing.append(f"Format constant mismatch: DEVTOOLS_FORMAT declared={formats['DEVTOOLS_FORMAT']} kept_tests={dt_fmt_match.group(1)}")

    if "DOWNLOAD_FORMAT" in formats:
        dl_fmt_match = re.search(r"\bDOWNLOAD_FORMAT\s*==\s*(\d+)", kept_text)
        if not dl_fmt_match:
            missing.append("DOWNLOAD_FORMAT is declared in profile/unfinished.blood but missing assertion in profile/kept_tests.blood")
        elif formats["DOWNLOAD_FORMAT"] != dl_fmt_match.group(1):
            missing.append(f"Format constant mismatch: DOWNLOAD_FORMAT declared={formats['DOWNLOAD_FORMAT']} kept_tests={dl_fmt_match.group(1)}")

    details.extend(missing)

    # Scan *_tests.blood for `// shortcut:` comments that mask known bugs.
    shortcut_hits = 0
    for tpath in sorted(repo_root.rglob("*_tests.blood")):
        if ".git" in tpath.parts:
            continue
        rel = tpath.relative_to(repo_root).as_posix()
        for lineno, line in enumerate(tpath.read_text(encoding="utf-8", errors="replace").splitlines(), 1):
            sm = SHORTCUT_RE.search(line)
            if sm:
                shortcut_hits += 1
                sub = "/".join(rel.split("/")[:2]) if rel.startswith("engine/") else rel.split("/")[0]
                bugs.append(BugRecord(
                    id=f"TEST-SHORTCUT-{rel.replace('/', '_').replace('.', '_')}-L{lineno}",
                    title=f"Masked/skipped case in {rel}:{lineno}",
                    severity="Medium",
                    subsystem=sub,
                    file_ref=f"{rel}:{lineno}",
                    repro=f"rg -n 'shortcut:' {rel}",
                    observed=sm.group(1).strip(),
                    expected="Case enabled and passing (or tracked in explicit XFAIL list)",
                ))

    metrics = {
        "persisted_types": len(persisted),
        "covered_types": len(covered),
        "missing_types": len(missing),
        "masked_test_shortcuts": shortcut_hits,
    }
    return (len(missing) == 0, details, bugs, metrics)


def run(ctx: RunContext) -> SuiteResult:
    t0 = time.monotonic()
    ok, details, bugs, metrics = check_persistence_tree(ctx.repo_root)
    dur = time.monotonic() - t0
    summary = (
        f"{metrics.get('covered_types', 0)} golden-covered types, "
        f"{metrics.get('missing_types', 0)} missing, "
        f"{metrics.get('masked_test_shortcuts', 0)} masked test shortcut(s)"
    )
    return SuiteResult("s03_kept_guard", "PASS" if ok else "FAIL", dur, summary, metrics=metrics, bugs=bugs, details=details)


SUITE = SuiteSpec(
    id="s03_kept_guard",
    name="Persistence format & test-shortcut guard",
    tiers=("A", "B", "C", "D"),
    description="Ensures every on-disk bind.Pack type is golden-tested in kept_tests.blood and flags masked `// shortcut:` test exclusions.",
    run=run,
)

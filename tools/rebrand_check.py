#!/usr/bin/env python3
"""Brand leak detector & structural invariant checker for the Odin fork.

Exits 0 when zero unallowlisted Hemoglobin/hemo/G-man3207/hemoglobin.io traces
remain and all cross-file protocol & branding invariants hold; exits 1 otherwise.
"""
from __future__ import annotations

import argparse
import json
import pathlib
import re
import subprocess
import sys

DEFAULT_ROOT = pathlib.Path(__file__).resolve().parent.parent

LEAK_RE = re.compile(r"(?<!cac)hemo|hemoglobin|G-man3207|hemoglobin\.io|io\.hemoglobin", re.IGNORECASE)

ALLOWLIST_FILES = {
    "LICENSE",
    "tools/brand.json",
    "tools/rebrand.py",
    "tools/rebrand_check.py",
    "harness/suites/s13_brand_audit.py",
}

ALLOWLIST_LINES: dict[str, list[re.Pattern[str]]] = {
    "HYPHENS-LICENSE.txt": [
        re.compile(r"Odin \(forked from Hemoglobin\)"),
    ],
    "AGENTS.md": [
        re.compile(r"Fork divergences live in `docs/fork-notes\.md`.*G-man3207/Hemoglobin"),
    ],
    "README.md": [
        re.compile(r"This project is a fork of \[Hemoglobin\]\(https://github\.com/G-man3207/Hemoglobin\)"),
    ],
    "bench/README.md": [
        re.compile(r"https://github\.com/G-man3207/Hemoglobin/releases/download/v0\.1\.1/agent-bugs\.tar\.gz"),
    ],
    "ui/interface.blood": [
        re.compile(r"Fork divergence \(upstream G-man3207/Hemoglobin\)"),
    ],
    "docs/fork-notes.md": [
        # Fork notes explicitly record upstream origin and pre-rebrand historical divergences.
        re.compile(r"."),
    ],
    "vulkan/pretend_tests.blood": [
        re.compile(r"bL8Jfs7d4XJCXL//twEEIiXxRpqtl5ZYAiL76wFXTq4mL/aNBKKY40UwSRCaECVYksCBYxJYECwmCVzOD/3mcByFQImaMxTgOAATDLA5MEABSIAAICAAFuKD"),
    ],
}

BINARY_TEXT_SCAN = {
    "harness/fixtures/visual/ahem_minimal.ttf",
}

BINARY_SUFFIXES = {
    ".png", ".jpg", ".jpeg", ".webp", ".avif", ".gif", ".ico", ".icns",
    ".bmp", ".ttf", ".otf", ".woff", ".woff2", ".pdf", ".mp4", ".webm",
    ".ogg", ".mp3", ".wav", ".zip", ".tar", ".gz", ".xz", ".o", ".a",
    ".so", ".dylib", ".dll", ".exe", ".bin", ".profdata",
}


def load_config(root: pathlib.Path) -> dict[str, str]:
    cfg_path = root / "tools/brand.json"
    if not cfg_path.exists():
        cfg_path = DEFAULT_ROOT / "tools/brand.json"
    return json.loads(cfg_path.read_text(encoding="utf-8"))


def list_tracked_files(root: pathlib.Path) -> list[str]:
    out = subprocess.check_output(["git", "ls-files", "-z"], cwd=root)
    return [p for p in out.decode("utf-8", errors="replace").split("\0") if p]


def is_allowed_line(rel: str, line: str) -> bool:
    for pat in ALLOWLIST_LINES.get(rel, ()):
        if pat.search(line):
            return True
    return False


def check_repo(root: pathlib.Path) -> tuple[list[str], list[str]]:
    """Return (leaks, invariant_failures)."""
    cfg = load_config(root)
    display = cfg["display_name"]
    cli = cfg["cli_name"]
    accent = cfg["accent_hex"].lower()
    upstream = cfg["upstream_repo"]

    leaks: list[str] = []
    invariants: list[str] = []

    tracked = list_tracked_files(root)
    for rel in tracked:
        if LEAK_RE.search(rel):
            leaks.append(f"FILENAME {rel}")
        if rel in ALLOWLIST_FILES:
            continue
        fpath = root / rel
        if not fpath.is_file():
            continue
        if rel in BINARY_TEXT_SCAN:
            raw = fpath.read_bytes()
            for pat in (b"HEMO", b"Hemo", b"hemo", b"Hemoglobin", b"hemoglobin"):
                if pat in raw:
                    leaks.append(f"{rel}:BINARY contains {pat.decode('ascii')}")
            continue
        if fpath.suffix.lower() in BINARY_SUFFIXES:
            continue
        try:
            text = fpath.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            continue
        if "\0" in text[:4096]:
            continue
        for lineno, line in enumerate(text.splitlines(), 1):
            if LEAK_RE.search(line) and not is_allowed_line(rel, line):
                snippet = line.strip()[:120]
                leaks.append(f"{rel}:{lineno}: {snippet}")

    def read(rel: str) -> str:
        p = root / rel
        return p.read_text(encoding="utf-8") if p.exists() else ""

    # 1. Fixed 40-byte cache header in net/boxes.blood
    boxes = read("net/boxes.blood")
    m = re.search(r'priv const VERSION: str = "([^"]*)"', boxes)
    if not m:
        invariants.append("net/boxes.blood: missing priv const VERSION")
    else:
        val = m.group(1)
        if len(val.encode("utf-8")) != 40:
            invariants.append(f"net/boxes.blood: VERSION length is {len(val.encode('utf-8'))}, must be exactly 40")
        if display not in val:
            invariants.append(f"net/boxes.blood: VERSION does not contain {display!r}: {val!r}")

    # 2. Trusted JS part wiring between engine/web/input.blood and engine/web/parts.blood
    inp = read("engine/web/input.blood")
    parts = read("engine/web/parts.blood")
    if f'.Told => "{cli}"' not in inp:
        invariants.append(f'engine/web/input.blood: missing .Told => "{cli}"')
    expected_part = f'Part {{ name: "{cli}", source: SOURCE_{cfg["env_prefix"]}, globals: "{cli}", trusted: true }}'
    if expected_part not in parts:
        invariants.append(f"engine/web/parts.blood: missing {expected_part}")

    # 3. User-Agent / Net.agent_at / UA-CH brand regex lockstep
    browser = read("browser/browser.blood")
    req = read("net/request.blood")
    win_js = read("engine/web/script/window.blood")
    if f"; {display}/$VERSION)" not in browser:
        invariants.append(f'browser/browser.blood: USER_AGENT missing "; {display}/$VERSION)"')
    if f'find("; {display}/")' not in req:
        invariants.append(f'net/request.blood: missing find("; {display}/")')
    if f"/(Chrome|{display})\\/" not in win_js:
        invariants.append(f"engine/web/script/window.blood: UA-CH regex missing /(Chrome|{display})\\/")

    # 4. Auto-updater must NOT point at upstream Hemoglobin releases
    newer = read("browser/newer.blood")
    rm = re.search(r'const RELEASES: str = "([^"]*)"', newer)
    if not rm or upstream in rm.group(1):
        invariants.append(f"browser/newer.blood: RELEASES must not point at upstream {upstream}")

    # 5. Root package manifest
    pkg = read("package.blood")
    if f'name: "{cli}"' not in pkg or f'entry: "{cli}.main"' not in pkg:
        invariants.append(f'package.blood: expected name: "{cli}" and entry: "{cli}.main"')

    # 6. Brand SVG parity with browser/browser.blood MARK & ui/interface.blood <symbol id="logo">
    mm = re.search(r'const MARK: str = "([^"]*)"', browser)
    mark_svg = read("brand/mark.svg")
    logo_svg = read("brand/logo.svg")
    iface = read("ui/interface.blood")
    if not mm or f'd="{mm.group(1)}"' not in mark_svg:
        invariants.append(f"brand/mark.svg: does not match {cli}.MARK in browser/browser.blood")
    stripped_logo = logo_svg.replace(f' fill="{accent}"', "")
    start = stripped_logo.find("<path")
    end = stripped_logo.find("</svg>")
    if start < 0 or end <= start or stripped_logo[start:end].strip() not in iface:
        invariants.append(f"ui/interface.blood: <symbol id=\"logo\"> does not match brand/logo.svg (accent {accent})")

    return leaks, invariants


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--root", default=str(DEFAULT_ROOT))
    ap.add_argument("--max-show", type=int, default=80)
    args = ap.parse_args(argv)
    root = pathlib.Path(args.root).resolve()
    leaks, invariants = check_repo(root)
    if not leaks and not invariants:
        print("OK: 0 unallowlisted brand leaks, all 6 structural invariants passed.")
        return 0
    if leaks:
        print(f"LEAKS ({len(leaks)}):")
        for item in leaks[: args.max_show]:
            print(f"  {item}")
        if len(leaks) > args.max_show:
            print(f"  ... and {len(leaks) - args.max_show} more")
    if invariants:
        print(f"INVARIANT FAILURES ({len(invariants)}):")
        for item in invariants:
            print(f"  {item}")
    return 1


if __name__ == "__main__":
    sys.exit(main())

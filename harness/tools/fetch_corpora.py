#!/usr/bin/env python3
"""Optional helper to download pinned upstream conformance corpora into `.harness-cache/corpora/`.

All fetched data stays gitignored. `s08_conformance` automatically discovers
any corpus present there during Tier C/D runs.
"""
from __future__ import annotations

import argparse
import pathlib
import subprocess
import sys

REPO_ROOT = pathlib.Path(__file__).resolve().parent.parent.parent
CORPORA_DIR = REPO_ROOT / ".harness-cache" / "corpora"

REPOS: dict[str, str] = {
    "html5lib-tests": "https://github.com/html5lib/html5lib-tests.git",
    "test262": "https://github.com/tc39/test262.git",
    "wasm-spec": "https://github.com/WebAssembly/spec.git",
    "wpt": "https://github.com/web-platform-tests/wpt.git",
}


def fetch(names: list[str], depth: int = 1) -> int:
    CORPORA_DIR.mkdir(parents=True, exist_ok=True)
    for name in names:
        url = REPOS[name]
        dest = CORPORA_DIR / name
        if dest.exists():
            print(f"Already present: {dest}")
            continue
        print(f"Cloning {name} -> {dest} ...")
        cmd = ["git", "clone", "--depth", str(depth), url, str(dest)]
        if name == "wpt":
            cmd = ["git", "clone", "--depth", "1", "--filter=blob:none", "--sparse", url, str(dest)]
        rc = subprocess.call(cmd)
        if rc != 0:
            return rc
        if name == "wpt":
            subprocess.check_call(["git", "-C", str(dest), "sparse-checkout", "set", "dom", "css/css-grid", "css/css-flexbox", "webdriver/tests/bidi"])
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Fetch optional upstream conformance corpora")
    ap.add_argument("corpora", nargs="*", choices=list(REPOS.keys()) + ["all"], default=["html5lib-tests"])
    args = ap.parse_args(argv)
    targets = list(REPOS.keys()) if "all" in args.corpora else args.corpora
    return fetch(targets)


if __name__ == "__main__":
    raise SystemExit(main())

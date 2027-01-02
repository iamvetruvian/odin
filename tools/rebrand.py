#!/usr/bin/env python3
"""Deterministic, idempotent rebrand engine for the Hemoglobin -> Odin fork.

Usage:
    python3 tools/rebrand.py --dry-run [--root DIR]
    python3 tools/rebrand.py --apply [--root DIR]
    python3 tools/rebrand.py --check-idempotent [--root DIR]
    python3 tools/rebrand.py update-org --repo-owner OWNER --repo-name NAME [--bundle-id ID] [--homepage-url URL] [--dry-run] [--root DIR]
    python3 tools/rebrand.py rebase-plan --upstream upstream/main --old-base v0.7.1 --last-pre-rebrand SHA --old-rebrand-tip SHA
"""
from __future__ import annotations

import argparse
import json
import os
import pathlib
import re
import subprocess
import sys
from typing import Callable

DEFAULT_ROOT = pathlib.Path(__file__).resolve().parent.parent
CONFIG_REL = pathlib.Path("tools/brand.json")

SKIP_FILES = {
    "LICENSE",
    "HYPHENS-LICENSE.txt",
    "docs/fork-notes.md",
    "tools/brand.json",
    "tools/rebrand.py",
    "tools/rebrand_check.py",
    "harness/suites/s13_brand_audit.py",
}

BINARY_SUFFIXES = {
    ".png", ".jpg", ".jpeg", ".webp", ".avif", ".gif", ".ico", ".icns",
    ".bmp", ".ttf", ".otf", ".woff", ".woff2", ".pdf", ".mp4", ".webm",
    ".ogg", ".mp3", ".wav", ".zip", ".tar", ".gz", ".xz", ".o", ".a",
    ".so", ".dylib", ".dll", ".exe", ".bin", ".profdata",
}

# Lines matching these regexes are intentionally preserved (upstream fork attribution,
# rebase divergence markers, or external immutable fixture URLs).
LINE_EXCLUSIONS: dict[str, list[re.Pattern[str]]] = {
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
}

CACHE_HEADER_OLD = "What Hemoglobin keeps, version 1        "
CACHE_HEADER_NEW = "What Odin keeps, version 1              "
CACHE_HEADER_V2_OLD = "What Hemoglobin keeps, version 2        "
CACHE_HEADER_V2_NEW = "What Odin keeps, version 2              "
assert len(CACHE_HEADER_OLD) == 40 and len(CACHE_HEADER_NEW) == 40
assert len(CACHE_HEADER_V2_OLD) == 40 and len(CACHE_HEADER_V2_NEW) == 40


def load_config(root: pathlib.Path) -> dict[str, str]:
    cfg_path = root / CONFIG_REL
    if not cfg_path.exists():
        cfg_path = DEFAULT_ROOT / CONFIG_REL
    return json.loads(cfg_path.read_text(encoding="utf-8"))


def bundle_prefix(bundle_id: str) -> str:
    return bundle_id.rsplit(".", 1)[0] if "." in bundle_id else bundle_id


def file_renames(cfg: dict[str, str]) -> list[tuple[str, str]]:
    cli = cfg["cli_name"]
    display = cfg["display_name"]
    bid = cfg["bundle_id"]
    return [
        ("engine/web/script/hemo.blood", f"engine/web/script/{cli}.blood"),
        ("packaging/Hemoglobin.py", f"packaging/{display}.py"),
        ("packaging/hemoglobin.desktop", f"packaging/{cli}.desktop"),
        ("packaging/io.hemoglobin.hemo.metainfo.xml", f"packaging/{bid}.metainfo.xml"),
    ]


def build_rules(cfg: dict[str, str]) -> list[tuple[re.Pattern[str], str]]:
    display = cfg["display_name"]
    cli = cfg["cli_name"]
    env = cfg["env_prefix"]
    owner = cfg["repo_owner"]
    repo = cfg["repo_name"]
    home = cfg["homepage_url"].rstrip("/")
    bid = cfg["bundle_id"]
    bpref = bundle_prefix(bid)

    raw_rules: list[tuple[str, str]] = [
        # 1. Fixed-width disk cache header (MUST stay exactly 40 bytes).
        (re.escape(CACHE_HEADER_OLD), CACHE_HEADER_NEW),
        (re.escape(CACHE_HEADER_V2_OLD), CACHE_HEADER_V2_NEW),
        # 2. X11 WM_CLASS literal.
        (re.escape(r'b"hemo\0Hemoglobin\0"'), lambda _m: f'b"{cli}\\0{display}\\0"'),
        # 3. User-Agent / UA-CH brand matching (kept in exact lockstep).
        (re.escape(r'/(Chrome|Hemoglobin)\/([\d.]+)/g'), lambda _m: f'/(Chrome|{display})\\/([\\d.]+)/g'),
        (r"; Hemoglobin/", f"; {display}/"),
        # 4. Trusted JS part wiring.
        (r'\.Told => "hemo"', f'.Told => "{cli}"'),
        (
            r'Part \{ name: "hemo", source: SOURCE_HEMO, globals: "hemo", trusted: true \}',
            f'Part {{ name: "{cli}", source: SOURCE_{env}, globals: "{cli}", trusted: true }}',
        ),
        (r"\bSOURCE_HEMO\b", f"SOURCE_{env}"),
        # 5. Reverse-DNS, MIME, MPRIS, D-Bus, WebDriver, schemes.
        (r"io\.hemoglobin\.hemo", bid),
        (r"io\.hemoglobin\.tab", f"{bid}.tab"),
        (r"io\.hemoglobin", bpref),
        (r"application/x-hemoglobin-tab", f"application/x-{cli}-tab"),
        (r"org\.mpris\.MediaPlayer2\.hemoglobin", f"org.mpris.MediaPlayer2.{cli}"),
        (r"\$PLAYERS\.hemoglobin", f"$PLAYERS.{cli}"),
        (r"/org/hemoglobin/playing", f"/org/{cli}/playing"),
        (r"\bhemo:options\b", f"{cli}:options"),
        (r"\bhemo:let-in\b", f"{cli}:let-in"),
        # 6. External URLs & GitHub handles (upstream citations are excluded per-line).
        (r"https://www\.hemoglobin\.io/#side", home),
        (r"https://hemoglobin\.io/", f"{home}/"),
        (r"https://hemoglobin\.io\b", home),
        (r"G-man3207/Hemoglobin", f"{owner}/{repo}"),
        (r"g-man3207/tap/hemoglobin", f"{owner}/tap/{cli}"),
        (r"@G-man3207\b", f"@{owner}"),
        # 7. Blood packages, namespaces, qualified identifiers, C FFI symbols.
        (r'\bnamespace hemo\b', f"namespace {cli}"),
        (r'\bentry: "hemo\.main"', f'entry: "{cli}.main"'),
        (r'"hemo_\*"', f'"{cli}_*"'),
        (r"_hemo_env\b", f"_{cli}_env"),
        (r"\\nhemo\.([A-Za-z_])", rf"\\n{cli}.\1"),
        (r"\bhemo\.([A-Za-z_])", rf"{cli}.\1"),
        (r"\bhemo_([a-z0-9_]+)\b", rf"{cli}_\1"),
        # 8. Environment variables & X11 atoms.
        (r"\bHEMO_([A-Z0-9_]+)\b", rf"{env}_\1"),
        # 9. macOS ObjC classes, selectors & keys.
        (r"\bHemo(View|Head|Sense|Share|Thing|Servant)\b", rf"{display}\1"),
        (r"\bhemo(Beat|Bars|Offer|Pads|Looks|Turned|Pick|Wish|Check|Show|Late|Nowhere|Served|Fill):", rf"{cli}\1:"),
        (r"\bhemoCover\b", f"{cli}Cover"),
        # 10. Harness lint baseline keys.
        (r"\|hemo\.", f"|{cli}."),
        # 11. Compound & general brand tokens.
        (r"HemoglobinFormBoundary", f"{display}FormBoundary"),
        (r"HemoglobinPage", f"{display}Page"),
        (r"Hemoglobin", display),
        (r"hemoglobin", cli),
        (r"HemoTestFont", f"{display}TestFont"),
        (r"HemoTestCA", f"{display}TestCA"),
        (r'b"HEMO"', f'b"{env[:4].ljust(4)}"'),
        (r"HemoWidget", f"{display}Widget"),
        (r"hemo-widget", f"{cli}-widget"),
        (r"Hemo E2E", f"{display} E2E"),
        (r"Hemo\$i", f"{display}$i"),
        (r"\bhemo([1-4])\b", rf"{cli}\1"),
        (r"\[h\]emo", f"[{cli[0]}]{cli[1:]}"),
        (r"\.hemo-tmp\b", f".{cli}-tmp"),
        (r"data-hemo-shut", f"data-{cli}-shut"),
        (r"\bhemo\.exe\b", f"{cli}.exe"),
        (r"\bhemo\b", cli),
    ]
    return [(re.compile(pat), repl) for pat, repl in raw_rules]


def list_tracked_files(root: pathlib.Path) -> list[str]:
    try:
        out = subprocess.check_output(
            ["git", "ls-files", "-z"],
            cwd=root,
            stderr=subprocess.DEVNULL,
        )
        return [p for p in out.decode("utf-8", errors="replace").split("\0") if p]
    except (subprocess.CalledProcessError, FileNotFoundError):
        files: list[str] = []
        for path in sorted(root.rglob("*")):
            if path.is_file() and ".git" not in path.parts:
                files.append(path.relative_to(root).as_posix())
        return files


def is_binary_path(path: pathlib.Path) -> bool:
    if path.suffix.lower() in BINARY_SUFFIXES:
        return True
    try:
        chunk = path.read_bytes()[:4096]
    except OSError:
        return True
    return b"\0" in chunk


def is_line_excluded(rel: str, line: str) -> bool:
    for pat in LINE_EXCLUSIONS.get(rel, ()):
        if pat.search(line):
            return True
    return False


def transform_text(rel: str, text: str, rules: list[tuple[re.Pattern[str], str]]) -> tuple[str, int]:
    changed_lines = 0
    out_lines: list[str] = []
    for line in text.splitlines(keepends=True):
        if is_line_excluded(rel, line):
            out_lines.append(line)
            continue
        new_line = line
        for pat, repl in rules:
            new_line = pat.sub(repl, new_line)
        if new_line != line:
            changed_lines += 1
        out_lines.append(new_line)
    return "".join(out_lines), changed_lines


def rename_path(root: pathlib.Path, old_rel: str, new_rel: str, dry_run: bool) -> bool:
    old_p = root / old_rel
    new_p = root / new_rel
    if not old_p.exists() or old_rel == new_rel:
        return False
    if dry_run:
        return True
    new_p.parent.mkdir(parents=True, exist_ok=True)
    if (root / ".git").exists():
        res = subprocess.run(["git", "mv", old_rel, new_rel], cwd=root, capture_output=True, text=True)
        if res.returncode == 0:
            return True
    os.rename(old_p, new_p)
    return True


def run_transform(
    root: pathlib.Path,
    rules: list[tuple[re.Pattern[str], str]],
    renames: list[tuple[str, str]],
    *,
    dry_run: bool,
    skip_files: set[str] | None = None,
    line_filter: Callable[[str, str], bool] | None = None,
) -> tuple[list[tuple[str, str]], list[tuple[str, int]]]:
    skips = SKIP_FILES if skip_files is None else skip_files
    did_renames: list[tuple[str, str]] = []
    for old_rel, new_rel in renames:
        if rename_path(root, old_rel, new_rel, dry_run):
            did_renames.append((old_rel, new_rel))

    changed_files: list[tuple[str, int]] = []
    for rel in list_tracked_files(root):
        if rel in skips:
            continue
        fpath = root / rel
        if not fpath.is_file() or is_binary_path(fpath):
            continue
        try:
            orig = fpath.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            continue
        if line_filter is None:
            updated, nlines = transform_text(rel, orig, rules)
        else:
            nlines = 0
            out_lines = []
            for line in orig.splitlines(keepends=True):
                if line_filter(rel, line):
                    out_lines.append(line)
                    continue
                new_line = line
                for pat, repl in rules:
                    new_line = pat.sub(repl, new_line)
                if new_line != line:
                    nlines += 1
                out_lines.append(new_line)
            updated = "".join(out_lines)
        if updated != orig:
            changed_files.append((rel, nlines))
            if not dry_run:
                fpath.write_text(updated, encoding="utf-8")
    return did_renames, changed_files


def cmd_rebrand(args: argparse.Namespace) -> int:
    root = pathlib.Path(args.root).resolve()
    cfg = load_config(root)
    rules = build_rules(cfg)
    renames = file_renames(cfg)

    if args.check_idempotent:
        did_renames, changed_files = run_transform(root, rules, renames, dry_run=True)
        if did_renames or changed_files:
            print(f"NOT idempotent: {len(did_renames)} pending rename(s), {len(changed_files)} pending file edit(s)")
            for old_rel, new_rel in did_renames:
                print(f"  RENAME {old_rel} -> {new_rel}")
            for rel, n in changed_files[:40]:
                print(f"  EDIT   {rel} ({n} line(s))")
            return 1
        print("OK: rebrand.py is idempotent (0 pending renames, 0 pending edits).")
        return 0

    dry_run = args.dry_run
    did_renames, changed_files = run_transform(root, rules, renames, dry_run=dry_run)
    total_lines = sum(n for _, n in changed_files)
    mode = "DRY-RUN" if dry_run else "APPLIED"
    print(f"[{mode}] {len(did_renames)} file rename(s), {len(changed_files)} file(s) modified ({total_lines} line(s))")
    for old_rel, new_rel in did_renames:
        print(f"  RENAME {old_rel} -> {new_rel}")
    for rel, n in changed_files[:30]:
        print(f"  EDIT   {rel} ({n})")
    if len(changed_files) > 30:
        print(f"  ... and {len(changed_files) - 30} more file(s)")
    return 0


def cmd_update_org(args: argparse.Namespace) -> int:
    root = pathlib.Path(args.root).resolve()
    cfg_path = root / CONFIG_REL
    old_cfg = json.loads(cfg_path.read_text(encoding="utf-8"))

    old_owner = old_cfg["repo_owner"]
    old_repo = old_cfg["repo_name"]
    old_slug = f"{old_owner}/{old_repo}"
    old_home = old_cfg["homepage_url"].rstrip("/")
    old_bid = old_cfg["bundle_id"]
    old_bpref = bundle_prefix(old_bid)

    new_owner = args.repo_owner
    new_repo = args.repo_name
    new_slug = f"{new_owner}/{new_repo}"
    new_home = (args.homepage_url or f"https://github.com/{new_slug}").rstrip("/")
    new_bid = args.bundle_id or old_bid
    new_bpref = bundle_prefix(new_bid)

    new_cfg = dict(old_cfg)
    new_cfg["repo_owner"] = new_owner
    new_cfg["repo_name"] = new_repo
    new_cfg["homepage_url"] = new_home
    new_cfg["bundle_id"] = new_bid

    raw_rules: list[tuple[str, str]] = [
        (re.escape(old_bid), new_bid),
        (re.escape(old_bpref), new_bpref),
        (re.escape(old_home), new_home),
        (re.escape(old_slug), new_slug),
        (re.escape(f"{old_owner}/tap/"), f"{new_owner}/tap/"),
        (rf"@{re.escape(old_owner)}\b", f"@{new_owner}"),
    ]
    # Drop no-op pairs and sort longest-first.
    seen: set[str] = set()
    rules: list[tuple[re.Pattern[str], str]] = []
    for pat, repl in sorted(raw_rules, key=lambda pair: len(pair[0]), reverse=True):
        if pat in seen:
            continue
        seen.add(pat)
        # Skip identity replacements.
        if re.fullmatch(pat, repl):
            continue
        rules.append((re.compile(pat), repl))

    renames = []
    if old_bid != new_bid:
        renames.append((f"packaging/{old_bid}.metainfo.xml", f"packaging/{new_bid}.metainfo.xml"))

    skips = {"LICENSE", "tools/brand.json", "tools/rebrand.py", "tools/rebrand_check.py", "harness/suites/s13_brand_audit.py"}
    did_renames, changed_files = run_transform(
        root,
        rules,
        renames,
        dry_run=args.dry_run,
        skip_files=skips,
        line_filter=lambda _rel, line: old_cfg["upstream_repo"] in line,
    )
    if not args.dry_run:
        cfg_path.write_text(json.dumps(new_cfg, indent=2) + "\n", encoding="utf-8")
        changed_files.append((CONFIG_REL.as_posix(), 1))
    else:
        changed_files.append((CONFIG_REL.as_posix(), 1))

    mode = "DRY-RUN" if args.dry_run else "APPLIED"
    print(f"[update-org {mode}] {old_slug} -> {new_slug}, {old_bid} -> {new_bid}, {old_home} -> {new_home}")
    print(f"  {len(did_renames)} file rename(s), {len(changed_files)} file(s) affected")
    for old_rel, new_rel in did_renames:
        print(f"  RENAME {old_rel} -> {new_rel}")
    for rel, n in changed_files:
        print(f"  EDIT   {rel} ({n})")
    return 0


def cmd_rebase_plan(args: argparse.Namespace) -> int:
    print(f"""# Odin <-> Upstream Rebase Plan
# 1. Create a safety backup branch:
git branch backup-pre-rebase-$(date +%Y%m%d)
git fetch upstream

# 2. Rebase pre-rebrand fork commits (still in upstream 'hemo' naming) onto new upstream:
git checkout -b rebase/f-layer {args.last_pre_rebrand}
git rebase --onto {args.upstream} {args.old_base} rebase/f-layer

# 3. Cherry-pick R1 (rebrand toolchain) and deterministically regenerate R2':
git cherry-pick <R1_SHA>
python3 tools/rebrand.py --apply
python3 harness/fixtures/visual/make_test_font.py
git add -A && git commit -m "Apply deterministic mechanical rebrand from Hemoglobin to Odin"

# 4. Cherry-pick R3 (Odin Trident visual assets) and R4 (curated docs/packaging/fork-notes):
git cherry-pick <R3_SHA> <R4_SHA>

# 5. Rebase post-rebrand Odin feature commits (already in 'odin' naming -> minimal conflicts):
git rebase --onto HEAD {args.old_rebrand_tip} main

# 6. Verify zero brand leaks and run Tier B regression harness:
python3 tools/rebrand.py --check-idempotent
python3 tools/rebrand_check.py
python3 harness/verify.py --tier B --odin ./odin
""")
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd")

    p_org = sub.add_parser("update-org", help="Move Odin repo owner/name/bundle ID/homepage URL in one command")
    p_org.add_argument("--repo-owner", required=True)
    p_org.add_argument("--repo-name", required=True)
    p_org.add_argument("--bundle-id", default=None)
    p_org.add_argument("--homepage-url", default=None)
    p_org.add_argument("--dry-run", action="store_true")
    p_org.add_argument("--root", default=str(DEFAULT_ROOT))

    p_reb = sub.add_parser("rebase-plan", help="Print the 6-step layered upstream rebase command sequence")
    p_reb.add_argument("--upstream", default="upstream/main")
    p_reb.add_argument("--old-base", default="v0.7.1")
    p_reb.add_argument("--last-pre-rebrand", required=True)
    p_reb.add_argument("--old-rebrand-tip", required=True)

    ap.add_argument("--apply", action="store_true", help="Apply rebrand changes in place")
    ap.add_argument("--dry-run", action="store_true", help="Preview changes without editing files")
    ap.add_argument("--check-idempotent", action="store_true", help="Exit 0 only if --apply would make no changes")
    ap.add_argument("--root", default=str(DEFAULT_ROOT), help="Repository root directory")

    args = ap.parse_args(argv)
    if args.cmd == "update-org":
        return cmd_update_org(args)
    if args.cmd == "rebase-plan":
        return cmd_rebase_plan(args)
    if not (args.apply or args.dry_run or args.check_idempotent):
        ap.error("specify one of --apply, --dry-run, --check-idempotent, update-org, or rebase-plan")
    return cmd_rebrand(args)


if __name__ == "__main__":
    sys.exit(main())

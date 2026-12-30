#!/usr/bin/env bash
# Fetches the latest CI-built Linux x86-64 `odin` binary artifact into ./dist/odin.
# Usage:
#   tools/fetch-bin.sh [--branch BRANCH] [--run-id ID] [--out DIR]
set -euo pipefail

BRANCH=""
RUN_ID=""
OUT_DIR="./dist"
WORKFLOW="ci.yml"
ARTIFACT="odin-linux-x86_64"

while [[ $# -gt 0 ]]; do
    case "$1" in
        --branch) BRANCH="$2"; shift 2 ;;
        --run-id) RUN_ID="$2"; shift 2 ;;
        --out) OUT_DIR="$2"; shift 2 ;;
        -h|--help)
            sed -n '2,4p' "$0" | sed 's/^# //'
            exit 0
            ;;
        *) echo "Unknown option: $1" >&2; exit 2 ;;
    esac
done

command -v gh >/dev/null 2>&1 || { echo "Error: GitHub CLI (gh) is required." >&2; exit 1; }

if [[ -z "$RUN_ID" ]]; then
    if [[ -z "$BRANCH" ]]; then
        BRANCH="$(git branch --show-current)"
    fi
    RUN_ID="$(gh run list --workflow "$WORKFLOW" --branch "$BRANCH" --status success --limit 1 --json databaseId --jq '.[0].databaseId // empty')"
    if [[ -z "$RUN_ID" ]]; then
        echo "No successful '$WORKFLOW' run found on branch '$BRANCH'." >&2
        echo "Tip: push to 'main' or a 'try/*' branch first, or pass --run-id ID." >&2
        exit 1
    fi
fi

mkdir -p "$OUT_DIR"
rm -f "$OUT_DIR/odin"
echo "Downloading artifact '$ARTIFACT' from run $RUN_ID into $OUT_DIR..."
gh run download "$RUN_ID" --name "$ARTIFACT" --dir "$OUT_DIR"
chmod +x "$OUT_DIR/odin"
echo "Ready: $OUT_DIR/odin"
"$OUT_DIR/odin" --version

#!/usr/bin/env bash
set -euo pipefail
job=${RUN_OUTPUT:?}
sources="$(dirname "$0")/artifact_sources.py"
url=${UCM_GIT_URL:-$(python3 "$sources")}
ref=${UCM_DAILY_SOURCE_REF:-$(python3 "$sources" --ref)}
export GIT_TERMINAL_PROMPT=0
resolved=$(timeout 60 git ls-remote --exit-code "$url" "$ref")
read -r sha actual_ref <<< "$resolved"
[[ $sha =~ ^[a-f0-9]{40}$ && $actual_ref == "$ref" ]]
git init -q "$job/source"
git -C "$job/source" fetch --depth 1 "$url" "$sha"
git -C "$job/source" checkout --detach "$sha"
printf '%s\n' "$sha" | tee "$job/ucm-commit.txt"

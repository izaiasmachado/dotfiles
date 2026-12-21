#!/usr/bin/env bash
set -euo pipefail

# Posts a PUBLISHED inline comment in a single request via the discussions API,
# bypassing the draft_notes + bulk_publish flow. Use this when an instance's
# draft-publish path is broken (e.g. a self-hosted instance returns HTTP 500 on
# `draft_notes/bulk_publish` and the failed publish silently discards the draft).
#
# The discussions endpoint requires a `position[line_code]` (it rejects a blank
# one with 400). This script computes it from the MR diff:
#   line_code = sha1_hex(<file_path>)_<old_pos>_<new_pos>
# where (old_pos, new_pos) are the diff cursor positions of the target line.

usage() {
  cat <<'EOF'
Usage:
  post_inline_comment_direct.sh [--old] <project_ref> <mr_iid> <path> <line> <comment>

Posts a published inline discussion in one call (no draft). <line> is the line
number in the NEW version of the file; pass --old to anchor to a removed line
(line number in the OLD version). The target line must appear in the MR diff.

Examples:
  post_inline_comment_direct.sh my-group/my-app 498 \
    'src/components/Dialogs/ReportDialog.tsx' 56 \
    'This check drops the newly selected item.'

  post_inline_comment_direct.sh --old my-group/my-api 666 \
    'MyApi.Application/Services/Foo.cs' 119 \
    'The removed block had a race condition.'
EOF
}

line_side="new"
while [[ $# -gt 0 ]]; do
  case "$1" in
    --old) line_side="old"; shift ;;
    -h|--help) usage; exit 0 ;;
    *) break ;;
  esac
done

if [[ $# -lt 5 ]]; then
  usage >&2
  exit 1
fi

project_ref="$1"
mr_iid="$2"
file_path="$3"
line_number="$4"
comment="$5"

for bin in glab python3; do
  if ! command -v "$bin" >/dev/null 2>&1; then
    echo "$bin is required" >&2
    exit 1
  fi
done

encoded_project="$(python3 - <<'PY' "$project_ref"
import sys
from urllib.parse import quote
print(quote(sys.argv[1], safe=''))
PY
)"

mr_json="$(glab api "projects/${encoded_project}/merge_requests/${mr_iid}")"
changes_json="$(glab api "projects/${encoded_project}/merge_requests/${mr_iid}/changes")"

read_sha() {
  python3 - <<'PY' "$mr_json" "$1"
import json, sys
print(json.loads(sys.argv[1])["diff_refs"][sys.argv[2]])
PY
}

base_sha="$(read_sha base_sha)"
start_sha="$(read_sha start_sha)"
head_sha="$(read_sha head_sha)"

# Compute line_code by walking the unified diff and tracking old/new cursors.
line_code="$(python3 - <<'PY' "$changes_json" "$file_path" "$line_number" "$line_side"
import json, re, sys, hashlib

changes = json.loads(sys.argv[1])
path = sys.argv[2]
target = int(sys.argv[3])
side = sys.argv[4]  # "new" or "old"

diff = None
for ch in changes.get("changes", []):
    if ch.get("new_path") == path or ch.get("old_path") == path:
        diff = ch.get("diff", "")
        break

if diff is None:
    sys.stderr.write(f"File not found in MR diff: {path}\n")
    sys.exit(2)

old = new = 0
found = None
for line in diff.split("\n"):
    if line.startswith("@@"):
        m = re.match(r"@@ -(\d+)(?:,\d+)? \+(\d+)(?:,\d+)? @@", line)
        if m:
            old, new = int(m.group(1)), int(m.group(2))
        continue
    if not line:
        continue
    tag = line[0]
    if tag == "\\":  # "\ No newline at end of file"
        continue
    if tag == " ":
        if side == "new" and new == target: found = (old, new); break
        if side == "old" and old == target: found = (old, new); break
        old += 1; new += 1
    elif tag == "+":
        if side == "new" and new == target: found = (old, new); break
        new += 1
    elif tag == "-":
        if side == "old" and old == target: found = (old, new); break
        old += 1

if not found:
    sys.stderr.write(
        f"Line {target} ({side} side) is not part of the diff for {path}. "
        "Inline comments must anchor to a line shown in the MR diff.\n")
    sys.exit(3)

old_pos, new_pos = found
print(f"{hashlib.sha1(path.encode()).hexdigest()}_{old_pos}_{new_pos}")
PY
)"

declare -a api_args=(
  "projects/${encoded_project}/merge_requests/${mr_iid}/discussions"
  -X POST
  --form "body=${comment}"
  --form "position[position_type]=text"
  --form "position[base_sha]=${base_sha}"
  --form "position[start_sha]=${start_sha}"
  --form "position[head_sha]=${head_sha}"
  --form "position[line_code]=${line_code}"
)

if [[ "$line_side" == "old" ]]; then
  api_args+=(--form "position[old_path]=${file_path}")
  api_args+=(--form "position[old_line]=${line_number}")
else
  api_args+=(--form "position[new_path]=${file_path}")
  api_args+=(--form "position[old_path]=${file_path}")
  api_args+=(--form "position[new_line]=${line_number}")
fi

glab api "${api_args[@]}"

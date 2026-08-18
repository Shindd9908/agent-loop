#!/usr/bin/env bash
# Read-only validation for the shared .ai/ coordination layer.
set -euo pipefail

script_dir="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=agent-context-lib.sh
source "$script_dir/agent-context-lib.sh"

root="$(agent_context_root)"

failures=0
fail() {
    printf '[agent-context] %s\n' "$*" >&2
    failures=1
}

while IFS= read -r relative; do
    [[ -d "$root/$relative" ]] || fail "missing directory: $relative"
done < <(agent_context_required_dirs)
while IFS= read -r relative; do
    [[ -f "$root/$relative" ]] || fail "missing file: $relative"
    if [[ "$relative" != '.ai/tasks/completed/.gitkeep' && ! -s "$root/$relative" ]]; then
        fail "empty file: $relative"
    fi
done < <(agent_context_required_files)

index="$root/.ai/INDEX.md"
if [[ -f "$index" ]]; then
    if ! agent_context_markers_valid "$index"; then
        fail 'malformed auto-inventory markers in .ai/INDEX.md'
    else
        actual="$(mktemp "${TMPDIR:-/tmp}/agent-context-actual.XXXXXX")"
        expected="$(mktemp "${TMPDIR:-/tmp}/agent-context-expected.XXXXXX")"
        trap 'rm -f "$actual" "$expected"' EXIT
        awk '
            $0 == "<!-- BEGIN AUTO-INVENTORY -->" { capture = 1; next }
            $0 == "<!-- END AUTO-INVENTORY -->" { capture = 0; exit }
            capture { print }
        ' "$index" > "$actual"
        agent_context_inventory "$root" > "$expected"
        cmp -s "$actual" "$expected" || fail 'auto-inventory is out of sync; run scripts/sync-agent-context.sh'
        rm -f "$actual" "$expected"
        trap - EXIT
    fi
fi

if git -C "$root" rev-parse --is-inside-work-tree >/dev/null 2>&1; then
    while IFS= read -r relative; do
        if git -C "$root" check-ignore -q -- "$relative"; then
            fail ".ai must not be ignored by Git: $relative"
        fi
    done < <(agent_context_inventory "$root")
fi

if [[ -d "$root/.ai" ]] && grep -RIlE \
    '(-----BEGIN [A-Z ]*PRIVATE KEY-----|AKIA[0-9A-Z]{16}|gh[pousr]_[A-Za-z0-9_]{20,}|sk-[A-Za-z0-9_-]{20,}|xox[baprs]-[A-Za-z0-9-]{10,})' \
    "$root/.ai" >/dev/null 2>&1; then
    fail 'possible sensitive material detected under .ai/'
fi

if [[ "$failures" -ne 0 ]]; then
    exit 1
fi
printf '[agent-context] OK\n'

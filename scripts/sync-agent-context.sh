#!/usr/bin/env bash
# Refresh only the marker-delimited inventory in .ai/INDEX.md.
set -euo pipefail

script_dir="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=agent-context-lib.sh
source "$script_dir/agent-context-lib.sh"

root="$(agent_context_root)"

index="$root/.ai/INDEX.md"
if [[ ! -f "$index" ]]; then
    printf 'Cannot sync agent context: missing %s\n' "$index" >&2
    exit 1
fi

if ! agent_context_markers_valid "$index"; then
    printf 'Cannot sync agent context: malformed inventory markers in %s\n' "$index" >&2
    exit 1
fi

temp="$(mktemp "${TMPDIR:-/tmp}/agent-context-index.XXXXXX")"
inventory_file="$(mktemp "${TMPDIR:-/tmp}/agent-context-inventory.XXXXXX")"
trap 'rm -f "$temp" "$inventory_file"' EXIT
agent_context_inventory "$root" > "$inventory_file"
awk -v inventory_file="$inventory_file" '
    $0 == "<!-- BEGIN AUTO-INVENTORY -->" {
        print
        while ((getline line < inventory_file) > 0) {
            print line
        }
        close(inventory_file)
        in_inventory = 1
        next
    }
    $0 == "<!-- END AUTO-INVENTORY -->" { in_inventory = 0; print; next }
    !in_inventory { print }
' "$index" > "$temp"
mv "$temp" "$index"
trap - EXIT
rm -f "$inventory_file"

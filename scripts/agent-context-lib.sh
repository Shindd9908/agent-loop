#!/usr/bin/env bash
# Shared, read-only helpers for the agent-context scripts. Requires Bash 3.2+.

agent_context_root() {
    local root

    if root="$(git rev-parse --show-toplevel 2>/dev/null)"; then
        printf '%s\n' "$root"
    else
        cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd
    fi
}

agent_context_inventory() {
    local root="$1"
    local file

    find "$root/.ai" -type f -print |
        while IFS= read -r file; do
            printf '%s\n' "${file#"$root/"}"
        done |
        LC_ALL=C sort
}

agent_context_required_files() {
    cat <<'EOF'
.ai/README.md
.ai/BOOTSTRAP.md
.ai/INDEX.md
.ai/project-context.md
.ai/architecture.md
.ai/conventions.md
.ai/current-state.md
.ai/handoff.md
.ai/decisions/README.md
.ai/lessons/README.md
.ai/lessons/candidates.md
.ai/tasks/active/README.md
.ai/tasks/completed/.gitkeep
EOF
}

agent_context_required_dirs() {
    cat <<'EOF'
.ai/decisions
.ai/lessons
.ai/tasks/active
.ai/tasks/completed
EOF
}

agent_context_markers_valid() {
    local index="$1"
    local begin='<!-- BEGIN AUTO-INVENTORY -->'
    local end='<!-- END AUTO-INVENTORY -->'

    awk -v begin="$begin" -v end="$end" '
        $0 == begin {
            if (state != 0) {
                invalid = 1
                exit
            }
            state = 1
            next
        }
        $0 == end {
            if (state != 1) {
                invalid = 1
                exit
            }
            state = 2
            next
        }
        END {
            exit invalid || state != 2 ? 1 : 0
        }
    ' "$index"
}

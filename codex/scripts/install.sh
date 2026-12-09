#!/bin/sh
# Register this checkout as a local Codex marketplace and refresh its cached plugins.
set -eu

root=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
codex plugin marketplace add "$root"
for name in milestone-flow fleet coding-principles mason-lsp; do
    codex plugin add "$name@harness-codex"
done
python3 "$root/scripts/install_preferences.py"

# A merge into main refreshes Codex's cached copy for other projects.
if git -C "$root" rev-parse --is-inside-work-tree >/dev/null 2>&1; then
    hook=$(git -C "$root" rev-parse --git-path hooks/post-merge)
    case "$hook" in /*) ;; *) hook="$root/$hook" ;; esac
    if [ ! -e "$hook" ]; then
        mkdir -p "$(dirname -- "$hook")"
        cp "$root/scripts/hooks/post-merge" "$hook"
        chmod +x "$hook"
        echo "Installed post-merge hook for Codex plugin refresh."
    elif ! grep -q 'harness-codex-toolkit refresh' "$hook"; then
        echo "Existing post-merge hook left alone; run make install after merges." >&2
    fi
fi

echo "Refreshed 4 plugins and 5 managed agents in ${CODEX_HOME:-$HOME/.codex}. Open a new Codex session and run /hooks if Codex flags updated hook definitions for review."

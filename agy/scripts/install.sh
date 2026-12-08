#!/bin/sh
# Install or refresh all native Antigravity plugins from this toolkit into
# ~/.gemini/config/plugins/ via `agy plugin install`.
set -eu

here=$(cd "$(dirname "$0")/.." && pwd)
plugins_dir="$HOME/.gemini/config/plugins"
plugins="preferences fleet milestone-flow playwright"

for name in $plugins; do
    src="$here/plugins/$name"
    agy plugin validate --strict "$src" >/dev/null
    # Replace symlinked dev installs without `agy plugin uninstall`, which would wipe
    # `enabled: false` state in ~/.gemini/config/config.json. Normal installs overwrite in place.
    if [ -L "$plugins_dir/$name" ]; then
        rm -f "$plugins_dir/$name"
    fi
    agy plugin install "$src"
done

# Install custom status line script for Antigravity CLI
cli_dir="$HOME/.gemini/antigravity-cli"
mkdir -p "$cli_dir"
install -m 755 "$here/scripts/statusline-command.sh" "$cli_dir/statusline-command.sh"

echo ""
agy plugin list

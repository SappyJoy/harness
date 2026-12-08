#!/bin/sh
# Install `heavy` into ~/.local/bin (or $PREFIX) on Linux.
set -eu

here=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
dest_dir="${PREFIX:-$HOME/.local/bin}"

mkdir -p "$dest_dir"
install -m 755 "$here/heavy" "$dest_dir/heavy"

echo "Installed $dest_dir/heavy"
if ! command -v systemd-run >/dev/null 2>&1; then
    echo "Warning: systemd-run was not found on PATH; heavy requires Linux systemd user scopes (cgroup v2)." >&2
fi
case ":${PATH:-}:" in
    *":$dest_dir:"*) ;;
    *) echo "Add $dest_dir to your PATH to run \`heavy\` directly." ;;
esac

#!/bin/sh
# Records and converts the demo of a review (the gate skill's Write mode).
#
#   demo.sh rec OUT.cast SCRIPT [COLSxROWS]   run SCRIPT in a terminal of that size
#                                              (default 100x30) and record what it shows
#   demo.sh gif OUT.cast OUT.gif               a GIF of the recording, for the notes site
#
# SCRIPT is a shell script. For a CLI it runs the commands, with `sleep` between them.
# For a TUI it starts the program in a private tmux server, sends keys with
# `tmux send-keys` in the background, and ends with `exec tmux -L NAME attach`, so the
# recording shows the screen. It must use throwaway data, never the user's.
# The .cast plays anywhere: `asciinema play OUT.cast` (ssh, tmux and nvim's :terminal too).
# Needs asciinema 3 and agg (GitHub releases of asciinema/asciinema and asciinema/agg).

set -u

# agg's colours: background, foreground, then the 16 ANSI colours of kitty's theme (ayu mirage)
THEME=212733,d9d7ce,191e2a,ed8274,a6cc70,fad07b,6dcbfa,cfbafa,90e1c6,c7c7c7,686868,f28779,bae67e,ffd580,73d0ff,d4bfff,95e6cb,ffffff
LIMIT=2000000 # a GIF in the notes stays under 2 MB

die() { echo "demo.sh: $*" >&2; exit 1; }
need() { command -v "$1" >/dev/null 2>&1 || die "$1 isn't installed: $2"; }

case ${1:-} in
rec)
    [ $# -ge 3 ] || die "usage: demo.sh rec OUT.cast SCRIPT [COLSxROWS]"
    need asciinema "download the release binary of asciinema/asciinema into ~/.local/bin"
    [ -f "$3" ] || die "no script $3"
    # v2 so that older players (the asciinema on other machines) can play it too.
    # The idle limit shortens long waits when it is played.
    exec timeout 300 env CODEX_DEMO_SCRIPT="$3" TERM=xterm-256color LC_ALL=C.UTF-8 \
        asciinema rec --headless --overwrite --quiet --return \
        --output-format asciicast-v2 --idle-time-limit 2 --window-size "${4:-100x30}" \
        --command 'exec sh "$CODEX_DEMO_SCRIPT"' "$2"
    ;;
gif)
    [ $# -eq 3 ] || die "usage: demo.sh gif OUT.cast OUT.gif"
    need agg "download the release binary of asciinema/agg into ~/.local/bin"
    [ -f "$2" ] || die "no recording $2"
    # A lower frame rate makes a smaller file; the typing stays readable down to 8
    for fps in 20 12 8; do
        agg --quiet --theme "$THEME" --font-size 14 --fps-cap "$fps" --idle-time-limit 2 \
            --last-frame-duration 3 "$2" "$3" || { rm -f "$3"; die "agg failed"; }
        [ "$(wc -c <"$3")" -le "$LIMIT" ] && exit 0
    done
    rm -f "$3"
    die "$3 is still over 2 MB at 8 fps: record less, or a smaller terminal"
    ;;
*)
    die "usage: demo.sh rec OUT.cast SCRIPT [COLSxROWS] | gif OUT.cast OUT.gif"
    ;;
esac

#!/bin/bash
# Antigravity CLI status line: Ayu Light / Ayu Mirage (following theme-switcher)
# with permission mode and cache-hit %.
# dir (branch) [model · effort] mode ▓▓░░░░░░░░ % · cache %

input=$(cat)

dir=$(printf '%s' "$input" | jq -r '.workspace.current_dir // .cwd // ""')
model=$(printf '%s' "$input" | jq -r '.model.display_name // ""')
effort=$(printf '%s' "$input" | jq -r '.model.effort // empty')
mode=$(printf '%s' "$input" | jq -r '.cycle_mode // "default"')
ctx=$(printf '%s' "$input" | jq -r '.context_window.used_percentage // empty')
cache=$(printf '%s' "$input" | jq -r '
  .context_window.current_usage // empty
  | ((.input_tokens // 0) + (.cache_read_input_tokens // 0) + (.cache_creation_input_tokens // 0)) as $total
  | (.cache_read_input_tokens // 0) as $hit
  | if $total > 0 then ($hit / $total * 100 | round) else empty end' 2>/dev/null)

theme_mode="light"
if [ -r "$HOME/.config/nvim/.theme_state" ]; then
  read -r theme_mode < "$HOME/.config/nvim/.theme_state"
fi

rgb() { printf '\033[38;2;%d;%d;%dm%s\033[0m' "$1" "$2" "$3" "$4"; }
if [ "$theme_mode" = "dark" ]; then
  blue()   { rgb 115 208 255 "$1"; }  # ayu mirage #73D0FF
  green()  { rgb 186 230 126 "$1"; }  # ayu mirage #BAE67E
  purple() { rgb 212 191 255 "$1"; }  # ayu mirage #D4BFFF
  yellow() { rgb 255 213 128 "$1"; }  # ayu mirage #FFD580
  red()    { rgb 242 135 121 "$1"; }  # ayu mirage #F28779
  gray()   { rgb 112 122 140 "$1"; }  # ayu mirage #707A8C
  dim()    { rgb 92 103 115 "$1"; }   # ayu mirage #5C6773
else
  blue()   { rgb 57 158 230 "$1"; }   # ayu light #399EE6
  green()  { rgb 134 179 0 "$1"; }    # ayu light #86B300
  purple() { rgb 163 122 204 "$1"; }  # ayu light #A37ACC
  yellow() { rgb 242 174 73 "$1"; }   # ayu light #F2AE49
  red()    { rgb 240 113 113 "$1"; }  # ayu light #F07171
  gray()   { rgb 138 145 153 "$1"; }  # ayu light #8A9199
  dim()    { rgb 171 176 182 "$1"; }  # ayu light #ABB0B6
fi

branch=""
if [ -n "$dir" ] && git -C "$dir" --no-optional-locks rev-parse --is-inside-work-tree >/dev/null 2>&1; then
  branch=$(git -C "$dir" --no-optional-locks branch --show-current 2>/dev/null)
fi

display_dir=$dir
case "$display_dir" in
  "$HOME"*) display_dir="~${display_dir#"$HOME"}" ;;
esac

# Strip trailing "(Effort)" from display_name if effort is reported separately so it formats as "model · effort"
if [ -n "$effort" ] && [ -n "$model" ]; then
  stripped=$(printf '%s' "$model" | sed -E 's/[[:space:]]*\((Low|Medium|High|XHigh|Max)\)$//i')
  model="$stripped · $effort"
fi

out=$(blue "$display_dir")
[ -n "$branch" ] && out="$out $(green "($branch)")"
[ -n "$model" ] && out="$out $(purple "[$model]")"

case "$mode" in
  auto)         out="$out $(yellow "$mode")" ;;
  plan)         out="$out $(blue "$mode")" ;;
  accept-edits) out="$out $(green "$mode")" ;;
  *)            out="$out $(gray "$mode")" ;;
esac

if [ -n "$ctx" ]; then
  pct=$(printf '%.0f' "$ctx" 2>/dev/null || printf '%s' "${ctx%.*}")
  filled=$(( (pct + 5) / 10 ))
  [ "$filled" -gt 10 ] && filled=10
  bar="" empty="" i=0
  while [ "$i" -lt 10 ]; do
    if [ "$i" -lt "$filled" ]; then bar="$bar▓"; else empty="$empty░"; fi
    i=$((i + 1))
  done
  color=green
  [ "$pct" -ge 75 ] && color=yellow
  [ "$pct" -ge 90 ] && color=red
  out="$out $($color "$bar")$(dim "$empty") $($color "${pct}%")"
fi
[ -n "$cache" ] && out="$out $(gray "· cache ${cache}%")"

printf '%s' "$out"

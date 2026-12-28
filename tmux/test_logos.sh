#!/bin/bash
# Renders logos.conf + badges.conf in private tmux servers. Prints the top of the screen.
set -u
here=$(cd "$(dirname "$0")" && pwd); dir=$(mktemp -d); export SHELL=/bin/bash; fail=0
i() { env -u TMUX tmux -u -S "$dir/in" "$@"; }; o() { env -u TMUX tmux -u -S "$dir/out" "$@"; }
trap 'o kill-server 2>/dev/null; i kill-server 2>/dev/null; rm -rf "$dir"' EXIT
as() { echo "exec -a $1 python3 -c 'import time; time.sleep(60)'"; }
i -f /dev/null new-session -d -x 188 -y 53 "$(as claude)" || exit 1
i source-file "$here/badges.conf" && i source-file "$here/logos.conf" || exit 1
i split-window -h "$(as agy)"; i split-window -v "$(as lazygit)"; i select-pane -t %0 -T TITLE
o -f /dev/null new-session -d -x 188 -y 53 "env -u TMUX tmux -u -S $dir/in attach"
shot() { sleep 1.5; o capture-pane "${@:2}" -p | head -7 | tee "$dir/$1"; }
want() { grep -q "$2" "$dir/$1" || { echo "FAIL $1: no '$2'"; fail=1; }; }
col() { python3 -I -c 'import sys; print(next((l.find(sys.argv[2]) for l in open(sys.argv[1]) if sys.argv[2] in l),-1))' "$dir/$1" "$2"; }
echo "== side by side"; shot side
want side "Claude Code"; want side Antigravity; want side TITLE; want side "0:"
left=$(i display -p -t %1 '#{pane_left}'); c=$(col side Antigravity)
[ "$c" -ge "$left" ] && [ "$c" -le $((left + 14)) ] || { echo "FAIL: agy logo at $c, pane at $left"; fail=1; }
[ "$(sed -n 3p "$dir/side" | cut -c$((left + 1))- | grep -c '▄▀▀  ▀▀▄')" = 1 ] || { echo "FAIL: agy logo rows not aligned"; fail=1; }
echo "== zoomed agy"; i select-pane -t %1; i resize-pane -Z -t %1; shot zoom; want zoom Antigravity
grep -q "Claude Code" "$dir/zoom" && { echo "FAIL: hidden pane shown"; fail=1; }; i resize-pane -Z -t %1
echo "== agy below"; i select-layout even-vertical; shot low; want low "Claude Code"; want low Antigravity
grep -q '#[[{]' "$dir"/{side,zoom,low} && { echo "FAIL: broken format"; fail=1; }
[ "${1:-}" = -e ] && { i select-layout tiled; o capture-pane -e -p | head -4; }
exit $fail

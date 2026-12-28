#!/bin/bash
# Loads badges.conf in a private tmux server and checks the label of each kind of pane.
set -u
here=$(cd "$(dirname "$0")" && pwd)
dir=$(mktemp -d)
t() { env -u TMUX tmux -u -S "$dir/s" "$@"; }
trap 't kill-server 2>/dev/null; rm -rf "$dir"' EXIT
fail=0
export SHELL=/bin/bash  # tmux runs pane commands with it; "exec -a" needs bash
as() { echo "exec -a $1 python3 -c 'import time; time.sleep(60)'"; }  # sleep is a multi-call binary here
t -f /dev/null new-session -d -x 180 -y 50 "$(as claude)" || exit 1
t source-file "$here/badges.conf" || { echo "FAIL: badges.conf does not load"; exit 1; }
[ "$(t show -gwv pane-border-status)" = top ] || { echo "FAIL: pane-border-status is not top"; fail=1; }
check() { # pane, expected text
  t select-pane -t "$1" -T "MYTITLE"
  out=$(t display-message -p -t "$1" '#{E:pane-border-format}')
  plain=$(sed 's/#\[[^]]*\]//g' <<<"$out")
  case "$plain" in *"$2"*) echo "ok: $plain" ;; *) echo "FAIL: want '$2', got: $out"; fail=1 ;; esac
  case "$plain" in *'#{'*|*'#['*|*'}'*|*%[0-9]*) echo "FAIL: broken format: $out"; fail=1 ;; esac
}
split() { t split-window -d -P -F '#{pane_id}' "$1"; t select-layout tiled >/dev/null; }
a=$(split "$(as agy)"); g=$(split "$(as lazygit)")
l=$(split "$(as tail)"); o=$(split "$(as vim)")
t set-option -p -t "$l" @agy_live 1
sleep 1
check %0 "✻ CLAUDE"; check %0 MYTITLE
check "$a" "▲ AGY"; check "$g" "LAZYGIT"; check "$l" "AGY LIVE"; check "$o" "vim"
t select-pane -t "$a" -T localhost
case "$(t display-message -p -t "$a" '#{E:pane-border-format}')" in *localhost*) echo "FAIL: shows the default title localhost"; fail=1 ;; esac
exit $fail

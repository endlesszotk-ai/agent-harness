#!/data/data/com.termux/files/usr/bin/bash
# Run in Termux (not in Ubuntu): opens Claude (left) and agy (right) in tmux. lazygit: Ctrl-b g.
# Already open: just goes back to it.   work new = new Claude chat instead of the last one.
# work full (or: work new full) = with claude.ai connectors; the default leaves them out (about 16k fewer tokens).
# agy --no-server: one process instead of agy plus a background server (about 250 MB less).
set -eu
if [ -n "${TMUX:-}" ]; then echo "อยู่ใน tmux อยู่แล้ว"; exit 1; fi
if [ ! -d /data/data/com.termux/files/usr ] || { [ -f /etc/os-release ] && grep -qi ubuntu /etc/os-release && [ -z "${WORK_TEST:-}" ]; }; then
  echo "พิมพ์ exit ออกจาก Ubuntu ก่อน แล้วรัน work ใหม่ใน Termux"; exit 1
fi
S=${WORK_SESSION:-work}
if ! tmux has-session -t "=$S" 2>/dev/null; then
  read -r rows cols < <(stty size 2>/dev/null) || true
  resume=-c; lean="ENABLE_CLAUDEAI_MCP_SERVERS=false "
  for arg in "$@"; do case "$arg" in new) resume= ;; full) lean= ;; *) echo "ใช้: work [new] [full]"; exit 1 ;; esac; done
  # set -m gives the app its own process group, so the badge shows the app; bash stays after the app closes
  pane() { echo "exec ${WORK_LOGIN-proot-distro login ubuntu --} /bin/bash -lc 'set -m; cd $1; $2; exec bash -l'"; }
  left=$(tmux new-session -d -P -F '#{pane_id}' -s "$S" -x "${cols:-188}" -y "${rows:-53}" "$(pane /root "${lean}claude $resume")")
  tmux split-window -d -h -t "$left" "$(pane /root "agy --no-server")"
  tmux select-pane -t "$left"
fi
[ -n "${WORK_TEST:-}" ] || exec tmux attach -t "=$S"

#!/bin/zsh
# Send a folder from export_clips.py (or export_thumbs.py) to the PC and import it there. Run on the Mac.
#
#   scripts/mac/send_to_pc.sh data/archive/incoming/batch3           # videos: tracker.clip_batch (import, Gemini,
#                                                                    # lines, pre-cuts, frees the PC's batch copy)
#   scripts/mac/send_to_pc.sh data/archive/incoming/batch3 light     # same, then the PC keeps only the small copies
#   scripts/mac/send_to_pc.sh data/archive/incoming/batch3 import    # videos: just tracker.clips import
#   scripts/mac/send_to_pc.sh data/archive/incoming/thumbs1 thumbs   # preview images: tracker.clips thumbs
#
# Uses the "minipc" SSH alias (~/.ssh/config, over Tailscale). Tailscale falls back to a relay when the link has
# been idle (~0.5 MB/s instead of up to the Mac's upload speed direct), so it pings first until the path is direct
# (an open copy moves onto the direct path once there is one).
# Resumable: only files the PC doesn't have at the same size are sent, so after a drop (the Mac slept, Wi-Fi
# changed) running it again picks up where it left off; it retries on its own a few times and keeps the Mac awake
# while it runs. The import is safe to repeat (files already imported are skipped). "run" starts on the PC detached
# and is watched through its log, so a dropped connection doesn't stop it (the watch reconnects).
# PC_DIR overrides where the project lives on the PC.
set -euo pipefail

folder=${1:?usage: send_to_pc.sh <folder> [run|light|import|thumbs]}
kind=${2:-run}
light=""; [[ $kind == light ]] && { kind=run; light=" --light"; }
[[ -f "$folder/manifest.json" ]] || { echo "no manifest.json in $folder"; exit 1; }
PC_DIR=${PC_DIR:-C:/Users/Admin/Documents/events-tracker}
TS=/Applications/Tailscale.app/Contents/MacOS/Tailscale; [[ -x $TS ]] || TS=$(command -v tailscale)
host=$(ssh -G minipc | awk '/^hostname /{print $2}')
SSH_OPTS=(-o ServerAliveInterval=15 -o ServerAliveCountMax=4)
caffeinate -i -w $$ &   # no idle sleep until this script ends

name=$(basename "$folder")
remote="$PC_DIR/data/archive/incoming/$name"
remote_win=${remote//\//\\}

warm_up() {
  for i in {1..30}; do
    if "$TS" ping -c 1 "$host" 2>/dev/null | grep -q "via [0-9\[]"; then echo "direct path"; return; fi
    sleep 1
  done
  echo "still relayed: copying anyway (slower)"
}

missing() {  # local files the PC doesn't have at the same size; manifest.json last
  local have
  have=$(ssh "${SSH_OPTS[@]}" minipc "powershell -NoProfile -c \"Get-ChildItem '$remote_win' -File -EA SilentlyContinue | % { \$_.Name + '|' + \$_.Length }\"" 2>/dev/null | tr -d '\r')
  for f in "$folder"/*(.N); do
    local b=${f:t}
    [[ $b == manifest.json ]] && continue
    grep -qxF "$b|$(stat -f %z "$f")" <<< "$have" || print -r -- "$f"
  done
  grep -qxF "manifest.json|$(stat -f %z "$folder/manifest.json")" <<< "$have" || print -r -- "$folder/manifest.json"
}

echo "copying $name ($(du -sh "$folder" | cut -f1)) to the PC..."
ssh "${SSH_OPTS[@]}" minipc "if not exist \"$remote_win\" mkdir \"$remote_win\"" 2>/dev/null
start=$(date +%s)
for round in {1..8}; do
  warm_up
  todo=("${(@f)$(missing)}"); todo=(${todo:#})
  (( ${#todo} == 0 )) && break
  echo "round $round: ${#todo} file(s) to send"
  for f in $todo; do
    scp -q "${SSH_OPTS[@]}" "$f" "minipc:$remote/" || { echo "  dropped at ${f:t}; retrying in 20 s"; sleep 20; continue 2; }
  done
done
todo=("${(@f)$(missing)}"); todo=(${todo:#})
(( ${#todo} == 0 )) || { echo "${#todo} file(s) still missing after 8 rounds: run this again"; exit 1; }
echo "copied in $(( $(date +%s) - start )) s"
pc="cd /d ${PC_DIR//\//\\} && .venv\\Scripts\\python"
if [[ $kind != run ]]; then
  echo "importing on the PC..."
  ssh "${SSH_OPTS[@]}" minipc "$pc -m tracker.clips $kind data\\archive\\incoming\\$name"
  exit
fi
echo "starting the batch on the PC (import, song ID, Gemini, lines); this can take an hour or more..."
ssh "${SSH_OPTS[@]}" minipc "$pc -m tracker.clip_batch start data\\archive\\incoming\\$name$light"
shown=0
while true; do
  sleep 30
  log=$(ssh "${SSH_OPTS[@]}" -o ConnectTimeout=20 minipc "type ${remote_win}.log" 2>/dev/null | tr -d '\r') || continue
  lines=("${(@f)log}"); lines=(${lines:#})
  for l in "${(@)lines[$((shown + 1)),-1]}"; do [[ $l == DONE* ]] || echo "  $l"; done
  shown=${#lines}
  # any FAILED line ends it (an older PC version wrote its traceback after it)
  failed=${(M)lines:#FAILED*}
  if [[ -n $failed ]]; then echo "${failed[1]}"; echo "fix that, then run this again (it resumes)"; exit 1; fi
  case ${lines[-1]:-} in
    DONE*) print -r -- "${lines[-1]#DONE }" > "$folder.result.json"; echo "done on the PC (result: $folder.result.json)"; exit 0 ;;
  esac
done

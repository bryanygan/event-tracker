#!/bin/zsh
# The next batch for Post from Archive, in one go. Run in Terminal on the Mac (it has Photos access; VS Code doesn't).
#
#   scripts/mac/batch.sh             # the next 100 videos
#   scripts/mac/batch.sh 50          # the next 50
#   scripts/mac/batch.sh --light 60  # the next 60 (or as many as fit), and the PC keeps only the small copies: the
#                                    # full videos stay in iCloud. In a row: for i in {1..20}; do ... --light 60 || break; done
#   scripts/mac/batch.sh --fetch     # bring back the ones you tried to save (--fetch all: every one, as room allows)
#   scripts/mac/batch.sh --resume batch-20261217-0930   # pick up an interrupted batch where it stopped
#   for i in {1..8}; do scripts/mac/batch.sh 100 || break; done   # several in a row; stops on a problem or no room
#
# 1. the PC picks the next videos (confirmed nights, not imported yet, favorites/edits/longest first, turns across
#    nights): tracker.clip_batch pick
# 2. Photos exports them here, downloading from iCloud as needed (scripts/mac/export_clips.py)
# 3. send_to_pc.sh copies them (resumable), then the PC imports them, runs song ID, Gemini moments and clip lines,
#    and deletes its batch copy once each file is safely in its media folder
# 4. if every file made it, this Mac's copy is deleted too
# Everything stays in data/archive/ (git-ignored). Safe to stop and --resume at any step.
set -euo pipefail
cd "$(dirname "$0")/../.."
PY=${OSXPHOTOS_PY:-$HOME/osxphotos-venv/bin/python}
PC_DIR=${PC_DIR:-C:/Users/Admin/Documents/events-tracker}
mode=batch
case ${1:-} in --light) mode=light; shift ;; --fetch) mode=fetch; shift ;; esac
if [[ $mode == batch ]]; then PC_KEEP_GB=${PC_KEEP_GB:-15}; else PC_KEEP_GB=${PC_KEEP_GB:-5}; fi   # free space the PC keeps
pc_free_gb() { ssh minipc "powershell -NoProfile -Command [int]((Get-PSDrive C).Free/1GB)" 2>/dev/null | tr -d '\r' | grep -E '^[0-9]+$' | tail -1; }

if [[ ${1:-} == --resume ]]; then
  name=${2:?usage: batch.sh --resume <batch name>}
  [[ $name == light-* ]] && mode=light
  [[ -f data/archive/${name}_uuids.txt ]] || { echo "no data/archive/${name}_uuids.txt"; exit 1; }
else
  name=$mode-$(date +%Y%m%d-%H%M)
  ask="pick ${1:-100}"
  if [[ $mode != batch ]]; then   # a batch is on the PC twice while it's copied in: take what fits, on both machines
    pc_free=$(pc_free_gb); mac_free=$(df -g . | awk 'NR==2 {print $4}')
    fits=$(( (${pc_free:-0} - PC_KEEP_GB) / 2 )); (( mac_free - 4 < fits )) && fits=$(( mac_free - 4 ))
    (( fits > 0 )) || { echo "== not enough room (Mac ${mac_free} GB free, PC ${pc_free:-?} GB free): stopping"; exit 1; }
    ask="pick ${1:-60} --max-gb $fits"
    if [[ $mode == fetch ]]; then ask="wanted --max-gb $fits"; [[ ${1:-} == all ]] && ask="$ask --all"; fi
  fi
  echo "== choosing the videos on the PC ($ask)..."
  ssh minipc "cd /d ${PC_DIR//\//\\} && .venv\\Scripts\\python -m tracker.clip_batch $ask" \
    > data/archive/${name}_uuids.txt 2> data/archive/${name}_pick.txt || { grep -v -i "post-quantum\|vulnerable\|upgraded\|openssh.com" data/archive/${name}_pick.txt; exit 1; }
  summary=$(grep '^{' data/archive/${name}_pick.txt || true)
  echo "$summary"
  rm -f data/archive/${name}_pick.txt
  count=$(grep -c '^[0-9A-Fa-f]' data/archive/${name}_uuids.txt || true)
  none="nothing left to import: confirm more nights in My shows"
  [[ $mode == light ]] && none="nothing left to import, or nothing small enough for the space there is"
  [[ $mode == fetch ]] && none="nothing to bring back (tap Save video on a clip first), or not enough room for it"
  (( count > 0 )) || { echo "$none"; rm -f data/archive/${name}_uuids.txt; exit 1; }
  # room on both sides first: a chain of batches stops here instead of filling a disk
  need=$(print -r -- "$summary" | python3 -c 'import json,sys; print(int(json.load(sys.stdin)["gb"] + 1))' 2>/dev/null || echo 0)
  mac_free=$(df -g . | awk 'NR==2 {print $4}')
  pc_free=$(pc_free_gb)
  if (( mac_free < need + 3 || ${pc_free:-0} < need + PC_KEEP_GB )); then
    echo "== not enough room for ${need} GB (Mac ${mac_free} GB free, PC ${pc_free:-?} GB free, the PC keeps ${PC_KEEP_GB}): stopping"
    rm -f data/archive/${name}_uuids.txt
    exit 1
  fi
fi
dir=data/archive/incoming/$name

echo "== exporting from Photos into $dir (iCloud downloads can take a while)..."
caffeinate -i "$PY" scripts/mac/export_clips.py --out "$dir" --download --uuids-file data/archive/${name}_uuids.txt
got=$(find "$dir" -type f ! -name '.*' 2>/dev/null | wc -l | tr -d ' ')
if (( got == 0 )); then
  echo "== nothing was exported, so nothing was sent. If it says 'authorization to use Photos', run this in Terminal"
  echo "   yourself (System Settings > Privacy & Security > Photos lets Terminal in), then: scripts/mac/batch.sh --resume $name"
  exit 1
fi

echo "== sending to the PC and finishing it there..."
scripts/mac/send_to_pc.sh "$dir" $([[ $mode == light ]] && echo light || echo run)

ok=$(python3 -c 'import json,sys; r=json.load(open(sys.argv[1])); print("yes" if not r["failed"] and not r["prune"]["kept"] else "no")' "$dir.result.json")
if [[ $ok == yes ]]; then
  rm -rf "$dir"
  echo "== all in; deleted the Mac's copy ($dir)"
else
  echo "== kept $dir: some files didn't import (see $dir.result.json); fix and run: scripts/mac/batch.sh --resume $name"
fi
python3 - "$dir.result.json" <<'EOF'
import json, sys
r = json.load(open(sys.argv[1]))
g, lines = r.get("gemini") or {}, r.get("lines") or {}
print(f"added {r['added']} videos ({r['unchanged']} already in, {len(r['failed'])} failed); songs {r['songs']}")
print(f"Gemini: {g.get('analysed', 0)} analysed, {len(g.get('failed', []))} failed{', stopped: ' + g['stopped'] if g.get('stopped') else ''};"
      f" lines for {lines.get('written', 0)} moments; spent ${r['spent_total_usd']:.2f} of ${r['budget_usd']:.2f} so far")
print(f"freed {r['prune']['freed_gb']} GB on the PC")
if r.get("restored"):
    print(f"back in full quality: {r['restored']}. Save them from Post from Archive now.")
small = r.get("light")
if small:
    print(f"small copies: {small['set_aside']} videos ({small['freed_gb']} GB) now only in iCloud in full; "
          f"{small['waiting']} still whole {small['why'] or ''}")
    if small["waiting"] > small["set_aside"]:  # Gemini down or out of budget: more batches would only fill the disk
        sys.exit("== most weren't finished, so stopping here: check the messages above before the next batch")
EOF
[[ $ok == yes ]] || exit 1  # a kept copy stops a chain of batches before the Mac fills up

#!/bin/zsh
# The next batch for Post from Archive, in one go. Run in Terminal on the Mac (it has Photos access; VS Code doesn't).
#
#   scripts/mac/batch.sh             # the next 100 videos
#   scripts/mac/batch.sh 50          # the next 50
#   scripts/mac/batch.sh --resume batch-20261217-0930   # pick up an interrupted batch where it stopped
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

if [[ ${1:-} == --resume ]]; then
  name=${2:?usage: batch.sh --resume <batch name>}
  [[ -f data/archive/${name}_uuids.txt ]] || { echo "no data/archive/${name}_uuids.txt"; exit 1; }
else
  n=${1:-100}
  name=batch-$(date +%Y%m%d-%H%M)
  echo "== picking the next $n videos on the PC..."
  ssh minipc "cd /d ${PC_DIR//\//\\} && .venv\\Scripts\\python -m tracker.clip_batch pick $n" \
    > data/archive/${name}_uuids.txt 2> data/archive/${name}_pick.txt || { grep -v -i "post-quantum\|vulnerable\|upgraded\|openssh.com" data/archive/${name}_pick.txt; exit 1; }
  grep '^{' data/archive/${name}_pick.txt || true
  rm -f data/archive/${name}_pick.txt
  count=$(grep -c '^[0-9A-Fa-f]' data/archive/${name}_uuids.txt || true)
  (( count > 0 )) || { echo "nothing left to import: confirm more nights in My shows"; rm -f data/archive/${name}_uuids.txt; exit 0; }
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
scripts/mac/send_to_pc.sh "$dir" run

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
EOF

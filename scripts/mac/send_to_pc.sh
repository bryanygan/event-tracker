#!/bin/zsh
# Send a folder from export_clips.py (or export_thumbs.py) to the PC and import it there. Run on the Mac.
#
#   scripts/mac/send_to_pc.sh data/archive/incoming/pilot            # videos: tracker.clips import
#   scripts/mac/send_to_pc.sh data/archive/incoming/thumbs1 thumbs   # preview images: tracker.clips thumbs
#
# Uses the "minipc" SSH alias (~/.ssh/config, over Tailscale). Tailscale falls back to a relay when the link has
# been idle (0.5 MB/s instead of ~1.7 MB/s direct between our two networks), so it pings first until the path is
# direct. PC_DIR overrides where the project lives on the PC.
set -euo pipefail

folder=${1:?usage: send_to_pc.sh <folder> [import|thumbs]}
kind=${2:-import}
[[ -f "$folder/manifest.json" ]] || { echo "no manifest.json in $folder"; exit 1; }
PC_DIR=${PC_DIR:-C:/Users/Admin/Documents/events-tracker}
TS=/Applications/Tailscale.app/Contents/MacOS/Tailscale; [[ -x $TS ]] || TS=$(command -v tailscale)
host=$(ssh -G minipc | awk '/^hostname /{print $2}')

echo "warming up a direct Tailscale path..."
for i in {1..30}; do
  if "$TS" ping -c 1 "$host" 2>/dev/null | grep -q "via [0-9\[]"; then echo "direct"; break; fi
  [[ $i == 30 ]] && echo "still relayed: copying anyway (slower)"
  sleep 1
done

name=$(basename "$folder")
size=$(du -sh "$folder" | cut -f1)
echo "copying $name ($size)..."
start=$(date +%s)
scp -q -r "$folder" "minipc:$PC_DIR/data/archive/incoming/"
echo "copied in $(( $(date +%s) - start )) s; importing on the PC..."
ssh minipc "cd /d ${PC_DIR//\//\\} && .venv\\Scripts\\python -m tracker.clips $kind data\\archive\\incoming\\$name"

#!/usr/bin/env bash
# ExecStopPost for the ow-autonomy waves: runs even if the wave was killed (RuntimeMaxSec,
# systemctl stop). Only if the shared GPU lease is still held by "ow-autonomy" (i.e. our
# wave died holding it) does it unload OUR model and release OUR lease. It never touches
# another holder's lease or any other model.
set -uo pipefail
MODEL="${1:?model}"
LEASE="/mnt/disks/disk-socrateai-local-1/gpu_lease/gpu_lease.py"
# Read the raw lease record: status() reports a dead holder's lease as "free", but we
# still want to clean up after our own crashed wave.
holder="$(/usr/bin/python3 -I -c 'import json,sys
try: print(json.load(open(sys.argv[1])).get("holder",""))
except Exception: print("")' /mnt/disks/disk-socrateai-local-1/gpu_lease/t4.json)"
if [[ "${holder}" == "ow-autonomy" ]]; then
  /usr/bin/curl -s --noproxy '*' -m 60 http://127.0.0.1:11434/api/generate \
    -d "{\"model\": \"${MODEL}\", \"keep_alive\": 0}" >/dev/null || true
  /usr/bin/python3 -I "${LEASE}" release --holder ow-autonomy || true
fi
exit 0

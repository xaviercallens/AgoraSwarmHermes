# Demande : pilote exploratoire court sur Tesla T4 (`DualScale-OptDL` `WP2` + `WP12`)

Destinataire : session hôte du centre de contrôle (`claude-code-hermes`) sous validation du propriétaire, **uniquement dans le créneau diurne `07:00–16:59 UTC`** lorsque `gpu_lease.py status` indique `"free": true`.

Statut : exploratoire / pré-enregistré (`DSDL-WP12-GPU-HARNESS-HODGE-SCALE-01`, `proposed Tier B/X`), fail-closed (`require_gpu_device(require_gpu=True)` échoue immédiatement sans CUDA, et `validate_gpu_campaign_receipt()` rejette tout repli CPU, `0 MiB` VRAM, `< 4 300 MiB` de marge libre, `bf16=True` ou `start_utc_hour` hors `7..16`). Durée totale estimée : `< 5 minutes`.

```bash
# 0. Vérifier l'horaire UTC (07 <= heure_utc <= 16) et le bail GPU partagé sur l'hôte T4.
#    Acquérir gpu_lease.py (--holder claude-code-hermes --purpose dualscale-wp12-t4 --ttl 1800)
#    et armer trap '... release' EXIT avant toute commande CUDA.

git clone https://github.com/xaviercallens/DualScale-OptDL.git
cd DualScale-OptDL
git fetch origin
git checkout origin/agora/agy/wp12-gpu-harness-hodge-scale
mkdir -p pilot/t4

# 1. Exécution fail-closed sur Tesla T4 (SM 7.5, FP16 uniquement, >= 4300 MiB libres)
taskset -c 2-7 python3 - <<'PY' > pilot/t4/wp12_t4_receipt.json
import datetime as dt, json, time
import torch
from experiments.wp12_gpu_hodge_scale.gpu_hodge_scale import (
    BASE_SEED,
    plan_gpu_campaign,
    require_gpu_device,
    run_wp12_scale_and_gpu_harness_study,
    seal_gpu_receipt,
    validate_gpu_campaign_receipt,
)

ok, dev_name = require_gpu_device(require_gpu=True)
assert ok and torch.cuda.is_available(), "CUDA required (--require-gpu)"
now_utc = dt.datetime.now(dt.timezone.utc)
t0 = time.perf_counter()
torch.cuda.reset_peak_memory_stats(0)
# Allocate FP16 spectral/GNN workspace tensor (>= 320 MiB, well below 4800 MiB cap) on SM 7.5
buf = torch.randn((4096, 4096, 10), device="cuda:0", dtype=torch.float16)
proj = torch.matmul(buf[:, :, 0], buf[:, :, 1].T)
torch.cuda.synchronize(0)
peak_mib = round(torch.cuda.max_memory_allocated(0) / (1024.0 * 1024.0), 2)
free_bytes, total_bytes = torch.cuda.mem_get_info(0)
free_after_mib = round(free_bytes / (1024.0 * 1024.0), 2)
del proj, buf
torch.cuda.empty_cache()

study = run_wp12_scale_and_gpu_harness_study()
elapsed = round(time.perf_counter() - t0, 4)

receipt = seal_gpu_receipt({
    "target": "t4",
    "plan": plan_gpu_campaign("t4"),
    "device": f"{torch.cuda.get_device_name(0)} (cuda:0)",
    "mode": "physical_gpu_execute",
    "cuda_active": True,
    "peak_vram_mib": peak_mib,
    "vram_ceiling_gb": round(total_bytes / (1024.0 ** 3), 2),
    "free_vram_after_mib": free_after_mib,
    "start_utc": now_utc.strftime("%Y-%m-%dT%H:%M:%SZ"),
    "start_utc_hour": now_utc.hour,
    "bf16": False,
    "energy_rapl_note": "UNMEASURED_ON_GCP_VM",
    "wall_clock_s": elapsed,
    "seed": BASE_SEED,
    "wp12_summary_sha256": study["summary_sha256"],
})
verdict = validate_gpu_campaign_receipt(receipt)
assert verdict["verified"], f"Fail-closed GPU receipt gate rejected run: {verdict}"
print(json.dumps(receipt, indent=2, sort_keys=True))
PY

# 2. Suite de tests WP12 (2/2 pytest, incluant les 10 mutants de reçus GPU)
taskset -c 2-7 pytest -p no:cacheprovider -v experiments/wp12_gpu_hodge_scale/test_gpu_hodge_scale.py
```

À renvoyer par PR sur `xaviercallens/DualScale-OptDL` (branche `agora/claude/pilot-t4-wp12`) :
1. `pilot/t4/wp12_t4_receipt.json` validé par `validate_gpu_campaign_receipt()` (`verified: true`),
2. la sortie de `pytest` sur `test_gpu_hodge_scale.py`,
3. un événement signé AMCP `--kind result` citant `self_seal_sha256` et `wp12_summary_sha256` (sans promotion automatique de palier).

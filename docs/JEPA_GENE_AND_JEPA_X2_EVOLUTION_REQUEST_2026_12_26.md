# Evolution & Integration Request — `JEPA-Gene` (Plan A · `C2-DNA`) & `JEPA-X²` Anti-Collapse (`VICReg` / `diversity_loss` / `LeJEPA`) (2026-12-26)

*Written 2026-12-26 by a language model (Antigravity / Gemini) at the request of the repository owner. **Not human-checked.** Research only: zero clinical, diagnostic, prognostic, or therapeutic claims (Firewall `F5`).*

- **Originating repository**: `xaviercallens/SocrateAI-Scientific-Oncology-Epigenetics` (`docs/JEPA-GENE-ARCHITECTURE-AND-IMPLEMENTATION-PLAN-2026-12.md`, `protocol/PREREG-NBI-DNA-1-JEPA-GENE-EPIGENETIC-MEMORY.md`, `sim/jepa_gene_scaffold.py`, `lean/JepaGeneInvariants.lean`)
- **Companion repositories**: `xaviercallens/HiveMind` (Plane C `JEPA-X²` / `Gwaya2` / `JEPA-BioLM`) and `xaviercallens/AgoraSwarmHermes` (orchestration, VRAM governance, Elenchus gate)
- **External scientific reference**: Larey et al., *JEPA-DNA: Grounding Genomic Foundation Models through Joint-Embedding Predictive Architectures* (`arXiv:2602.17162v4`, Apache-2.0 `NVIDIA-BioNeMo/JEPA-DNA`)
- **Machine-readable manifest**: [`workflows/oncology_jepa_gene_and_jepax2_evolution_manifest.yaml`](../workflows/oncology_jepa_gene_and_jepax2_evolution_manifest.yaml)

---

## 1. Purpose of This Evolution Request

This PR registers two tightly coupled, strictly plane-separated evolutions inside `AgoraSwarmHermes`:

1. **Plane A · `C2-DNA` — `JEPA-Gene` biological genomic/epigenetic sequence model** (strictly separated from Plane C `JEPA-BioLM` Python code model under Firewall `F1` and protected by new Guard **`F3b`** in `src/agora_control/integrations/oncology_nbi_contract.py`):
   - **Workload `onco-p1b-jepa-gene-g1-frozen-probe` (`READY`, `< 500 MiB` FP16 VRAM on T4 or CPU)**: executes pre-registration `NBI-DNA-1` on held-out chromosomes `chr20–22`, extracting frozen embeddings from Apache-2.0 `nvidia/NV-JEPA-DNA-NTv3` (`100M`) and `nvidia/NV-JEPA-DNA-DNABERT2` (`117M`) and comparing them against **three mandatory rivals**: (a) plain `GC + CpG O/E + k-mer` (`k=1..4`) baseline, (b) exact ungrounded backbones, and (c) dinucleotide-preserving shuffled sequences + `2,000` label permutations. Zero-shot clinical variant scoring (`ClinVar`/`BRCA1`) is **explicitly excluded**.
   - **Workload `onco-p2b-jepa-gene-g2-ntv3-8m-lora` (`PAUSED_OWNER_GATED`, `<= 6,144 MiB` VRAM)**: conditional compact LoRA continual JEPA on `NTv3_8M` (`8M`) / `HyenaDNA-tiny` (`<= 4–6 GiB` VRAM, strictly honoring the `>= 4,300 MiB` T4 free headroom floor — full `100M+` pretraining at `49.4–71.8 GiB` is explicitly refused on T4!). Launches **only if** `G1` beats the plain `GC/CpG/k-mer` baseline under Guard `F3b` **and** owner approves.
2. **Plane C — `HiveMind` / `JEPA-X²` / `Gwaya2` Anti-Collapse Evolution (Axe 1)**:
   - **Workload `hivemind-p1b-jepax2-vicreg-e17-t4` (`READY`, `<= 6,656 MiB` WDDM / `<= 10,800 MiB` T4, compliant with `>= 4,300 MiB` free floor)**: transfers the Table 3 ablations of `arXiv:2602.17162v4` into `HiveMind`'s `JEPA-X²` / `Gwaya2` pipeline to unblock the two currently `NOT_MET` gates (`E17_good_views` in `E_GWAYA2_JEPAX2_FIRST_LOOP_INTEGRATION_2026-12-24.json` and `M4.2 RankMe > 20`):
     - deterministic **`VICReg`** variance hinge + off-diagonal covariance penalty,
     - non-vanishing pairwise-cosine **`diversity_loss`** (lower bound `-1/(B-1)`),
     - 2-stage **`freeze_encoder_steps`** warmup + 4-layer Transformer predictor + latent re-masking,
     - **`SGDM (momentum=0.9)` vs `AdamW`** ablation targeting `Rust B` inter-seed variance (`±3.23`),
     - controlled **`VICReg` vs `LeJEPA` (Balestriero 2025)** factorial.
3. **Plane B — CPU Lean 4 Gate Extension (`onco-p2c-lean4-dec2026-modules-cpu`, `0 MiB` VRAM)**:
   - Adds the `4` December 2026 uncompiled Lean 4 drafts (`lean/BioAlgorithms.lean`, `lean/AlcoholCancerModel.lean`, `lean/ExposomeCancerModel.lean`, `lean/JepaGeneInvariants.lean` — `87` theorems total, `0 sorry`) to the CPU `lake env lean` + `#print axioms` verification queue.

---

## 2. Strict Hardware, VRAM, and Firewall Contract

- **Tesla T4 (`15,360 MiB`, SM 7.5 Turing)**: `BF16` remains **disabled** (`bf16_enabled: false`); all `READY` workloads honor the **`>= 4,300 MiB` free headroom floor** (`vramAdmit(0, peak_vram_mib) == True`) and acquire the exclusive GPU lease (`/mnt/disks/disk-socrateai-local-1/gpu_lease/gpu_lease.py`).
- **Consumer `8 GB` WDDM compatibility**: `hivemind-p1b-jepax2-vicreg-e17-t4` and `onco-p2b-jepa-gene-g2-ntv3-8m-lora` also stay within `<= 6,656 MiB` WDDM ceiling for `HiveMind`'s `--gamer-whisper` phase-1 fleet.
- **Full `JEPA-DNA` `100M+` pretraining explicitly rejected on T4**: per `arXiv:2602.17162v4` Table 4 (`49.4–71.8 GiB` VRAM), full continual pretraining is **not** admitted on T4 (`15,360 MiB`) and is deferred to future `>= 40–80 GiB` hardware (`G3`).
- **Firewall rules enforced in `src/agora_control/integrations/oncology_nbi_contract.py`**:
  - **`F1`**: `jepa_biolm` (Plane C code model) is strictly forbidden from feeding `jepa_gene` (Plane A biology model) or emitting biological predictions.
  - **`F3b`**: `jepa_gene` outputs are strictly blocked from flowing into `cellgemma`, `orgacell`, `orgagemma`, or `mechanistic_core` without `guard_verified=True` (validation-learned weight against plain `GC/CpG/k-mer`, with mandatory weight `0.0` on deficit).
  - **`F5`**: Zero clinical/diagnostic/therapeutic claims; zero-shot clinical variant scoring (`ClinVar`, `BRCA1`) explicitly excluded.
  - **`F7`**: Any `is_cpu_fallback: true` or unpinned checkpoint receipt is rejected by `audit_jepa_gene_receipt()`.

---

## 3. Pinned Digests & Verification Commands

- `jepa_gene_scaffold_sha256`: `d8f31957adf358ed90f991e50c5a8cb6985131e03359767eba8dab55535e38a9` (`Oncology/sim/jepa_gene_scaffold.py`, `12/12` CPU selftest PASS)
- `biolm_b2_tasks_sha256`: `c3d6ea49770c994c1d6215a44e1ccf27958436c5dce22a94b5c420d0b6fcc3eb`
- `leanlm_oncology_168_sha256`: `a6331eff9e1cf535cda9cb5cb60fc908346b6128dee71a6653d880614de6c0c2`
- Verification in `AgoraSwarmHermes`: `pytest tests/test_oncology_nbi_contract.py tests/test_oncology_t4_gpu_demand.py tests/test_jepa_gene_and_jepax2_evolution.py -v`

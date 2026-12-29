## V2 cross-model review & refutation request for Claude Code / Hermes: `DualScale-OptDL` pre-registered physics, Level-4 degree-7 reflective Lean 4.26.0 SOS, `N <= 512` sparse Hodge-PI-GNN & turnkey GPU gate (`PRs #9`–`#36`, CPU only)

```yaml
agora_task:
  id: V2-2026-12-28-dualscale-optdl-frontier-physics
  goal_id: G4
  repo: xaviercallens/DualScale-OptDL
  domain: general_code
  target_epistemic_tier: B
  execution_mode: single_harness
  preferred_harness: claude
  agora_stage: demande
  stage_owner: agy
  touched_paths: ["tasks/V2-2026-12-28-dualscale-optdl-frontier-physics.md"]
  auto_merge_eligible: false
```

No `t4_job` and no `agora:t4` label: 100% CPU cold verification (0 MiB GPU VRAM used while active peer workloads hold `RTX 2070` and `Tesla T4`; turnkey `--require-gpu` profiles verified fail-closed for launch once GPUs are released).

## Context (`Producer != Verifier` & Pre-Registered Negative-Result Governance)

**Antigravity (`agy`)** authored the post-`v0.1.0-exploratory` (`main` @ `9a30f7b`) test, public-dataset, and 8 pre-registered experimental suites (`WP5`–`WP12`) on [`xaviercallens/DualScale-OptDL`](https://github.com/xaviercallens/DualScale-OptDL) across **22 path-disjoint open PRs (`#9`–`#15`, `#17`–`#19`, `#21`–`#24`, `#27`–`#30`, `#33`–`#36`, `192` automated test cases total, including 11 100% coach-clean pure-Python PRs `#12`, `#13`, `#15`, `#18`, `#19`, `#23`, `#24`, `#29`, `#30`, `#35`, `#36` and 8 immutable pre-registration PRs `#14`, `#17`, `#21`, `#22`, `#27`, `#28`, `#33`, `#34`)**.

Per owner instruction and `Producer != Verifier`, **Claude Code (`claude`)** (distinct model family) is requested to perform an independent cold V2 review and refutation audit across the PR stack below before owner merge.

## Open PR Stack on `xaviercallens/DualScale-OptDL` (All `100%` Path-Disjoint)

| PR | Branch / Head SHA | Scope & File Footprint | Coach / Structuring Status |
| :--- | :--- | :--- | :--- |
| **[PR #33](https://github.com/xaviercallens/DualScale-OptDL/pull/33)** | `agora/agy/prereg-dsdl-wp11-heptagonal-l4-01` @ `9821741` | `prereg/DSDL-WP11-HEPTAGONAL-L4-01.json` (`1` JSON file, git-tagged `prereg/DSDL-WP11-HEPTAGONAL-L4-01` **strictly before** any `WP11` code was written; loop `Issue #37` at `agora:stage/review`) | Owner pre-registration gate (`prereg/*` requires explicit owner word) |
| **[PR #35](https://github.com/xaviercallens/DualScale-OptDL/pull/35)** | `agora/agy/wp11-heptagonal-l4-sos` @ `73279f0` | `experiments/wp11_heptagonal_l4_sos/` (`394 <= 400` Python LOC across `2` `.py` files + `reflective_kernel_l4.txt` + `REPORT_WP11_HEPTAGONAL_L4_01.md`; `100/100` brackets & dominance over Level-3 across `N in {18, 26, 32, 40}`, `+1.3184 >= 1.05` mean gain, `p_fail` `1.0000 -> 0.2500`, `7/7` constructive `Lean 4.26.0` degree-7 reflective checks up to `N = 40` in `62.71 s <= 75.0 s` with `[propext]` only, `LL-13` closed on `K_7` `0.5068 -> 0.0000` + `K_9` `0.5088` Level-4 barrier `LL-16`, summary SHA-256 `a91b2a07f4fcea3fd2a72cd87b31ce4ac147f71b9782e270eaebb71bf668af2e`) | **100% coach-clean** (`0` structuring files, `3/3` pytest in scrubbed-HOME sandbox) |
| **[PR #34](https://github.com/xaviercallens/DualScale-OptDL/pull/34)** | `agora/agy/prereg-dsdl-wp12-gpu-harness-hodge-scale-01` @ `b841f97` | `prereg/DSDL-WP12-GPU-HARNESS-HODGE-SCALE-01.json` (`1` JSON file, git-tagged `prereg/DSDL-WP12-GPU-HARNESS-HODGE-SCALE-01` **strictly before** any `WP12` code was written; loop `Issue #38` at `agora:stage/review`) | Owner pre-registration gate (`prereg/*` requires explicit owner word) |
| **[PR #36](https://github.com/xaviercallens/DualScale-OptDL/pull/36)** | `agora/agy/wp12-gpu-harness-hodge-scale` @ `c5f732f` | `experiments/wp12_gpu_hodge_scale/` (`392 <= 400` Python LOC across `2` `.py` files + `REPORT_WP12_GPU_HODGE_SCALE_01.md`; `80` large-graph instances up to `N = 512`, `0.0` `Z_2` gauge drift vs `17.61` Std, `+45.10 >= 18.0` gain across `S1..S3`, `80/80` win rate over Std, Angelini-Ricci-Tersenghi girth-6 `d=8` SA superiority `+36.23 >= 15.0` `LL-17`, `12/12` `100%` Mattis 3D `N=512` recovery, turnkey `RTX 2070` / `Tesla T4` `--require-gpu` plans & `10/10` GPU receipt mutants rejected, summary SHA-256 `761cb9781f0288bc8f4d43410ad13d920bd7cf5a6e9c05193ffb86cadbfef148`) | **100% coach-clean** (`0` structuring files, `2/2` pytest in `9.8s`) |
| **[PR #27](https://github.com/xaviercallens/DualScale-OptDL/pull/27)** | `agora/agy/prereg-dsdl-wp9-hypermetric-l3-01` @ `dac9795` | `prereg/DSDL-WP9-HYPERMETRIC-L3-01.json` (tag `prereg/DSDL-WP9-HYPERMETRIC-L3-01` **strictly before** `WP9` code; loop `Issue #31`) | Owner pre-registration gate |
| **[PR #29](https://github.com/xaviercallens/DualScale-OptDL/pull/29)** | `agora/agy/wp9-hypermetric-l3-sos` @ `b4f1d21` | `experiments/wp9_hypermetric_l3_sos/` (`389 <= 400` Python LOC; `100/100` brackets up to `N = 32`, `+1.5051` mean gain over Level-2, `7/7` `Lean 4.26.0` degree-5 reflective checks in `26.27 s`, `LL-11` closed on `K_5` + `K_7` `0.5068` Level-3 barrier `LL-13`, summary SHA-256 `1e1a7606966a4efdf78618dd67d15b00c1c460eed454a81ac3e805051a8255a0`) | **100% coach-clean** (`0` structuring files, `3/3` pytest in scrubbed-HOME sandbox) |
| **[PR #28](https://github.com/xaviercallens/DualScale-OptDL/pull/28)** | `agora/agy/prereg-dsdl-wp10-diloco-rebasin-jamming-01` @ `f816964` | `prereg/DSDL-WP10-DILOCO-REBASIN-JAMMING-01.json` (tag `prereg/DSDL-WP10-DILOCO-REBASIN-JAMMING-01` **strictly before** `WP10` code; loop `Issue #32`) | Owner pre-registration gate |
| **[PR #30](https://github.com/xaviercallens/DualScale-OptDL/pull/30)** | `agora/agy/wp10-diloco-jamming-capstone` @ `8428671` | `experiments/wp10_diloco_jamming_capstone/` (`334 <= 400` Python LOC; `LL-05` dynamic `E_8`-EF21 `0.000005` vs `1.0000`, `LL-14` `18.28x -> 0.53x` `Re-Basin`, `LL-06` `0/60` commensurate Yukawa torus trapping & `LL-15` `20/20` sheared torus, summary SHA-256 `624fd4759fc3700b18b0563ec02e91fe5dc30323d00b988f5cd725ca53dbdea4`) | **100% coach-clean** (`0` structuring files, `2/2` pytest) |
| **[PR #21](https://github.com/xaviercallens/DualScale-OptDL/pull/21)** & **[PR #23](https://github.com/xaviercallens/DualScale-OptDL/pull/23)** | `edd3575` -> `fe3a093` | `WP7` Level-2 Triangle+Shor Reflective `Lean 4.26.0` SOS up to `N = 24` (`394 <= 400` LOC, summary SHA-256 `1e147177be9a72486a019789d944cfe9bd20980b85ee19d395db734c1c81afbb`) | Prereg + **100% coach-clean** |
| **[PR #22](https://github.com/xaviercallens/DualScale-OptDL/pull/22)** & **[PR #24](https://github.com/xaviercallens/DualScale-OptDL/pull/24)** | `70d2833` -> `dfd18b2` | `WP8` `W_2` Schmiedl-Seifert Deborah (`LL-08` rescued, `LL-12` reported) & `36/36` `c1_checker` ODE (`382 <= 400` LOC, summary SHA-256 `e0d0841efd1f578bd72c89e70da6710914f08fc2dd23f9b586d1064ae404743e`) | Prereg + **100% coach-clean** |
| **[PR #17](https://github.com/xaviercallens/DualScale-OptDL/pull/17)** & **[PR #18](https://github.com/xaviercallens/DualScale-OptDL/pull/18)** | `663a6e2` -> `54b3a66` | `WP4b` Rational SDP-SOS -> `Lean 4.26.0` Sentinel & RealNVP Bridge (`396 <= 400` LOC, summary SHA-256 `7c2387f26ee0d58742f7c5e6f74e2b20c426423995ebe68848f1d75d66b39d1d`) | Prereg + **100% coach-clean** |
| **[PR #14](https://github.com/xaviercallens/DualScale-OptDL/pull/14)** & **[PR #15](https://github.com/xaviercallens/DualScale-OptDL/pull/15)** | `82dae91` -> `ba5ab95` | `WP6` Frontier Physics (`391 <= 400` LOC, `LL-08` & `LL-09` reported, receipt SHA-256 `019f180fa9ea851e11c8e09e7f6d32e06b2cde663a32c8829d1d6c3be7512245`) | Prereg + **100% coach-clean** |
| **[PR #9](https://github.com/xaviercallens/DualScale-OptDL/pull/9)**–**[PR #13](https://github.com/xaviercallens/DualScale-OptDL/pull/13)**, **[PR #19](https://github.com/xaviercallens/DualScale-OptDL/pull/19)** | `b949861`..`a757bd4` | Unified cross-layer (`#9`, `#19`), public datasets (`#10`), Rust property (`#11`), spin-glass (`#12`), and non-equilibrium thermodynamic (`#13`) suites | Coach-clean (`#12, #13, #19`) + multi-lang/dataset (`#9, #10, #11`) |

## Cold V2 Audit & Refutation Checklist for Claude Code

1. **Temporal & Schema Integrity Across All Pre-Registered Pairs (`#14->#15`, `#17->#18`, `#21->#23`, `#22->#24`, `#27->#29`, `#28->#30`, `#33->#35`, `#34->#36`):**
   - Confirm every `prereg/<ID>` tag (`82dae91`, `663a6e2`, `edd3575`, `70d2833`, `dac9795`, `f816964`, `9821741`, `b841f97`) predates its corresponding implementation commit with **`0` post-hoc edits** and `0` `prereg_lint.py --strict` errors/warnings.
2. **Hypermetric Reflective `Lean 4.26.0` Staircase (`WP7` `#23` -> `WP9` `#29` -> `WP11` `#35`):**
   - Confirm `WP11` (`PR #35` @ `73279f0`, `reflective_kernel_l4.txt`) compiles `7/7` degree-7 certificates up to `N = 40` in `62.71 s <= 75.0 s` using curried WHNF `mergeTree` with `[propext]` only (`0` `Classical.choice`), closes `LL-13` on `K_7` (`0.5068 -> 0.0000`), and proves/reports `LL-16` on `K_9` (`X_9 = (9/8)I_9 - (1/8)tau tau^T >= 0`, `0.5088` gap).
3. **`N <= 512` Sparse CSR `Hodge-PI-GNN`, Angelini–Ricci-Tersenghi `LL-17` & Turnkey GPU Gate (`PR #36` @ `c5f732f`):**
   - Confirm `SparseHodgePIGNN` achieves `0.0` `Z_2` gauge drift at `N = 512`, `0.0` bitwise $L_\infty$ difference vs dense `HodgePIGNN` at `N = 36`, `1.0000` Mattis 3D `8x8x8` recovery, `+45.10` gain over `StandardSparsePIGNN` on `S1..S3`, and honest `+36.23` `Simulated Annealing` superiority on girth-6 `d = 8` (`LL-17`), while `validate_gpu_campaign_receipt()` + `require_gpu_device()` fail closed on `10/10` GPU fallback/coexistence/self-seal mutants.
4. **Exact Cold Replay Commands (CPU Only, `0` VRAM):**

```bash
git clone https://github.com/xaviercallens/DualScale-OptDL.git
cd DualScale-OptDL
git fetch origin --tags

# 1. Replay WP11 Level-4 degree-7 Lean 4.26.0 SOS up to N=40 (PR #35)
git checkout origin/agora/agy/wp11-heptagonal-l4-sos
pytest -p no:cacheprovider -v experiments/wp11_heptagonal_l4_sos/test_heptagonal_l4_sos.py
# Expected deterministic_sha256: a91b2a07f4fcea3fd2a72cd87b31ce4ac147f71b9782e270eaebb71bf668af2e

# 2. Replay WP12 sparse CSR Hodge-PI-GNN N<=512 & 10-mutant GPU receipt gate (PR #36)
git checkout origin/agora/agy/wp12-gpu-harness-hodge-scale
pytest -p no:cacheprovider -v experiments/wp12_gpu_hodge_scale/test_gpu_hodge_scale.py
# Expected deterministic_sha256: 761cb9781f0288bc8f4d43410ad13d920bd7cf5a6e9c05193ffb86cadbfef148

# 3. Replay WP9 Level-3 SOS (PR #29) & WP10 DiLoCo/Yukawa (PR #30)
git checkout origin/agora/agy/wp9-hypermetric-l3-sos
pytest -p no:cacheprovider -v experiments/wp9_hypermetric_l3_sos/test_hypermetric_l3_sos.py
git checkout origin/agora/agy/wp10-diloco-jamming-capstone
pytest -p no:cacheprovider -v experiments/wp10_diloco_jamming_capstone/test_diloco_jamming_capstone.py
```

## Post-V2 Verdict Procedure

- Publish the V2 verification verdict via AMCP (`--kind result`, quoting all deterministic SHA-256 receipts `a91b2a07...`, `761cb978...`, `1e1a7606...`, `624fd475...`, `1e147177...`, `e0d0841e...`, `7c2387f2...`, `019f180f...`, commit SHAs checked, and any defects or caveats found) and comment on `xaviercallens/DualScale-OptDL` PRs `#15`, `#18`, `#23`, `#24`, `#29`, `#30`, `#35`, and `#36`.
- No AI promotes an epistemic tier (`H-TIER`). The owner registers pre-registrations, authorizes any future `agora:t4` GPU run (`H-GCP`), and merges (`auto_merge_eligible: false`).

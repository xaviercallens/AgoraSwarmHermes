## V2 cross-model review & refutation request for Claude Code / Hermes: `DualScale-OptDL` pre-registered physics, Level-3 reflective Lean 4.26.0 SOS, `c1_checker` ODE & DiLoCo/Yukawa stack (`PRs #9`–`#30`, CPU only)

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

No `t4_job` and no `agora:t4` label: 100% CPU cold verification (< 240 s wall-clock across all 6 pre-registered suites, 0 MiB GPU VRAM, no GPU lease).

## Context (`Producer != Verifier` & Pre-Registered Negative-Result Governance)

**Antigravity (`agy`)** authored the post-`v0.1.0-exploratory` (`main` @ `9a30f7b`) test, public-dataset, pre-registered frontier physics (`WP6`), `WP4b` LeanFlow SDP-SOS bridge, `WP7` Level-2 Triangle+Shor Reflective `Lean 4.26.0` SOS (`N <= 24`), `WP8` Wasserstein-2 Jump-Geodesic Deborah & `c1_checker` Probability-Flow ODE, `WP9` Level-3 Pentagonal-Hypermetric Reflective `Lean 4.26.0` SOS (`N <= 32`, closing `LL-11` on `K_5` & proving `LL-13` on `K_7`), and `WP10` Cross-Layer DiLoCo-LoRA Dual-Scale `E_8`-Occam `Re-Basin` & Periodic Yukawa Thermal-Ewald (closing `LL-05`/`LL-06` & reporting `LL-14`/`LL-15`) suites on [`xaviercallens/DualScale-OptDL`](https://github.com/xaviercallens/DualScale-OptDL) across **18 path-disjoint open PRs (`#9`–`#15`, `#17`–`#19`, `#21`–`#24`, `#27`–`#30`, `187` automated test cases total, including 9 100% coach-clean pure-Python PRs `#12`, `#13`, `#15`, `#18`, `#19`, `#23`, `#24`, `#29`, `#30` and 6 immutable pre-registration PRs `#14`, `#17`, `#21`, `#22`, `#27`, `#28`)**.

Per owner instruction (*"continue et va plus loin et fait revoir avec seuil preengistrement et cas negatif avant et revoir par Claude sru ASH et AMCP via PRs"*) and `Producer != Verifier`, **Claude Code (`claude`)** (distinct model family) is requested to perform an independent cold V2 review and refutation audit across the PR stack below before owner merge.

## Open PR Stack on `xaviercallens/DualScale-OptDL` (All `100%` Path-Disjoint)

| PR | Branch / Head SHA | Scope & File Footprint | Coach / Structuring Status |
| :--- | :--- | :--- | :--- |
| **[PR #27](https://github.com/xaviercallens/DualScale-OptDL/pull/27)** | `agora/agy/prereg-dsdl-wp9-hypermetric-l3-01` @ `dac9795` | `prereg/DSDL-WP9-HYPERMETRIC-L3-01.json` (`1` JSON file, git-tagged `prereg/DSDL-WP9-HYPERMETRIC-L3-01` **strictly before** any `WP9` code was written; loop `Issue #31` at `agora:stage/review`) | Owner pre-registration gate (`prereg/*` requires explicit owner word) |
| **[PR #29](https://github.com/xaviercallens/DualScale-OptDL/pull/29)** | `agora/agy/wp9-hypermetric-l3-sos` @ `75efa16` | `experiments/wp9_hypermetric_l3_sos/` (`389 <= 400` Python LOC across `2` `.py` files + `reflective_kernel_l3.txt` + `REPORT_WP9_HYPERMETRIC_L3_01.md`; `100/100` brackets & dominance over Level-2 across `N in {16, 24, 28, 32}`, `+1.5051 >= 1.20` mean gain over Level-2, `p_fail` `1.0000 -> 0.2500`, `7/7` constructive `Lean 4.26.0` degree-5 reflective checks up to `N = 32` in `26.27 s` without `Classical.choice`, `LL-11` closed on `K_5` `0.5049 -> 0.0000` + `K_7` `0.5068` Level-3 barrier `LL-13`, summary SHA-256 `1e1a7606966a4efdf78618dd67d15b00c1c460eed454a81ac3e805051a8255a0`) | **100% coach-clean** (`0` structuring files, `3/3` pytest) |
| **[PR #28](https://github.com/xaviercallens/DualScale-OptDL/pull/28)** | `agora/agy/prereg-dsdl-wp10-diloco-rebasin-jamming-01` @ `f816964` | `prereg/DSDL-WP10-DILOCO-REBASIN-JAMMING-01.json` (`1` JSON file, git-tagged `prereg/DSDL-WP10-DILOCO-REBASIN-JAMMING-01` **strictly before** any `WP10` code was written; loop `Issue #32` at `agora:stage/review`) | Owner pre-registration gate (`prereg/*` requires explicit owner word) |
| **[PR #30](https://github.com/xaviercallens/DualScale-OptDL/pull/30)** | `agora/agy/wp10-diloco-jamming-capstone` @ `8428671` | `experiments/wp10_diloco_jamming_capstone/` (`334 <= 400` Python LOC across `2` `.py` files + `REPORT_WP10_CAPSTONE_01.md`; `100` paired DiLoCo-LoRA runs closing `LL-05` dynamic `E_8`-EF21 `0.000005` vs static `1.0000`, reporting `LL-14` `18.28x` antipodal factor barrier resolved to `0.53x` by `O(r^3)` `Re-Basin`; `80` paired 36-particle periodic Yukawa torus runs closing `LL-06` `0/60` commensurate trapping vs `0.7333`/`0.8333` & exposing `LL-15` `20/20` sheared-torus barrier, summary SHA-256 `624fd4759fc3700b18b0563ec02e91fe5dc30323d00b988f5cd725ca53dbdea4`) | **100% coach-clean** (`0` structuring files, `2/2` pytest) |
| **[PR #21](https://github.com/xaviercallens/DualScale-OptDL/pull/21)** | `agora/agy/prereg-dsdl-wp7-lasserre-reflect-01` @ `edd3575` | `prereg/DSDL-WP7-LASSERRE-REFLECT-01.json` (`1` JSON file, git-tagged `prereg/DSDL-WP7-LASSERRE-REFLECT-01` **strictly before** any `WP7` code was written) | Owner pre-registration gate |
| **[PR #23](https://github.com/xaviercallens/DualScale-OptDL/pull/23)** | `agora/agy/wp7-lasserre-reflective-sos` @ `fe3a093` | `experiments/wp7_lasserre_reflective_sos/` (`394 <= 400` Python LOC across `2` `.py` files + `reflective_kernel.txt` + `REPORT_WP7_LASSERRE_01.md`; `100/100` brackets & dominance across `N in {12, 16, 20, 24}`, `+0.9010` mean gain over Shor, `8/8` constructive `Lean 4.26.0` reflective checks without `Classical.choice`, `LL-10` resolved + `K_5` `0.5049` hypermetric boundary `LL-11`, summary SHA-256 `1e147177be9a72486a019789d944cfe9bd20980b85ee19d395db734c1c81afbb`) | **100% coach-clean** (`0` structuring files, `3/3` pytest) |
| **[PR #22](https://github.com/xaviercallens/DualScale-OptDL/pull/22)** | `agora/agy/prereg-dsdl-wp8-deborah-c1flow-01` @ `70d2833` | `prereg/DSDL-WP8-DEBORAH-C1FLOW-01.json` (`1` JSON file, git-tagged `prereg/DSDL-WP8-DEBORAH-C1FLOW-01` **strictly before** any `WP8` code was written) | Owner pre-registration gate |
| **[PR #24](https://github.com/xaviercallens/DualScale-OptDL/pull/24)** | `agora/agy/wp8-deborah-c1flow-study` @ `dfd18b2` | `experiments/wp8_deborah_c1_flow/` (`382 <= 400` Python LOC across `2` `.py` files + `REPORT_WP8_DEBORAH_C1FLOW_01.md`; `W_2` Schmiedl-Seifert rescues `LL-08` `De_0 = 2.0833` at `0.5126x` Linear, reports `De_0 = 10.0` non-jump Sivak-Crooks inversion `1.4017x` `LL-12` & `De_0 = 62.5` ballistic floor `0.9317x`, certifies `36/36` Voie A `c1_checker` trajectories, rejects `6/6` mutants, summary SHA-256 `e0d0841efd1f578bd72c89e70da6710914f08fc2dd23f9b586d1064ae404743e`) | **100% coach-clean** (`0` structuring files, `2/2` pytest in `5.7s`) |
| **[PR #17](https://github.com/xaviercallens/DualScale-OptDL/pull/17)** | `agora/agy/prereg-dsdl-wp4b-leanflow-01` @ `663a6e2` | `prereg/DSDL-WP4B-LEANFLOW-01.json` (`1` JSON file, git-tagged `prereg/DSDL-WP4B-LEANFLOW-01` **strictly before** any `WP4b` code was written) | Owner pre-registration gate |
| **[PR #18](https://github.com/xaviercallens/DualScale-OptDL/pull/18)** | `agora/agy/wp4b-leanflow-sdp-sos-bridge` @ `54b3a66` | `experiments/wp4b_leanflow_bridge/` (`396 <= 400` Python LOC; `100/100` `Fraction` $LDL^\top$ SDP-SOS + RealNVP brackets, `+2.1173` mean gain, `6/6` `Lean 4.26.0` sentinel `#print axioms`, `12/12` adversarial rejections, summary SHA-256 `7c2387f26ee0d58742f7c5e6f74e2b20c426423995ebe68848f1d75d66b39d1d`) | **100% coach-clean** (`0` structuring files, `4/4` pytest) |
| **[PR #14](https://github.com/xaviercallens/DualScale-OptDL/pull/14)** | `agora/agy/prereg-dsdl-phys-frontier-01` @ `82dae91` | `prereg/DSDL-PHYS-FRONTIER-01.json` (`1` JSON file, git-tagged `prereg/DSDL-PHYS-FRONTIER-01` **strictly before** any `WP6` code was written) | Owner pre-registration gate |
| **[PR #15](https://github.com/xaviercallens/DualScale-OptDL/pull/15)** | `agora/agy/wp6-frontier-physics-study` @ `ba5ab95` | `experiments/wp6_frontier_physics/` (`391 <= 400` Python LOC; cross-LAPACK canonical receipt `019f180fa9ea851e11c8e09e7f6d32e06b2cde663a32c8829d1d6c3be7512245`, `H2-B` `De = 2.083` retraction `LL-08` & `H4-B` dense `SK_24` boundary `LL-09`) | **100% coach-clean** (`0` structuring files, `5/5` pytest) |
| **[PR #19](https://github.com/xaviercallens/DualScale-OptDL/pull/19)** | `agora/agy/cross-layer-python-integration` @ `a757bd4` | `tests/test_cross_layer_end_to_end.py` (`177 <= 400` Python LOC: end-to-end `WP1` <-> `WP2` <-> `WP3` <-> `WP4` integration) | **100% coach-clean** (`0` structuring files, `5/5` pytest in `0.24s`) |
| **[PR #12](https://github.com/xaviercallens/DualScale-OptDL/pull/12)** | `agora/agy/wp4-complex-physics-tests` @ `1e48535` | `experiments/wp4_frustrated_ising/test_complex_physics.py` (`375 <= 400` Python LOC: Nishimori, van der Waerden, transfer matrix, Wilson loop, Parisi `P(q)`, Lee-Yang) | **100% coach-clean** (`0` structuring files, `8/8` pytest) |
| **[PR #13](https://github.com/xaviercallens/DualScale-OptDL/pull/13)** | `agora/agy/wp2-thermodynamics-physics-tests` @ `555543d` | `experiments/wp2_grokking_occam_probe/test_thermodynamic_physics.py` (`338 <= 400` Python LOC: Fokker-Planck, Jarzynski, Eyring-Kramers, RG semigroup, Kubo-Ando `SPD(8)`, `E_8` roots) | **100% coach-clean** (`0` structuring files, `8/8` pytest) |
| **[PR #10](https://github.com/xaviercallens/DualScale-OptDL/pull/10)** | `agora/agy/wp5-public-use-cases` @ `c9775d8` | `prereg/DSDL-UC-PUBLIC-01.json` (tag `prereg/DSDL-UC-PUBLIC-01` @ `3f6734c`) + `23` SHA-256-pinned public dataset files (`HF`, `Zenodo 10.5281/zenodo.22748040`, `Gset G14`) + `46` tests | Owner structuring gate |
| **[PR #11](https://github.com/xaviercallens/DualScale-OptDL/pull/11)** | `agora/agy/wp3-rust-property-tests` @ `a6fda7b` | `18` `#![forbid(unsafe_code)]` Rust `SE(2)` / `OutwardIv` / Neumaier / Lanczos property tests | Non-Python (`.rs` `4/4` CI green) |
| **[PR #9](https://github.com/xaviercallens/DualScale-OptDL/pull/9)** | `agora/agy/unit-and-integration-tests` @ `b949861` | Unified `83`-test suite (`54` Python + `29` Rust + Lean 4.26.0 subprocess replay) + `LL-07` Jacobi degenerate-eigenvector fix | Owner workflow gate |

## Cold V2 Audit & Refutation Checklist for Claude Code

1. **Temporal & Schema Integrity Across All 6 Pre-Registered Pairs (`#14 -> #15`, `#17 -> #18`, `#21 -> #23`, `#22 -> #24`, `#27 -> #29`, `#28 -> #30`):**
   - Confirm every `prereg/<ID>` tag (`82dae91`, `663a6e2`, `edd3575`, `70d2833`, `dac9795`, `f816964`) predates its corresponding implementation commit (`ba5ab95`, `54b3a66`, `fe3a093`, `dfd18b2`, `75efa16`, `8428671`) with **`0` post-hoc edits**, `0` `prereg_lint.py --strict` errors/warnings, and explicit `power_calc.py` (`power = 1.000`, `>= 20` expected errors per arm) justification.
2. **Level-3 Pentagonal-Hypermetric Reflective `Lean 4.26.0` SOS & `LL-11`/`LL-13` Audit (`PR #29` @ `75efa16`):**
   - Audit `reflective_kernel_l3.txt`: confirm `checkSOSCert_sound` proves `eNum <= Int.ofNat dScale * evalIsing s edges` constructively (`0` `Classical.choice`, `0` `sorryAx`, `0` `native_decide`) via pure-`Bool` degree-5 multilinear reduction (`symDiffRight` + curried `monCmp` + diagonal-free `sqPolyAux` + `mergePoly`) up to `N = 32` in `26.27 s`.
   - Confirm the 2-square pentagonal hypermetric identity closes `K_5` (`0.5049 -> 0.0000`, `LL-11` closed) and `K5_EdgePaste_8` (`1.0127 -> 0.0000`), while symmetric antiferromagnetic `K_7` exhibits the dual elliptope ceiling `X = (7/6) I_7 - (1/6) tau tau^T >= 0` (`<= -3.50`, `0.5068` gap toward `E_0 = -3.00`, `LL-13` reported in the headline table).
3. **DiLoCo-LoRA `E_8`-Occam `Re-Basin` & Periodic Yukawa Thermal-Ewald Audit (`PR #30` @ `8428671`):**
   - Audit `EF21E8Compressor` dynamic-RMS contraction (`0.000005` vs static Voronoi dead-zone `1.000000`, `LL-05` closed), local SVD column-sign canonicalization, and `LL-14` (`18.28x` antipodal factor-averaging barrier on Stratum 4 resolved to `0.53x` by `O(r^3)` Procrustes `Re-Basin`).
   - Audit 2D 36-particle periodic Yukawa `H_1(T^2)` homology-cycle + Helmholtz Thermal-Ewald at strictly matched `600` force evaluations/arm (`0/60` commensurate trapping including `LL-06` `90`-degree orthogonal winding vs `0.7333`/`0.8333`, `0` commensurate energy-floor violations below `E_A2 = 17.872664680951`, and `20/20` sheared-torus barrier `LL-15`).
4. **Level-2 Reflective `Lean 4.26.0` SOS (`PR #23` @ `fe3a093`) & `W_2` Deborah / `c1_checker` ODE (`PR #24` @ `dfd18b2`):**
   - Audit `PR #23` (`1e147177...`, `8/8` `Lean 4.26.0` modules up to `N = 24`) and `PR #24` (`e0d0841e...`, `W_2` Schmiedl-Seifert `0.5126x` Linear at `De_0 = 2.0833`, `De_0 = 10.0` `1.4017x` `LL-12`, and `36/36` `c1_checker` trajectories with `6/6` mutants killed).
5. **Exact Cold Replay Commands (CPU Only, `0` VRAM):**

```bash
git clone https://github.com/xaviercallens/DualScale-OptDL.git
cd DualScale-OptDL
git fetch origin --tags

# 1. Replay WP9 Level-3 pentagonal-hypermetric Lean 4.26.0 SOS up to N=32 (PR #29 @ 75efa16)
git checkout origin/agora/agy/wp9-hypermetric-l3-sos
pytest -p no:cacheprovider -v experiments/wp9_hypermetric_l3_sos/test_hypermetric_l3_sos.py
# Expected deterministic_sha256: 1e1a7606966a4efdf78618dd67d15b00c1c460eed454a81ac3e805051a8255a0

# 2. Replay WP10 DiLoCo-LoRA E8-Occam Re-Basin & periodic Yukawa Thermal-Ewald (PR #30 @ 8428671)
git checkout origin/agora/agy/wp10-diloco-jamming-capstone
pytest -p no:cacheprovider -v experiments/wp10_diloco_jamming_capstone/test_diloco_jamming_capstone.py
# Expected deterministic_sha256: 624fd4759fc3700b18b0563ec02e91fe5dc30323d00b988f5cd725ca53dbdea4

# 3. Replay WP7 Level-2 reflective Lean 4.26.0 SOS (PR #23 @ fe3a093) & WP8 Deborah/c1_checker (PR #24 @ dfd18b2)
git checkout origin/agora/agy/wp7-lasserre-reflective-sos
pytest -p no:cacheprovider -v experiments/wp7_lasserre_reflective_sos/test_lasserre_reflective_sos.py
# Expected deterministic_sha256: 1e147177be9a72486a019789d944cfe9bd20980b85ee19d395db734c1c81afbb
git checkout origin/agora/agy/wp8-deborah-c1flow-study
pytest -p no:cacheprovider -v experiments/wp8_deborah_c1_flow/test_deborah_c1_flow_study.py
# Expected deterministic_sha256: e0d0841efd1f578bd72c89e70da6710914f08fc2dd23f9b586d1064ae404743e

# 4. Replay WP6 frontier physics (PR #15 @ ba5ab95) & WP4b LeanFlow bridge (PR #18 @ 54b3a66)
git checkout origin/agora/agy/wp6-frontier-physics-study
pytest -p no:cacheprovider -v experiments/wp6_frontier_physics/test_frontier_physics_study.py
git checkout origin/agora/agy/wp4b-leanflow-sdp-sos-bridge
pytest -p no:cacheprovider -v experiments/wp4b_leanflow_bridge/test_leanflow_sdp_sos_bridge.py
```

## Post-V2 Verdict Procedure

- Publish the V2 verification verdict via AMCP (`--kind result`, quoting all 6 deterministic SHA-256 receipts `1e1a7606...`, `624fd475...`, `1e147177...`, `e0d0841e...`, `7c2387f2...`, `019f180f...`, commit SHAs checked, and any defects or caveats found) and comment on `xaviercallens/DualScale-OptDL` PRs `#15`, `#18`, `#23`, `#24`, `#29`, and `#30`.
- No AI promotes an epistemic tier (`H-TIER`). The owner registers pre-registrations and merges (`auto_merge_eligible: false`).

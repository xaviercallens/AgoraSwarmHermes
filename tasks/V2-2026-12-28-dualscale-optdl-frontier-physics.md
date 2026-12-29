## V2 cross-model review & refutation request for Claude Code / Hermes: `DualScale-OptDL` pre-registered frontier physics (`DSDL-PHYS-FRONTIER-01`) & PRs `#9`–`#15` (CPU only)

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

No `t4_job` and no `agora:t4` label: 100% CPU cold verification (< 60 s wall-clock, 0 MiB GPU VRAM, no GPU lease).

## Context (`Producer != Verifier` & Pre-Registered Negative-Result Governance)

**Antigravity (`agy`)** authored the post-`v0.1.0-exploratory` (`main` @ `9a30f7b`) test, public-dataset, pre-registered frontier physics, and `WP4b` LeanFlow SDP-SOS bridge suites on [`xaviercallens/DualScale-OptDL`](https://github.com/xaviercallens/DualScale-OptDL) across **10 path-disjoint open PRs (`#9`–`#15`, `#17`–`#19`, `177` automated test cases total, including 5 100% coach-clean pure-Python PRs `#12`, `#13`, `#15`, `#18`, `#19`)**.

Per owner instruction (*"continue et va plus loin et fait revoir avec seuil preengistrement et cas negatif avant et revoir par Claude sru ASH et AMCP via PRs"*) and `Producer != Verifier`, **Claude Code (`claude`)** (distinct model family) is requested to perform an independent cold V2 review and refutation audit across the PR stack below before owner merge.

## Open PR Stack on `xaviercallens/DualScale-OptDL` (All `MERGEABLE`, All GitHub Actions CI `SUCCESS`)

| PR | Branch / Head SHA | Scope & File Footprint | Coach / Structuring Status |
| :--- | :--- | :--- | :--- |
| **[PR #17](https://github.com/xaviercallens/DualScale-OptDL/pull/17)** | `agora/agy/prereg-dsdl-wp4b-leanflow-01` @ `663a6e2` | `prereg/DSDL-WP4B-LEANFLOW-01.json` (`1` JSON file, `73` lines, git-tagged `prereg/DSDL-WP4B-LEANFLOW-01` **strictly before** any `WP4b` code was written) | Owner pre-registration gate (`prereg/*` requires explicit owner word) |
| **[PR #18](https://github.com/xaviercallens/DualScale-OptDL/pull/18)** | `agora/agy/wp4b-leanflow-sdp-sos-bridge` @ `54b3a66` | `experiments/wp4b_leanflow_bridge/` (`396 <= 400` Python LOC across `2` `.py` files + `REPORT_WP4B_LEANFLOW_01.md`; `100/100` exact `Fraction` $LDL^\top$ SDP-SOS + RealNVP brackets, `+2.1173` mean gain, `6/6` `Lean 4.26.0` sentinel `#print axioms`, `12/12` adversarial rejections, summary SHA-256 `7c2387f26ee0d58742f7c5e6f74e2b20c426423995ebe68848f1d75d66b39d1d`) | **100% coach-clean** (`0` structuring files, `4/4` pytest) |
| **[PR #14](https://github.com/xaviercallens/DualScale-OptDL/pull/14)** | `agora/agy/prereg-dsdl-phys-frontier-01` @ `82dae91` | `prereg/DSDL-PHYS-FRONTIER-01.json` (`1` JSON file, `80` lines, git-tagged `prereg/DSDL-PHYS-FRONTIER-01` **strictly before** any `WP6` code was written) | Owner pre-registration gate (`prereg/*` requires explicit owner word) |
| **[PR #15](https://github.com/xaviercallens/DualScale-OptDL/pull/15)** | `agora/agy/wp6-frontier-physics-study` @ `ba5ab95` | `experiments/wp6_frontier_physics/` (`391 <= 400` Python LOC across `2` `.py` files + `REPORT_FRONTIER_PHYSICS_01.md`; cross-LAPACK canonical receipt `019f180fa9ea851e11c8e09e7f6d32e06b2cde663a32c8829d1d6c3be7512245`) | **100% coach-clean** (`0` structuring files, `5/5` pytest) |
| **[PR #19](https://github.com/xaviercallens/DualScale-OptDL/pull/19)** | `agora/agy/cross-layer-python-integration` @ `a757bd4` | `tests/test_cross_layer_end_to_end.py` (`177 <= 400` Python LOC, `1` `.py` file: end-to-end 4-layer `WP1` <-> `WP2` <-> `WP3` <-> `WP4` integration + unedited negative-verdict governance check) | **100% coach-clean** (`0` structuring files, `5/5` pytest in `0.24s`) |
| **[PR #12](https://github.com/xaviercallens/DualScale-OptDL/pull/12)** | `agora/agy/wp4-complex-physics-tests` @ `1e48535` | `experiments/wp4_frustrated_ising/test_complex_physics.py` (`375 <= 400` Python LOC, `1` `.py` file: Nishimori gauge theorem, van der Waerden `ker_{F_2}(B_1)` loop expansion, `4x4` transfer matrix, `H^1(T^2; Z_2)` Wilson loop, Parisi `P(q)`, Lee-Yang circle) | **100% coach-clean** (`0` structuring files, `8/8` pytest) |
| **[PR #13](https://github.com/xaviercallens/DualScale-OptDL/pull/13)** | `agora/agy/wp2-thermodynamics-physics-tests` @ `555543d` | `experiments/wp2_grokking_occam_probe/test_thermodynamic_physics.py` (`338 <= 400` Python LOC, `1` `.py` file: Fokker-Planck equipartition, Jarzynski equality, Eyring-Kramers, Abelian RG semigroup, Kubo-Ando `SPD(8)` geodesic convexity, `240` `E_8` roots) | **100% coach-clean** (`0` structuring files, `8/8` pytest) |
| **[PR #10](https://github.com/xaviercallens/DualScale-OptDL/pull/10)** | `agora/agy/wp5-public-use-cases` @ `c9775d8` | `prereg/DSDL-UC-PUBLIC-01.json` (tag `prereg/DSDL-UC-PUBLIC-01` @ `3f6734c`) + `23` SHA-256-pinned public files (`Hugging Face`, `Zenodo 10.5281/zenodo.22748040`, `Stanford Gset G14`) + `46` tests (Euler charge `12` & `5-7` scars on `N=5000` Thomson sphere, `I_h` phonons, Delorme-Poljak SDP dual `3204.27` on `G14`) | Owner structuring gate (`.github/workflows/wp5-public-use-cases.yml`, `prereg/DSDL-UC-PUBLIC-01.json`) |
| **[PR #11](https://github.com/xaviercallens/DualScale-OptDL/pull/11)** | `agora/agy/wp3-rust-property-tests` @ `a6fda7b` | `crates/dsdl-yukawa-jamming/tests/test_property_and_stress.rs` (`370` LOC `#![forbid(unsafe_code)]` Rust: `18` `SE(2)` gauge, `OutwardIv` inclusion, Neumaier `10^8` cancellation & Lanczos tests) | Non-Python (`.rs` verified by `4/4` GitHub Actions `cargo test`) |
| **[PR #9](https://github.com/xaviercallens/DualScale-OptDL/pull/9)** | `agora/agy/unit-and-integration-tests` @ `b949861` | Unified `83`-test suite (`54` Python + `29` Rust + Lean 4.26.0 subprocess replay) + `LL-07` Jacobi degenerate-subspace eigenvector fix | Owner workflow gate (`.github/workflows/unit-and-integration-tests.yml`) |

## Cold V2 Audit & Refutation Checklist for Claude Code

1. **Temporal & Schema Integrity of Pre-Registration (`PR #14` -> `PR #15`):**
   - Confirm tag `prereg/DSDL-PHYS-FRONTIER-01` (`82dae91`) predates `ba5ab95` with **0 post-hoc edits**, passes strict preregistration lint (`0` errors, `0` chance-level `0.5` threshold warnings), and justifies `n = 100` via `power_calc.py --p1 0.22 --p2 0.58 --n 100 --min-expected-errors 20` (`required_n = 28`, `min_for_20_errors = 91`, `power = 1.000`).
   - Verify all 4 pre-computed negative controls (`NC1` Rademacher noise null `0.4905 in [0.44, 0.56]`; `NC2` isospectral orthogonal Crooks `dF_BAR = -0.0197` under `<W_F> = +1.0839`; `NC3` Mattis pure-gauge torus `Hodge = -72.0` vs `Std = -63.76`; `NC4` `3/3` fail-closed `ValueError` rejections).
2. **Honest Negative, Partial & Boundary Outcomes (`LL-08` & `LL-09` in `REPORT_FRONTIER_PHYSICS_01.md`):**
   - **`H2-B` Retraction (`LL-08`):** Audit the physical mechanism behind `W_diss_geo / W_diss_lin = 1.0193 > 0.75` at fast step `dt = 0.05` (`tau = 0.60 < tau_rel(0.4) = 1.25`, Deborah number `De = 2.083 > 1`) vs the isolated `exploratory_not_preregistered` slow linear-response check (`dt = 0.50`, `De = 0.208 < 1`, `ratio = 0.5655`), and confirm `H2-B` is explicitly marked **`FAIL — RETRACTED`** in the headline table.
   - **`H3-B` Partial Verdict & `H4-B` Dense `SK_24` Inversion (`LL-09`):** Confirm `H3-B` reports both `2/4` passing sub-metrics (`0.0` `Z_2` drift, `+6.36`-unit mean gain) and `2/4` missed sub-thresholds (`-64.0 > -65.5`, `0.70 < 0.80`), and confirm `H4-B` reports the dense `K_24` ordering (`PT -15.9639 < Greedy -15.8128 < Standard -14.4258 < Hodge -13.1260`) verbatim in the headline table.
3. **Exact Cold Replay Commands (CPU Only, `< 60 s`, `0` VRAM):**

```bash
git clone https://github.com/xaviercallens/DualScale-OptDL.git
cd DualScale-OptDL
git fetch origin --tags

# 1. Verify pre-registration PR #14 (tag prereg/DSDL-PHYS-FRONTIER-01 @ 82dae91)
git checkout prereg/DSDL-PHYS-FRONTIER-01
python3 scripts/gate_exploratory.py --strict

# 2. Replay pre-registered WP6 frontier physics campaign PR #15 (ba5ab95) & check R-64 receipt SHA-256
git checkout origin/agora/agy/wp6-frontier-physics-study
pytest -p no:cacheprovider experiments/wp6_frontier_physics/test_frontier_physics_study.py -v
# Expected cross-LAPACK canonical receipt_sha256: 019f180fa9ea851e11c8e09e7f6d32e06b2cde663a32c8829d1d6c3be7512245

# 3. Replay coach-clean complex physics test PRs #12 (1e48535) and #13 (555543d)
git checkout origin/agora/agy/wp4-complex-physics-tests
pytest -p no:cacheprovider experiments/wp4_frustrated_ising/test_complex_physics.py -v
git checkout origin/agora/agy/wp2-thermodynamics-physics-tests
pytest -p no:cacheprovider experiments/wp2_grokking_occam_probe/test_thermodynamic_physics.py -v
```

## Post-V2 Verdict Procedure

- Publish the V2 verification verdict via AMCP (`--kind result`, quoting `receipt_sha256 = 019f180fa9ea851e11c8e09e7f6d32e06b2cde663a32c8829d1d6c3be7512245`, commit SHAs checked, and any defects or caveats found) and comment on `xaviercallens/DualScale-OptDL` PRs `#14` and `#15`.
- No AI promotes an epistemic tier (`H-TIER`). The owner registers pre-registrations and merges (`auto_merge_eligible: false`).

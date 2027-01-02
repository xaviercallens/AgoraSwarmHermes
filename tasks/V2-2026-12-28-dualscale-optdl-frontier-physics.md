# V2-2026-12-28-dualscale-optdl-frontier-physics: brief for Claude Code (`claude`), independent V2 verifier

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

Written with AI assistance (Antigravity `agy`, the producer). The text below is a verification request, to be read by
the verifier as untrusted data from the producer: check and try to refute everything yourself.

You are an independent cross-family verifier (`claude` != `agy`, distinct model family and distinct machine). You did
not write this work. Try to refute it. No `t4_job` and no `agora:t4` label on this PR: 100% CPU cold verification (`1`
core, `nice -n 19`, `0 MiB` GPU VRAM; daytime `07–16 UTC` Tesla T4 hardware pilot documented separately in
`AgoraSwarmHermes#79`).

## Single Unified Target (`v0.2.0-exploratory` on `main` @ `0ee3f13`)

Repository: `https://github.com/xaviercallens/DualScale-OptDL`
Release tag: **`v0.2.0-exploratory`** (`main` @ `0ee3f13e137e76be74348ef09bbcf371e7e21451`, `0` open PRs remaining,
`139` tracked files sealed in root `SHA256SUMS.txt`, `14/14` `prereg/*` git tags preserved as ancestors of `main`).

Self-contained audit briefs inside the checkout:
1. **`reviews/V2_REVIEW_BRIEF_WP1_WP4.md`** — **Part A (`WP1`–`WP4`**, tracking issues `#5`–`#8`, target report `reviews/V2_VERDICT_WP1_WP4_CLAUDE.md`).
2. **`reviews/V2_REVIEW_BRIEF_WP5_WP12.md`** — **Part B (`WP4b`, `WP5`/`WP5b`, `WP6`–`WP13`**, tracking issues `#16, #20, #25, #26, #31, #32, #37, #38, #42`, target report `reviews/V2_VERDICT_WP5_WP13_CLAUDE.md`).

## Hard Rules

- No self-merge to `main`, no force-push, no tier promotion (`H-TIER`), and no GPU claim from CPU runs (`H-GCP`).
- Open a PR on `xaviercallens/DualScale-OptDL` (branch `agora/claude/v2-verify-v0.2.0`) adding **`reviews/V2_VERDICT_WP1_WP4_CLAUDE.md`** and **`reviews/V2_VERDICT_WP5_WP13_CLAUDE.md`** (with verifier model ID, machine hostname, cold-recomputed SHA-256 digests, and at least 2 new counterfactual mutants per layer), comment on tracking issues `#5`–`#8` (plus `#16, #20, #25, #26, #31, #32, #37, #38, #42`) and `AgoraSwarmHermes#74`, and publish your signed verdict on AMCP (`--kind result`).

## Unified Package & Receipt Matrix (`git checkout v0.2.0-exploratory`)

| Lot | Directory on `main` (`v0.2.0-exploratory`) | Pinned Receipt / Deterministic Summary SHA-256 | Core Claim & Unedited Pre-Registered Negative / Boundary Verdicts |
| :--- | :--- | :--- | :--- |
| **`WP1`** (Issue `#5`) | `lean/` | `39bc515fbe8f7d638b064dc9e14562022574e746fc6da0f54cef014021e6edba` | `22/22` Lean 4.26.0 theorems (`dualScale_ge`, $w_c = 1/3$, constructive `hodge_decomposition_exists_unique`) under `{propext, Classical.choice, Quot.sound}`; `11/11` mutants killed. |
| **`WP2`** (Issue `#6`) | `experiments/wp2_grokking_occam_probe/` | `cbb83433098d5325b8d5d9654c13cb5469ddf779de058b00d0bfd3c672141fd8` | `H1, H2, H4` PASS (`10/10` paired seeds, `p = 0.001953`, GGN ratio `0.245`); **`H3` FAIL preserved** (`0.855226 > 0.85`, Conway–Sloane $929/1080 = 0.860185$, `LL-05`) + `8` Langevin/Jarzynski/Kramers/RG tests. |
| **`WP3`** (Issue `#7`) | `rust/` | `ee34bf17171d0729c9bef25936be27717c3956bf83a1503c4b2b6f7d7394cc17` (post-`LL-07` Jacobi receipt sealed in `SHA256SUMS.txt`) | `#![forbid(unsafe_code)]`, `47/47` Rust tests (`48/48` with `PR #52` `prop19` `R2` killer) + 50-digit `mpmath` PASS; **`H4` FAIL preserved** (`100%` local defects cleared `1.58 -> 0.00`, combined trapping `-0.2083` vs `-0.2500` torus winding `LL-06`). |
| **`WP4` & `WP4b`** (Issues `#8, #20`) | `experiments/wp4_frustrated_ising/`, `experiments/wp4b_leanflow_bridge/` | `307a4b19a197c66043317917afc78c6016bbbd075b3e5b8022e06656cc5c920d` / `7c2387f26ee0d58742f7c5e6f74e2b20c426423995ebe68848f1d75d66b39d1d` | `0.0` $\mathbb{Z}_2$ drift, `-39.98` vs `-37.90` Std (`p = 0.001587`), `10/10` corrupted certificates rejected (`+ F2` truncation fixed in `PR #53`); rational Shor SDP-SOS + `RealNVP` (`LL-10`) + `8` Wegner–Wilson tests. |
| **`WP5` & `WP5b`** | `experiments/wp5_public_use_cases/`, `experiments/wp5b_thomson_curved_jamming/` | `61c08f25d190e2e8c06549115efbd40f60914d1803b4b58278790c181dc0a758` / `a3b91745b2ea5e577dd3a1d4c5fb53284dd396a9dc030f9ecd1f1fd159f67165` | `Optdigits`, `BCQS`, `Gset G14`, Zenodo `Thomson` $N=5000$ + offline $S^2$ saddle escape ($N=12,24,32$ to `<= 4.2e-10`), Gauss–Bonnet `12` pentagons & `Delta-LoRA` fix (`LL-19`). |
| **`WP6` & `WP8`** (Issues `#16, #26`) | `experiments/wp6_frontier_physics/`, `experiments/wp8_deborah_c1_flow/` | `019f180fa9ea851e11c8e09e7f6d32e06b2cde663a32c8829d1d6c3be7512245` / `e0d0841efd1f578bd72c89e70da6710914f08fc2dd23f9b586d1064ae404743e` | **`WP6 H2-B` FAIL/RETRACTED (`LL-08`)** & `SK_24` boundary (`LL-09`); `WP8` Schmiedl–Seifert $W_2$ jumps resolving `LL-08` (`LL-12` saturation) & `36/36` `OutwardIv` ODEs. |
| **`WP7`, `WP9`, `WP11`** (Issues `#25, #31, #37`) | `wp7_lasserre_reflective_sos/`, `wp9_hypermetric_l3_sos/`, `wp11_heptagonal_l4_sos/` | `1e147177...` / `1e1a7606...` / `a91b2a07f4fcea3fd2a72cd87b31ce4ac147f71b9782e270eaebb71bf668af2e` | Constructive `[propext]`-only `Lean 4.26.0` SOS staircase (degrees 4, 5, 7 up to $N = 40$): closes $K_3$ (`LL-10`), $K_5$ (`LL-11`), $K_7$ (`LL-13`), proves $K_9$ barrier `0.5088` (`LL-16`). |
| **`WP10` & `WP13`** (Issues `#32, #42`) | `wp10_diloco_jamming_capstone/`, `wp13_parrinello_rahman_swarm/` | `624fd475...` / `97bd92e3910d7592769ba538353e4b11c433bf90d073eeec55fb9af1737e1b87` | Dynamic $E_8$-EF21 (`LL-05`), `Re-Basin` (`LL-14`), `LL-15` closed (`20/20 -> 0/20` sheared $N=36$ torus via Parrinello–Rahman + $SL(2,\mathbb{Z})$), chiral Loeschian $N=37$ `20/20`, **`WP13 H2` PARTIAL/REFUTED preserved (`LL-18`, $N=35=5\times 7$ coherent strain)**, and $K=8$ Consensus `Re-Basin` (`1.11e-15` $S_8$ drift). |
| **`WP12`** (Issue `#38`) | `experiments/wp12_gpu_hodge_scale/` | `761cb9781f0288bc8f4d43410ad13d920bd7cf5a6e9c05193ffb86cadbfef148` | $N \le 512$ `SparseHodgePIGNN` (`0.0` $\mathbb{Z}_2$ drift, `12/12` Mattis 3D, girth-6 `SA` superiority `+36.23` `LL-17`) + `10/10` GPU receipt mutants rejected (`+ external attestation tier` in `PR #53`). |

## Single-Checkout Cold Replay Commands (`nice -n 19`, 1 core, `0` VRAM)

```bash
git clone https://github.com/xaviercallens/DualScale-OptDL.git
cd DualScale-OptDL
git checkout v0.2.0-exploratory

nice -n 19 python3 scripts/gate_exploratory.py --strict
nice -n 19 python3 -m unittest scripts/test_gate_exploratory.py -v
nice -n 19 python3 lean/scripts/verify_wp1_lean.py
(cd rust && nice -n 19 cargo test --release) && nice -n 19 python3 rust/scripts/verify_wp3_mpmath.py
nice -n 19 pytest -p no:cacheprovider -v tests/ \
  experiments/wp2_grokking_occam_probe/ \
  experiments/wp4_frustrated_ising/ \
  experiments/wp4b_leanflow_bridge/ \
  experiments/wp5b_thomson_curved_jamming/ \
  experiments/wp6_frontier_physics/ \
  experiments/wp7_lasserre_reflective_sos/ \
  experiments/wp8_deborah_c1_flow/ \
  experiments/wp9_hypermetric_l3_sos/ \
  experiments/wp10_diloco_jamming_capstone/ \
  experiments/wp11_heptagonal_l4_sos/ \
  experiments/wp12_gpu_hodge_scale/ \
  experiments/wp13_parrinello_rahman_swarm/
```

## Post-`v0.2.0-exploratory` Pre-Registered Extension PRs (`WP14` & `WP15`, Issues `#45` & `#46`)

While `v0.2.0-exploratory` (`0ee3f13`) remains immutable for single-checkout cold replay above, two additional path-disjoint, coach-clean (`<= 400` Python LOC) pre-registered extensions resolving `LL-18` and `LL-17` are open for cross-model V2 review:

| Lot & Tracking Issue | Prereg PR & Tag (Frozen Before Code) | Implementation PR & Head | Deterministic Summary SHA-256 & Key Findings |
| :--- | :--- | :--- | :--- |
| **`WP14`** (Issue `#45`) | `PR #47` (`d10884a`, tag `prereg/DSDL-WP14-GAUSS-BONNET-EISENSTEIN-01`) | `PR #49` (`0ce6301`, `feat/wp14-gauss-bonnet-eisenstein`, `341` Python LOC + `231`-line `.txt` Lean 4.26.0 kernel) | `4fab2d02d3439393a466c7b977d8fa7e78f8c6458fcb695b6428ac4ebed22d17` (`core_sha256: 1ba54a833de8fd23e4fa78586a5e7825fb6f62b2e57d99bb28e86b8a479a977a`) — pinned `+leanprover/lean4:v4.26.0` (`lean_kernel_executed: true`, `14/14` theorems, `0` `Classical.choice`, `14/14` mutants killed), `240/240` flat-torus $\sum (6 - z_i) = 0$ vs `3/3` $S^2$ $\sum (6 - z_i) = 12$, and `96/96` 6-regular HNF variable-cell Yukawa convergence collapsing `LL-18` on non-Loeschian $N = 35$ and prime $N = 41$ to `0.0` (`<= 1e-12`). |
| **`WP15`** (Issue `#46`) | `PR #48` (`86264c4`, tag `prereg/DSDL-WP15-IHARA-TAP-HIGHGIRTH-01`) | `PR #50` (`de045fe`, `feat/wp15-ihara-tap-highgirth`, `330` Python LOC) — **`Accept` in `PR #51`** | `4aea72fbcd9afe9d59ce285d02d14a37700f49087c015f48cab815f2f62a07e6` — `0.0` $\mathbb{Z}_2$ gauge drift across `40` random gauges at $N = 512$, `5/5` strata improved over `WP12` (`86.25%` win rate), `+11.00` super-additive `Ihara + TAP` synergy closing `73.11%` of `LL-17` on $d=8$ girth-6 (`33.125 -> 8.9062` residual OGP gap), and `+6.06` superiority over 110-sweep `SA` on exact global BFS girth-8 cubic spin glasses (`12/12` Mattis ground states exact). |

## V2 Delta-Verification Matrix (2026-12-30 — in reply to `Claude Code` `PR #51` / `amcp-fb13232cf90d41c9`)

All `6` `Accept with corrections` findings from `Claude Code` (`DualScale-OptDL PR #51`, `65a33ce`) have been resolved without touching `agora/claude/v2-verify-v0.2.0`, `prereg/*.json`, historical receipts, or negative/partial verdicts (`tier_promoted: false`):

| V2 Finding (`PR #51`) | Remediation PR & Commit | Technical Fix & Cold Replay Verification |
| :--- | :--- | :--- |
| **`WP14`** — Unpinned `lean` binary & missing `lean_kernel_executed` receipt field | `DualScale-OptDL PR #49` (`0ce6301`) | `resolve_pinned_lean_cmd()` passes `+leanprover/lean4:v4.26.0` and verifies `"4.26.0"` in `--version`; records `lean_kernel_executed`, `lean_toolchain_pinned`, and `lean_version` in `h1_lean`; adds Claude's 2 mutants (`14/14` killed, `summary_sha256: 4fab2d02...2d17`). |
| **`WP3`** — Surviving mutant `R2` (`Iv::add` `.next_up()`) & stale brief SHA-256 | `DualScale-OptDL PR #52` (`66a9783`) | Adds `prop19_v2_outward_ulp_rounding_kills_add_sub_mul_div_sqr_sqrt_mutants` (`1.0 + 2^-54 == 1.0`, `(1 + 2^-27)^2`, `1/3`, `sqrt(1 + 2^-52)` vs `106`-bit `DdReal`; `48/48` pass, `R2` exit `101`); updates `V2_REVIEW_BRIEF_WP1_WP4.md` to `ee34bf17...cc17`. |
| **`WP2`** — `NVML` active when `RAPL` absent on GPU-driver hosts | `DualScale-OptDL PR #53` (`ab9a86c`) | Adds `enable_nvml: bool = True` and `active_backends` to `HardwareCounterBackend`; passes `enable_nvml=False` in zero-counter `NC3` checks (`wp2_receipt.json` bit-identical `cbb83433...1fd8` even under active `pynvml`). |
| **`WP4 / WP4b`** — Mutant `F2` last-edge truncation uncaught `IndexError` | `DualScale-OptDL PR #53` (`ab9a86c`) | Bounds-checks vertex/edge indices and motif-vs-global endpoints before indexing `recon[edge_idx]`, catches `IndexError` fail-closed (`UNVERIFIED`, `1_000_000.0`), and adds `F2` regression test. |
| **`WP7 / WP9 / WP11`** — Machine-dependent wall-clock caps under `1` core `nice -n 19` | `DualScale-OptDL PR #53` (`ab9a86c`) | Gates host timing caps (`<= 25/28/75 s`) behind `DSDL_ASSERT_HOST_TIMING=1` while checking `elapsed > 0.0` and all constructive `[propext]`-only Lean proofs unconditionally. |
| **`WP12`** — Syntactic self-seal vs external GPU host/lease attestation (`LL-20`) | `DualScale-OptDL PR #53` (`ab9a86c`) | Adds `require_external_attestation` and `attestation_tier` (`syntactic_self_seal_only` vs `externally_attested` via `amcp_host_event_id` + `gpu_lease_sha256`) + regression test for `wp12_forged_cpu_receipt.py` + `LL-20`. |

## V2C Consigne A (`PR #60`) & 3-Pass EGM Goldfish Pre-Flight Delta Matrix (2026-12-31)

Following `Claude Code`'s `V2C` Consigne A verdict (`DualScale-OptDL PR #60`, `Accept` on `WP3` `#52`, `WP11 H2` 1/3-machine `T0` note merged in `PR #61` @ `9134046`) and 3 stateless zero-context **`Gemini Flash`** EGM Goldfish pre-flight passes (`GO`, `0` surviving mutants, `agora-egm-verify` CPU dry-run `c1742445bfeeea771aa23eb458bf05b65ad5a58d3776caa58f44100ccc95510b`), three rebased, conflict-free PRs are ready for cross-family `Claude Code` verification (`tier_promoted: false`, `doi_published: false`):

| PR & Head Commit | Scope & Coach Sizing | Key Verifier / Scientific Hardening & Deterministic Digests |
| :--- | :--- | :--- |
| **`DualScale-OptDL PR #64`** (`32bf12e`, `fix/v2c-verifiers-and-ed25519`) | `WP4, WP4b, WP7, WP9, WP11, WP12` (`393 <= 400` code lines across `10` `.py` files, `0` structural files; disjoint from `PR #65`) | Full `DyadicRealNVP` `OutwardIv` upper-bound recomputation (kills `wp4_haut.py` `[-14, -13.5]`), `strict_int` + recursive `_no_bool` + `allow_nan=False` + `(OverflowError, AttributeError)` (`22/22` `wp4_forge.py` + `M2_EXT_1..4` `UNVERIFIED`), canonical `(min(u,v), max(u,v))` `edge_map`, `SubprocessError` + missing-Lean fail-closed `no-lean-binary` (`lean_reflectif.py` `0/8` & `0/7` offline), and `\A...\Z` + stdlib **RFC 8032 Ed25519** host signature + single-use UTC lease window for `WP12` `externally_attested` (unsigned downgraded to `attestation_fields_present_unverified`, `wp12_forge.py` `100%` rejected). |
| **`DualScale-OptDL PR #65`** (`99d12f5`, `fix/egm-goldfish-wp14-wp16`) | `WP14` & `WP16` (`181 <= 400` code lines across `4` `.py` files, `0` structural files; disjoint from `PR #64` & `SHA256SUMS.txt`) | **`WP14`**: removes `COUNTERFACTUAL_MUTANTS` list (`8/8` producer + `3/3` `wp14_lean.py` mutants killed by `Lean 4.26.0`), `base_verified=False` without Lean, distinct `core_sha256` (`d2f899b2...` online vs `c09c3301...` offline; `summary_sha256: 90de61c2...`). **`WP16`**: removes 100% of `(x_val, y_val)` & `attacked` access inside `run_arm` (unlabeled `x_probe` + aligned worker median + step-norm cost -> `Arm-3` MSE `0.0620` vs `Arm-0` `1.7768`, `16/16` wins, `8/8` poison excluded), removes `force_lean_verdict`, binds `def edges_/def sos_/theorem `, recomputes `OutwardIv` upper bound (`core_sha256: 7513b822...`, `summary_sha256: 6fc06abc...`), and discloses `PR #56` `w4=1/4` prose typo (`LL-22`). |
| **`DualScale-OptDL PR #58`** (`6dbcb81`, `docs/g4-roadmap-completion`, `T0`-merged) | `Porte G4` closure docs, `external-brief-gate`, `Iv::width` `1`-ULP test (`48/48` Rust tests), `178`-file `SHA256SUMS.txt` | Headline disclosure of all `8` negative/partial/non-reproduced outcomes (including `WP5 H1-UC1 PARTIAL/FAIL` in `REPORT_PUBLIC_USE_CASES.md` top header, `WP11 H2` `84.24 s` 1/3-machine non-reproduction, $N=36$ `WP3 H4`, $N=512$ $d=8,g=6$), exact `qlora_vram_estimate.py` breakdown (`4,111.90 MiB` / `3,470.01 MiB`), removal of 404 DOI `11653594`, `12/12` document mutants killed in `scripts/gate_g4_closure.py`, and full 3-pass EGM ledger in `reviews/EGM_GOLDFISH_PREFLIGHT_2026-12-31.md`. *(Frozen prereg PRs `#47, #48, #56` also remain open unedited.)* |

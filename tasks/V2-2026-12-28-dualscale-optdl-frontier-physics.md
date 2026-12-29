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
| **`WP3`** (Issue `#7`) | `rust/` | `f78ceecad110900e45d819466c67e58a9639251ed012cf8923c3d4ad4954ba4b` (updated Jacobi `LL-07` sealed in `SHA256SUMS.txt`) | `#![forbid(unsafe_code)]`, `47/47` Rust tests + 50-digit `mpmath` PASS; **`H4` FAIL preserved** (`100%` local defects cleared `1.58 -> 0.00`, combined trapping `-0.2083` vs `-0.2500` torus winding `LL-06`). |
| **`WP4` & `WP4b`** (Issues `#8, #20`) | `experiments/wp4_frustrated_ising/`, `experiments/wp4b_leanflow_bridge/` | `307a4b19a197c66043317917afc78c6016bbbd075b3e5b8022e06656cc5c920d` / `7c2387f26ee0d58742f7c5e6f74e2b20c426423995ebe68848f1d75d66b39d1d` | `0.0` $\mathbb{Z}_2$ drift, `-39.98` vs `-37.90` Std (`p = 0.001587`), `10/10` corrupted certificates rejected; rational Shor SDP-SOS + `RealNVP` (`LL-10`) + `8` Wegner–Wilson tests. |
| **`WP5` & `WP5b`** | `experiments/wp5_public_use_cases/`, `experiments/wp5b_thomson_curved_jamming/` | `61c08f25d190e2e8c06549115efbd40f60914d1803b4b58278790c181dc0a758` / `a3b91745b2ea5e577dd3a1d4c5fb53284dd396a9dc030f9ecd1f1fd159f67165` | `Optdigits`, `BCQS`, `Gset G14`, Zenodo `Thomson` $N=5000$ + offline $S^2$ saddle escape ($N=12,24,32$ to `<= 4.2e-10`), Gauss–Bonnet `12` pentagons & `Delta-LoRA` fix (`LL-19`). |
| **`WP6` & `WP8`** (Issues `#16, #26`) | `experiments/wp6_frontier_physics/`, `experiments/wp8_deborah_c1_flow/` | `019f180fa9ea851e11c8e09e7f6d32e06b2cde663a32c8829d1d6c3be7512245` / `e0d0841efd1f578bd72c89e70da6710914f08fc2dd23f9b586d1064ae404743e` | **`WP6 H2-B` FAIL/RETRACTED (`LL-08`)** & `SK_24` boundary (`LL-09`); `WP8` Schmiedl–Seifert $W_2$ jumps resolving `LL-08` (`LL-12` saturation) & `36/36` `OutwardIv` ODEs. |
| **`WP7`, `WP9`, `WP11`** (Issues `#25, #31, #37`) | `wp7_lasserre_reflective_sos/`, `wp9_hypermetric_l3_sos/`, `wp11_heptagonal_l4_sos/` | `1e147177...` / `1e1a7606...` / `a91b2a07f4fcea3fd2a72cd87b31ce4ac147f71b9782e270eaebb71bf668af2e` | Constructive `[propext]`-only `Lean 4.26.0` SOS staircase (degrees 4, 5, 7 up to $N = 40$ in `62.71 s <= 75 s`): closes $K_3$ (`LL-10`), $K_5$ (`LL-11`), $K_7$ (`LL-13`), proves $K_9$ barrier `0.5088` (`LL-16`). |
| **`WP10` & `WP13`** (Issues `#32, #42`) | `wp10_diloco_jamming_capstone/`, `wp13_parrinello_rahman_swarm/` | `624fd475...` / `97bd92e3910d7592769ba538353e4b11c433bf90d073eeec55fb9af1737e1b87` | Dynamic $E_8$-EF21 (`LL-05`), `Re-Basin` (`LL-14`), `LL-15` closed (`20/20 -> 0/20` sheared $N=36$ torus via Parrinello–Rahman + $SL(2,\mathbb{Z})$), chiral Loeschian $N=37$ `20/20`, **`WP13 H2` PARTIAL/REFUTED preserved (`LL-18`, $N=35=5\times 7$ coherent strain)**, and $K=8$ Consensus `Re-Basin` (`1.11e-15` $S_8$ drift). |
| **`WP12`** (Issue `#38`) | `experiments/wp12_gpu_hodge_scale/` | `761cb9781f0288bc8f4d43410ad13d920bd7cf5a6e9c05193ffb86cadbfef148` | $N \le 512$ `SparseHodgePIGNN` (`0.0` $\mathbb{Z}_2$ drift, `12/12` Mattis 3D, girth-6 `SA` superiority `+36.23` `LL-17`) + `10/10` GPU receipt mutants rejected. |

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
| **`WP14`** (Issue `#45`) | `PR #47` (`d10884a`, tag `prereg/DSDL-WP14-GAUSS-BONNET-EISENSTEIN-01`) | `PR #49` (`78cc3ed`, `feat/wp14-gauss-bonnet-eisenstein`, `315` Python LOC + `231`-line `.txt` Lean 4.26.0 kernel) | `573df58212c67e6c2747a16df909713a49eb5947103e357d6d7b63963d985577` — `14/14` constructive `0`-`Classical.choice` `Lean 4.26.0` theorems (`12/12` mutants killed), `240/240` flat-torus $\sum (6 - z_i) = 0$ vs `3/3` $S^2$ $\sum (6 - z_i) = 12$, and `96/96` 6-regular HNF variable-cell Yukawa convergence collapsing `LL-18` on non-Loeschian $N = 35$ and prime $N = 41$ to `0.0` (`<= 1e-12`). |
| **`WP15`** (Issue `#46`) | `PR #48` (`86264c4`, tag `prereg/DSDL-WP15-IHARA-TAP-HIGHGIRTH-01`) | `PR #50` (`de045fe`, `feat/wp15-ihara-tap-highgirth`, `330` Python LOC) | `4aea72fbcd9afe9d59ce285d02d14a37700f49087c015f48cab815f2f62a07e6` — `0.0` $\mathbb{Z}_2$ gauge drift across `40` random gauges at $N = 512$, `5/5` strata improved over `WP12` (`86.25%` win rate), `+11.00` super-additive `Ihara + TAP` synergy closing `73.11%` of `LL-17` on $d=8$ girth-6 (`33.125 -> 8.9062` residual OGP gap), and `+6.06` superiority over 110-sweep `SA` on exact global BFS girth-8 cubic spin glasses (`12/12` Mattis ground states exact). |

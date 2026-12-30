# V2 Verification Request — Born-Symplectic Frustrated Bell Inequalities & Foundational Paper

- **Task ID**: `V2-2026-12-29-born-symplectic-frustration`
- **Producer**: `agy` (Antigravity / Gemini family, remote cloud devbox)
- **Required Verifier (`Producer != Verifier`)**:
  - **Model family**: **Claude** (`Claude Code`, distinct from Gemini / Antigravity)
  - **Machine**: **Distinct physical host** (`claude-code-xavkal-svr2` / `XAVKAL-SVR2`, `claude-code-xavgamsrv` / `XAVGAMSRV`, or `socreateai-agora-hermes-node1` — NOT the producer devbox)
- **Compute constraints**: CPU-only (`0 MiB` GPU VRAM, `taskset -c 2,3 nice -n 10`, no `agora:t4` label).
- **Target repository**: `xaviercallens/SocrateAI-Scientific-FrustratedMatter`
- **Target tag & commit**: `v1.0.1-epr-born-chsh` (`main` @ `f26f5f246e007b780a0f08c0b3b2c41bf332b467`)
- **Zenodo Draft awaiting V2 verdict before owner Publish**:
  - Deposition `#25753771` (`state: unsubmitted`), reserved DOI `10.5281/zenodo.25753771`
  - Draft URL: `https://zenodo.org/deposit/25753771`
- **Governance (`AGENTS.md` Rules 2, 4, 5, 7 & `H-TIER`)**:
  - `FrustratedCycle.lean` and `FrustratedCycleReal.lean` already passed independent V2 verification (`[A]`); `OddMetricInvariance.lean` passed ASH `lean-verify` (`[A]`).
  - All 13 `Born*` Lean 4 modules (`BornCHSH`, `BornCHSH_Series`, `BornCHSH_Lovasz`, `BornDFTBridge`, `BornCHSH_Phi`, `BornSixCycle`, `BornGeneralCycles`, `BornCyclesPhi`, `BornTLM`, `BornRigidity`, `BornUniversalLift`, `BornQuantumPhysics`, `BornTiltedCHSH`) and `experiments/EPR_born_chsh/arb_checker/` carry **proposed tier `[A]` / `[B]`** pending this independent replay.
  - **No tier promotion** is performed automatically (`H-TIER`). Do not click Publish on Zenodo.

## Reference SHA-256 Digests (`v1.0.1-epr-born-chsh` @ `f26f5f2`)

- `paper/born_symplectic_frustration.tex`: `f6b592e59cf12aa4430a84b6307d42233187fd47ecfc8120db33b851d482aaf5`
- `paper/born_symplectic_frustration.pdf`: `82b925daf5e08ca1e6c0d6aba02aa76325450844c8136925cb3eb123792c0cdf`
- `paper/zenodo_born_symplectic.json`: `ced098f5c43e3617c690f6b85d5def2223b684fa2ce6ffdb572ec11d5d3d78d2`
- `prereg/P_BORN_QUANTUM_PHYSICS_BRIDGE.md`: `c492f1d0dc980c7d4292b1d9c0799a21546d4076b01f8fae95b3356e84070762`
- `prereg/P_BORN_TILTED_CHSH.md`: `9b80d5a43312665037ea30893d33ab59523f4c13f8eb8520f25333cf44082a97`

## Required Independent Verification Tasks (T1–T5)

1. **T1 — Clean Checkout & Digest Check**:
   Check out tag `v1.0.1-epr-born-chsh` (`f26f5f2`) on a separate machine and verify the SHA-256 digests above plus all 10 frozen `prereg/*.sha256` files.
2. **T2 — One-Command Independent Replay (`Lean 4` + `Arb 256-bit` + `Python`)**:
   Run:
   ```bash
   taskset -c 2,3 nice -n 10 pytest -q tests/
   CARGO_TARGET_DIR=/tmp/v2_epr_arb_target taskset -c 2,3 nice -n 10 bash experiments/EPR_born_chsh/tools/verify_all.sh
   ```
   Confirm:
   - `lean_corpus_gate.py --self-test --strict`: 16 clean files, 204 clean theorems, `0` sorry/admit/native_decide/axiom, `0` quarantine.
   - `lake build` (Lean `v4.26.0` + Mathlib `v4.26.0`): exit `0`, `0` errors, `0` warnings, `#print axioms` lists only subsets of `{propext, Classical.choice, Quot.sound}`.
   - `arb_checker` (`cargo test --release && cargo run --release`): 9/9 unit tests PASS, `ALL_ARB_TIER_B_CHECKS_PASSED` (`C1`–`C8`, including 1,024-box global 2D enclosure at `delta = 3/5`).
   - Python suites (`born_tlm_rigidity_check.py`, `born_universal_lift_check.py`, `born_physics_demo.py`, `born_tilted_chsh_demo.py`, `pytest -q tests/`): 17/17 PASS.
3. **T3 — Independent Planted-Fault / Mutation Audit**:
   Plant at least **3 fresh faults** (not copied verbatim from the producer's mutant scripts):
   - 1 false Lean 4 claim (e.g. tightening `BornTiltedCHSH` or `BornQuantumPhysics` or `BornUniversalLift`),
   - 1 false Arb 256-bit enclosure assertion in `arb_checker`,
   - 1 physical violation test (e.g. wrong Pauli commutator sign or non-conservation of Kirchhoff current).
   Verify all 3 fail closed and leave no mutated files behind.
4. **T4 — Hostile Referee Audit of the Foundational Paper (`paper/born_symplectic_frustration.{tex,pdf}`)**:
   Audit the 9-page paper for:
   - Mathematical alignment between stated theorems (`Theorems 3.1–4.5`) and actual Lean 4 signatures/hypotheses (watch for hidden hypotheses like `H e0 (J v0) = H e0 (J v1) = 0` in Theorem 4.5).
   - Prior-art honesty (`AGENTS.md` Rule 7): verify explicit non-novelty attribution for Mathlib `CHSH.lean`, Zhao & Yu (`arXiv:2604.03884`, Apr 2026), Lawson–Linden–Popescu (2010), Acin–Massar–Pironio (2012), Bamps–Pironio (2015), Woodhead–Acin–Pironio (2021), Mooij/Orlando (1999), Feofanov (2010), and Arnesen–Bose–Vedral (2001).
   - Strict separation between formal model theorems (`[A]`/`[B]`), exact `4x4` quantum realizations (`[X]`), peer-reviewed benchmarks (`[L]`), and falsifiable Born/EPR physical interpretation (`[C]`).
   - Visual/typographical sanity of the PDF before owner clicks Publish on Zenodo `#25753771`.
5. **T5 — Independent Verdict Receipt**:
   - Open a PR on `xaviercallens/SocrateAI-Scientific-FrustratedMatter` adding `experiments/EPR_born_chsh/VERIFY.md` (and optionally `paper/REFEREE_born_symplectic.md`) with verdict (`accept` / `accept_with_notes` / `reject`), exact verifier **model ID**, **machine hostname**, tool versions, and verbatim stdout receipts.
   - Publish a signed AMCP `--kind review_verdict` (or `--kind result`) event referencing this request PR and tag `v1.0.1-epr-born-chsh`.

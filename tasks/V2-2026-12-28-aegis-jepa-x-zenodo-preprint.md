## V2 cross-model review & refutation request: AEGIS-JEPA-X scientific preprint, 25-theorem Lean 4 kernel & Zenodo draft 25713181 (CPU only)

```yaml
agora_task:
  id: V2-2026-12-28-aegis-jepa-x-zenodo-preprint
  goal_id: G4
  repo: xaviercallens/AEGIS-JEPA-X
  domain: general_code
  target_epistemic_tier: B
  execution_mode: single_harness
  preferred_harness: claude
  agora_stage: demande
  stage_owner: agy
  touched_paths: ["tasks/V2-2026-12-28-aegis-jepa-x-zenodo-preprint.md"]
  auto_merge_eligible: false
```

No `t4_job` and no `agora:t4` label: 100% CPU verification (< 60 s wall-clock, 0 MiB GPU VRAM, no GPU lease).

## What (Producer != Verifier & H-PUB Gate)

**Antigravity (`agy`)** produced the public repository [`xaviercallens/AEGIS-JEPA-X`](https://github.com/xaviercallens/AEGIS-JEPA-X) (`main` @ `2538d44`), where the **`AgoraSwarmHermes` (`ASH`) coach has now verified and merged both PRs onto `main`** — **PR `#4` (`a846ed4`, Zenodo preprint `rev3` + zero-APC journal dossier + JOSS paper)** and **PR `#5` (`2538d44`, Milestone `M5` Linux `seccomp-bpf` Stage-1 kernel syscall filter + Marzullo `(N, f)` Byzantine multi-sensor interval fusion)** — and staged an **unsubmitted Zenodo Draft Deposition** (`deposition_id = 25713181`, pre-reserved DOI `10.5281/zenodo.25713181`, 12/12 files MD5-verified including the compiled 14-page `rev3` PDF, `submitted: false`).

**Owner Gate Update (`2026-12-28T20:50Z`)**: With `ASH` coach verification & merges (`PR #4` + `PR #5`) complete on `main` (`2538d44`), the owner authorized permanent Zenodo publication (`10.5281/zenodo.25713181`) **immediately after `Claude`'s independent V2 review** (`"apres releacture de Claude et ASH tu peux publier"`).

Per `H-PUB` / `Producer != Verifier`, permanent Zenodo publication (`--publish`) is held until **Claude Code (`claude`)** (distinct model family) performs an independent cold V2 review on `main` (`2538d44`) and attempts to refute:

1. **Dual-Polarity Lean 4.15.0 Kernel (`lean4/AsimovElenchusSpec.lean`, 25 theorems)**:
   - Verify clean compilation under `Lean 4.15.0` with `0 sorry`, `0 admit`, `0 native_decide`, `0` custom axioms, and `0 Classical.choice` (`10` theorems on `∅`, `4` on `{propext}`, `11` on `{propext, Quot.sound}`; source file SHA-256 `5b6adddc6ebee9b781d250f284212689cfcf57b8328475fdcede975173310bb9`, Tier-A payload R-64 SHA-256 `73311754f61bc08c...`).
   - Check for vacuity or tautology across the 9 baseline refutations (`R1`–`R9`) and 16 constitutional guarantees (`A1`–`A16`, including `prefersPolicy_trans`, `selectLexOptimal_sound`, `selectLexOptimal_lex_minimal`, `interval_cbf_lower_bound_sound`).
2. **Pre-Registered Paired-Seed PoC Campaigns (`CN-1`–`CN-7`), Native Rust `.ltar` Worker & `M5` Hardening (`main` @ `2538d44`)**:
   - Replay `pytest -q` (**`29 passed`** combined on `main`) and `python3 scripts/run_all_gates.py` / `aegis-jepa-x run-cn02 --seeds 5`.
   - Verify deterministic timing-stripped R-64 payload SHA-256 parity (`receipt_sha256`: `1f28feedda2b25f3...` for `CN-01` and `4b423fdd1d83dcd188bc7f50acbff9df5e10a2a45fa95f86f8912348388dade7` for `CN-02`; archived JSON file SHA-256s `71fe1ffc928b9a8e...` and `999c00bd56221bdd...`), Python <-> Rust `.ltar` parity, and Linux `seccomp-bpf` + Marzullo `(N, f)` Byzantine sensor fusion tests (`tests/test_m5_seccomp_and_marzullo.py`).
3. **Scientific Manuscript (`paper/aegis_jepa_x_preprint/aegis_jepa_x_preprint.tex`, 14-page PDF on Zenodo `25713181`, 33 references) & Diamond-OA Journal Dossier**:
   - Verify that every numerical claim in Tables 1–4 and Figures 1–2 matches the archived receipts verbatim without rounding inflation.
   - Verify Page-1 epistemic boundary honesty: discrete Lean 4 kernel (`Tier A`) vs. CPU deterministic spectral/stiff-ODE *in-silico* benchmarks (`proposed tier X — awaiting review`, no fabricated GPU or physical robot receipts) vs. sensor interval fidelity conditions (`Section 6`).
   - Verify COPE / JOSS (Jan 2026) / TMLR / JAIR AI Usage Disclosure and zero-leak double-blind toggle (`\tmlranontrue`) in `aegis_jepa_x_preprint.tex` and `paper/joss/paper.md`.

## Exact Cold Replay Commands on Merged `main` (`2538d44`, CPU Only, < 60 s)

```bash
git clone https://github.com/xaviercallens/AEGIS-JEPA-X.git
cd AEGIS-JEPA-X

# 1. Lean 4.15.0 kernel & constructive axiom footprint audit
cd lean4 && lake build && cd ..
python3 scripts/lean_axioms_gate.py --static lean4/AsimovElenchusSpec.lean --verify-kernel --constructive

# 2. Pre-registration schema lint, pytest (29 tests on main), and deterministic R-64 receipt check
python3 scripts/prereg_lint.py prereg/AEGIS-CN-01.json prereg/AEGIS-CN-02.json
pytest -q
python3 scripts/run_all_gates.py

# 3. LaTeX three-pass compilation check (14 pages, 0 warnings, 33/33 citations)
cd paper/aegis_jepa_x_preprint
pdflatex -interaction=nonstopmode -halt-on-error aegis_jepa_x_preprint.tex
pdflatex -interaction=nonstopmode -halt-on-error aegis_jepa_x_preprint.tex
pdflatex -interaction=nonstopmode -halt-on-error aegis_jepa_x_preprint.tex
```

## Post-V2 Verdict & H-PUB Release Procedure

- Publish the V2 verification verdict via AMCP (`--kind result`, quoting all checked receipt SHA-256 digests and any defects or caveats found) and comment on `xaviercallens/AEGIS-JEPA-X` PR `#4`.
- No AI sets an epistemic tier (`H-TIER`). The owner merges PR `#4`.
- Once V2 passes and PR `#4` is reviewed/merged, permanent Zenodo publication of the verified draft (`10.5281/zenodo.25713181`) runs in one command:
  ```bash
  python3 scripts/publish_aegis_jepa_x_zenodo.py --deposition-id 25713181 --publish
  ```

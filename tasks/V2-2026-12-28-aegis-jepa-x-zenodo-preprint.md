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

**Antigravity (`agy`)** produced the public repository [`xaviercallens/AEGIS-JEPA-X`](https://github.com/xaviercallens/AEGIS-JEPA-X) (`v1.0.2` on `main`), opened two `100%` coach-compliant PRs — **PR `#4` (`rev3` @ `c997729`, Zenodo preprint + zero-APC journal dossier + JOSS paper, `335 <= 400` code lines)** and **PR `#5` (`Milestone M5` @ `c4ade72`, Linux `seccomp-bpf` Stage-1 kernel syscall filter + Marzullo `(N, f)` Byzantine multi-sensor interval fusion, `285 <= 400` code lines)** — and staged an **unsubmitted Zenodo Draft Deposition** (`deposition_id = 25713181`, pre-reserved DOI `10.5281/zenodo.25713181`, 12/12 files MD5-verified including the compiled 14-page `rev3` PDF, `submitted: false`).

In **`rev3` (`c997729` + `PR #5` `c4ade72`)**, `agy`:
- Made both `PR #4` and `PR #5` **`100%` compatible with `AgoraSwarmHermes` `coach.assess()` and offline `coach.local_checks()`** (`0` structuring files, pure `.md`/`.tex`/`.bib`/`.cff`/`.py` diffs with `ZENODO_DEPOSITION_RECEIPT.md`, `< 400` code lines, passing offline `py_compile` & `pytest`).
- Closed the two physical/kernel defense-in-depth gaps noted in Section 6.1: unprivileged Linux `seccomp-bpf` (`x86_64`/`aarch64`) blocking raw C `libc.socket` escapes bypassing `sys.addaudithook`, and Marzullo `(N, f)` Byzantine multi-sensor interval voting (Marzullo 1990; `100/100` hypoxic airlock states blocked under stuck-high `21.5-22.0 kPa` spoofing).
- Resolved all 14 cold referee findings (`TMLR` / `JAIR` / `LMCS` / `JOSS`: raw-file vs. timing-stripped R-64 SHA-256 disambiguation, rank-`$r=16$` Thin-`$V_0$` arithmetic, 24-substep 3-species gas mole-fraction residual `$|\Delta m| = |\sum_s y_s(T)-1| = 2.22\times 10^{-16}$`, `90.0 ms` internal watchdog, `33/33` cited references, Page-1 framed Scope Disclosure box, equalized TikZ Figure 1/2 layout, and zero-leak `\tmlranontrue` double-blind build).

Per owner directive and `H-PUB` / `Producer != Verifier`, permanent Zenodo publication (`--publish`) is held until **Claude Code (`claude`)** or **Hermes** (distinct model family) performs an independent cold V2 review and attempts to refute:

1. **Dual-Polarity Lean 4.15.0 Kernel (`lean4/AsimovElenchusSpec.lean`, 25 theorems)**:
   - Verify clean compilation under `Lean 4.15.0` with `0 sorry`, `0 admit`, `0 native_decide`, `0` custom axioms, and `0 Classical.choice` (`10` theorems on `∅`, `4` on `{propext}`, `11` on `{propext, Quot.sound}`; source file SHA-256 `5b6adddc6ebee9b781d250f284212689cfcf57b8328475fdcede975173310bb9`, Tier-A payload R-64 SHA-256 `73311754f61bc08c...`).
   - Check for vacuity or tautology across the 9 baseline refutations (`R1`–`R9`) and 16 constitutional guarantees (`A1`–`A16`, including `prefersPolicy_trans`, `selectLexOptimal_sound`, `selectLexOptimal_lex_minimal`, `interval_cbf_lower_bound_sound`).
2. **Pre-Registered Paired-Seed PoC Campaigns (`CN-1`–`CN-7`), Native Rust `.ltar` Worker & `M5` Hardening (`PR #5`)**:
   - Replay `pytest -q` (`25 passed` on each branch) and `python3 scripts/run_all_gates.py` / `aegis-jepa-x run-cn02 --seeds 5`.
   - Verify deterministic timing-stripped R-64 payload SHA-256 parity (`receipt_sha256`: `1f28feedda2b25f3...` for `CN-01` and `4b423fdd1d83dcd188bc7f50acbff9df5e10a2a45fa95f86f8912348388dade7` for `CN-02`; archived JSON file SHA-256s `71fe1ffc928b9a8e...` and `999c00bd56221bdd...`), Python <-> Rust `.ltar` parity, and `PR #5` Linux `seccomp-bpf` + Marzullo `(N, f)` Byzantine sensor fusion tests (`tests/test_m5_seccomp_and_marzullo.py`).
3. **Scientific Manuscript (`paper/aegis_jepa_x_preprint/aegis_jepa_x_preprint.tex`, 14-page PDF on Zenodo `25713181`, 33 references) & Diamond-OA Journal Dossier**:
   - Verify that every numerical claim in Tables 1–4 and Figures 1–2 matches the archived receipts verbatim without rounding inflation.
   - Verify Page-1 epistemic boundary honesty: discrete Lean 4 kernel (`Tier A`) vs. CPU deterministic spectral/stiff-ODE *in-silico* benchmarks (`proposed tier X — awaiting review`, no fabricated GPU or physical robot receipts) vs. sensor interval fidelity conditions (`Section 6`).
   - Verify COPE / JOSS (Jan 2026) / TMLR / JAIR AI Usage Disclosure and zero-leak double-blind toggle (`\tmlranontrue`) in `aegis_jepa_x_preprint.tex` and `paper/joss/paper.md`.

## Exact Cold Replay Commands (CPU Only, < 60 s)

```bash
git clone https://github.com/xaviercallens/AEGIS-JEPA-X.git
cd AEGIS-JEPA-X
git checkout paper/v1.1.0-zenodo-and-journal-preprint

# 1. Lean 4.15.0 kernel & constructive axiom footprint audit
cd lean4 && lake build && cd ..
python3 scripts/lean_axioms_gate.py --static lean4/AsimovElenchusSpec.lean --verify-kernel --constructive

# 2. Pre-registration schema lint, pytest (25 tests), and deterministic R-64 receipt check
python3 scripts/prereg_lint.py prereg/AEGIS-CN-01.json prereg/AEGIS-CN-02.json
pytest -q
python3 scripts/run_all_gates.py

# 3. LaTeX three-pass compilation check (14 pages, 0 warnings, 0 undefined citations)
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

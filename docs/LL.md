# Lessons learnt — Dream, ratchet and verified self-training

Written 2026-12-18 by Claude Code. **Not human-checked.** Each lesson: what happened, then the rule.

- **LL-1 Constants are not measurements.** The ratchet added 0.50 (base) and 0.25 (control) by hand, giving 0.65 vs 0.89 while token accuracy was 80.39 % vs 80.66 % (control 80.67 %). *Rule:* one scoring function for every arm; no literal in a score.
- **LL-2 Train-set scores are not evidence.** Win rate and AUROC were measured on the training rows. With held-out tasks: JEPA-X 0.684/0.685/0.687 (base/control/trained), no gain. *Rule:* promotion needs held-out cases (`held_out_evidence` gate).
- **LL-3 A control with fewer steps is not a control.** *Rule:* same init, steps and loss; only labels differ.
- **LL-4 Do not repair a model's output before judging it.** Samples with `pass` were replaced by hand-written functions.
- **LL-5 Never write two runs to one directory.** A manual re-run overwrote the date-named folder and the GWAYA adapter promoted that morning was lost; only the receipt had been backed up. *Rule:* timestamped run directories; before a manual run, back up every file it can overwrite, not only receipts.
- **LL-6 Retraining on unchanged data adds nothing.** *Rule:* fingerprint datasets, settings and code.
- **LL-7 Check the base model before tuning.** GWAYA used a non-instruct base (Qwen2.5-3B) with a chat template and looped on `import math`. That this causes the loop is likely, not proven. *Rule:* compare base models on training families first.
- **LL-8 Verification is necessary, not sufficient.** JEPA-X self-training (LoRA r=16, 4 epochs, lr 1e-4): round 0 gain over base -0.004 (CI -0.071..0.079), over the unfiltered control +0.083 (CI 0.012..0.167); round 1 over base **-0.087** (CI -0.171..-0.016). Cause not established (candidates: narrow verified set, too strong an update). *Rule:* always report against the base, not only against the control; keep a degraded adapter out.
- **LL-9 The T4 is shared.** Two evaluations ran out of memory behind another training run. *Rule:* check who holds the GPU, queue behind them, never stop their process.
- **LL-10 A pull leaves build artefacts stale.** The Lean certificate check failed until `lake build` was re-run.
- **LL-11 Check how old a checkout is.** The oncology checkout was 84 commits behind and lacked a required file. *Rule:* use a worktree of `origin/main`, leave the user's checkout alone.

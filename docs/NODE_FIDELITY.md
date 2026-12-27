# Node fidelity: tests for one node of a Lean proof

`agora-ctl node …` supports a **human** who wants to understand one node of a Lean proof (a file and the statements in it): what the statements
say, where they break when changed, and how much a human has to read. It does not decide that a statement is faithful, and it never sets a tier.

A passed test says a statement is not too weak **at the place tested**. Nothing here replaces the comparison of each statement with its source.

## The commands

| Command | What it does | Exit codes |
|---|---|---|
| `node defs FILE… --root NAME…` | Counts the **local definitions** in the closure of the roots' statements (a theorem's signature, a definition's whole body) and lists them: this is the surface a human has to read. A syntactic reading; an ambiguous name counts all its candidates, so the number is an upper bound | 0 counted; 2 not run (nothing parsed, or a root not found) |
| `node totalisation FILE… [--name NAME=GUARD]… [--external-linter CMD…]` | Lists places where Lean gives a junk value instead of an error (`x / 0 = 0`, `Real.sqrt` of a negative number, a non-summable `tsum`, `Nat.card` of an infinite type, natural subtraction, `.getD`, …) with the reason each matters. For each `NAME=GUARD`, finds every use of the function and says whether the guard text appears in the same declaration. A linter you installed can be run on each file; with none, the report says `not_done` | 0 scanned and no unguarded named use; 1 an unguarded named use; 2 nothing scanned |
| `node mutate --project DIR --spec FILE --out NEWDIR [--spec-sha256 H]` | Runs preregistered mutants (one statement or definition changed, the proof untouched) on a **copy** of a Lake project | 0 completed, enough conclusive; 1 too few conclusive, negative control survived, stopped as too slow, or hash mismatch; 2 not run |
| `node replay --reference JSON (--produced JSON \| … --run CMD…) [--min PATH=N]…` | Compares a replayed result with the reference leaf by leaf (timing fields ignored), and checks minimum counts (non-vacuity). With `--run`, the command runs in the new directory `--out-dir` | 0 identical and minimums met; 1 any difference; 2 nothing compared |
| `node table --file FILE --id ID=DECL… --out NEW.md [--project DIR --module M]` | Prepares the statement-comparison table for a human: the file's comment, the Lean statement unfolded (`#check`, `#print`, if Lean is available), the constants and exponents to compare with the source. **The source column is left empty and no box is ticked** | 0 written; 2 not run |
| `node record-init`, `node record-check` | The node record (`noeud.yaml`), with its rules (below) | 0 / 1 / 2 |

`--run` and `--external-linter` take the rest of the command line: put them last.

## Rules the tools enforce

- **Absence rule (E5).** A check that passes by finding nothing must have scanned something: zero subjects is `not_run`, exit 2, never clean.
- **Predictions before the run.** The mutation spec carries each mutant's predicted outcome. Pass the spec's SHA-256 (`--spec-sha256`) frozen
  elsewhere beforehand: another file stops the run. Without it, the table says the predictions are not shown to precede the run.
- **The unmutated project must build**, or nothing is run (`not_run`).
- **Negative control.** A mutant that is false on purpose must be killed, or the chain tests nothing and the run stops.
- **Outcomes.** *Killed*: the build failed with an error located in the sources. *Survivor*: it compiled (for a removed hypothesis: it was not
  used; to report, not necessarily a fault). *Not conclusive* (never counted as a kill): a timeout, an infrastructure error, a failure with no
  located error, a patch that does not apply, or a **first error that is a removed name left free**. One mutant slower than the limit
  (default 3,600 s) stops the run and says the format does not scale.
- **The project you give is never changed.** A run copies it into the new directory (`.lake/packages` is linked, not copied) and refuses a
  non-empty directory. Only files of the project can be mutated, not library files reached through the link.
- **Record rules** (`noeud.yaml`): `null` where nothing is established; `palier` is **never** written by a tool and `record-check` fails if it
  is set; `niveau_credite` stays `null` until a human has compared (`compare_humain.par` names a human, not a model); `verificateur` must be of a
  different model family from `producteur` (otherwise the field stays empty and the reserve is written; `agy` is Gemini); a later write cannot
  change or remove a value that was established.

## How it maps to the readings that motivated it

These come from the node file written by another session (`SPEC_NOEUD_1_VOISINS_DE_KNESER.md`, section 12), which cites the works below. I did not read
them, so what follows is what that file says they bring, not a check of them.

| Reading (as cited there) | Capability |
|---|---|
| ProofVMM: two grades per statement (proof closed; statement compared with its source) | the two fields `niveau_technique` and `niveau_credite`; the rule that the credited one is human only |
| ProofVMM: totalisation traps (`x / 0 = 0`, …) | `node totalisation` |
| AnnalsChallenge: audit by AI that tests particular cases and tries to refute | `node mutate` (change a statement, see if the proof notices) and the instances replayed with `node replay`; the audit prompt itself is not in this repository |
| "Lost in translation" (Navier–Stokes): constants and exponents that differ from the text | the "Constants to compare" column of `node table` |
| "Verification abundance, adjudication scarcity": count the local definitions a human must read | `node defs` |
| SemantEq: needs a trusted formal reference | not implemented: there is none for the first node |

## What this does not do, and what has not been tried

- It does not compare any statement with its source. The table is prepared for a human; the human fills the source column and ticks the boxes.
- The syntactic reader does not type-check. It can miss a definition reached through an instance or a notation, and it can over-count an
  ambiguous name. The totalisation list is a list of candidates to read.
- The mutation runner was tried with real Lean 4.34 on a small project **without Mathlib** (three kills, one survivor, one removed-name case), not
  yet on a project the size of a full Mathlib-based proof: build time, the disk used by the copy, and the 3,600 s limit are untested there.
- A kill does not say the mutant statement is false, only that this proof no longer proves it. A false mutant needs an explicit counterexample
  (an instance computed outside Lean, for which `node replay` compares a rerun with a reference).
- Replaying a result with a script shows it can be reproduced. It does not make the replay independent of its author: the independence rule
  (another model family) is for whoever runs the replay and fills `verificateur`.

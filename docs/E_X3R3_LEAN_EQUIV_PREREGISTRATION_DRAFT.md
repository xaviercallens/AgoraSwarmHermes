# E-X3R3-LEAN (draft): an encoder for Lean statements trained on kernel-proved equivalences

**Status: DRAFT, not registered.** Written on 30 December 2026 by an AI (Claude) at the owner's request. Nothing here
has been run. Every threshold is a proposal for the owner; an agent does not register, tag or freeze this text. The
registered version belongs with the X3 line in HiveMind (`docs/E_JEPAX3_*`), once the owner has confirmed it.

## 1. Why

X3R-2 (HiveMind, `docs/E_JEPAX3_X3R2_RESULTS_2026-12-28.md`) is MET: an encoder trained on pairs of circuits **proved
equivalent** by an oracle, with sibling circuits as negatives, ranks the equivalent circuit first for 0.890 of the
queries on 822 unseen classes, against 0.196 for the best simple method. The same encoder with the earlier loss
(prediction + SIGReg) stays at 0.190. The pairs made the difference, not the architecture.

Lean offers the same kind of oracle: the kernel can prove that two statements are equivalent. This experiment asks
whether the X3R-2 recipe carries over to Lean statements, for two uses: premise retrieval, and finding a statement that
is already proved under another form.

Prior work to beat or match, read as abstracts only (to be read in full by the verifier): random-forest premise
selection for Lean (arXiv:2304.00994), MePo, and LeanHammer's contrastive premise selector (arXiv:2506.07477).
**This draft claims no novelty.**

## 2. Preparation, before any training

Each step ends with a receipt in a new directory. No GPU is needed before P3.

### P0. Inventory of the libraries on node1

One row per library: path, commit, Lean toolchain, Mathlib revision, licence, number of files and declarations, number
of `sorry`, and whether it builds on node1 (`lake build`, exit code and wall clock).

| Library | Known to this draft | To record |
|---|---|---|
| Mathlib | pinned per project | revision per project (they differ: 4.26, 4.34, 4.36) |
| Fermat's Last Theorem project | named by the owner | commit, licence, sorry count, build status |
| The OpenAI library the owner calls "NSE" (Navier-Stokes / Euler) | named by the owner; **not seen by the author of this draft** | exact repository, licence, whether its proofs are kernel-checked |
| `constantterm/gln` | commit `2e2c0bfdd88e`, Apache-2.0, 129,496 files, 18,164,373 lines, Lean v4.34.1 (figures from A. Sutherland's check page) | whether any sub-tree builds alone on node1 (`ForMathlib/`, 767 files, is the first to try) |
| The lab's own Lean code (`lean-niemeier`, `DualScale`, `AgoraSpec`) | builds in CI | declarations and axioms ledger |

A library whose licence is unknown, or whose proofs are not kernel-checked, is left out and listed as left out.

### P1. Extraction

- **Statements.** For every library: declaration name, kind, statement text, module, library. This needs no build.
- **Premises used.** Only for a library that builds on node1: for each theorem, the premises its proof uses. This
  gives a second kind of positive pair (goal, premise used).
- `gln` as a whole is not expected to build on node1: its export is 99.7 GB and the independent checks used more than
  100 GB of memory. Unless a sub-tree builds, `gln` gives **statements only**.

### P2. Pairs, decided by the kernel

- **Positive pairs.** From a statement `A`, rewrite rules produce `B`: rename bound variables, reorder hypotheses,
  commute `∧`, `∨`, `=` and `↔`, take the contrapositive, move a coercion, replace a notation by its unfolding. The
  pair is kept **only if the Lean kernel accepts a proof of `A ↔ B`** found by the tactic battery, in the environment
  of the library `A` comes from, with axioms inside `{propext, Classical.choice, Quot.sound}`.
- **Sibling negatives.** From the same `A`, mutations produce `A'`: change a constant, an exponent, the direction of
  an inequality, or drop a hypothesis. `A'` is a sibling negative when the battery does not prove `A ↔ A'`. The subset
  for which non-equivalence is itself proved (decidable instances) is reported separately; the rest is "not proved
  equivalent", which is weaker and is said so.
- **Throughput.** Candidates are checked eight per Lean invocation, reading the per-declaration axioms report
  (`PROPOSAL_ONE_INVOCATION_LEAN_GATE.md` in GWAYA). A false candidate must never be accepted: the receipt reports the
  number of seeded false pairs and how many passed (required: 0).
- **Consequence for `gln`.** A library that does not build gives no kernel-decided pair. Its statements enter only as
  unlabelled text: distractors in the retrieval pool, and nothing else unless a later amendment says so.

### P3. Data gates (same shape as X3R-2), checked before training

| Gate | Proposed value |
|---|---|
| Best simple method on validation (R@1) | ≤ 0.30 |
| Library / size / length baseline on validation | ≤ 0.10 |
| No statement, and no family, in two splits | none |
| Test split | ≥ 600 classes from ≥ 90 families |
| Split unit | whole families; **the test split comes from libraries absent from training** |
| Share of any single library in the training pairs | ≤ 30 % |
| Near-duplicate statements across libraries | removed before the split, count reported |

If a gate fails, the data are rebuilt; no model is trained to "see what happens".

## 3. Arms and baselines

- **A**: positives = kernel-proved equivalent statement; negatives = siblings. This is the tested recipe.
- **C** (control): the partner is a sibling statement (another class).
- **J** (control): as A, with the earlier loss (prediction + SIGReg).
- **Baselines**: character n-grams, bag of tokens, name overlap, MePo, and the random forest of arXiv:2304.00994 if
  it installs on the pinned toolchain. The encoder before training is reported too.
- Three seeds per learned arm. Intervals resample whole families.

## 4. Hypotheses (proposals; the owner fixes them)

| | Statement | Needed |
|---|---|---|
| **P** | A − best baseline, R@1 on the test split | ≥ 0.03, interval above 0 |
| **S** | A − C | ≥ 0.01, interval above 0 |
| **K** | each seed of A above the best baseline | 3 of 3 |
| **T** (transfer, secondary) | premise recall@10 on the lab's own theorems (held out), A against MePo | ≥ +0.05, interval above 0 |

Stop rules: P fails → the recipe does not carry over to Lean statements as built here; the result is written as it is
and no second training is run on the same test split. T is secondary: its failure does not change the verdict on P.

Negative controls of the whole pipeline: (i) labels shuffled within families must bring A down to the baselines;
(ii) the encoder before training must stay near 0, as in X3R-2.

## 5. Compute and rules

- GPU: Tesla T4, lease taken with `gpu_lease.py`, 07-16 UTC only, ≥ 4,300 MiB left free. KEPA runs keep priority; a
  pre-registered KEPA energy run never shares the card.
- Extraction and pair checking are CPU and memory work; they run without the lease.
- Producer and verifier are of different model families. Weights stay out of the repository; their SHA-256 go in a
  freeze file. The test split is read once.
- Every output of a model is Tier X. A retrieval score is a measurement, not a proof of anything about a statement.

## 6. What this draft does not know

- The author has not seen the libraries on node1. Every count in P0 is to be measured.
- Whether `gln` statements mean what their names say is unreviewed. That does not matter for training (each kept pair
  is decided by the kernel), but no claim about `gln` follows from this experiment.
- How many statements survive P2 is unknown. If fewer than the test-split gate needs, the experiment stops at P3.

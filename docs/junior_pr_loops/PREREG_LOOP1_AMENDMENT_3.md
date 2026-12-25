# Loop 1 pre-registration: Amendment 3 (25 December 2026, before any draw)

Written on 25 December 2026, about 07:55 UTC, by the coordinating session, **before any draw** of the run described in
(a) and before the loop file is frozen. It adds to `PREREG_LOOP1.md` (Amendments 1 and 2) and changes none of its
definitions, targets or rules. It is a separate file because Amendment 2 was still being completed on its branch.
Sources: the owner's messages of 25 December ("continue et lance le pilote dès que les tâches sont gelées";
"continue sur cette session la boucle de PR de 100").

## (a) A cross-repository validation run before the loop file is frozen

The runner freezes a loop as one file of 130 tasks (100 main tasks, of which 10 are its pilot, 20 anchors, 10 reserve).
Writing and validating 130 task records takes several hours. Ten task records are ready now, two per repository
(`QC-M02`, `QC-I02`, `RS-M06`, `RS-I01`, `ONC-M04`, `ONC-I01`, `LM-T01`, `LM-I08`, `HM-M12`, `HM-I01`),
written at the guide level of Amendment 2 (a), with style checks (b) and designed failure (c).

- They run first, as a **cross-repository validation run**: their own file, shape `free`, their own run directory
  (`junior_loop_L1_crossrepo`), harness commit = the commit that holds this file (same harness sources as `bb9adfb`).
- Purpose: to validate the harness on the five repositories (Rust, Lean and HiveMind environments, the agreement
  control, style checks, guides without edit tips) before the loop file is frozen. The dry run covered one Python
  repository only.
- These ten tasks are **outside the 100**: never counted in loop 1, reported separately, kept out of the loop file like
  the five dry-run tasks. Same path as a loop run: three draws, every gate, agreement control, frontier review, one
  round of feedback, frontier patch for what the junior cannot do.
- Their PRs are ordinary loop PRs (label `agora:junior-loop`, branches `agora/junior/L1-<task>`) and follow the
  owner's merge policy (CI green and frontier merge review).
- The loop's own pilot (10 of the 100, drawn in (b)) still runs first once the loop file is frozen, as section 8 says.
- If this run shows a harness defect, the harness is fixed before the loop file is frozen, and the change is recorded.

## (b) The sets of loop 1 are drawn with a seed, with no hand picking

Inventory: `candidates.jsonl` of 24 December 2026 (184 candidates, sha256 `af9e9d3fc173e24bb614da609cf33ed21a03dd55b89b445023ff67a39c679a69`). Excluded: the 5 dry-run tasks and
the 10 tasks of (a). Rule, fixed here: per repository, the candidates left are sorted by (difficulty, sha256(seed,
"select", repository, id)) and the first 26 are kept; then `assign_sets` of the harness (commit `bb9adfb`) with the
same seed gives, per repository, 4 anchors (whole clusters, a cluster = the first file of a task), 2 reserve tasks,
2 pilot tasks and 18 other main tasks. Seed: `20261224`.

Result: `loop1_sets.json` next to this file (sha256 `596565bcbde35f085f2876e46ae7445f00c0bbb2b7075fd3ff9523f5dbb4d34a`). It replaces the pilot and anchor suggestions of the
inventory summary, which were picked by hand.

| | main (pilot included) | anchors | reserve |
|---|---|---|---|
| per repository | 20 | 4 | 2 |
| total | 100 | 20 | 10 |

Main set by category: 49 maintenance, 32 tests, 19 improvements. By estimated difficulty: 49 at level 1, 46 at 2, 4 at 3,
1 at 4 (an estimate made for a 9B model, not a measurement).

- **Order of work** (owner, 24 December): inside the main set the tasks run by category: maintenance, then tests, then
  improvements. The runner's pilot (10 tasks) runs before all others.
- **Replacement rule.** A selected candidate that cannot be written as a valid task (not reproducible, collides with an
  open PR, needs the network, the designed failure cannot be shown) is replaced by the next candidate of the same
  repository in the order of `spare_in_order` of `loop1_sets.json`, in the same set; each replacement is listed with
  its reason in the freeze record. Oncology-Epigenetics has no spare candidate: a replacement there needs a new
  inventory row with its evidence, written before the loop file is frozen.
- The loop file is frozen with `--strict` only when all 130 records pass `validate`; no draw of loop 1 before that.

## (c) Values for section 14 that are known now

| item | value |
|---|---|
| repositories | QuantumComputing, rusty-SUNDIALS, Oncology-Epigenetics, Agora-LeanMaster, HiveMind (all under `xaviercallens/`) |
| junior model | `qwen3.5:9b` on local Ollama, digest `56671c2ab938`, context 8192, answer limit 2048, 3 draws per attempt |
| selection rule | `agreement_then_first` (Amendment 2 (f)) |
| supervisor: `prs` for loop 1 | `open` (owner's merge policy of 24 December) |
| `--accept-remote-after-hours` | not used |
| judge | not used in loop 1; replayed afterwards (Amendment 2 (g)) |

The harness commit and the sha256 of the frozen loop file go into the freeze record when the file is frozen.

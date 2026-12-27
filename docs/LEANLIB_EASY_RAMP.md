# Rampe Lean 4 facile (`LeanLib` — `ROADMAP.md` Volet 1 / Goal `G6`)

- **Objectif feuille de route** : proposer une rampe progressive de preuves **Lean 4 pur cœur** (sans `Mathlib`, `0 sorry`, `0 native_decide`, axiomes constructifs uniquement) pour faciliter la montée en compétence de `GWAYA` et `JEPA-X` en Lean avant des lemmes plus profonds.
- **Comparabilité préservée (`LL-22`)** : les bancs `v1` (`130` tâches) et `v2` (`212` tâches) sont **strictement inchangés**. La rampe s'active uniquement via les nouveaux bancs opt-in `build_tasks("lean_ramp")` (`90` tâches Lean sur `30` familles disjointes) ou `build_tasks("v2_lean_ramp")` (`302` tâches au total).

## Structure en 3 paliers (15 familles `train` / 15 familles `test` strictement disjointes)

| Palier | Familles (`train` / `test`) | Tâches | Tactiques ciblées |
|---|---|---|---|
| **`rung1_core`** | `5` / `5` | `30` | `omega`, arithmétique `Nat`, congruences modulaires, bornes `min`/`max` |
| **`rung2_struct`** | `5` / `5` | `30` | `simp`, `rfl`, `cases`, `List`, `Option`, involution XOR `Bool` (`DelayedMBU`) |
| **`rung3_induct`** | `5` / `5` | `30` | `induction` constructive, sommes sur `List`, puissances `2^n`, parité $E_8$ & double flip |

## Vérification directe au noyau Lean 4 (`selfcheck`)

```bash
CUDA_VISIBLE_DEVICES="" python3 scripts/selfcheck_lean_ramp.py --bank lean_ramp
```
Chaque tâche est validée par `selfcheck` : la preuve de référence compile sous `lean` avec empreinte d'axiomes propre, **et** une fausse preuve est rejetée par le noyau (`E5` fail-closed : exit `2` si `lean` est absent).

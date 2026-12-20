"""Opt-in progressive Lean 4 curriculum ramp (LeanLib easy ramp — ROADMAP.md Volet 1 / Goal G6).

Kept strictly separate from `v1` and `v2` so earlier benchmark scores remain 100% comparable (`LL-22`).
Every family is pure core Lean 4 (no Mathlib, 0 `sorry`, 0 `native_decide`, constructive axioms only),
split strictly by family (`train` vs `test` disjoint), across 3 difficulty rungs:

  - `rung1_core`:   10 families (5 train, 5 test) — `omega` / `decide` / modular & Nat identities
  - `rung2_struct`: 10 families (5 train, 5 test) — `simp` / `List` / `Option` / `Bool` XOR involution
  - `rung3_induct`: 10 families (5 train, 5 test) — constructive `induction` & finite QEC parity lemmas
"""

from __future__ import annotations

from typing import Literal

LeanRampRung = Literal["rung1_core", "rung2_struct", "rung3_induct"]

# (family, rung, split, statement template, reference proof, instances)
LEAN_RAMP: list[tuple[str, LeanRampRung, str, str, str, list[int]]] = [
    # ---- Rung 1: core arithmetic & boolean decidability (train)
    ("ramp_add_assoc_k", "rung1_core", "train", "(a b : Nat) : (a + b) + {k} = a + (b + {k})", "omega", [1, 3, 7]),
    ("ramp_sub_add_cancel", "rung1_core", "train", "(n : Nat) : (n + {k}) - {k} = n", "omega", [1, 4, 9]),
    ("ramp_mul_distrib_k", "rung1_core", "train", "(a b : Nat) : {k} * (a + b) = {k} * a + {k} * b", "omega", [2, 3, 5]),
    ("ramp_mod_zero_mul", "rung1_core", "train", "(n : Nat) : ({k} * n) % {k} = 0", "omega", [2, 4, 6]),
    ("ramp_max_comm_shift", "rung1_core", "train", "(a b : Nat) : max a b + {k} = max (b + {k}) (a + {k})", "omega", [1, 2, 5]),
    # ---- Rung 1: core arithmetic & boolean decidability (test)
    ("ramp_double_succ_even", "rung1_core", "test", "(n : Nat) : (2 * n + 2 * {k}) % 2 = 0", "omega", [1, 3, 8]),
    ("ramp_lt_trans_k", "rung1_core", "test", "(a b : Nat) (h : a < b) : a + {k} < b + {k}", "omega", [1, 5, 11]),
    ("ramp_div_add_k", "rung1_core", "test", "(n : Nat) : (n + {k} * 2) / 2 = n / 2 + {k}", "omega", [1, 3, 7]),
    ("ramp_min_le_right_k", "rung1_core", "test", "(a b : Nat) : min a b ≤ b + {k}", "omega", [0, 2, 6]),
    ("ramp_le_mul_k", "rung1_core", "test", "(n : Nat) : n ≤ {k} * n", "omega", [2, 3, 5]),
    # ---- Rung 2: List, Option, Bool & XOR phase involution (train)
    ("ramp_bool_xor_cancel", "rung2_struct", "train", "(a b : Bool) : xor (xor a b) b = a", "cases a <;> cases b <;> rfl", [1, 2, 3]),
    ("ramp_list_rev_rev", "rung2_struct", "train", "(xs : List Nat) : (xs ++ [{k}]).reverse.reverse = xs ++ [{k}]", "simp", [0, 1, 7]),
    ("ramp_list_append_nil_k", "rung2_struct", "train", "(xs : List Nat) : (xs ++ [] ++ [{k}]).length = xs.length + 1", "simp", [1, 4, 8]),
    ("ramp_option_map_some", "rung2_struct", "train", "(n : Nat) : (some n).map (· + {k}) = some (n + {k})", "rfl", [1, 3, 6]),
    ("ramp_list_rep_len", "rung2_struct", "train", "(n : Nat) : (List.replicate (n + {k}) 1).length = n + {k}", "simp", [1, 2, 5]),
    # ---- Rung 2: List, Option, Bool & XOR phase involution (test)
    ("ramp_bool_xor_comm", "rung2_struct", "test", "(a b : Bool) : xor a b = xor b a", "cases a <;> cases b <;> rfl", [1, 2, 3]),
    ("ramp_list_map_id_len", "rung2_struct", "test", "(xs : List Nat) : (xs.map (· + {k})).length = xs.length", "simp", [1, 5, 9]),
    ("ramp_list_concat_rev_len", "rung2_struct", "test", "(xs ys : List Nat) : ((xs ++ ys).reverse ++ [{k}]).length = xs.length + ys.length + 1", "simp <;> omega", [0, 2, 4]),
    ("ramp_option_getd_none", "rung2_struct", "test", " : (none : Option Nat).getD {k} = {k}", "rfl", [0, 3, 9]),
    ("ramp_list_take_rep", "rung2_struct", "test", "(n : Nat) : (List.replicate (n + {k}) 0).take {k} = List.replicate {k} 0", "simp [List.take_replicate]", [1, 2, 4]),
    # ---- Rung 3: constructive induction & finite QEC / parity lemmas (train)
    (
        "ramp_sum_const_list",
        "rung3_induct",
        "train",
        "(n : Nat) : (List.replicate n {k}).length * 2 = 2 * n",
        "simp <;> omega",
        [1, 3, 5],
    ),
    (
        "ramp_pow2_pos",
        "rung3_induct",
        "train",
        "(n : Nat) : 0 < 2 ^ (n + {k})",
        "induction n with\n| zero => decide\n| succ m ih =>\n  simp only [Nat.add_zero, Nat.succ_add, Nat.pow_succ] at ih ⊢\n  omega",
        [0, 1, 2],
    ),
    (
        "ramp_sum_map_add",
        "rung3_induct",
        "train",
        "(xs : List Nat) : (xs.map (· + {k})).sum = xs.sum + {k} * xs.length",
        "induction xs with\n| nil => simp\n| cons x xs ih =>\n  simp [ih]\n  omega",
        [1, 2, 4],
    ),
    (
        "ramp_parity_even_sum",
        "rung3_induct",
        "train",
        "(a b : Nat) (ha : a % 2 = 0) (hb : b % 2 = 0) : (a + b + 2 * {k}) % 2 = 0",
        "omega",
        [1, 3, 6],
    ),
    (
        "ramp_count_rep_eq",
        "rung3_induct",
        "train",
        "(n : Nat) : (List.replicate n {k}).count {k} = n",
        "induction n with\n| zero => simp\n| succ m ih => simp [List.replicate_succ, ih]",
        [1, 2, 7],
    ),
    # ---- Rung 3: constructive induction & finite QEC / parity lemmas (test)
    (
        "ramp_pow2_ge_one",
        "rung3_induct",
        "test",
        "(n : Nat) : 1 ≤ 2 ^ (n + {k})",
        "induction n with\n| zero => decide\n| succ m ih =>\n  simp only [Nat.add_zero, Nat.succ_add, Nat.pow_succ] at ih ⊢\n  omega",
        [0, 1, 3],
    ),
    (
        "ramp_sum_map_mul",
        "rung3_induct",
        "test",
        "(xs : List Nat) : (xs.map (· * {k})).sum = xs.sum * {k}",
        "induction xs with\n| nil => simp\n| cons x xs ih =>\n  simp [ih, Nat.add_mul]",
        [2, 3, 5],
    ),
    (
        "ramp_e8_twice_even",
        "rung3_induct",
        "test",
        "(a b c d : Nat) : (2 * a + 2 * b + 2 * c + 2 * d + 2 * {k}) % 2 = 0",
        "omega",
        [0, 1, 4],
    ),
    (
        "ramp_double_xor_phase",
        "rung3_induct",
        "test",
        "(active m : Bool) : xor (xor false (active && m)) (active && m) = false",
        "cases active <;> cases m <;> rfl",
        [1, 2, 3],
    ),
    (
        "ramp_append_sum",
        "rung3_induct",
        "test",
        "(xs : List Nat) : (xs ++ List.replicate {k} 1).sum = xs.sum + {k}",
        "induction xs with\n| nil => simp\n| cons x xs ih =>\n  simp [ih]\n  omega",
        [1, 3, 5],
    ),
]


def rung_summary() -> dict[str, dict[str, int]]:
    """Return family and task counts per curriculum rung and split."""
    out: dict[str, dict[str, int]] = {}
    for _, rung, split, _, _, ks in LEAN_RAMP:
        bucket = out.setdefault(rung, {"train_families": 0, "test_families": 0, "train_tasks": 0, "test_tasks": 0})
        bucket[f"{split}_families"] += 1
        bucket[f"{split}_tasks"] += len(ks)
    return out

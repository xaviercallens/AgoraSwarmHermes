"""Node fidelity: reading Lean sources without Lean, local-definition closure, totalisation traps."""

from __future__ import annotations

from pathlib import Path
import sys

import pytest

from agora_control.node_fidelity import totalisation
from agora_control.node_fidelity.lean_source import (
    identifiers,
    local_closure,
    parse_decls,
    statement_text,
    strip_comments,
)

SAMPLE = '''import Mathlib

/-- Residues of the places. -/
namespace A

/-- The standard thing. -/
def residueOrZero (s : K) : K := if v s ≤ 1 then s else 0

-- a vector that is a neighbour
structure IsNeighbour (w : Place) (x : Vec) : Prop where
  norm_mem : x * x ∈ O

@[simp] def usesBoth (w : Place) (x : Vec) : Prop := IsNeighbour w x ∧ residueOrZero 1 = 1

/-- No `:=` inside the parentheses of the signature matters. -/
theorem t1 (h : v s ≤ 1) (n : ℕ := 3) : Nat.card (S s) ≤ 3 := by
  have := residueOrZero s
  simp

theorem t2 (w : Place) (hw : w.IsSplit) : usesBoth w x := by
  exact ⟨1, 2⟩

end A

def B.bar := A.residueOrZero
private theorem _root_.top_level : True := trivial
instance : Inhabited Nat := ⟨0⟩
'''


def test_strip_comments_keeps_columns_and_strings() -> None:
    src = 'a -- line\nb /- block /- nested -/ still -/ c\n"x -- not a comment" d /-- doc -/ e\n"unterminated -- x'
    out = strip_comments(src)
    assert len(out) == len(src) and out.count("\n") == src.count("\n")
    assert "line" not in out and "nested" not in out and "still" not in out and "doc" not in out
    assert '"x -- not a comment"' in out and out.splitlines()[0].strip() == "a" and "c" in out.splitlines()[1]
    assert out.endswith('"unterminated -- x')


def test_parse_decls_names_spans_and_docs() -> None:
    ds = {d.name: d for d in parse_decls(SAMPLE, file="f.lean")}
    inst = 1 + next(i for i, line in enumerate(SAMPLE.splitlines()) if line.startswith("instance"))
    assert list(ds) == ["A.residueOrZero", "A.IsNeighbour", "A.usesBoth", "A.t1", "A.t2", "B.bar", "top_level", f"instance@L{inst}"]
    assert ds["A.residueOrZero"].doc == "The standard thing." and ds["A.residueOrZero"].kind == "def"
    assert ds["A.IsNeighbour"].doc == "a vector that is a neighbour"
    assert ds["A.t1"].doc == "No `:=` inside the parentheses of the signature matters."
    assert ds["A.usesBoth"].doc == "" and ds["A.usesBoth"].short == "usesBoth"
    assert ds["B.bar"].file == "f.lean" and ds["top_level"].short == "_root_.top_level"
    assert ds["A.t2"].text.rstrip().endswith("exact ⟨1, 2⟩") and ds["A.t2"].end < ds["B.bar"].start
    assert ds[f"instance@L{inst}"].kind == "instance"


def test_parse_decls_ignores_declarations_in_comments_and_unbalanced_end() -> None:
    src = "end Foo\n/- theorem hidden : True := trivial -/\n-- def alsoHidden := 1\nsection S\ntheorem real : True := trivial\nend S\nend\n"
    assert [d.name for d in parse_decls(src)] == ["real"]


def test_dotted_namespace_is_closed_by_its_end() -> None:
    src = "namespace A.B\ndef f := 1\nend A.B\ndef g := 2\n"
    assert [d.name for d in parse_decls(src)] == ["A.B.f", "g"]


def test_statement_text() -> None:
    ds = {d.name: d for d in parse_decls(SAMPLE)}
    assert statement_text(ds["A.t1"]).rstrip().endswith("Nat.card (S s) ≤ 3") and "simp" not in statement_text(ds["A.t1"])
    assert "(n : ℕ := 3)" in statement_text(ds["A.t1"])
    assert statement_text(ds["A.residueOrZero"]) == ds["A.residueOrZero"].text
    no_body = parse_decls("theorem lonely : True")[0]
    assert statement_text(no_body) == no_body.text


def test_identifiers() -> None:
    assert identifiers("w.IsSplit x₁ (A.f y)' Foo.bar!") == ["w.IsSplit", "x₁", "A.f", "y", "Foo.bar!"]


def test_local_closure_counts_definitions_in_statements() -> None:
    ds = parse_decls(SAMPLE, file="f.lean")
    out = local_closure(ds, ["t2"])
    names = [d["name"] for d in out["definitions"]]
    assert names == ["A.usesBoth", "A.IsNeighbour", "A.residueOrZero"] or sorted(names) == sorted(["A.usesBoth", "A.IsNeighbour", "A.residueOrZero"])
    assert out["definition_count"] == 3 and out["roots"] == ["A.t2"] and out["unresolved_roots"] == []
    assert all(d["root"] is False for d in out["definitions"])  # a theorem root is not a definition
    assert out["lemmas_in_statements"] == []
    # t1's statement has no local definition at all (the guard function is in the proof only)
    assert local_closure(ds, ["A.t1"])["definition_count"] == 0


def test_local_closure_roots_that_are_definitions_and_unresolved_roots() -> None:
    ds = parse_decls(SAMPLE)
    out = local_closure(ds, ["usesBoth", "Nope.missing"])
    assert out["unresolved_roots"] == ["Nope.missing"]
    roots = [d for d in out["definitions"] if d["root"]]
    assert [d["name"] for d in roots] == ["A.usesBoth"] and out["definition_count"] == 3


def test_local_closure_lemma_in_statement_and_ambiguity() -> None:
    src = "def X.size := 1\ndef Y.size := 2\ntheorem helper : True := trivial\ntheorem main (h : helper = size) : True := trivial\n"
    out = local_closure(parse_decls(src), ["main"])
    assert [x["name"] for x in out["lemmas_in_statements"]] == ["helper"]
    assert out["ambiguous_tokens"] == {"size": ["X.size", "Y.size"]} and out["definition_count"] == 2  # upper bound, both counted


def test_local_closure_follows_definition_bodies_and_dotted_tokens() -> None:
    src = "def Base.inner := 1\ndef outer := Base.inner + 1\ntheorem t (w : W) (h : w.outer = 0) : True := trivial\n"
    out = local_closure(parse_decls(src), ["t"])
    assert sorted(d["name"] for d in out["definitions"]) == ["Base.inner", "outer"]


# ---------------------------------------------------------------------------------------------- totalisation
PATTERN_SAMPLES = {
    "division": "def f (x y : ℚ) := x / y",
    "inverse": "def f (x : ℚ) := x⁻¹",
    "sqrt": "def f (x : ℝ) := Real.sqrt x",
    "log": "def f (x : ℝ) := Real.log x",
    "tsum": "def f (a : ℕ → ℝ) := ∑' n, a n",
    "integral": "def f := ∫ x, g x",
    "deriv": "def f := deriv g 1",
    "card_infinite": "theorem t : Nat.card S ≤ 3 := by simp",
    "finrank": "def d := Module.finrank K V",
    "order_of": "def o := orderOf g",
    "supremum": "def s := sSup S",
    "nat_pred_sub": "def p (n : ℕ) := Nat.pred n",
    "to_nat": "def p (n : ℤ) := n.toNat",
    "get_default": "def p (l : List ℕ) := l.head!",
    "choice": "def c := Classical.choose h",
    "else_zero": "def z (b : Bool) := if b then 5 else 0",
    "val_of_zero": "def v := padicValNat 2 n",
}


@pytest.mark.parametrize("pid, snippet", sorted(PATTERN_SAMPLES.items()))
def test_every_generic_pattern_fires_on_its_sample(pid: str, snippet: str) -> None:
    res = totalisation.scan(parse_decls(snippet))
    assert pid in {f.pattern for f in res.findings}
    assert res.subjects_scanned == 1 and res.exit_code == 0 and res.status == "scanned_no_unguarded_named_use"


def test_a_comment_or_a_lean_conjunction_is_not_a_division() -> None:
    res = totalisation.scan(parse_decls("-- x / y\ndef f (p q : Prop) := p ∧ q ∨ q\ntheorem g : True /\\ True := trivial\n"))
    assert [f for f in res.findings if f.pattern == "division"] == []


def test_named_function_needs_its_guard_in_the_same_declaration() -> None:
    ds = parse_decls(SAMPLE, file="f.lean")
    res = totalisation.scan(ds, named={"residueOrZero": "v s ≤ 1", "never_used": "x"})
    uses = {(u.decl, u.guard_found) for u in res.named_uses}
    assert ("A.t1", True) in uses  # the hypothesis h : v s ≤ 1 is in the declaration
    assert ("A.usesBoth", False) in uses and ("B.bar", False) in uses
    assert all(u.decl != "A.residueOrZero" for u in res.named_uses)  # the definition itself is not a use
    assert res.named_without_use == ["never_used"]
    assert res.exit_code == 1 and res.status == "unguarded_named_use" and len(res.unguarded) == 2
    out = totalisation.to_dict(res)
    assert out["unguarded_named_uses"] == 2 and out["subjects_scanned"] == len(ds) and "nothing was changed" in out["note"]


def test_whitespace_in_a_guard_does_not_matter() -> None:
    src = "def g := 1\ntheorem t (h : v   s\n  ≤ 1) : g = g := by exact rfl\n"
    assert totalisation.scan(parse_decls(src), named={"g": "v s ≤ 1"}).exit_code == 0


def test_scanning_nothing_is_not_clean() -> None:
    res = totalisation.scan([])
    assert res.subjects_scanned == 0 and res.exit_code == 2 and res.status == "not_run"


def test_external_linter_is_recorded_and_failures_are_not_swallowed(tmp_path: Path) -> None:
    f = tmp_path / "x.lean"
    f.write_text("def a := 1\n")
    ran = totalisation.run_external_linter([sys.executable, "-c", "import sys; print('seen', sys.argv[1][-6:]); sys.exit(3)"], str(f))
    assert ran["state"] == "ran" and ran["exit_code"] == 3 and "seen" in ran["stdout_tail"]
    assert totalisation.run_external_linter(["/nonexistent/linter"], str(f))["state"] == "not_run"
    slow = totalisation.run_external_linter([sys.executable, "-c", "import time; time.sleep(30)"], str(f), timeout_s=0.3)
    assert slow["state"] == "not_run" and "Timeout" in slow["reason"]

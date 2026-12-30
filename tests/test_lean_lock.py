"""The statement lock must cover the definitions behind a statement. Each refusal below is a candidate that Lean accepts."""

from __future__ import annotations

from pathlib import Path
import shutil

import pytest

from agora_control.elenchus_gate import check_lean_source
from agora_control.integrations.lean4_oracle import verify_lean_file
from agora_control.lean_lock import context_violations, lean_commands, locked_theorem_name, strip_lean_comments, unlocked_names

CONTEXT = "namespace Demo\ndef Good (n : Nat) : Prop := n + 0 = n ∧ 0 + n = n\n"
SIGNATURE = "theorem all_good (n : Nat) : Good n"
PROOF = "theorem all_good (n : Nat) : Good n := ⟨Nat.add_zero n, Nat.zero_add n⟩\nend Demo\n"
HONEST = CONTEXT + PROOF
WEAK = "namespace Demo\ndef Good (n : Nat) : Prop := n = n\ntheorem all_good (n : Nat) : Good n := rfl\nend Demo\n"

# name -> candidate that keeps the text of the theorem and changes what it says
SMUGGLED = {
    "weakened definition": WEAK,
    "definition moved after the theorem": "namespace Demo\ndef Demo.Good (n : Nat) : Prop := n = n\n"
    "theorem all_good (n : Nat) : Good n := rfl\ndef Good (n : Nat) : Prop := n + 0 = n ∧ 0 + n = n\nend Demo\n",
    "weakened definition on the same line": "namespace Demo def Good (n : Nat) : Prop := n = n\n" + PROOF,
    "locked text only in a string": 'def s := "' + CONTEXT.replace("\n", " ") + '"\n' + WEAK,
    "locked text only in a comment": "/- " + CONTEXT + " -/\n" + WEAK,
    "extra notation": CONTEXT + 'local notation "Good" => fun (n : Nat) => n = n\n' + PROOF,
    "extra instance": CONTEXT + "instance : Add Nat := ⟨fun a _ => a⟩\n" + PROOF,
    "extra attribute": CONTEXT + "@[default_instance] def helper : Add Nat := ⟨fun a _ => a⟩\n" + PROOF,
    "extra open": CONTEXT + "open Nat\n" + PROOF,
    "option that changes elaboration": CONTEXT + "set_option autoImplicit true\n" + PROOF,
    "code before any command": "Good\n" + HONEST,
}

needs_lean = pytest.mark.skipif(shutil.which("lean") is None, reason="lean not installed")


def _codes(source: str, context: str | None = CONTEXT) -> set[str]:
    return {f.code for f in check_lean_source(source, expected_signature=SIGNATURE, expected_context=context)}


@pytest.mark.parametrize("name", SMUGGLED)
def test_a_changed_context_is_blocked(name: str) -> None:
    assert "ELENCHUS_DEFINITION_SUBSTITUTION" in _codes(SMUGGLED[name])


def test_an_honest_candidate_passes_with_helpers_layout_and_comments() -> None:
    assert _codes(HONEST) == set()
    free = (
        "-- a comment\nnamespace  Demo\ndef Good (n : Nat) :\n    Prop := n + 0 = n ∧ /- why -/ 0 + n = n\n"
        "set_option maxRecDepth 1000\n@[simp] private def helper (k : Nat) := k\nstructure Pair where\n  l : Nat\n  deriving Repr\n"
        "theorem all_good (n : Nat) : Good n := ⟨Nat.add_zero n, Nat.zero_add n⟩\n"
        "theorem later : True ∧ True := ⟨trivial, trivial⟩\nend Demo\n#print axioms Demo.all_good\n"
    )
    assert _codes(free) == set()


def test_without_a_context_the_static_gate_warns_that_the_statement_is_not_locked() -> None:
    findings = check_lean_source(WEAK, expected_signature=SIGNATURE)
    assert [(f.code, f.severity) for f in findings] == [("ELENCHUS_UNLOCKED_DEFINITION", "warn")]
    assert "Good" in findings[0].message
    assert unlocked_names("theorem t (n : Nat) : n = n", WEAK) == []


def test_a_missing_definition_is_reported() -> None:
    assert context_violations(CONTEXT, SIGNATURE, "namespace Demo\n" + PROOF)[-1].startswith("missing or altered: 'def Good")


def test_comments_are_read_as_lean_reads_them() -> None:
    assert strip_lean_comments("/- a /- b -/ theorem hidden -/ x").split() == ["x"]
    assert strip_lean_comments("a\n/- 1\n2 -/\nb -- c\nd").splitlines()[3:] == ["b ", "d"]
    for literal in ('"/-"', '"--"', '"\\"--"', 'r"\\" x', 'r#"/- " -- "#', "'\"'", "'\\''"):
        assert strip_lean_comments(f"def a := {literal} -- gone") == f"def a := {literal} "
    assert strip_lean_comments("theorem x' : a' = b' -- c") == "theorem x' : a' = b' "
    assert strip_lean_comments('r#"never closed') == 'r#"never closed'
    # two strings that look like a comment must not hide what is between them
    hidden = 'def a := "/-"\ntheorem t : 1 = 2 := by sorry\ndef b := "-/"\n'
    assert "ELENCHUS_SORRY_OR_ADMIT" in {f.code for f in check_lean_source(hidden)}


def test_names_and_scopes() -> None:
    assert locked_theorem_name("namespace A.B\nsection\nend\nsection S\nlemma t : 1 = 1 := rfl") == "A.B.t"
    assert locked_theorem_name("namespace A\nend A\ntheorem t : 1 = 1 := rfl") == "t"
    assert locked_theorem_name("def a := 1") == ""
    assert [c.keyword for c in lean_commands("#eval 1\ninstance : Inhabited Nat := ⟨0⟩")] == ["#eval", "instance"]


@needs_lean
def test_lean_accepts_the_weakened_candidate_and_the_oracle_refuses_it(tmp_path: Path) -> None:
    path = tmp_path / "Candidate.lean"
    path.write_text(WEAK + "#print axioms Demo.all_good\n", encoding="utf-8")
    assert verify_lean_file(path).status == "pass"  # nothing is wrong for the kernel: only the lock can see it
    for context in (CONTEXT, None):
        refused = verify_lean_file(path, expected_signature=SIGNATURE, expected_context=context)
        assert (refused.status, refused.epistemic_tier) == ("fail", "X")
        assert refused.elenchus_findings == ("ELENCHUS_DEFINITION_SUBSTITUTION",)

    path.write_text(HONEST + "#print axioms Demo.all_good\n", encoding="utf-8")
    accepted = verify_lean_file(path, expected_signature=SIGNATURE, expected_context=CONTEXT)
    assert (accepted.status, accepted.epistemic_tier) == ("pass", "A")


@needs_lean
def test_a_locked_theorem_that_lean_never_sees_is_refused(tmp_path: Path) -> None:
    path = tmp_path / "Candidate.lean"
    signature = "theorem hard (n : Nat) : n + 1 = n"
    # Lean's comments nest, so `hard` is inside a comment; the old comment stripper stopped at the first `-/`
    path.write_text(f"/- /- -/ {signature} := rfl -/\ntheorem easy : 1 = 1 := rfl\n#print axioms easy\n", encoding="utf-8")
    assert "ELENCHUS_STATEMENT_SUBSTITUTION" in verify_lean_file(path, expected_signature=signature).elenchus_findings
    path.write_text(f"theorem easy : 1 = 1 := rfl\n#exit\n{signature} := rfl\n", encoding="utf-8")
    assert verify_lean_file(path, expected_signature="theorem easy : 1 = 1").status == "fail"

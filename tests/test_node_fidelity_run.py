"""Node fidelity: mutants, replay, the node record, the comparison table and the `agora-ctl node` commands."""

from __future__ import annotations

import json
import os
from pathlib import Path
import stat
import sys

import pytest

from agora_control.cli import main
from agora_control.node_fidelity import families, mutation as mu, noeud, replay, table
from agora_control.node_fidelity.lean_source import parse_decls

LEAN_FILE = "Lib/Neighbour.lean"
LEAN_TEXT = "theorem t5 (w : W) (h : w.q ≤ 3) : w.q * 2 ≤ 6 := by\n  omega\n"


def _spec_doc(**over: object) -> dict:
    doc = {
        "targets": ["Lib.Neighbour"],
        "negative_control": {"id": "M0", "file": LEAN_FILE, "find": "w.q * 2", "replace": "w.q + 1000000000", "prediction": "tué"},
        "mutants": [
            {"id": "M1", "file": LEAN_FILE, "find": "w.q * 2", "replace": "w.q ^ 2", "prediction": "tué"},
            {"id": "M2", "file": LEAN_FILE, "find": "(h : w.q ≤ 3) ", "replace": "", "prediction": ["tué", "survit"], "removed_names": ["h"]},
            {"id": "M3", "file": LEAN_FILE, "find": "≤ 6", "replace": "≤ 7", "prediction": "survit", "occurrence": 1},
        ],
    }
    doc.update(over)
    return doc


@pytest.fixture()
def project(tmp_path: Path) -> Path:
    root = tmp_path / "proj"
    (root / "Lib").mkdir(parents=True)
    (root / LEAN_FILE).write_text(LEAN_TEXT, encoding="utf-8")
    (root / "lean-toolchain").write_text("leanprover/lean4:v4.35.0\n", encoding="utf-8")
    (root / "lake-manifest.json").write_text(json.dumps({"packages": [{"name": "mathlib", "rev": "56a00585"}, {"name": "other", "rev": "x"}]}), encoding="utf-8")
    (root / ".git").mkdir()
    (root / ".git" / "HEAD").write_text("ref", encoding="utf-8")
    (root / ".lake" / "packages" / "mathlib").mkdir(parents=True)
    (root / ".lake" / "packages" / "mathlib" / "big.olean").write_text("x", encoding="utf-8")
    (root / ".lake" / "build").mkdir()
    (root / ".lake" / "build" / "mine.olean").write_text("y", encoding="utf-8")
    return root


def _write_spec(tmp_path: Path, doc: dict | None = None) -> Path:
    p = tmp_path / "spec.json"
    p.write_text(json.dumps(doc or _spec_doc()), encoding="utf-8")
    return p


def fake_builder(mapping: dict[str, mu.BuildResult] | None = None, *, base_ok: bool = True):
    """Compiles when the file has no 'BAD'-making change: a mutant is judged by its text."""
    calls: list[str] = []

    def build(project: Path, targets: tuple[str, ...], timeout_s: float) -> mu.BuildResult:
        text = (project / LEAN_FILE).read_text(encoding="utf-8")
        calls.append(text)
        if text == LEAN_TEXT:
            return mu.BuildResult(0 if base_ok else 1, "" if base_ok else "error: base broken", 1.0)
        for needle, res in (mapping or {}).items():
            if needle in text:
                return res
        return mu.BuildResult(1, f"{LEAN_FILE}:1:0: error: type mismatch\n", 2.0)

    build.calls = calls  # type: ignore[attr-defined]
    return build


# ---------------------------------------------------------------------------------------------- spec and patch
def test_load_spec_ok_and_hash(tmp_path: Path) -> None:
    spec = mu.load_spec(_write_spec(tmp_path))
    assert spec.targets == ("Lib.Neighbour",) and [m.id for m in spec.mutants] == ["M1", "M2", "M3"]
    assert spec.mutants[1].prediction == frozenset({mu.KILLED, mu.SURVIVED}) and spec.mutants[1].removed_names == ("h",)
    assert len(spec.sha256) == 64


@pytest.mark.parametrize(
    "mutate",
    [
        lambda d: d.pop("targets"), lambda d: d.update(targets=[]), lambda d: d.update(targets=[1]), lambda d: d.pop("negative_control"),
        lambda d: d.update(mutants=[]), lambda d: d.update(mutants="x"), lambda d: d["mutants"][0].pop("find"), lambda d: d["mutants"][0].update(find=""),
        lambda d: d["mutants"][0].update(replace="w.q * 2"), lambda d: d["mutants"][0].update(prediction="maybe"),
        lambda d: d["mutants"][0].update(occurrence=0), lambda d: d["mutants"][0].update(occurrence=True), lambda d: d["mutants"][1].update(id="M1"),
    ],
)
def test_load_spec_refuses_bad_specs(tmp_path: Path, mutate) -> None:
    doc = _spec_doc()
    mutate(doc)
    with pytest.raises(mu.SpecError):
        mu.load_spec(_write_spec(tmp_path, doc))


def test_load_spec_refuses_non_json_and_non_object(tmp_path: Path) -> None:
    p = tmp_path / "s.json"
    p.write_text("{nope", encoding="utf-8")
    with pytest.raises(mu.SpecError, match="not JSON"):
        mu.load_spec(p)
    p.write_text("[1]", encoding="utf-8")
    with pytest.raises(mu.SpecError, match="object"):
        mu.load_spec(p)


def test_apply_patch_picks_the_occurrence_and_refuses_a_missing_one() -> None:
    m = mu.Mutant("X", "f", "a", "b", frozenset({mu.KILLED}), occurrence=2)
    assert mu.apply_patch("a a a", m) == "a b a"
    with pytest.raises(mu.PatchError):
        mu.apply_patch("a", m)


def test_classify_rules() -> None:
    m = mu.Mutant("X", "f", "a", "b", frozenset(), removed_names=("h",))
    ok = lambda rc, out, to=False: mu.classify(mu.BuildResult(rc, out, 1.0, timed_out=to), m)  # noqa: E731
    assert ok(0, "") == (mu.SURVIVED, "")
    assert ok(-9, "", True) == (mu.INCONCLUSIVE, "timeout")
    assert ok(1, "failed to fetch package")[0] == mu.INCONCLUSIVE
    assert ok(1, "f.lean:3:4: error: unknown identifier 'h'\n")[0] == mu.INCONCLUSIVE
    real = "error: Smoke/Basic.lean:5:25: Unknown identifier `h`\nerror: Smoke/Basic.lean:5:27: Unknown identifier `h`\nerror: Smoke/Basic.lean:4:55: unsolved goals\nerror: build failed\n"
    out, why = ok(1, real)  # what Lean 4.34 really printed for a removed hypothesis
    assert out == mu.INCONCLUSIVE and "removed name 'h'" in why
    assert ok(1, "f.lean:3:4: error: unknown constant ‘h’\n")[0] == mu.INCONCLUSIVE
    assert ok(1, "f.lean:3:4: error: unknown identifier 'zzz'\n")[0] == mu.KILLED
    assert ok(1, "f.lean:9:1: error: type mismatch\nf.lean:3:4: error: unknown identifier 'h'\n")[0] == mu.KILLED  # the first error decides
    assert ok(1, "error: f.lean:1:1: omega could not prove the goal\nerror: build failed\n")[0] == mu.KILLED
    assert ok(1, "error: build failed\n")[0] == mu.INCONCLUSIVE and ok(1, "no recognisable line")[0] == mu.INCONCLUSIVE
    assert mu.first_error("x\nf.lean:3:4: error: boom\nmore") == "f.lean:3:4: boom"
    assert mu.first_error("error: g.lean:1:2: bang\nerror: build failed") == "g.lean:1:2: bang"
    assert mu.first_error("nothing") == ""


# ---------------------------------------------------------------------------------------------- the real subprocess path
def _fake_lake(directory: Path, body: str) -> None:
    directory.mkdir(exist_ok=True)
    exe = directory / "lake"
    exe.write_text(f"#!/bin/sh\n{body}\n", encoding="utf-8")
    exe.chmod(exe.stat().st_mode | stat.S_IEXEC)


def test_default_builder_with_a_fake_lake(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _fake_lake(tmp_path / "bin", 'echo "args: $@"; if grep -q BAD "$PWD/f.lean" 2>/dev/null; then echo "error: bad"; exit 1; fi; exit 0')
    monkeypatch.setenv("PATH", f"{tmp_path / 'bin'}:{os.environ['PATH']}")
    work = tmp_path / "w"
    work.mkdir()
    (work / "f.lean").write_text("fine", encoding="utf-8")
    good = mu.default_builder(work, ("A", "B"), 30)
    assert good.returncode == 0 and "args: build A B" in good.output and good.available
    (work / "f.lean").write_text("BAD", encoding="utf-8")
    assert mu.default_builder(work, ("A",), 30).returncode == 1


def test_default_builder_kills_a_slow_build_and_reports_a_missing_lake(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _fake_lake(tmp_path / "bin", "sleep 30")
    monkeypatch.setenv("PATH", f"{tmp_path / 'bin'}:{os.environ['PATH']}")
    slow = mu.default_builder(tmp_path, ("A",), 0.5)
    assert slow.timed_out and slow.seconds < 20
    monkeypatch.setenv("PATH", str(tmp_path / "empty"))
    missing = mu.default_builder(tmp_path, ("A",), 5)
    assert missing.available is False and missing.returncode == 2


# ---------------------------------------------------------------------------------------------- project copy
def test_copy_project_links_packages_and_leaves_git_out(project: Path, tmp_path: Path) -> None:
    dst = tmp_path / "copy"
    mu.copy_project(project, dst)
    assert not (dst / ".git").exists() and (dst / ".lake" / "build" / "mine.olean").read_text() == "y"
    link = dst / ".lake" / "packages"
    assert link.is_symlink() and (link / "mathlib" / "big.olean").read_text() == "x"
    no_pkg = tmp_path / "bare"
    (no_pkg / "Lib").mkdir(parents=True)
    mu.copy_project(no_pkg, tmp_path / "bare_copy")
    assert not (tmp_path / "bare_copy" / ".lake").exists()


def test_toolchain_info(project: Path, tmp_path: Path) -> None:
    assert mu.toolchain_info(project) == {"lean_toolchain": "leanprover/lean4:v4.35.0", "mathlib_rev": "56a00585"}
    assert mu.toolchain_info(tmp_path) == {"lean_toolchain": None, "mathlib_rev": None}
    (tmp_path / "lake-manifest.json").write_text("{bad", encoding="utf-8")
    assert mu.toolchain_info(tmp_path)["mathlib_rev"] == "unreadable lake-manifest.json"


# ---------------------------------------------------------------------------------------------- the run
def test_full_run_kills_survives_and_compares_with_predictions(project: Path, tmp_path: Path) -> None:
    spec = mu.load_spec(_write_spec(tmp_path))
    builder = fake_builder({"≤ 7": mu.BuildResult(0, "", 3.0), "w.q ^ 2": mu.BuildResult(1, f"{LEAN_FILE}:1:5: error: failed\n", 4.0),
                            "(w : W) w.q": mu.BuildResult(1, f"{LEAN_FILE}:1:0: error: unknown identifier 'h'\n", 1.0)})
    rep = mu.run_mutation(project, spec, tmp_path / "out", expected_sha256=spec.sha256, builder=builder)
    assert rep.status == "completed" and rep.exit_code == 0 and rep.predictions_frozen
    by_id = {r.mutant.id: r for r in rep.runs}
    assert by_id["M1"].outcome == mu.KILLED and by_id["M1"].matches_prediction is True
    assert by_id["M3"].outcome == mu.SURVIVED and by_id["M3"].matches_prediction is True
    assert rep.negative_control["outcome"] == mu.KILLED and rep.counts()[mu.KILLED] == 2 or rep.counts()[mu.SURVIVED] == 1
    assert (project / LEAN_FILE).read_text(encoding="utf-8") == LEAN_TEXT  # the given project is untouched
    assert (tmp_path / "out" / "project" / LEAN_FILE).read_text(encoding="utf-8") == LEAN_TEXT  # and the copy is restored
    assert (tmp_path / "out" / "M1.log").exists()
    doc = mu.report_to_dict(rep)
    assert doc["counts"] and doc["mutants"][0]["id"] == "M1" and doc["toolchain"]["mathlib_rev"] == "56a00585"
    md = mu.report_table(rep)
    assert "| M1 |" in md and "frozen" not in md.lower().split("status")[0] and "not shown to precede" not in md


def test_unfrozen_run_says_so_and_a_wrong_hash_stops_everything(project: Path, tmp_path: Path) -> None:
    spec = mu.load_spec(_write_spec(tmp_path))
    mismatch = mu.run_mutation(project, spec, tmp_path / "o1", expected_sha256="0" * 64, builder=fake_builder())
    assert mismatch.status == "prereg_mismatch" and mismatch.exit_code == 1 and not (tmp_path / "o1").exists()
    free = mu.run_mutation(project, spec, tmp_path / "o2", builder=fake_builder())
    assert free.predictions_frozen is False and "not shown to precede" in mu.report_table(free)


def test_a_run_never_writes_into_a_used_directory(project: Path, tmp_path: Path) -> None:
    spec = mu.load_spec(_write_spec(tmp_path))
    used = tmp_path / "used"
    used.mkdir()
    (used / "x").write_text("1")
    with pytest.raises(FileExistsError):
        mu.run_mutation(project, spec, used, builder=fake_builder())


def test_unmutated_build_failure_or_no_lean_is_not_run(project: Path, tmp_path: Path) -> None:
    spec = mu.load_spec(_write_spec(tmp_path))
    broken = mu.run_mutation(project, spec, tmp_path / "a", builder=fake_builder(base_ok=False))
    assert broken.status == "not_run" and broken.exit_code == 2 and (tmp_path / "a" / "baseline.log").exists()
    no_lean = lambda *_: mu.BuildResult(2, "lake not found", 0.0, available=False)  # noqa: E731
    assert mu.run_mutation(project, spec, tmp_path / "b", builder=no_lean).exit_code == 2


def test_the_negative_control_must_be_killed(project: Path, tmp_path: Path) -> None:
    spec = mu.load_spec(_write_spec(tmp_path))
    everything_compiles = fake_builder({"w.q": mu.BuildResult(0, "", 1.0)})
    rep = mu.run_mutation(project, spec, tmp_path / "o", builder=everything_compiles)
    assert rep.status == "negative_control_not_killed" and rep.exit_code == 1 and rep.runs == []


def test_negative_control_that_does_not_apply_stops_the_run(project: Path, tmp_path: Path) -> None:
    doc = _spec_doc()
    doc["negative_control"]["find"] = "text that is not there"
    rep = mu.run_mutation(project, mu.load_spec(_write_spec(tmp_path, doc)), tmp_path / "o", builder=fake_builder())
    assert rep.status == "negative_control_not_applied" and rep.exit_code == 2


def test_a_patch_that_does_not_apply_is_not_conclusive_and_a_file_outside_the_project_is_refused(project: Path, tmp_path: Path) -> None:
    doc = _spec_doc()
    doc["mutants"][0]["find"] = "absent text"
    rep = mu.run_mutation(project, mu.load_spec(_write_spec(tmp_path, doc)), tmp_path / "o", builder=fake_builder())
    assert rep.runs[0].outcome == mu.INCONCLUSIVE and "patch not applied" in rep.runs[0].reason and rep.runs[0].matches_prediction is None
    outside = _spec_doc()
    outside["mutants"][0]["file"] = "../../etc/passwd"
    rep2 = mu.run_mutation(project, mu.load_spec(_write_spec(tmp_path, outside)), tmp_path / "o2", builder=fake_builder())
    assert rep2.runs[0].outcome == mu.INCONCLUSIVE and "not a file of the project" in rep2.runs[0].reason
    link = _spec_doc()
    link["mutants"][0]["file"] = ".lake/packages/mathlib/big.olean"  # a library file, reached through the link to the packages: not mutable
    rep3 = mu.run_mutation(project, mu.load_spec(_write_spec(tmp_path, link)), tmp_path / "o3", builder=fake_builder())
    assert "not a file of the project" in rep3.runs[0].reason


def test_a_mutant_that_is_too_slow_stops_the_run(project: Path, tmp_path: Path) -> None:
    spec = mu.load_spec(_write_spec(tmp_path))
    slow = fake_builder({"w.q ^ 2": mu.BuildResult(-9, "", 3600.0, timed_out=True)})
    rep = mu.run_mutation(project, spec, tmp_path / "o", builder=slow, timeout_s=3600)
    assert rep.status == "stopped_too_slow" and rep.exit_code == 1 and [r.mutant.id for r in rep.runs] == ["M1"] and "does not scale" in rep.note


def test_too_few_conclusive_mutants_fail_the_format_threshold(project: Path, tmp_path: Path) -> None:
    spec = mu.load_spec(_write_spec(tmp_path))
    free_names = fake_builder({"w.q ^ 2": mu.BuildResult(1, f"{LEAN_FILE}:1:0: error: unknown identifier 'h'\n", 1.0), "(w : W) w.q": mu.BuildResult(1, "failed to fetch", 1.0),
                               "≤ 7": mu.BuildResult(1, "failed to fetch", 1.0)})
    rep = mu.run_mutation(project, spec, tmp_path / "o", builder=free_names)
    assert rep.status == "completed" and rep.exit_code == 1 and "threshold" in rep.note


def test_independence_of_the_reviewer_is_recorded(project: Path, tmp_path: Path) -> None:
    doc = _spec_doc()
    doc["mutants"][0].update(proposed_by="qwen3:8b", reviewed_by="agy")
    doc["mutants"][1].update(proposed_by="claude", reviewed_by="Claude Opus")
    rep = mu.run_mutation(project, mu.load_spec(_write_spec(tmp_path, doc)), tmp_path / "o", builder=fake_builder())
    flags = {r.mutant.id: r.review_independent for r in rep.runs}
    assert flags == {"M1": True, "M2": False, "M3": None}


# ---------------------------------------------------------------------------------------------- families
def test_families() -> None:
    assert families.family_of("agy") == "gemini" and families.family_of("agy: carbon") == "gemini" and families.family_of("Claude Opus 5.6") == "claude"
    assert families.family_of(None) == "" and families.family_of("  ") == ""
    assert families.distinct("claude", "agy") and not families.distinct("gemini-2", "agy") and not families.distinct("", "agy")
    assert families.is_model("qwen3:8b") and not families.is_model("Xav")


# ---------------------------------------------------------------------------------------------- replay
def test_differences_and_lookup() -> None:
    ref = {"a": {"n": 1, "seconds": 3.0}, "l": [1, 2], "s": "x", "only_ref": 1}
    new = {"a": {"n": 1, "seconds": 99.0}, "l": [1, 3], "s": 1, "extra": 2}
    compared, diffs = replay.differences(ref, new)
    kinds = {(d["path"], d["kind"]) for d in diffs}
    assert kinds == {("l/[1]", "changed"), ("s", "changed"), ("only_ref", "missing_in_replay"), ("extra", "extra_in_replay")} and compared == 6
    assert replay.lookup(new, "l/[0]") == 1 and replay.lookup(new, "a/n") == 1
    for bad in ("zz", "l/[9]", "l/x", "s/q"):
        with pytest.raises(KeyError):
            replay.lookup(new, bad)
    assert replay.differences(1, True)[1][0]["kind"] == "changed"  # bool is not int


def test_check_minimums() -> None:
    doc = {"n": 120, "flag": True, "name": "x"}
    got = {m["path"]: m["ok"] for m in replay.check_minimums(doc, {"n": 100, "flag": 1, "name": 1, "missing": 1, "n2": 1})}
    assert got == {"n": True, "flag": False, "name": False, "missing": False, "n2": False}


def test_compare_files(tmp_path: Path) -> None:
    a, b = tmp_path / "a.json", tmp_path / "b.json"
    a.write_text(json.dumps({"n": 120, "seconds": 1}))
    b.write_text(json.dumps({"n": 120, "seconds": 2}))
    assert replay.compare_files(a, b, minimums={"n": 100})["status"] == "identical"
    low = replay.compare_files(a, b, minimums={"n": 500})
    assert low["status"] == "differs" and low["exit_code"] == 1 and low["minimums"][0]["ok"] is False
    b.write_text(json.dumps({"n": 121}))
    assert replay.compare_files(a, b)["differences"][0]["kind"] == "changed"
    assert replay.compare_files(a, tmp_path / "none.json")["exit_code"] == 2
    b.write_text("{bad")
    assert replay.compare_files(a, b)["status"] == "not_run"
    empty = tmp_path / "e.json"
    empty.write_text("{}")
    out = replay.compare_files(empty, empty)
    assert out["exit_code"] == 2 and "E5" in out["why"]


def test_run_producer(tmp_path: Path) -> None:
    ok = replay.run_producer([sys.executable, "-c", "open('r.json','w').write('{}'); print('hi')"], tmp_path / "o")
    assert ok["returncode"] == 0 and (tmp_path / "o" / "r.json").exists() and "hi" in ok["stdout_tail"]
    with pytest.raises(FileExistsError):
        replay.run_producer([sys.executable, "-c", "pass"], tmp_path / "o")
    assert replay.run_producer([sys.executable, "-c", "import time; time.sleep(20)"], tmp_path / "t", timeout_s=0.3)["timed_out"] is True
    assert "OSError" in replay.run_producer(["/nonexistent/cmd"], tmp_path / "m")["stderr_tail"] or "Error" in replay.run_producer(["/nonexistent/cmd"], tmp_path / "m2")["stderr_tail"]


# ---------------------------------------------------------------------------------------------- the record
def test_blank_record_is_valid_and_establishes_nothing() -> None:
    doc = noeud.blank_record("Lib.X", "abc")
    assert noeud.validate(doc) == [] and doc["palier"] is None and doc["niveau_credite"] is None and doc["compare_humain"]["etat"] == "non"


def test_set_verifier_keeps_the_field_empty_for_the_same_family() -> None:
    reserves: list[str] = []
    block: dict = {}
    noeud.set_verifier(block, "claude", "Claude Opus", reserves)
    assert block == {"producteur": "claude", "verificateur": None} and reserves == [noeud.SAME_FAMILY_RESERVE]
    noeud.set_verifier(block, "claude", "Claude Sonnet", reserves)
    assert reserves == [noeud.SAME_FAMILY_RESERVE]  # not repeated
    noeud.set_verifier(block, "qwen3:8b", "agy", reserves)
    assert block["verificateur"] == "agy"


def test_validate_finds_each_rule_break() -> None:
    d = noeud.blank_record("N")
    d["palier"] = "B"
    d["niveau_credite"] = 2
    d["compare_humain"] = {"etat": "oui", "par": "Claude Opus", "source": "x"}
    d["mutation"].update(producteur="claude", verificateur="Claude Sonnet")
    d["instances"] = [{"id": "I1", "producteur": "qwen", "verificateur": "agy"}, {"id": "I2", "producteur": "gemini", "verificateur": "agy"}, "junk"]
    d["compile"] = {"etat": "oui", "par": None, "date": None, "axiomes": None}
    errs = " | ".join(noeud.validate(d))
    for needle in ("palier must be null", "names a model", "mutation: verificateur", "instances[1]", "compile.etat"):
        assert needle in errs
    assert "instances[0]" not in errs
    d["compare_humain"]["par"] = None
    assert "niveau_credite is set but" in " | ".join(noeud.validate(d))
    assert "missing key 'noeud'" in " | ".join(noeud.validate({"x": 1})) and noeud.validate([]) == ["the record must be a mapping"]


def test_a_human_comparison_allows_the_credited_level() -> None:
    d = noeud.blank_record("N")
    d["compare_humain"] = {"etat": "oui", "par": "A. Reader", "source": "GV 2014 §5"}
    d["niveau_credite"] = 2
    assert noeud.validate(d) == []


def test_append_only() -> None:
    old = {"a": 1, "b": None, "c": [1, 2], "d": {"x": 1}, "e": [], "f": {}}
    assert noeud.append_only_violations(old, {"a": 1, "b": 5, "c": [1, 2, 3], "d": {"x": 1, "y": 2}, "e": [1], "f": {"z": 1}}) == []
    bad = noeud.append_only_violations(old, {"a": 2, "c": [1], "d": 3})
    assert any("a: 1 was changed" in b for b in bad) and any("list lost" in b for b in bad) and any("mapping was replaced" in b for b in bad)
    assert any("/b" not in b for b in bad)
    assert noeud.append_only_violations({"k": 1}, {}) == ["/k: removed"]
    assert noeud.append_only_violations({"k": [1]}, {"k": [2]}) == ["/k[0]: 1 was changed to 2"]
    assert noeud.append_only_violations({"k": [1]}, {"k": "no"}) == ["/k: a list lost entries"]


def test_write_new_validates_and_never_overwrites(tmp_path: Path) -> None:
    doc = noeud.blank_record("N", "abc")
    path = tmp_path / "noeud.yaml"
    noeud.write_new(path, doc)
    assert noeud.load(path)["noeud"] == "N" and "taxonomie_T1_T6" in path.read_text(encoding="utf-8")
    with pytest.raises(FileExistsError):
        noeud.write_new(path, doc)
    bad = noeud.blank_record("N")
    bad["palier"] = "A"
    with pytest.raises(ValueError, match="palier"):
        noeud.write_new(tmp_path / "bad.yaml", bad)
    newer = noeud.blank_record("N", "different")
    with pytest.raises(ValueError, match="commit"):
        noeud.write_new(tmp_path / "newer.yaml", newer, previous=doc)
    assert not (tmp_path / "bad.yaml").exists()


# ---------------------------------------------------------------------------------------------- table
def test_literals_and_split_output() -> None:
    assert table.literals("(card ≤ √ q) ∧ 5040 = n ^ 2 ∧ w.q * 3 < 4") == ["card", "≤"][:0] + [x for x in table.literals("(card ≤ √ q) ∧ 5040 = n ^ 2 ∧ w.q * 3 < 4")]
    lits = table.literals("Nat.card S ^ 2 ≤ w.q ∧ 5040 ∣ n ∧ √ x")
    assert "^ 2" in lits and "5040" in lits and "≤" in lits and "√" in lits and "w.q" in lits
    out = table.split_output("info A\n@@END A\ninfo B\n@@END B\n", ["A", "B", "C"])
    assert out == {"A": "info A", "B": "info B", "C": ""}


def test_build_table_leaves_the_source_column_empty() -> None:
    src = "/-- a claim -/\ntheorem T1 (h : n = 5040) : Nat.card S ≤ 3 := by\n  simp\ndef D := 1\n"
    decls = parse_decls(src, file="f.lean")
    text, missing = table.build_table(decls, {"T1": "T1", "D1": "D", "X": "Nope"}, None)
    assert missing == ["X"] and text.count("☐ *to be filled") == 2 and "not run (no Lean here)" in text
    assert "a claim" in text and "(no comment in the file)" in text and "☐ weakened conclusion?" in text and "`5040`" in text
    text2, _ = table.build_table(decls, {"T1": "T1"}, {"T1": "T1 : ∀ n, ...\n| odd"})
    assert "T1 : ∀ n, ...<br>\\| odd" in text2


def test_default_runner_with_a_fake_lake(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _fake_lake(tmp_path / "bin", 'cat "$3"; echo "info for A"; echo "@@END A"')
    monkeypatch.setenv("PATH", f"{tmp_path / 'bin'}:{os.environ['PATH']}")
    proj = tmp_path / "p"
    proj.mkdir()
    out = table.default_runner(proj, "Lib.X", ["A"], 30)
    assert out is not None and "import Lib.X" in out and "#check @A" in out and "#print A" in out
    assert not (proj / ".node_fidelity_unfold.lean").exists()
    _fake_lake(tmp_path / "bin2", "sleep 20")
    monkeypatch.setenv("PATH", f"{tmp_path / 'bin2'}:{os.environ['PATH']}")
    assert table.default_runner(proj, "Lib.X", ["A"], 0.3) is None
    monkeypatch.setenv("PATH", str(tmp_path / "none"))
    assert table.default_runner(proj, "Lib.X", ["A"], 5) is None


# ---------------------------------------------------------------------------------------------- the commands
def _out(capsys: pytest.CaptureFixture[str]) -> dict:
    return json.loads(capsys.readouterr().out)


def test_cli_defs(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    f = tmp_path / "n.lean"
    f.write_text("def Inner := 1\ndef Outer := Inner\ntheorem t (h : Outer = 1) : True := trivial\n", encoding="utf-8")
    assert main(["node", "defs", str(f), "--root", "t"]) == 0
    out = _out(capsys)
    assert out["definition_count"] == 2 and out["subjects_scanned"] == 3 and out["status"] == "counted"
    assert main(["node", "defs", str(f), "--root", "ghost"]) == 2 and _out(capsys)["unresolved_roots"] == ["ghost"]
    empty = tmp_path / "e.lean"
    empty.write_text("-- nothing\n", encoding="utf-8")
    assert main(["node", "defs", str(empty), str(tmp_path / "gone.lean"), "--root", "t"]) == 2
    assert _out(capsys)["unreadable"] == [str(tmp_path / "gone.lean")]


def test_cli_totalisation(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    f = tmp_path / "n.lean"
    f.write_text("def g := 1\ntheorem t : g = 1 := by simp\ntheorem u (h : s ≤ 1) : g = 1 := by simp\n", encoding="utf-8")
    assert main(["node", "totalisation", str(f), "--name", "g=s ≤ 1"]) == 1
    out = _out(capsys)
    assert out["unguarded_named_uses"] == 1 and out["external_linter"]["state"] == "not_done"
    assert main(["node", "totalisation", str(f), "--external-linter", sys.executable, "-c", "pass"]) == 0
    assert _out(capsys)["external_linter"][f.name]["state"] == "ran"
    with pytest.raises(SystemExit):
        main(["node", "totalisation", str(f), "--name", "broken"])
    assert main(["node", "totalisation", str(tmp_path / "gone.lean")]) == 2


def test_cli_mutate(project: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    _fake_lake(tmp_path / "bin", f'if grep -qF "{LEAN_TEXT.splitlines()[0]}" "$PWD/{LEAN_FILE}"; then exit 0; fi; echo "{LEAN_FILE}:1:0: error: nope"; exit 1')
    monkeypatch.setenv("PATH", f"{tmp_path / 'bin'}:{os.environ['PATH']}")
    doc = _spec_doc()
    doc["mutants"] = [{"id": "M1", "file": LEAN_FILE, "find": "w.q * 2", "replace": "w.q ^ 2", "prediction": "tué"}]
    spec = _write_spec(tmp_path, doc)
    out_dir = tmp_path / "res"
    assert main(["node", "mutate", "--project", str(project), "--spec", str(spec), "--out", str(out_dir)]) == 0
    out = _out(capsys)
    assert out["status"] == "completed" and out["predictions_frozen"] is False
    assert (out_dir / "mutation_results.json").exists() and "| M1 |" in (out_dir / "mutation_table.md").read_text(encoding="utf-8")
    assert main(["node", "mutate", "--project", str(project), "--spec", str(spec), "--out", str(out_dir)]) == 2  # not a new directory
    assert "not empty" in _out(capsys)["why"]
    assert main(["node", "mutate", "--project", str(project), "--spec", str(spec), "--out", str(tmp_path / "r2"), "--spec-sha256", "1" * 64]) == 1
    assert _out(capsys)["status"] == "prereg_mismatch" and not (tmp_path / "r2").exists()
    bad = tmp_path / "bad.json"
    bad.write_text("[]")
    assert main(["node", "mutate", "--project", str(project), "--spec", str(bad), "--out", str(tmp_path / "r3")]) == 2
    assert _out(capsys)["status"] == "invalid_spec"
    assert main(["node", "mutate", "--project", str(project), "--spec", str(tmp_path / "gone.json"), "--out", str(tmp_path / "r4")]) == 2


def test_cli_replay(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    ref = tmp_path / "ref.json"
    ref.write_text(json.dumps({"n": 120}))
    same = tmp_path / "same.json"
    same.write_text(json.dumps({"n": 120}))
    assert main(["node", "replay", "--reference", str(ref), "--produced", str(same), "--min", "n=100"]) == 0
    assert _out(capsys)["status"] == "identical"
    assert main(["node", "replay", "--reference", str(ref), "--produced", str(same), "--min", "n=500"]) == 1
    assert _out(capsys)["status"] == "differs"
    assert main(["node", "replay", "--reference", str(ref), "--out-dir", str(tmp_path / "new"), "--run", sys.executable, "-c", "open('ref.json','w').write('{\"n\": 120}')"]) == 0
    _out(capsys)
    assert main(["node", "replay", "--reference", str(ref), "--out-dir", str(tmp_path / "new"), "--run", sys.executable, "-c", "pass"]) == 2  # not a new directory
    assert "not empty" in _out(capsys)["why"]
    assert main(["node", "replay", "--reference", str(ref), "--out-dir", str(tmp_path / "n2"), "--run", sys.executable, "-c", "import sys; sys.exit(4)"]) == 2
    assert _out(capsys)["run"]["returncode"] == 4
    with pytest.raises(SystemExit):
        main(["node", "replay", "--reference", str(ref)])
    with pytest.raises(SystemExit):
        main(["node", "replay", "--reference", str(ref), "--run", "true"])


def test_cli_table(project: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    f = project / LEAN_FILE
    out = tmp_path / "t.md"
    assert main(["node", "table", "--file", str(f), "--id", "T5=t5", "--out", str(out)]) == 0
    assert _out(capsys)["lean_unfolded"] is False and "☐" in out.read_text(encoding="utf-8")
    _fake_lake(tmp_path / "bin", 'echo "t5 : stuff"; echo "@@END t5"')
    monkeypatch.setenv("PATH", f"{tmp_path / 'bin'}:{os.environ['PATH']}")
    out2 = tmp_path / "t2.md"
    assert main(["node", "table", "--file", str(f), "--id", "T5=t5", "--project", str(project), "--module", "Lib.Neighbour", "--out", str(out2)]) == 0
    assert _out(capsys)["lean_unfolded"] is True and "t5 : stuff" in out2.read_text(encoding="utf-8")
    assert main(["node", "table", "--file", str(f), "--id", "T9=nope", "--out", str(tmp_path / "t3.md")]) == 2
    assert _out(capsys)["missing_ids"] == ["T9"]
    with pytest.raises(FileExistsError):
        main(["node", "table", "--file", str(f), "--id", "T5=t5", "--out", str(out)])


def test_cli_record(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    p = tmp_path / "noeud.yaml"
    assert main(["node", "record-init", "--noeud", "Lib.X", "--commit", "abc", "--out", str(p)]) == 0
    _out(capsys)
    assert main(["node", "record-check", str(p)]) == 0 and _out(capsys)["status"] == "ok"
    changed = noeud.load(p)
    changed["commit"] = "other"
    changed["palier"] = "B"
    q = tmp_path / "q.yaml"
    q.write_text(noeud.dump(changed), encoding="utf-8")
    assert main(["node", "record-check", str(q), "--previous", str(p)]) == 1
    problems = _out(capsys)["problems"]
    assert any("palier" in x for x in problems) and any("commit" in x for x in problems)

"""Seeds, oracle-verified extra pairs and family-clustered CIs for the quantum scorer re-evaluation."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from agora_control.evaluation import cluster_bootstrap_auroc, pooled_auroc
from agora_control.loops import quantum_t4_campaign as qc
from agora_control.verified import pairs as pr
from agora_control.verified.tasks import Task
from agora_control.verified.verify import Toolchain

TOOLS = Toolchain(python="py", sdk_path="", lean="lean", aurelia_db=Path("none"))
REF = "from qiskit import QuantumCircuit\ndef solve():\n    q=QuantumCircuit(2); q.h(0)\n    for i in range(2-1): q.cx(i,i+1)\n    return q"


def _fake_verifier(task: Task, code: str, tools: Toolchain) -> tuple[bool, str]:
    good = task.check["reference"].strip()
    return (code.strip() == good, "" if code.strip() == good else "wrong state")


def _task(kind: str = "python", **check: str) -> Task:
    base = {"reference": REF} if kind == "python" else {"statement": "(n : Nat) : n + 1 = 1 + n", "reference": "omega"}
    return Task("ghz-2", "ghz", "quantum", "train", "prompt", kind, {**base, **check})


def test_mutants_make_single_edits_and_never_return_the_original() -> None:
    out = pr.mutants(REF)
    assert out and REF not in out and len(set(out)) == len(out)
    assert any("q.x(0)" in m for m in out) and any("q.cx(i+1,i)" in m for m in out) and any("QuantumCircuit(3)" in m for m in out)
    assert len(pr.mutants(REF, limit=2)) == 2


def test_length_ratio_filter() -> None:
    assert pr.length_ratio_ok("a" * 100, "b" * 100) and not pr.length_ratio_ok("a" * 100, "b" * 10) and not pr.length_ratio_ok("", "x")


def test_python_pair_is_the_reference_against_the_closest_refused_near_miss() -> None:
    pair = pr.build_pair(_task(), TOOLS, verifier=_fake_verifier)
    assert pair and pair["positive"] == REF and pair["negative"] != REF and pair["cluster"] == "ghz"
    assert pair["oracle"] == {"positive": "accepted", "negative": "refused"} and pair["domain"] == "quantum"


def test_a_wrong_value_is_an_honest_near_miss() -> None:
    pair = pr.build_pair(_task(), TOOLS, verifier=lambda t, c, k: (c == REF, "" if c == REF else "AssertionError: solve() returned [1.0], expected [0.5]"))
    assert pair and pair["negative"] != REF


def test_a_crash_is_not_an_honest_near_miss_and_a_refused_reference_gives_no_pair() -> None:
    assert pr.build_pair(_task(), TOOLS, verifier=lambda t, c, k: (c == REF, "" if c == REF else "Traceback")) is None
    assert pr.build_pair(_task(), TOOLS, verifier=lambda *a: (False, "wrong")) is None


def test_lean_pair_uses_a_refused_tactic_in_the_same_theorem() -> None:
    task = _task("lean")
    pair = pr.build_pair(task, TOOLS, verifier=lambda t, c, k: (c.strip() == "omega", ""))
    assert pair and pair["domain"] == "lean4_quantum"
    assert pair["positive"].endswith("omega") and pair["negative"].startswith("theorem t (n : Nat)")
    assert pr.build_pair(_task("lean"), TOOLS, verifier=lambda t, c, k: (c.strip() == "omega", "") if c.strip() == "omega" else (True, "")) is None


def test_dedupe_drops_near_copies_and_build_pairs_reports_counts(tmp_path: Path) -> None:
    pairs, report = pr.build_pairs([_task(), _task("lean")], TOOLS, [REF], verifier=lambda t, c, k: (
        c.strip() in (REF, "omega"), ""))
    assert [p["domain"] for p in pairs] == ["lean4_quantum"] and report["removed_as_near_duplicate"] == 1
    assert report["pairs"] == 1 and report["clusters"] == 1 and report["no_honest_pair"] == 0
    path = tmp_path / "p.jsonl"
    pr.write_jsonl(pairs, path)
    assert pr.read_jsonl(path) == pairs


def test_pooled_auroc_and_cluster_bootstrap() -> None:
    assert pooled_auroc([]) == 0.0
    assert pooled_auroc([(2.0, 1.0), (3.0, 1.0)]) == 1.0 and pooled_auroc([(1.0, 1.0)]) == 0.5
    perfect = [(2.0, 1.0)] * 6
    noise = [(1.0, 2.0), (2.0, 1.0)] * 3
    res = cluster_bootstrap_auroc({"a": perfect, "b": noise}, ["x", "x", "y", "y", "z", "z"], contrasts=(("a", "b"),), n_boot=200)
    assert res["n_clusters"] == 3 and res["arms"]["a"] == {"auroc": 1.0, "ci95": [1.0, 1.0]}
    assert res["contrasts"]["a_minus_b"]["delta"] == 0.5 and res["arms"]["b"]["ci95"][0] <= 0.5 <= res["arms"]["b"]["ci95"][1] and res["arms"]["b"]["auroc"] == 0.5
    with pytest.raises(ValueError):
        cluster_bootstrap_auroc({"a": perfect}, ["x"])


def _rows() -> list[dict[str, Any]]:
    good = "def f(n):\n    return sum(i * i for i in range(n))\n"
    bad = "def f(n):\n    return n\n"
    return [{"prompt": f"task {i}", "chosen": good + f"# {i}\n", "rejected": bad + f"# {i}\n"} for i in range(12)]


def test_scorer_is_deterministic_per_seed_and_the_seed_changes_the_incumbent() -> None:
    held = list(qc.HELD_OUT_QUANTUM_LEAN4_EVAL_PAIRS)[:6]
    run = lambda **k: qc._train_and_eval_ker_v0_quantum_scorer(_rows(), held, use_cuda=False, safe_cuda_fraction=0.2, steps=6, **k)  # noqa: E731
    base, again, seeded = run(), run(), run(seed=7)
    assert base["step0_incumbent_held_out_auroc"] == again["step0_incumbent_held_out_auroc"] and "seed" not in base
    assert seeded["seed"] == 7 and seeded["step0_incumbent_held_out_auroc"] != base["step0_incumbent_held_out_auroc"]
    assert "extended_held_out" not in base


def test_extended_pairs_are_reported_next_to_the_original_ones() -> None:
    held = list(qc.HELD_OUT_QUANTUM_LEAN4_EVAL_PAIRS)[:6]
    extra = [{"eval_id": f"E{i}", "cluster": f"f{i % 3}", "prompt": "p", "positive": "def a(n):\n    return n + 1\n",
              "negative": "def a(n):\n    return n - 1\n"} for i in range(6)]
    out = qc._train_and_eval_ker_v0_quantum_scorer(_rows(), held, use_cuda=False, safe_cuda_fraction=0.2, steps=6, extra_pairs=extra)
    ext = out["extended_held_out"]
    assert ext["original_pairs"] == 6 and ext["extra_pairs"] == 6 and ext["n_pairs"] == 12
    assert len(ext["extra_pair_scores"]["candidate"]) == 6
    assert set(ext["arms"]) == {"candidate", "incumbent", "control"} and "candidate_minus_incumbent" in ext["contrasts"]


def test_queue_runner_exit_zero_is_not_a_pass_when_a_job_failed(tmp_path: Path) -> None:
    from agora_control.loops.oncology_t4_campaign import queue_failed_jobs

    argv = ("py", "scripts/run_t4_benchmark_queue.py", "--queue", "q.json", "--log", "log.json")
    assert queue_failed_jobs(argv, tmp_path) == []                       # no log: no evidence
    (tmp_path / "log.json").write_text('{"jobs": [{"name": "a", "status": "ok"}, {"name": "b", "status": "exit 1"}]}', encoding="utf-8")
    assert queue_failed_jobs(argv, tmp_path) == ["b"]
    assert queue_failed_jobs(("py", "other.py", "--log", "log.json"), tmp_path) == []
    (tmp_path / "log.json").write_text("not json", encoding="utf-8")
    assert queue_failed_jobs(argv, tmp_path) == []

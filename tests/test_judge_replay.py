"""Replay of the judge on the loop 1 draws: rendering, statistics, rule, runner with a fake model.  No GPU, no lease."""

from __future__ import annotations

import datetime as dt
import importlib.util
import json
import random
import subprocess
import sys
import types
from pathlib import Path

import pytest

from agora_control import judge_replay as jr

ROOT = Path(__file__).resolve().parents[1]


def load_script(name: str):
    spec = importlib.util.spec_from_file_location(name, ROOT / "scripts" / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


runner = load_script("run_judge_replay_l1")
worker = load_script("judge_replay_worker")

DIFF = """diff --git a/pkg/a.py b/pkg/a.py
index 1..2 100644
--- a/pkg/a.py
+++ b/pkg/a.py
@@ -1,3 +1,3 @@ def f():
 x = 1
-y = 2
+y = 3
 z = 4
@@ -9 +9,2 @@
 tail = 0
++plus = 1
\\ No newline at end of file
diff --git a/tests/b.py b/tests/b.py
new file mode 100644
--- /dev/null
+++ b/tests/b.py
@@ -0,0 +1 @@
+assert True
"""

PROMPT = """Repository: o/r
Task T1 (tests, python)

What to do and why (from the senior reviewer):
-----
Goal: do the thing.

Rules:
- one rule
-----

Files you may change (only these):
- pkg/a.py
- tests/b.py (does not exist yet: create it with an empty SEARCH)

Files shown to you:

=== FILE: pkg/a.py ===
SHOWN TEXT
=== END FILE ===
"""
FEEDBACK = PROMPT + """
This is your second and last try.
Feedback from the senior reviewer:
-----
THE FEEDBACK
-----
"""


def row(task="T1", attempt=1, candidate=0, label=1, *, cluster="xaviercallens/HiveMind::pkg/a.py", diff=DIFF, gate=None,
        agreement=None, split="train", source="junior", prompt=PROMPT, role="main"):
    return {"source": source, "role": role, "loop": 1, "task_id": task, "attempt": attempt, "candidate": candidate,
            "cluster": cluster, "split": split, "label": label, "failed_gate": gate, "agreement_status": agreement,
            "review_source": "control-center", "prompt": prompt, "diff": diff}


# --- rendering ------------------------------------------------------------------------------

def test_the_prompt_is_the_statement_and_the_files_only():
    first, second = (jr.build_items([row(prompt=p)])[0] for p in (PROMPT, FEEDBACK))
    assert first["prompt"] == ("Goal: do the thing.\n\nRules:\n- one rule\n\n"
                               "Files to change: pkg/a.py, tests/b.py (new file)\n```python\n")
    # neither the feedback, nor the shown files, nor the format rules reach the judge
    assert second["prompt"] == first["prompt"]


def test_post_image_keeps_context_and_added_lines():
    assert jr.post_image(DIFF) == "x = 1\ny = 3\nz = 4\n\ntail = 0\n+plus = 1\n\nassert True\n"


def test_a_pure_deletion_still_has_a_text_and_no_diff_has_none():
    assert jr.post_image("diff --git a/a b/a\n@@ -1,2 +1 @@\n keep\n--- gone\n") == "keep\n"
    assert jr.post_image("") == ""


def test_a_prompt_without_statement_is_refused():
    with pytest.raises(jr.ReplayError):
        jr.task_fields("nothing here")


@pytest.mark.parametrize(("repo", "target", "adapter"), [
    ("xaviercallens/HiveMind", "a.py", "quantum"), ("xaviercallens/HiveMind", "a.lean", "lean4"),
    ("xaviercallens/SocrateAI-Scientific-Oncology-Epigenetics", "a.py", "bio"),
    ("xaviercallens/SocrateAI-Scientific-Oncology-Epigenetics", "a.lean", "lean4"),
    ("xaviercallens/SocrateAI-Scientific-QuantumComputing", "a.rs", "rust"),
    ("xaviercallens/rusty-SUNDIALS", "paper/m.md", "quantum")])
def test_adapter_follows_the_target_file(repo, target, adapter):
    assert jr.adapter_for(repo, target) == adapter


def test_items_leave_out_frontier_rows_and_refuse_other_tasks():
    items = jr.build_items([row(), row(candidate=1, diff=""), row(source="frontier", attempt=0)])
    assert [i["id"] for i in items] == ["T1/1/0", "T1/1/1"]
    assert [i["scorable"] for i in items] == [True, False]
    with pytest.raises(jr.ReplayError):
        jr.build_items([row(role="anchor")])
    with pytest.raises(jr.ReplayError):
        jr.build_items([row(), row()])
    changed = [dict(items[0], label=0), items[1]]
    assert jr.items_digest(changed) != jr.items_digest(items)


# --- statistics -------------------------------------------------------------------------------

def table(n=60, signal=1.0, seed=0):
    """Invented rows: 30 clusters of two rows, two adapters."""
    rng = random.Random(seed)
    rows, scores = [], []
    for k in range(n):
        label = int(rng.random() < 0.4)
        rows.append({"id": f"T{k // 2}/1/{k % 2}", "task_id": f"T{k // 2}", "attempt": 1, "candidate": k % 2,
                     "cluster": f"c{k // 2}", "adapter": "bio" if k < n / 2 else "rust", "repo": "r" if k % 4 else "s",
                     "split": "heldout" if k % 5 == 0 else "train", "label": label,
                     "failed_gate": None if label else ("review" if k % 3 == 0 else "checks"),
                     "agreement": "AGREED" if k % 2 else "SINGLE", "scorable": True, "prompt_sha256": "p",
                     "completion_sha256": str(k), "diff_chars": 100 + k, "n_completion": 50 + 7 * k % 90,
                     "n_total": 900 + 5 * k})
        scores.append(signal * label + rng.gauss(0, 1))
    return rows, scores


def test_auroc_counts_wins_and_half_ties_inside_a_stratum():
    rows = [{"label": 1, "s": "a"}, {"label": 0, "s": "a"}, {"label": 0, "s": "a"}, {"label": 0, "s": "b"}]
    pairs = jr.pair_set(rows, lambda r: r["s"])
    assert pairs == [(0, 1), (0, 2)]
    assert jr.auroc(pairs, [1.0, 0.5, 1.0, 9.0]) == 0.75
    assert jr.auroc(jr.pair_set(rows), [1.0, 0.5, 1.0, 9.0]) == 0.5
    assert jr.auroc([], []) is None


def brute_resample(rows, scores, weights, within):
    """AUROC of a resample written out copy by copy, the definition the fast version must reproduce."""
    copies = [(r, s, n) for r, s in zip(rows, scores, strict=True) for n in range(weights[r["cluster"]])]
    win = total = 0.0
    for a, x, n in copies:
        for b, y, m in copies:
            if a["label"] == 1 and b["label"] == 0 and a["adapter"] == b["adapter"]:
                if within and (a["task_id"] != b["task_id"] or n != m):
                    continue
                total += 1
                win += 1.0 if x > y else 0.5 if x == y else 0.0
    return win / total if total else None


@pytest.mark.parametrize("within", [False, True])
def test_bootstrap_equals_the_copy_by_copy_definition(within):
    rows, scores = table(40)
    stratum = (lambda r: r["task_id"]) if within else (lambda r: r["adapter"])
    pairs = jr.pair_set(rows, stratum)
    got = jr.bootstrap(pairs, {"s": scores}, [r["cluster"] for r in rows], n_boot=25, seed=3, within=within)["s"]
    names = sorted({r["cluster"] for r in rows})
    rng = random.Random(3)
    want = []
    for _ in range(25):
        weights = dict.fromkeys(names, 0)
        for _ in names:
            weights[names[rng.randrange(len(names))]] += 1
        value = brute_resample(rows, scores, weights, within)
        if value is not None:
            want.append(value)
    assert got == pytest.approx(want)


def test_compare_gives_paired_differences():
    rows, scores = table()
    pairs = jr.pair_set(rows, lambda r: r["adapter"])
    out = jr.compare(pairs, {"judge": scores, "same": scores, "flat": [0.0] * len(rows)}, rows, n_boot=200)
    assert out["differences"]["judge_minus_same"] == {"delta": 0.0, "ci95": [0.0, 0.0]}
    assert out["arms"]["flat"] == {"auroc": 0.5, "ci95": [0.5, 0.5]}
    lo, hi = out["arms"]["judge"]["ci95"]
    assert lo < out["arms"]["judge"]["auroc"] < hi
    assert jr.compare([], {"judge": []}, [])["pairs"] == 0


def test_percentile_interpolates():
    assert jr.percentile([0.0, 1.0, 2.0, 3.0], 0.5) == 1.5


def test_shuffled_labels_sit_at_one_half_and_keep_the_adapter_counts():
    rows, scores = table(signal=3.0)
    null = jr.shuffled_null(rows, scores, n=2000)
    assert abs(null["mean"] - 0.5) < 0.01 and null["p_one_sided"] < 0.01
    # scores that differ only between the adapters carry nothing inside an adapter
    offset = [100.0 if r["adapter"] == "bio" else 0.0 for r in rows]
    assert jr.shuffled_null(rows, offset, n=50)["range95"] == [0.5, 0.5]
    with pytest.raises(jr.ReplayError):
        jr.shuffled_null([dict(r, label=1) for r in rows], scores, n=5)


def test_pick_first_against_the_order_of_the_runner():
    rows = [{"task_id": t, "attempt": 1, "candidate": c, "label": y} for t, c, y in
            [("A", 0, 1), ("A", 1, 0), ("B", 0, 0), ("B", 1, 1), ("C", 0, 0), ("C", 1, 0)]]
    out = jr.pick_first(rows, {"good": [2, 1, 1, 2, 0, 0], "bad": [1, 2, 2, 1, 0, 0]})
    assert (out["groups"], out["runner_order_good"], out["random_expected"]) == (2, 1, 1.0)
    assert out["good"] == {"good": 2, "won_against_order": 1, "lost_against_order": 0, "sign_test_p": 1.0}
    assert out["bad"]["good"] == 0
    assert jr.sign_test(10, 0) == 0.002


def test_task_means():
    rows = [{"task_id": "A"}, {"task_id": "A"}, {"task_id": "B"}]
    assert jr.task_means(rows, [1.0, 3.0, 5.0]) == [2.0, 2.0, 5.0]


# --- rule -------------------------------------------------------------------------------------

OK = {"scorer_parity": True, "every_labelled_row_scored": True}


@pytest.mark.parametrize(("judge", "low", "length", "base_low", "verdict", "words"), [
    (0.80, 0.70, 0.71, 0.01, "MET", "better than the untrained base model"),
    (0.80, 0.70, 0.71, -0.01, "MET", "is not shown"),
    (0.70, 0.60, 0.71, 0.01, "NOT_MET", "no more than the length"),
    (0.64, 0.55, 0.50, 0.01, "NOT_MET", "below the registered bar"),
    (0.66, 0.49, 0.50, 0.01, "NOT_MET", "no signal"),
    (0.65, 0.51, 0.65, 0.01, "NOT_MET", "no more than the length")])
def test_rule(judge, low, length, base_low, verdict, words):
    out = jr.decide(judge=judge, judge_low=low, length=length, base_delta_low=base_low, validity=OK)
    assert out["verdict"] == verdict and words in out["reading"]


def test_a_broken_control_voids_the_run():
    out = jr.decide(judge=0.9, judge_low=0.8, length=0.5, base_delta_low=0.1, validity={**OK, "scorer_parity": False})
    assert (out["verdict"], out["failed_validity"]) == ("VOID", ["scorer_parity"])


def as_scores(rows, scores):
    return [{"id": r["id"], "judge": s, "base": 0.0, "n_prompt": 10, "n_completion": r["n_completion"],
             "n_total": r["n_total"], "prompt_sha256": r["prompt_sha256"], "completion_sha256": r["completion_sha256"]}
            for r, s in zip(rows, scores, strict=True)]


def test_analyse_end_to_end():
    rows, scores = table(120, signal=4.0)
    extra = [dict(rows[0], id="U/1/0", label=None), dict(rows[0], id="N/1/0", label=0, scorable=False)]
    out = jr.analyse(rows + extra, [*as_scores(rows, scores), *as_scores(extra[:1], [9.0])], parity_ok=True,
                     n_boot=100, n_shuffle=400)
    assert out["decision"]["verdict"] == "MET"
    # an unreviewed draw is scored and never enters an AUROC; a draw without a diff is counted, not scored
    assert out["counts"]["scored_labelled"] == 120 and out["counts"]["labelled_without_diff"] == 1
    assert set(out["primary"]["arms"]) == {"judge", "base", "length_tokens", "length_diff_chars"}
    assert out["primary"]["arms"]["base"]["auroc"] == 0.5
    assert {"repository:r", "adapter:bio", "split_heldout", "pick_first"} <= set(out["reported_only"])
    assert out["reported_only"]["pooled_all_pairs"]["pairs"] > out["primary"]["pairs"]
    # a missing score voids the result instead of shrinking the sample in silence
    assert jr.analyse(rows, as_scores(rows, scores)[1:], parity_ok=True, n_boot=20, n_shuffle=400)["decision"]["verdict"] == "VOID"


def test_a_score_of_another_text_is_refused():
    rows, scores = table(4)
    bad = as_scores(rows, scores)
    bad[0]["completion_sha256"] = "other"
    with pytest.raises(jr.ReplayError):
        jr.join_scores(rows, bad)


def test_simulation_follows_the_true_auroc():
    rows, _ = table(120)
    low, high = (jr.simulate(rows, true_auroc=t, cluster_share=0.2, bar=0.65, runs=30, n_boot=60) for t in (0.5, 0.95))
    assert low["met_rate"] <= 0.2 and high["met_rate"] >= 0.9
    assert abs(low["mean_point"] - 0.5) < 0.06


def test_seal():
    sealed = jr.seal({"b": 1, "a": "é"})
    assert jr.seal_is_valid(sealed) and jr.seal(sealed) == sealed
    assert not jr.seal_is_valid({**sealed, "b": 2}) and not jr.seal_is_valid({"b": 1})


# --- worker -------------------------------------------------------------------------------------

def test_worker_answers():
    fake = worker.FakeModel(["bio"])
    ask = {"op": "score", "domain": "bio", "prompt": "a b", "completion": "c d e"}
    got = worker.answer(fake, ask, 100)
    assert got["ok"] and (got["n_prompt"], got["n_completion"], got["n_total"]) == (2, 3, 5)
    assert got["judge"] != got["base"] and worker.answer(fake, ask, 100)["judge"] == got["judge"]
    assert not worker.answer(fake, ask, 4)["ok"]  # refused, never cut
    assert not worker.answer(fake, {**ask, "domain": "rust"}, 100)["ok"]
    assert worker.answer(fake, {"op": "stats"}, 1)["ok"]


def test_worker_scorer_equals_the_reference_formula():
    """Same value as HiveMind's completion_mean_logp (full logits), on a tiny random model."""
    torch = pytest.importorskip("torch")
    transformers = pytest.importorskip("transformers")

    class CharTokenizer:
        def __call__(self, text, return_tensors=None):
            ids = [ord(c) % 97 for c in text]
            return {"input_ids": torch.tensor([ids]) if return_tensors else ids}

    torch.manual_seed(0)
    model = transformers.Qwen2ForCausalLM(transformers.Qwen2Config(
        vocab_size=97, hidden_size=32, intermediate_size=64, num_hidden_layers=2, num_attention_heads=4,
        num_key_value_heads=2)).eval()
    tok = CharTokenizer()
    for prompt, completion in (("hello world " * 9, "def f(): return 1\n" * 40), ("", "abc"), ("a", "b")):
        ids = tok(prompt + completion, return_tensors="pt")["input_ids"]
        with torch.no_grad():
            logits = model(input_ids=ids).logits[:, :-1, :].float()
            lp = -torch.nn.functional.cross_entropy(logits.reshape(-1, 97), ids[:, 1:].reshape(-1), reduction="none")
            p_len = min(len(prompt), ids.shape[1] - 1)
            assert worker.mean_logp(torch, model, tok, prompt, completion) == pytest.approx(
                float(lp[max(p_len - 1, 0):].mean()), abs=1e-5)


# --- runner ---------------------------------------------------------------------------------------

def soon(minutes=60):
    return (dt.datetime.now(dt.timezone.utc) + dt.timedelta(minutes=minutes)).isoformat()


@pytest.fixture
def run_dir(tmp_path, monkeypatch):
    export = tmp_path / "export"
    export.mkdir()
    rng = random.Random(1)
    rows = []
    for k in range(24):
        label = [1, 0, 0, None][k % 4]
        cluster = f"xaviercallens/{'rusty-SUNDIALS' if k % 8 > 3 else 'HiveMind'}::pkg/{k // 4}.{'rs' if k % 8 > 3 else 'py'}"
        diff = DIFF.replace("y = 3", f"y = {rng.random()}")
        rows.append(row(f"T{k // 4}", 1, k % 4, label, cluster=cluster, diff=diff, gate="checks" if label == 0 else None))
    half = {"train.jsonl": rows[:16], "heldout.jsonl": rows[16:]}
    for name, part in half.items():
        (export / name).write_text("".join(json.dumps(r) + "\n" for r in part))
    monkeypatch.setattr(jr, "EXPORT_SHA256", {n: runner.file_sha256(export / n) for n in half})
    monkeypatch.setattr(runner, "PAUSE_FILE", tmp_path / "PAUSE")
    d = tmp_path / "run"
    assert runner.main(["prepare", "--run-dir", str(d), "--export", str(export)]) == 0
    assert runner.main(["tokens", "--run-dir", str(d), "--fake"]) == 0
    return d


def test_prepare_refuses_another_export_and_a_used_directory(run_dir, tmp_path, monkeypatch):
    export = str(tmp_path / "export")
    assert runner.main(["prepare", "--run-dir", str(run_dir), "--export", export]) == 2
    monkeypatch.setattr(jr, "EXPORT_SHA256", {"train.jsonl": "0" * 64})
    assert runner.main(["prepare", "--run-dir", str(tmp_path / "new"), "--export", export]) == 2


def test_dry_run_from_items_to_receipt(run_dir, tmp_path, capsys):
    assert runner.main(["design", "--run-dir", str(run_dir), "--boot", "20", "--runs", "3"]) == 0
    assert runner.main(["score", "--run-dir", str(run_dir), "--fake", "--hard-stop", soon()]) == 0
    assert runner.main(["score", "--run-dir", str(run_dir), "--fake", "--hard-stop", soon()]) == 0  # nothing left
    assert len(runner.read_jsonl(run_dir / "scores.jsonl")) == 24
    out = tmp_path / "receipt.json"
    assert runner.main(["analyse", "--run-dir", str(run_dir), "--receipt", str(out), "--boot", "50"]) == 0
    receipt = json.loads(out.read_text())
    assert jr.seal_is_valid(receipt)
    assert receipt["dry_run"] is True and receipt["result"]["decision"]["verdict"] == "DRY_RUN"
    assert receipt["unreviewed_draws_scored"] == 6 and receipt["result"]["counts"]["scored_labelled"] == 18
    assert all("prompt" not in r and "completion" not in r for r in receipt["rows"])
    ranked = runner.read_jsonl(run_dir / "judge_scores.jsonl")
    assert set(ranked[0]) == {"task_id", "attempt", "candidate", "score"}  # the format of --judge-scores
    assert runner.main(["analyse", "--run-dir", str(run_dir), "--receipt", str(out)]) == 2  # written once
    assert runner.main(["design", "--run-dir", str(run_dir)]) == 2  # closed once a score exists
    assert runner.main(["status", "--run-dir", str(run_dir)]) == 0
    assert '"scored": 24' in capsys.readouterr().out


def test_scoring_stops_and_resumes(run_dir, monkeypatch):
    args = ["score", "--run-dir", str(run_dir), "--fake", "--hard-stop"]
    assert runner.main([*args, soon(-1)]) == 3
    assert not (run_dir / "scores.jsonl").exists()
    real, seen = runner.append, []

    def pause_after_five(path, data):
        real(path, data)
        if path.name == "scores.jsonl":
            seen.append(data["id"])
            if len(seen) == 5:
                runner.PAUSE_FILE.touch()

    monkeypatch.setattr(runner, "append", pause_after_five)
    assert runner.main([*args, soon()]) == 3
    runner.PAUSE_FILE.unlink()
    assert runner.main([*args, soon()]) == 0
    assert len(seen) == len(set(seen)) == 24  # resumed, nothing scored twice
    items = {i["id"]: i for i in runner.load_items(run_dir)}
    labelled = [items[i]["label"] is not None for i in seen]
    assert labelled == sorted(labelled, reverse=True)  # the unreviewed draws come last
    parts = runner.read_jsonl(run_dir / "parts.jsonl")
    assert [p["draws_scored"] for p in parts] == [0, 5, 19] and "PAUSE" in parts[1]["ended_because"]


def test_a_real_run_never_continues_a_dry_run(run_dir):
    assert runner.main(["score", "--run-dir", str(run_dir), "--fake", "--hard-stop", soon()]) == 0
    assert runner.main(["score", "--run-dir", str(run_dir), "--hard-stop", soon()]) == 2


def test_a_part_never_asks_for_more_than_forty_minutes(run_dir):
    assert runner.main(["score", "--run-dir", str(run_dir), "--fake", "--hard-stop", soon(), "--max-minutes", "41"]) == 2


class FakeLease:
    log: list[str] = []
    free = True

    def __init__(self, holder):
        self.mod = types.SimpleNamespace(status=lambda: {"free": self.free, "holder": "junior-pr-loop"})

    def acquire(self, ttl, wait, purpose):
        self.log.append("acquire")
        return True

    def release(self):
        self.log.append("release")


@pytest.fixture
def gpu(run_dir, monkeypatch):
    """The GPU path with a fake lease, a fake card and the fake model."""
    fake = worker.FakeModel(sorted(jr.ADAPTERS))
    parity = []
    for d in jr.ADAPTERS:
        judge, base = fake.score(d, "p", "c")
        parity.append({"domain": d, "key": d, "prompt": "p", "completion": "c", "judge": judge, "base": base})
    (run_dir / "parity.jsonl").write_text("".join(json.dumps(p) + "\n" for p in parity))
    FakeLease.log, FakeLease.free = [], True
    state = types.SimpleNamespace(free_mib=14900, run_dir=run_dir, parity=parity)
    monkeypatch.setattr(runner.wave, "Lease", FakeLease)
    monkeypatch.setattr(runner.wave, "loaded_models", lambda _url: [])
    monkeypatch.setattr(runner.wave, "nvidia_free_mib", lambda: state.free_mib)
    monkeypatch.setattr(runner, "check_registered", lambda c: {"prereg_commit": "a" * 40, "code_commit": "b" * 40})
    monkeypatch.setattr(runner, "check_adapters", lambda specs: None)
    real_cmd = runner.worker_cmd
    monkeypatch.setattr(runner, "worker_cmd", lambda a, *flags: real_cmd(a, "--fake"))
    state.run = lambda *extra: runner.main(["score", "--run-dir", str(run_dir), "--hard-stop", soon(), "--prereg-commit", "x",
                                            *[f"--adapter={d}=dir" for d in jr.ADAPTERS], *extra])
    return state


def test_gpu_path_checks_the_instrument_first_and_releases_the_lease(gpu, tmp_path):
    assert gpu.run() == 0
    assert FakeLease.log == ["acquire", "release"]
    part = runner.read_jsonl(gpu.run_dir / "parts.jsonl")[0]
    assert part["instrument"]["ok"] and part["instrument"]["items"] == 4 and part["min_free_mib"] == 14900
    longest = max(c["n_total"] for c in json.loads((gpu.run_dir / "tokens.json").read_text())["counts"].values())
    assert part["probe"]["tokens"] >= longest
    out = tmp_path / "receipt.json"
    assert runner.main(["analyse", "--run-dir", str(gpu.run_dir), "--receipt", str(out), "--boot", "50"]) == 0
    receipt = json.loads(out.read_text())
    assert receipt["prereg_commit"] == "a" * 40 and receipt["gpu"]["min_free_mib"] == 14900


def test_gpu_path_scores_nothing_when_the_instrument_is_off(gpu):
    gpu.parity[0]["judge"] += 1.0
    (gpu.run_dir / "parity.jsonl").write_text("".join(json.dumps(p) + "\n" for p in gpu.parity))
    assert gpu.run() == 2
    assert not (gpu.run_dir / "scores.jsonl").exists() and FakeLease.log == ["acquire", "release"]


def test_gpu_path_never_starts_without_the_lease_or_the_memory(gpu, monkeypatch):
    FakeLease.free = False
    assert gpu.run() == 75
    FakeLease.free = True
    gpu.free_mib = runner.START_FREE_MIB - 1
    assert gpu.run() == 75
    gpu.free_mib = 14900
    monkeypatch.setattr(runner.wave, "loaded_models", lambda _url: ["qwen3.5:9b"])
    assert gpu.run() == 75
    assert FakeLease.log == [] and not (gpu.run_dir / "parts.jsonl").exists()


def test_the_model_process_is_killed_under_the_memory_floor(gpu, monkeypatch):
    real = runner.append

    def drop(path, data):
        real(path, data)
        if path.name == "scores.jsonl":
            gpu.free_mib = jr.VRAM_FLOOR_MIB - 1

    monkeypatch.setattr(runner, "append", drop)
    assert gpu.run() == 3
    part = runner.read_jsonl(gpu.run_dir / "parts.jsonl")[0]
    assert "under the floor" in part["memory_breach"] and part["draws_scored"] >= 1
    assert FakeLease.log == ["acquire", "release"]


def test_an_unreadable_card_stops_the_run(gpu, monkeypatch):
    calls = []

    def broken():
        calls.append(1)
        if len(calls) > 1:
            raise RuntimeError("nvidia-smi")
        return 14900

    monkeypatch.setattr(runner.wave, "nvidia_free_mib", broken)
    assert gpu.run() == 3
    assert "unreadable" in runner.read_jsonl(gpu.run_dir / "parts.jsonl")[0]["ended_because"]


def test_a_failed_load_is_reported(gpu, monkeypatch):
    monkeypatch.setattr(runner, "worker_cmd", lambda a, *f: [sys.executable, str(runner.WORKER), "--base", "x", "--max-tokens", "9"])
    assert gpu.run() == 3
    assert "load:" in runner.read_jsonl(gpu.run_dir / "parts.jsonl")[0]["ended_because"]


def test_scores_need_a_pushed_and_unchanged_registration(tmp_path, monkeypatch):
    remote, repo = tmp_path / "remote.git", tmp_path / "repo"

    def g(*args, cwd=repo):
        return subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True, text=True).stdout.strip()

    repo.mkdir()
    g("init", "-q", "--bare", str(remote), cwd=tmp_path)
    g("init", "-q", "-b", "work")
    g("config", "user.email", "nobody")
    g("config", "user.name", "t")
    monkeypatch.setattr(runner, "ROOT", repo)
    (repo / "x").write_text("x")
    g("add", "-A")
    g("commit", "-qm", "empty")
    g("remote", "add", "origin", str(remote))
    g("push", "-q", "origin", "work")
    with pytest.raises(runner.Refused, match="not in the pre-registration commit"):
        runner.check_registered("HEAD")
    prereg = repo / runner.PREREG
    prereg.parent.mkdir(parents=True)
    prereg.write_text("rules")
    g("add", "-A")
    g("commit", "-qm", "prereg")
    commit = g("rev-parse", "HEAD")
    with pytest.raises(runner.Refused, match="push it first"):
        runner.check_registered(commit)
    g("push", "-q", "origin", "work")
    assert runner.check_registered(commit) == {"prereg_commit": commit, "code_commit": commit}
    prereg.write_text("other rules")
    with pytest.raises(runner.Refused, match="uncommitted"):
        runner.check_registered(commit)
    g("commit", "-qam", "edit")
    with pytest.raises(runner.Refused, match="changed since"):
        runner.check_registered(commit)
    with pytest.raises(runner.Refused, match="git:"):
        runner.check_registered("no-such-commit")


def test_adapters_are_checked_by_hash(tmp_path, monkeypatch):
    specs = []
    for d in jr.ADAPTERS:
        (tmp_path / d).mkdir()
        (tmp_path / d / "adapter_model.safetensors").write_text(d)
        specs.append(f"{d}={tmp_path / d}")
    with pytest.raises(runner.Refused, match="not the registered adapter"):
        runner.check_adapters(specs)
    monkeypatch.setattr(jr, "ADAPTERS", {d: jr.Adapter(1, jr.sha256_text(d), "MET") for d in jr.ADAPTERS})
    runner.check_adapters(specs)
    with pytest.raises(runner.Refused, match="exactly"):
        runner.check_adapters(specs[1:])


def test_parity_items_come_from_the_stored_receipt(run_dir, tmp_path):
    items = [{"prompt": f"p{k}", "code": f"c{k}"} for k in range(5)]
    receipt = {"adapter_sha256": {"adapter_model.safetensors": jr.ADAPTERS["bio"].weights_sha256},
               "item_scores": [{"key": jr.sha256_text(i["prompt"] + "\x00" + i["code"]), "adapter": -2.0, "base": -1.0} for i in items]}
    rec, cand = tmp_path / "r.json", tmp_path / "c.json"
    rec.write_text(json.dumps(receipt))
    cand.write_text(json.dumps({"rows": items}))

    def parity(domain):
        return runner.main(["parity", "--run-dir", str(run_dir), "--source", f"{domain}={rec},{cand}"])

    assert parity("rust") == 2 and parity("nothing") == 2
    assert parity("bio") == 0
    rows = runner.read_jsonl(run_dir / "parity.jsonl")
    assert len(rows) == 3 and rows[0]["judge"] == -2.0 and [r["key"] for r in rows] == sorted(r["key"] for r in rows)
    cand.write_text(json.dumps(items[:2]))
    assert parity("bio") == 2

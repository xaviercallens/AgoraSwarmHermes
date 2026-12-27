"""Replay of the JEPA-X2 judge on the stored junior draws of loop 1: deterministic core.

No subprocess, no GPU, no network, standard library only.  The runner is
``scripts/run_judge_replay_l1.py``; the model part is ``scripts/judge_replay_worker.py``.  The rules are
written in ``docs/junior_pr_loops/PREREG_JUDGE_REPLAY_L1.md`` before any judge score exists; the constants
below are those rules.

What is here:

* the rendering of one draw (:func:`render`): the senior's task statement and the files the task may change
  as the prompt, the new text of the changed hunks (:func:`post_image`) as the scored completion;
* the choice of the adapter from the task's target file (:func:`adapter_for`), the same for every draw of a task;
* AUROC over an explicit set of (positive, negative) pairs, with a cluster bootstrap that uses the same
  resamples for every arm, so that a difference between two arms is paired (:func:`bootstrap`);
* the controls: length only, shuffled labels inside each adapter (:func:`shuffled_null`);
* the readings that are reported only, the decision rule (:func:`decide`) and the seal.
"""

from __future__ import annotations

import hashlib
import json
import math
import random
import re
import statistics
from collections import defaultdict
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from operator import mul
from typing import Any

SCHEMA = "agora.judge_replay/1.0"
BASE_MODEL = "Qwen/Qwen2.5-Coder-7B-Instruct"
BASE_REVISION = "c03e6d358207e414f1eca0bb1891e29f1db0e242"

#: the training export of loop 1 (its manifest is next to it); the runner refuses any other file
EXPORT_SHA256 = {
    "train.jsonl": "49ec152099e1bf65e20d24ea4787a749fd38fdc0aafd9bdf11519199392aa83a",
    "heldout.jsonl": "0cc6c1120e55d3dc71d074b7439d20f7d4fe02807ac0585547ca2d15f6f7955e",
}


@dataclass(frozen=True)
class Adapter:
    """One DPO adapter: seed picked by the serving rule (best inner-validation AUROC, ties to the lowest seed)."""

    seed: int
    weights_sha256: str
    benchmark_verdict: str


ADAPTERS: dict[str, Adapter] = {
    "quantum": Adapter(3, "8c30dfcdc58792c1fa6a75f6c99e896f84c032400fc53ec9a11fa6ad7802e2e8", "MET"),
    "bio": Adapter(1, "1c9277744638e41df84987a5da9081e35d115d48c78db70e37697061be206099", "MET"),
    "lean4": Adapter(3, "469f69799e922c5257932df87d70124895dbe6b102860617e27e31c520ac4156", "MET"),
    "rust": Adapter(2, "308e15e7ddea03286e58603f4b4accf4f557fe2f88ef32a30e3820d0b4406c96", "NOT_MET"),
}

MAX_TOKENS = 3072
LENGTH_MATCH_RATIO = 1.25
SHORT_TOKENS = 1024
N_BOOT = 10_000
N_SHUFFLE = 10_000
SEED = 20261227
AUROC_BAR = 0.65
CHANCE = 0.50
NULL_TOLERANCE = 0.02
PARITY_TOLERANCE = 0.05
#: tasks whose target file holds functions of the bio adapter's training clusters (sensitivity reading only)
TRAINING_OVERLAP_TASKS = frozenset({"ONC-I02", "ONC-I03"})

VRAM_FLOOR_MIB = 4300

_TASK_RE = re.compile(r"What to do and why \(from the senior reviewer\):\n-----\n(.*?)\n-----\n\n"
                      r"Files you may change \(only these\):\n((?:- [^\n]*\n)+)", re.DOTALL)
_NEW_FILE_RE = re.compile(r" \(does not exist yet[^)]*\)$")  # the loop's note holds a format rule
_LANGUAGE = {"py": "python", "rs": "rust", "lean": "lean", "md": "markdown"}


class ReplayError(ValueError):
    """The input is not what the pre-registration describes."""


# --- rendering ---------------------------------------------------------------------------

def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def task_fields(prompt: str) -> tuple[str, list[str]]:
    """(statement, files the task may change) of a loop prompt.  Feedback, shown files, an earlier answer and
    the format rules are left out, so both attempts of a task give the same text."""
    found = _TASK_RE.findall(prompt)
    if len(found) != 1:
        raise ReplayError(f"{len(found)} task statements in the prompt, expected 1")
    statement, files = found[0]
    return statement.strip(), [_NEW_FILE_RE.sub(" (new file)", line[2:].strip()) for line in files.splitlines()]


def post_image(diff: str) -> str:
    """The new text of every hunk (context and added lines), hunks separated by one empty line."""
    hunks: list[list[str]] = []
    inside = False
    for line in diff.splitlines():
        if line.startswith("diff --git "):
            inside = False
        elif line.startswith("@@"):
            hunks.append([])
            inside = True
        elif inside and line[:1] in (" ", "+"):
            hunks[-1].append(line[1:])
    text = "\n\n".join("\n".join(h) for h in hunks if h)
    return text + "\n" if text.strip() else ""


def adapter_for(repo: str, target: str) -> str:
    """The adapter of a task, from its target file: Lean, Rust, else the Python adapter of the repository."""
    suffix = target.rsplit(".", 1)[-1]
    if suffix == "lean":
        return "lean4"
    if suffix == "rs":
        return "rust"
    return "bio" if repo.endswith("Oncology-Epigenetics") else "quantum"


def render(statement: str, files: Sequence[str], target: str, diff: str) -> tuple[str, str]:
    """(prompt, completion) in the template of the judge's training data: request, fence, code."""
    language = _LANGUAGE.get(target.rsplit(".", 1)[-1], "")
    return f"{statement}\n\nFiles to change: {', '.join(files)}\n```{language}\n", post_image(diff)


def build_items(rows: Iterable[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """One item per junior draw of the export (frontier rows are left out), sorted by adapter then id."""
    items: list[dict[str, Any]] = []
    for r in rows:
        if r["source"] != "junior":
            continue
        if r["role"] != "main" or int(r["loop"]) != 1:
            raise ReplayError(f"{r['task_id']}: only main tasks of loop 1 may be scored")
        repo, target = str(r["cluster"]).split("::", 1)
        statement, files = task_fields(r["prompt"])
        prompt, completion = render(statement, files, target, r["diff"])
        items.append({
            "id": f"{r['task_id']}/{r['attempt']}/{r['candidate']}", "task_id": r["task_id"],
            "attempt": int(r["attempt"]), "candidate": int(r["candidate"]), "repo": repo, "cluster": r["cluster"],
            "split": r["split"], "label": r["label"], "failed_gate": r["failed_gate"],
            "agreement": r["agreement_status"], "review_source": r["review_source"],
            "adapter": adapter_for(repo, target), "diff_chars": len(r["diff"]),
            "scorable": bool(completion), "prompt": prompt, "completion": completion,
            "prompt_sha256": sha256_text(prompt), "completion_sha256": sha256_text(completion)})
    items.sort(key=lambda i: (i["adapter"], i["id"]))
    if len({i["id"] for i in items}) != len(items):
        raise ReplayError("two rows share a task, an attempt and a candidate number")
    return items


def items_digest(items: Sequence[Mapping[str, Any]]) -> str:
    """Hash of what is scored and of every label, so that a changed input is seen."""
    keys = ("id", "adapter", "label", "cluster", "split", "scorable", "prompt_sha256", "completion_sha256")
    return hashlib.sha256(json.dumps([[i[k] for k in keys] for i in items], separators=(",", ":")).encode()).hexdigest()


# --- AUROC over an explicit set of pairs, cluster bootstrap --------------------------------

Pairs = list[tuple[int, int]]


def pair_set(rows: Sequence[Mapping[str, Any]], stratum: Callable[[Mapping[str, Any]], Any] = lambda _r: 0,
             keep: Callable[[Mapping[str, Any], Mapping[str, Any]], bool] | None = None) -> Pairs:
    """Every (positive, negative) pair of rows in the same stratum that ``keep`` accepts."""
    negatives: dict[Any, list[int]] = defaultdict(list)
    for j, r in enumerate(rows):
        if r["label"] == 0:
            negatives[stratum(r)].append(j)
    return [(i, j) for i, r in enumerate(rows) if r["label"] == 1 for j in negatives[stratum(r)]
            if keep is None or keep(r, rows[j])]


def _wins(pairs: Pairs, scores: Sequence[float]) -> list[float]:
    return [1.0 if scores[i] > scores[j] else 0.5 if scores[i] == scores[j] else 0.0 for i, j in pairs]


def auroc(pairs: Pairs, scores: Sequence[float]) -> float | None:
    """Share of the pairs in which the positive has the higher score (a tie counts one half)."""
    return sum(_wins(pairs, scores)) / len(pairs) if pairs else None


def percentile(values: Sequence[float], q: float) -> float:
    """Linear interpolation between order statistics."""
    s = sorted(values)
    x = (len(s) - 1) * q
    lo, hi = math.floor(x), math.ceil(x)
    return s[lo] + (s[hi] - s[lo]) * (x - lo)


def interval(values: Sequence[float]) -> list[float]:
    return [round(percentile(values, 0.025), 4), round(percentile(values, 0.975), 4)]


def bootstrap(pairs: Pairs, arms: Mapping[str, Sequence[float]], clusters: Sequence[Any], *,
              n_boot: int = N_BOOT, seed: int = SEED, within: bool = False) -> dict[str, list[float]]:
    """AUROC of every arm on the same cluster resamples.

    A resample draws as many clusters as there are, with replacement.  A pair counts once per copy of its two
    rows (weight of cluster a times weight of cluster b).  ``within``: the pairs are inside one task, a copy of
    a cluster is then a new task, and a pair counts once per copy.  Resamples without a pair are dropped."""
    names = sorted(set(clusters), key=str)
    index = {c: n for n, c in enumerate(names)}
    size = len(names)
    totals = [[0.0] * size for _ in names]
    wins = {a: [[0.0] * size for _ in names] for a in arms}
    for a, scores in arms.items():
        for (i, j), w in zip(pairs, _wins(pairs, scores), strict=True):
            wins[a][index[clusters[i]]][index[clusters[j]]] += w
    for i, j in pairs:
        totals[index[clusters[i]]][index[clusters[j]]] += 1.0
    used = [n for n in range(size) if any(totals[n])]
    rng = random.Random(seed)
    out: dict[str, list[float]] = {a: [] for a in arms}

    def weigh(table: list[list[float]], w: list[float]) -> float:
        if within:
            return sum(w[n] * table[n][n] for n in used)
        return sum(w[n] * sum(map(mul, table[n], w)) for n in used if w[n])

    for _ in range(n_boot):
        w = [0.0] * size
        for _ in range(size):
            w[rng.randrange(size)] += 1.0
        total = weigh(totals, w)
        if total:
            for a in arms:
                out[a].append(weigh(wins[a], w) / total)
    return out


def compare(pairs: Pairs, arms: Mapping[str, Sequence[float]], rows: Sequence[Mapping[str, Any]], *,
            n_boot: int = N_BOOT, seed: int = SEED, within: bool = False,
            reference: str = "judge") -> dict[str, Any]:
    """AUROC and 95 % interval of every arm, and of ``reference`` minus every other arm."""
    block: dict[str, Any] = {"pairs": len(pairs), "positives": len({i for i, _ in pairs}),
                             "negatives": len({j for _, j in pairs}),
                             "clusters": len({rows[k]["cluster"] for p in pairs for k in p})}
    if not pairs:
        return {**block, "arms": {}, "differences": {}}
    boot = bootstrap(pairs, arms, [r["cluster"] for r in rows], n_boot=n_boot, seed=seed, within=within)
    point = {a: sum(_wins(pairs, s)) / len(pairs) for a, s in arms.items()}
    block["arms"] = {a: {"auroc": round(point[a], 4), "ci95": interval(boot[a])} for a in arms}
    block["differences"] = {f"{reference}_minus_{a}": {
        "delta": round(point[reference] - point[a], 4),
        "ci95": interval([x - y for x, y in zip(boot[reference], boot[a], strict=True)])}
        for a in arms if a != reference}
    block["resamples_used"] = len(boot[reference])
    return block


def shuffled_null(rows: Sequence[Mapping[str, Any]], scores: Sequence[float], *, n: int = N_SHUFFLE,
                  seed: int = SEED) -> dict[str, Any]:
    """AUROC over same-adapter pairs when the labels are shuffled inside each adapter."""
    strata: dict[Any, list[int]] = defaultdict(list)
    for i, r in enumerate(rows):
        strata[r["adapter"]].append(i)
    groups = []
    for members in strata.values():
        values = [scores[i] for i in members]
        ranks = [sum(v < x for v in values) + (sum(v == x for v in values) + 1) / 2 for x in values]
        positives = sum(rows[i]["label"] == 1 for i in members)
        groups.append((ranks, positives, positives * (len(members) - positives)))
    total = sum(g[2] for g in groups)
    if not total:
        raise ReplayError("no pair to shuffle")
    rng = random.Random(seed)
    draws = [sum(sum(rng.sample(ranks, k)) - k * (k + 1) / 2 for ranks, k, _ in groups) / total for _ in range(n)]
    observed = auroc(pair_set(rows, lambda r: r["adapter"]), scores)
    assert observed is not None
    return {"n": n, "mean": round(statistics.fmean(draws), 4), "range95": interval(draws),
            "p_one_sided": round((1 + sum(d >= observed for d in draws)) / (n + 1), 5)}


# --- readings that are reported only -------------------------------------------------------

def sign_test(won: int, lost: int) -> float:
    """Exact two-sided sign test."""
    n = won + lost
    tail = sum(math.comb(n, k) for k in range(min(won, lost) + 1)) / 2 ** n
    return round(min(1.0, 2 * tail), 4)


def pick_first(rows: Sequence[Mapping[str, Any]], arms: Mapping[str, Sequence[float]]) -> dict[str, Any]:
    """In every (task, attempt) with both labels: is the draw ranked first a good one?

    The order of the runner is the draw number.  Unreviewed draws have no label and are left out, which favours
    that order: when several draws pass, only the selected one is labelled."""
    groups: dict[Any, list[int]] = defaultdict(list)
    for i, r in enumerate(rows):
        groups[(r["task_id"], r["attempt"])].append(i)
    mixed = [g for g in groups.values() if len({rows[i]["label"] for i in g}) == 2]
    order = [int(rows[min(g, key=lambda i: rows[i]["candidate"])]["label"]) for g in mixed]
    out: dict[str, Any] = {"groups": len(mixed), "runner_order_good": sum(order),
                           "random_expected": round(sum(statistics.fmean(rows[i]["label"] for i in g) for g in mixed), 2)}
    for a, scores in arms.items():
        best = [int(rows[min(g, key=lambda i: (-scores[i], rows[i]["candidate"]))]["label"]) for g in mixed]
        won, lost = sum(b > o for b, o in zip(best, order, strict=True)), sum(b < o for b, o in zip(best, order, strict=True))
        out[a] = {"good": sum(best), "won_against_order": won, "lost_against_order": lost, "sign_test_p": sign_test(won, lost)}
    return out


def task_means(rows: Sequence[Mapping[str, Any]], scores: Sequence[float]) -> list[float]:
    """Every row gets the mean score of its task: what is left is the difference between tasks."""
    by_task: dict[str, list[float]] = defaultdict(list)
    for r, s in zip(rows, scores, strict=True):
        by_task[r["task_id"]].append(s)
    return [statistics.fmean(by_task[r["task_id"]]) for r in rows]


def length_matched(a: Mapping[str, Any], b: Mapping[str, Any], ratio: float = LENGTH_MATCH_RATIO) -> bool:
    x, y = a["n_completion"], b["n_completion"]
    return max(x, y) <= ratio * min(x, y)


def reached_review(r: Mapping[str, Any]) -> bool:
    return r["label"] == 1 or r["failed_gate"] == "review"


# --- length control, decision ----------------------------------------------------------------

def length_scores(rows: Sequence[Mapping[str, Any]]) -> dict[str, list[float]]:
    """The two length controls, shorter is better: tokens of the scored completion, characters of the diff."""
    return {"length_tokens": [-float(r["n_completion"]) for r in rows],
            "length_diff_chars": [-float(r["diff_chars"]) for r in rows]}


def decide(*, judge: float, judge_low: float, length: float, base_delta_low: float,
           validity: Mapping[str, bool]) -> dict[str, Any]:
    """The registered rule.  ``length`` is the stronger of the two length controls."""
    checks = {f"auroc_at_least_{AUROC_BAR}": judge >= AUROC_BAR, "lower_bound_above_0.50": judge_low > CHANCE,
              "point_above_length_only": judge > length}
    broken = sorted(k for k, ok in validity.items() if not ok)
    verdict = "VOID" if broken else "MET" if all(checks.values()) else "NOT_MET"
    if verdict == "VOID":
        reading = "the instrument check or a control failed: nothing is concluded about the judge"
    elif verdict == "MET" and base_delta_low > 0:
        reading = "the judge ranks real candidates better than length alone, and better than the untrained base model"
    elif verdict == "MET":
        reading = "a likelihood score ranks real candidates better than length alone; that the DPO training adds to " \
                  "the base model is not shown"
    elif checks[f"auroc_at_least_{AUROC_BAR}"] and checks["lower_bound_above_0.50"]:
        reading = "the judge is related to the labels, but no more than the length of the change is"
    elif checks["lower_bound_above_0.50"]:
        reading = "the judge is related to the labels, below the registered bar"
    else:
        reading = "no signal of the judge is shown on real candidates at this sample size"
    return {"verdict": verdict, "checks": checks, "validity": dict(validity), "failed_validity": broken,
            "reading": reading}


def join_scores(items: Sequence[Mapping[str, Any]], scores: Iterable[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """Items with their scores.  A score whose text hashes differ from the item's is refused."""
    by_id: dict[str, Mapping[str, Any]] = {}
    for s in scores:
        by_id[s["id"]] = s
    out = []
    for i in items:
        s = by_id.get(i["id"])
        if s is None:
            continue
        if (s["prompt_sha256"], s["completion_sha256"]) != (i["prompt_sha256"], i["completion_sha256"]):
            raise ReplayError(f"{i['id']}: the score belongs to another text")
        out.append({**{k: v for k, v in i.items() if k not in ("prompt", "completion")},
                    **{k: s[k] for k in ("judge", "base", "n_prompt", "n_completion", "n_total")}})
    return out


def analyse(items: Sequence[Mapping[str, Any]], scores: Iterable[Mapping[str, Any]], *, parity_ok: bool,
            n_boot: int = N_BOOT, n_shuffle: int = N_SHUFFLE, seed: int = SEED) -> dict[str, Any]:
    """The registered analysis, from the items and the checkpoint of scores."""
    labelled = [i for i in items if i["label"] in (0, 1)]
    wanted = [i for i in labelled if i["scorable"]]
    rows = [r for r in join_scores(items, scores) if r["label"] in (0, 1)]
    arms = {"judge": [r["judge"] for r in rows], "base": [r["base"] for r in rows], **length_scores(rows)}

    def by_adapter(r: Mapping[str, Any]) -> Any:
        return r["adapter"]

    def block(keep: Callable[[Mapping[str, Any]], bool], stratum: Callable[[Mapping[str, Any]], Any] = by_adapter,
              pair: Callable[[Mapping[str, Any], Mapping[str, Any]], bool] | None = None, within: bool = False) -> dict[str, Any]:
        idx = [k for k, r in enumerate(rows) if keep(r)]
        sub = [rows[k] for k in idx]
        return compare(pair_set(sub, stratum, pair), {a: [s[k] for k in idx] for a, s in arms.items()}, sub,
                       n_boot=n_boot, seed=seed, within=within)

    primary = block(lambda _r: True)
    point = {a: v["auroc"] for a, v in primary["arms"].items()}
    length_arm = max(("length_tokens", "length_diff_chars"), key=lambda a: (point[a], a))
    null = shuffled_null(rows, arms["judge"], n=n_shuffle, seed=seed)
    validity = {"scorer_parity": parity_ok, "every_labelled_row_scored": len(rows) == len(wanted),
                "shuffled_labels_at_chance": abs(null["mean"] - CHANCE) <= NULL_TOLERANCE}
    decision = decide(judge=point["judge"], judge_low=primary["arms"]["judge"]["ci95"][0], length=point[length_arm],
                      base_delta_low=primary["differences"]["judge_minus_base"]["ci95"][0], validity=validity)

    between = {a: task_means(rows, s) for a, s in arms.items()}
    different_task = pair_set(rows, by_adapter, lambda a, b: a["task_id"] != b["task_id"])
    reported = {
        "pooled_all_pairs": block(lambda _r: True, lambda _r: 0),
        "same_repository_pairs": block(lambda _r: True, lambda r: r["repo"]),
        "length_matched_pairs": block(lambda _r: True, by_adapter, length_matched),
        "review_ok_against_defect": block(reached_review),
        "review_ok_against_defect_pooled": block(reached_review, lambda _r: 0),
        "between_tasks_mean_score": compare(different_task, between, rows, n_boot=n_boot, seed=seed),
        "within_task_same_attempt": block(lambda _r: True, lambda r: (r["task_id"], r["attempt"]), within=True),
        "within_task_all_attempts": block(lambda _r: True, lambda r: r["task_id"], within=True),
        "pick_first": pick_first(rows, {a: arms[a] for a in ("judge", "base", "length_tokens")}),
        "agreement_AGREED": block(lambda r: reached_review(r) and r["agreement"] == "AGREED", lambda _r: 0),
        "agreement_SINGLE": block(lambda r: reached_review(r) and r["agreement"] == "SINGLE", lambda _r: 0),
        "split_heldout": block(lambda r: r["split"] == "heldout"),
        "at_most_1024_tokens": block(lambda r: r["n_total"] <= SHORT_TOKENS),
        "without_training_overlap_tasks": block(lambda r: r["task_id"] not in TRAINING_OVERLAP_TASKS),
        **{f"repository:{name}": block(lambda r, name=name: r["repo"] == name)
           for name in sorted({r["repo"] for r in rows})},
        **{f"adapter:{name}": block(lambda r, name=name: r["adapter"] == name)
           for name in sorted({r["adapter"] for r in rows})},
    }
    return {"counts": {"junior_draws": len(items), "labelled": len(labelled),
                       "labelled_without_diff": len(labelled) - len(wanted), "scored_labelled": len(rows),
                       "positives": sum(r["label"] == 1 for r in rows), "negatives": sum(r["label"] == 0 for r in rows),
                       "clusters": len({r["cluster"] for r in rows}), "tasks": len({r["task_id"] for r in rows})},
            "primary": {"definition": "AUROC over (positive, negative) pairs scored by the same adapter", **primary,
                        "length_control": length_arm},
            "shuffled_labels": null, "decision": decision, "reported_only": reported}


# --- how decidable the rule is --------------------------------------------------------------

def simulate(rows: Sequence[Mapping[str, Any]], *, true_auroc: float, cluster_share: float, bar: float,
             runs: int = 300, n_boot: int = 300, seed: int = SEED,
             stratum: Callable[[Mapping[str, Any]], Any] = lambda r: r["adapter"]) -> dict[str, Any]:
    """The rule on invented normal scores with the real labels, adapters and clusters.

    ``cluster_share`` is the part of the variance shared by the rows of one cluster.  ``bar`` is the AUROC the
    point estimate must exceed (the larger of 0.65 and the length control).  ``met_rate`` is the share of runs that
    pass the bar with a lower bound above 0.50, ``seen_rate`` the share with a lower bound above 0.50."""
    rng = random.Random(seed)
    shift = statistics.NormalDist().inv_cdf(true_auroc) * math.sqrt(2)
    pairs = pair_set(rows, stratum)
    clusters = [r["cluster"] for r in rows]
    points, halves, met, seen = [], [], 0, 0
    for k in range(runs):
        shared = {c: rng.gauss(0, math.sqrt(cluster_share)) for c in sorted(set(clusters))}
        scores = [shift * r["label"] + shared[r["cluster"]] + rng.gauss(0, math.sqrt(1 - cluster_share)) for r in rows]
        point = auroc(pairs, scores)
        assert point is not None
        lo, hi = interval(bootstrap(pairs, {"s": scores}, clusters, n_boot=n_boot, seed=seed + k)["s"])
        points.append(point)
        halves.append((hi - lo) / 2)
        met += point > bar and lo > CHANCE
        seen += lo > CHANCE
    return {"true_auroc": true_auroc, "cluster_share": cluster_share, "runs": runs,
            "mean_point": round(statistics.fmean(points), 3), "sd_point": round(statistics.pstdev(points), 3),
            "mean_half_width": round(statistics.fmean(halves), 3), "met_rate": round(met / runs, 3),
            "seen_rate": round(seen / runs, 3)}


# --- seal --------------------------------------------------------------------------------------

SEAL_RULE = ('SHA-256 of the JSON without "receipt_sha256", '
             'json.dumps(..., sort_keys=True, separators=(",", ":")) encoded in UTF-8')


def seal(payload: Mapping[str, Any]) -> dict[str, Any]:
    body = {k: v for k, v in payload.items() if k != "receipt_sha256"}
    text = json.dumps(body, sort_keys=True, separators=(",", ":"))
    return {**body, "receipt_sha256": hashlib.sha256(text.encode("utf-8")).hexdigest()}


def seal_is_valid(receipt: Mapping[str, Any]) -> bool:
    return bool(receipt.get("receipt_sha256")) and seal(receipt)["receipt_sha256"] == receipt["receipt_sha256"]

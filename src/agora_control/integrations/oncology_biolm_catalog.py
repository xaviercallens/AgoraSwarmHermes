"""36-Pair Length-Deconfounded Oncology BioLM Catalog, Dual-Path Honest AUROC & Lesson-I4 Dream Harvester.

Bridges `xaviercallens/SocrateAI-Scientific-Oncology-Epigenetics` (post-`d3e0aeb` Loops 1-10: survival/Cox,
meta-analysis, dual-null permutations, expression-matched panels, single-cell sparse parsing & pseudobulk,
clinical/MAF curation, rank metrics, and OncoGraph leak checks) into `AgoraSwarmHermes` with:
  1. Fail-closed Elenchus E5 absence enforcement (`exit_code == 2` if `pairs_scanned == 0`).
  2. Deterministic isolated Python stdlib oracle harnesses (`36/36` positives PASS, `36/36` semantic negatives FAIL).
  3. Dual-path exact AUROC (tie-aware Mann-Whitney U == ROC trapezoidal integration within `1e-12`) and strict
     code-length deconfounding (`|AUROC_len - 0.50| <= 0.08` across char, line, and token counts).
  4. Strict split-isolated Lesson-I4 Dream exporter (`sft_rows` positive-only, `dpo_rows` and `grpo_rows` drawn
     strictly from `split == "train"` — NEVER `validation` or `test_ext`; secrets/emails/paths scrubbed via
     `agora_control.scrubber.scrub_text`), reserving the `24` held-out pairs (`48` programs) for Honest AUROC.

Note: `JEPA-BioLM` is a bioinformatics code model (Qwen2.5-Coder-7B 4-bit LoRA), NOT a biological predictor.
Synced with `HiveMind` `scripts/biolm_b2_task_bank.py` (`tasks_sha256=c3d6ea49770c994c1d6215a44e1ccf27958436c5dce22a94b5c420d0b6fcc3eb`).
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
import hashlib
import json
from pathlib import Path
import random
import re
import subprocess
import sys
import tempfile
from typing import Any, Sequence

from agora_control.scrubber import scrub_text

HIVEMIND_B2_TASKS_SHA256 = 'c3d6ea49770c994c1d6215a44e1ccf27958436c5dce22a94b5c420d0b6fcc3eb'
CONTAMINATION_CUTOFF_COMMIT = "d3e0aeb"


@dataclass(frozen=True)
class DualPathAurocSummary:
    n_samples: int
    n_pos: int
    n_neg: int
    auroc_mann_whitney: float
    auroc_roc_trapezoid: float
    dual_path_discrepancy: float
    ci95_low: float
    ci95_high: float
    shuffled_label_auroc_control: float


@dataclass(frozen=True)
class OncologyCatalogAuditReport:
    status: str
    exit_code: int
    pairs_scanned: int
    positives_passed: int
    negatives_rejected: int
    split_counts: dict[str, int]
    length_deconfounding: dict[str, Any]
    failures: list[str]
    sha256_digest: str


def _auroc_mann_whitney(labels: Sequence[int], scores: Sequence[float]) -> float:
    pos = [float(s) for y, s in zip(labels, scores) if y == 1]
    neg = [float(s) for y, s in zip(labels, scores) if y == 0]
    if not pos or not neg:
        return 0.5
    wins = sum(1.0 if p > q else (0.5 if p == q else 0.0) for p in pos for q in neg)
    return wins / float(len(pos) * len(neg))


def _auroc_trapezoid(labels: Sequence[int], scores: Sequence[float]) -> float:
    n1 = sum(1 for y in labels if y == 1)
    n0 = sum(1 for y in labels if y == 0)
    if n1 == 0 or n0 == 0:
        return 0.5
    pairs = sorted(zip(scores, labels), key=lambda x: -float(x[0]))
    tp = fp = prev_fpr = prev_tpr = auc = 0.0
    idx = 0
    while idx < len(pairs):
        thr = pairs[idx][0]
        while idx < len(pairs) and pairs[idx][0] == thr:
            tp += 1.0 if pairs[idx][1] == 1 else 0.0
            fp += 1.0 if pairs[idx][1] == 0 else 0.0
            idx += 1
        fpr, tpr = fp / n0, tp / n1
        auc += (fpr - prev_fpr) * 0.5 * (tpr + prev_tpr)
        prev_fpr, prev_tpr = fpr, tpr
    return auc


def compute_dual_path_auroc(
    labels: Sequence[int],
    scores: Sequence[float],
    *,
    n_boot: int = 400,
    seed: int = 20261217,
) -> DualPathAurocSummary:
    """Compute tie-aware Mann-Whitney and ROC trapezoidal AUROC plus bootstrap CI and shuffled control."""
    ys = [int(y) for y in labels]
    ss = [float(s) for s in scores]
    pos_idx = [i for i, y in enumerate(ys) if y == 1]
    neg_idx = [i for i, y in enumerate(ys) if y == 0]
    mw = _auroc_mann_whitney(ys, ss)
    trap = _auroc_trapezoid(ys, ss)
    rng = random.Random(seed)
    boots: list[float] = []
    for _ in range(max(1, n_boot)):
        bp = [rng.choice(pos_idx) for _ in pos_idx] if pos_idx else []
        bn = [rng.choice(neg_idx) for _ in neg_idx] if neg_idx else []
        by = [1] * len(bp) + [0] * len(bn)
        bs = [ss[i] for i in bp] + [ss[i] for i in bn]
        boots.append(_auroc_mann_whitney(by, bs))
    boots.sort()
    lo = boots[int(0.025 * (len(boots) - 1))]
    hi = boots[int(0.975 * (len(boots) - 1))]
    shuf = list(ys)
    rng.shuffle(shuf)
    ctrl = _auroc_mann_whitney(shuf, ss)
    return DualPathAurocSummary(
        n_samples=len(ys),
        n_pos=len(pos_idx),
        n_neg=len(neg_idx),
        auroc_mann_whitney=round(mw, 12),
        auroc_roc_trapezoid=round(trap, 12),
        dual_path_discrepancy=abs(mw - trap),
        ci95_low=round(lo, 6),
        ci95_high=round(hi, 6),
        shuffled_label_auroc_control=round(ctrl, 6),
    )


def _run_isolated_oracle(code: str, harness: str, *, timeout_s: float = 10.0) -> bool:
    with tempfile.TemporaryDirectory(prefix="agora_biolm_") as td:
        script = Path(td) / "oracle_check.py"
        script.write_text(code + "\n" + harness + "\n", encoding="utf-8")
        try:
            proc = subprocess.run(
                [sys.executable, "-I", str(script)],
                capture_output=True,
                text=True,
                timeout=timeout_s,
                check=False,
            )
        except subprocess.TimeoutExpired:
            return False
        return proc.returncode == 0


def audit_oncology_biolm_catalog(
    catalog: Sequence[dict[str, str]] | None = None,
) -> OncologyCatalogAuditReport:
    """Run fail-closed Elenchus E5 oracle verification and length-deconfounding audit."""
    items = list(ONCOLOGY_BIOLM_36PAIR_CATALOG if catalog is None else catalog)
    if not items:
        return OncologyCatalogAuditReport(
            status="not_run",
            exit_code=2,
            pairs_scanned=0,
            positives_passed=0,
            negatives_rejected=0,
            split_counts={},
            length_deconfounding={"ok": False},
            failures=["E5_ABSENCE: 0 oncology BioLM pairs provided."],
            sha256_digest="",
        )

    pos_ok = neg_rej = 0
    failures: list[str] = []
    splits: dict[str, int] = {}
    ys: list[int] = []
    c_len: list[float] = []
    l_len: list[float] = []
    t_len: list[float] = []
    for item in items:
        sp = item["split"]
        splits[sp] = splits.get(sp, 0) + 1
        if _run_isolated_oracle(item["positive"], item["oracle_harness"]):
            pos_ok += 1
        else:
            failures.append(f"POSITIVE_FAILED:{item['id']}")
        if not _run_isolated_oracle(item["negative"], item["oracle_harness"]):
            neg_rej += 1
        else:
            failures.append(f"NEGATIVE_PASSED:{item['id']}")
        for lbl, src in ((1, item["positive"]), (0, item["negative"])):
            ys.append(lbl)
            c_len.append(float(len(src)))
            l_len.append(float(len(src.splitlines())))
            t_len.append(float(len(re.findall(r"\w+|[^\w\s]", src))))

    au_c = round(_auroc_mann_whitney(ys, c_len), 4)
    au_l = round(_auroc_mann_whitney(ys, l_len), 4)
    au_t = round(_auroc_mann_whitney(ys, t_len), 4)
    len_ok = all(abs(v - 0.5) <= 0.08 for v in (au_c, au_l, au_t))
    if not len_ok:
        failures.append(f"LENGTH_CONFOUNDED: char={au_c} line={au_l} token={au_t}")

    passed = (pos_ok == len(items)) and (neg_rej == len(items)) and len_ok
    payload_for_hash = {
        "pairs_scanned": len(items),
        "positives_passed": pos_ok,
        "negatives_rejected": neg_rej,
        "split_counts": splits,
        "char_auroc": au_c,
        "line_auroc": au_l,
        "token_auroc": au_t,
    }
    digest = hashlib.sha256(json.dumps(payload_for_hash, sort_keys=True).encode("utf-8")).hexdigest()
    return OncologyCatalogAuditReport(
        status="pass" if passed else "fail",
        exit_code=0 if passed else 1,
        pairs_scanned=len(items),
        positives_passed=pos_ok,
        negatives_rejected=neg_rej,
        split_counts=splits,
        length_deconfounding={"char": au_c, "line": au_l, "token": au_t, "ok": len_ok},
        failures=failures,
        sha256_digest=digest,
    )


def export_oncology_lesson_i4_dream_rows(
    *,
    catalog: Sequence[dict[str, str]] | None = None,
    external_b2_json: Path | None = None,
) -> dict[str, Any]:
    """Export split-isolated, Lesson-I4 Dream rows (train-only SFT/DPO/GRPO; held-out eval reserved)."""
    items = list(ONCOLOGY_BIOLM_36PAIR_CATALOG if catalog is None else catalog)
    ext_loaded = 0
    if external_b2_json is not None and external_b2_json.is_file():
        raw = json.loads(external_b2_json.read_text(encoding="utf-8"))
        seen_ids = {it["id"] for it in items}
        for t in raw.get("tasks", []):
            tid = str(t["task_id"])
            if tid not in seen_ids:
                items.append(
                    {
                        "id": tid,
                        "split": str(t["split"]),
                        "family": str(t.get("category", "oncology_ext")),
                        "source_loop": str(t.get("source_loop", "external")),
                        "source_ref": str(t.get("source_ref", tid)),
                        "prompt": str(t["prompt"]),
                        "positive": str(t["reference_code"]),
                        "negative": str(t["wrong_code"]),
                        "critique": str(t.get("critique", "Oracle-rejected candidate.")),
                        "oracle_harness": str(t["test_harness"]),
                    }
                )
                seen_ids.add(tid)
                ext_loaded += 1

    audit = audit_oncology_biolm_catalog(items)
    sft_rows: list[dict[str, Any]] = []
    dpo_rows: list[dict[str, Any]] = []
    grpo_rows: list[dict[str, Any]] = []
    heldout_eval_pairs: list[dict[str, Any]] = []

    for it in items:
        prompt_c = scrub_text(it["prompt"]).scrubbed_text
        pos_c = scrub_text(it["positive"]).scrubbed_text
        neg_c = scrub_text(it["negative"]).scrubbed_text
        crit_c = scrub_text(it["critique"]).scrubbed_text

        if it["split"] == "train":
            sft_rows.append(
                {
                    "id": f"sft_{it['id']}",
                    "domain": "oncology_biolm",
                    "family": it["family"],
                    "source_ref": it["source_ref"],
                    "epistemic_tier": "A",
                    "messages": [
                        {"role": "user", "content": prompt_c},
                        {"role": "assistant", "content": pos_c},
                    ],
                }
            )
            dpo_rows.append(
                {
                    "id": f"dpo_{it['id']}",
                    "domain": "oncology_biolm",
                    "family": it["family"],
                    "cluster": it["id"],
                    "prompt": prompt_c,
                    "chosen": pos_c,
                    "rejected": neg_c,
                    "verifier_critique": crit_c,
                }
            )
            grpo_rows.append(
                {
                    "id": f"grpo_{it['id']}",
                    "domain": "oncology_biolm",
                    "family": it["family"],
                    "prompt": prompt_c,
                    "rollouts": [
                        {"turn": 1, "model_family": "biolm", "completion": pos_c, "reward": 1.0, "epistemic_tier": "A"},
                        {"turn": 0, "model_family": "nearmiss", "completion": neg_c, "reward": -1.0, "epistemic_tier": "X"},
                    ],
                }
            )
        else:
            heldout_eval_pairs.append(
                {
                    "id": it["id"],
                    "split": it["split"],
                    "family": it["family"],
                    "source_ref": it["source_ref"],
                    "prompt": prompt_c,
                    "positive": pos_c,
                    "negative": neg_c,
                }
            )

    return {
        "catalog_audit": asdict(audit),
        "catalog_pairs": len(items),
        "external_tasks_added": ext_loaded,
        "hivemind_b2_tasks_sha256": HIVEMIND_B2_TASKS_SHA256,
        "contamination_cutoff_commit": CONTAMINATION_CUTOFF_COMMIT,
        "sft_rows": sft_rows,
        "dpo_rows": dpo_rows,
        "grpo_rows": grpo_rows,
        "heldout_eval_pairs": heldout_eval_pairs,
    }


ONCOLOGY_BIOLM_36PAIR_CATALOG: tuple[dict[str, str], ...] = tuple([
    {
        "id": "biob2_train_roman_ajcc_stage",
        "split": "train",
        "family": "clinical_curation",
        "source_loop": "Loop 6/10",
        "source_ref": "sim/clinical_pooled_crc_pancancer.py::parse_roman_stage",
        "prompt": "Write `parse_ajcc_stage(raw: str) -> int` using Python stdlib only: return integer 1..4 for AJCC stages I/II/III/IV (with optional 'STAGE' prefix or A/B/C suffix), else 0.\n```python\ndef parse_ajcc_stage(raw: str) -> int:\n",
        "positive": "def parse_ajcc_stage(raw: str) -> int:\n    tok = raw.strip().upper().replace('STAGE', '').strip()\n    for prefix, num in (('IV', 4), ('4', 4), ('III', 3), ('3', 3), ('II', 2), ('2', 2), ('I', 1), ('1', 1)):\n        if tok.startswith(prefix) and tok not in ('I/II NOS',):\n            return num\n    return 0\n",
        "negative": "def parse_ajcc_stage(raw: str) -> int:\n    tok = raw.strip().upper().replace('STAGE', '').strip()\n    for prefix, num in (('I', 1), ('1', 1), ('II', 2), ('2', 2), ('III', 3), ('3', 3), ('IV', 4), ('4', 4)):\n        if tok.startswith(prefix) and tok not in ('I/II NOS',):\n            return num\n    return 0\n",
        "critique": "Checks prefix 'I' before 'IV'/'III'/'II', silently collapsing Stages II-IV to Stage 1.",
        "oracle_harness": "assert parse_ajcc_stage('STAGE IVB') == 4\nassert parse_ajcc_stage('stage iiia') == 3\nassert parse_ajcc_stage('II') == 2\nassert parse_ajcc_stage('STAGE IA') == 1\nassert parse_ajcc_stage('[Not Available]') == 0\nassert parse_ajcc_stage('I/II NOS') == 0\n"
    },
    {
        "id": "biob2_train_colon_sidedness",
        "split": "train",
        "family": "clinical_curation",
        "source_loop": "Loop 10",
        "source_ref": "sim/clinical_pooled_crc_pancancer.py::load_silu_nonmsi_full",
        "prompt": "Write `colon_sidedness(site: str) -> str` using Python stdlib only: return 'proximal' for cecum/ceceum/ascending/ascendens/hepatic/hepatica/transverse/transversum, 'distal' for descending/descendens/sigmoid/sigmoideum/splenic/rectum, else 'unknown'.\n```python\ndef colon_sidedness(site: str) -> str:\n",
        "positive": "def colon_sidedness(site: str) -> str:\n    low = site.strip().lower()\n    prox = ('cecum', 'ceceum', 'ascend', 'hepatic', 'transvers')\n    dist = ('descend', 'sigmoid', 'splenic', 'rectum')\n    if any(k in low for k in prox):\n        return 'proximal'\n    if any(k in low for k in dist):\n        return 'distal'\n    return 'unknown'\n",
        "negative": "def colon_sidedness(site: str) -> str:\n    low = site.strip().lower()\n    prox = ('cecum', 'ceceum', 'ascend', 'hepatic')\n    dist = ('descend', 'sigmoid', 'splenic', 'rectum', 'transvers')\n    if any(k in low for k in prox):\n        return 'proximal'\n    if any(k in low for k in dist):\n        return 'distal'\n    return 'unknown'\n",
        "critique": "Misclassifies transverse colon as distal instead of proximal (embryologic midgut boundary).",
        "oracle_harness": "assert colon_sidedness('Ceceum') == 'proximal'\nassert colon_sidedness('Colon Transversum') == 'proximal'\nassert colon_sidedness('Flexura Hepatica') == 'proximal'\nassert colon_sidedness('Colon Sigmoideum') == 'distal'\nassert colon_sidedness('Rectum') == 'distal'\nassert colon_sidedness('NA') == 'unknown'\n"
    },
    {
        "id": "biob2_train_log2_tpm_clamp",
        "split": "train",
        "family": "expression_norm",
        "source_loop": "Loop 7/8/10",
        "source_ref": "sim/clinical_pooled_crc_pancancer.py::load_tcga_coadread_mss_full",
        "prompt": "Write `log2_tpm_plus_one(values: list[float]) -> list[float]` using Python stdlib only: clamp negative entries to 0.0 and return [log2(v + 1.0)] for each value.\n```python\ndef log2_tpm_plus_one(values: list[float]) -> list[float]:\n",
        "positive": "import math\ndef log2_tpm_plus_one(values: list[float]) -> list[float]:\n    out = []\n    for v in values:\n        clamped = v if v > 0.0 else 0.0\n        out.append(math.log2(clamped + 1.0))\n    return out\n",
        "negative": "import math\ndef log2_tpm_plus_one(values: list[float]) -> list[float]:\n    out = []\n    for v in values:\n        clamped = v if v > 0.0 else 0.0\n        out.append(math.log(clamped + 1.0))\n    return out\n",
        "critique": "Uses natural log (ln) instead of base-2 log2, shrinking fold-change magnitudes by ln(2).",
        "oracle_harness": "res = log2_tpm_plus_one([-2.5, 0.0, 1.0, 3.0, 7.0])\nexp = [0.0, 0.0, 1.0, 2.0, 3.0]\nassert all(abs(a - b) < 1e-9 for a, b in zip(res, exp))\n"
    },
    {
        "id": "biob2_train_cpm_normalize",
        "split": "train",
        "family": "expression_norm",
        "source_loop": "Loop 3/4",
        "source_ref": "sim/mbd2_kcc07_breast_replay.py",
        "prompt": "Write `counts_to_cpm(counts: list[float]) -> list[float]` using Python stdlib only: return c / total * 1e6 for each non-negative count, or all 0.0 if library total <= 0.\n```python\ndef counts_to_cpm(counts: list[float]) -> list[float]:\n",
        "positive": "def counts_to_cpm(counts: list[float]) -> list[float]:\n    total = float(sum(c for c in counts if c > 0.0))\n    if total <= 0.0:\n        return [0.0 for _ in counts]\n    scale = 1_000_000.0 / total\n    return [float(c) * scale if c > 0.0 else 0.0 for c in counts]\n",
        "negative": "def counts_to_cpm(counts: list[float]) -> list[float]:\n    total = float(sum(c for c in counts if c > 0.0))\n    if total <= 0.0:\n        return [0.0 for _ in counts]\n    scale = 1_000_000.0 / (total + 1_000_000.0)\n    return [float(c) * scale if c > 0.0 else 0.0 for c in counts]\n",
        "critique": "Adds 1e6 to the library-size denominator, shrinking CPM well below 1e6 total.",
        "oracle_harness": "r = counts_to_cpm([25, 75, 0])\nassert abs(r[0] - 250000.0) < 1e-6 and abs(r[1] - 750000.0) < 1e-6 and r[2] == 0.0\nassert counts_to_cpm([0, 0]) == [0.0, 0.0]\n"
    },
    {
        "id": "biob2_train_zscore_sample",
        "split": "train",
        "family": "stats_transform",
        "source_loop": "Loop 5-10",
        "source_ref": "sim/singlecell_crc_icb_compartments.py::zscore_vec",
        "prompt": "Write `zscore_sample(values: list[float]) -> list[float]` using Python stdlib only: standardize with sample SD (ddof=1); return all 0.0 if len < 2 or SD <= 1e-12.\n```python\ndef zscore_sample(values: list[float]) -> list[float]:\n",
        "positive": "import math\ndef zscore_sample(values: list[float]) -> list[float]:\n    n = len(values)\n    if n < 2:\n        return [0.0] * n\n    mu = sum(values) / n\n    var = sum((x - mu) ** 2 for x in values) / (n - 1)\n    sd = math.sqrt(var)\n    return [0.0] * n if sd <= 1e-12 else [(x - mu) / sd for x in values]\n",
        "negative": "import math\ndef zscore_sample(values: list[float]) -> list[float]:\n    n = len(values)\n    if n < 2:\n        return [0.0] * n\n    mu = sum(values) / n\n    var = sum((x - mu) ** 2 for x in values) / n\n    sd = math.sqrt(var)\n    return [0.0] * n if sd <= 1e-12 else [(x - mu) / sd for x in values]\n",
        "critique": "Divides variance by n (ddof=0) instead of n-1 (ddof=1), inflating standardized scores.",
        "oracle_harness": "z = zscore_sample([2.0, 4.0, 6.0])\nassert abs(z[0] + 1.0) < 1e-9 and abs(z[1]) < 1e-9 and abs(z[2] - 1.0) < 1e-9\nassert zscore_sample([5.0, 5.0, 5.0]) == [0.0, 0.0, 0.0]\nassert zscore_sample([3.0]) == [0.0]\n"
    },
    {
        "id": "biob2_train_phipson_smyth_p",
        "split": "train",
        "family": "dual_null_stats",
        "source_loop": "Loop 5-10",
        "source_ref": "sim/singlecell_crc_icb_compartments.py::paired_delta_dual_null",
        "prompt": "Write `phipson_smyth_upper_p(obs: float, null_vals: list[float]) -> float` using Python stdlib only: return (1 + count(v >= obs)) / (len(null_vals) + 1) so p is never zero.\n```python\ndef phipson_smyth_upper_p(obs: float, null_vals: list[float]) -> float:\n",
        "positive": "def phipson_smyth_upper_p(obs: float, null_vals: list[float]) -> float:\n    b = len(null_vals)\n    exceed = sum(1 for v in null_vals if v >= obs)\n    return float(1 + exceed) / float(b + 1)\n",
        "negative": "def phipson_smyth_upper_p(obs: float, null_vals: list[float]) -> float:\n    b = len(null_vals)\n    exceed = sum(1 for v in null_vals if v > obs)\n    return float(exceed) / float(b if b > 0 else 1)\n",
        "critique": "Drops the +1 pseudo-count and uses strict '>', producing illegal p=0.0.",
        "oracle_harness": "assert abs(phipson_smyth_upper_p(5.0, [1.0, 2.0, 3.0, 4.0]) - 0.2) < 1e-9\nassert abs(phipson_smyth_upper_p(4.0, [1.0, 2.0, 3.0, 4.0]) - 0.4) < 1e-9\nassert phipson_smyth_upper_p(99.0, [0.0] * 1999) > 0.0\n"
    },
    {
        "id": "biob2_train_sc_atomic_comp",
        "split": "train",
        "family": "single_cell",
        "source_loop": "Loop 9",
        "source_ref": "sim/singlecell_crc_icb_compartments.py::_map_crc_atomic_comp",
        "prompt": "Write `map_crc_compartment(cell_type: str, cell_subtype: str) -> str` using Python stdlib only: map to Epi, CD8, CD4 (CD4+/Tfh/Th17/Treg), OtherT_NK, Myeloid, B, Stromal, or Other.\n```python\ndef map_crc_compartment(cell_type: str, cell_subtype: str) -> str:\n",
        "positive": "def map_crc_compartment(cell_type: str, cell_subtype: str) -> str:\n    cd4 = {'CD4+ T cells', 'T follicular helper cells', 'T helper 17 cells', 'Regulatory T cells'}\n    if cell_type == 'Epithelial cells':\n        return 'Epi'\n    if cell_subtype == 'CD8+ T cells':\n        return 'CD8'\n    if cell_subtype in cd4:\n        return 'CD4'\n    if cell_type == 'T cells':\n        return 'OtherT_NK'\n    return {'Myeloids': 'Myeloid', 'B cells': 'B', 'Stromal cells': 'Stromal'}.get(cell_type, 'Other')\n",
        "negative": "def map_crc_compartment(cell_type: str, cell_subtype: str) -> str:\n    cd4 = {'CD4+ T cells', 'T follicular helper cells', 'T helper 17 cells', 'Regulatory T cells'}\n    if cell_type == 'Epithelial cells':\n        return 'Epi'\n    if cell_type == 'T cells':\n        return 'OtherT_NK'\n    if cell_subtype == 'CD8+ T cells':\n        return 'CD8'\n    if cell_subtype in cd4:\n        return 'CD4'\n    return {'Myeloids': 'Myeloid', 'B cells': 'B', 'Stromal cells': 'Stromal'}.get(cell_type, 'Other')\n",
        "critique": "Checks coarse cell_type=='T cells' before cell_subtype, misrouting all CD8/CD4 cells to OtherT_NK.",
        "oracle_harness": "assert map_crc_compartment('T cells', 'CD8+ T cells') == 'CD8'\nassert map_crc_compartment('T cells', 'T follicular helper cells') == 'CD4'\nassert map_crc_compartment('T cells', 'NK cells') == 'OtherT_NK'\nassert map_crc_compartment('Epithelial cells', 'CMS2') == 'Epi'\nassert map_crc_compartment('Stromal cells', 'Myofibroblasts') == 'Stromal'\n"
    },
    {
        "id": "biob2_train_sparse_tsv_row",
        "split": "train",
        "family": "single_cell",
        "source_loop": "Loop 9",
        "source_ref": "sim/singlecell_crc_icb_compartments.py::parse_sparse_tsv_line",
        "prompt": "Write `parse_sparse_gene_row(line: str, n_cells: int, strip_trailing: bool = False) -> tuple[str, list[tuple[int, float]], bool]` using Python stdlib only: strip CRLF (and optional single trailing tab), validate n_cells columns, skip '0'/'0.00', return (gene, [(col, val)], ok).\n```python\ndef parse_sparse_gene_row(line: str, n_cells: int, strip_trailing: bool = False) -> tuple[str, list[tuple[int, float]], bool]:\n",
        "positive": "def parse_sparse_gene_row(line: str, n_cells: int, strip_trailing: bool = False) -> tuple[str, list[tuple[int, float]], bool]:\n    s = line.rstrip('\\r\\n')\n    if strip_trailing and s.endswith('\\t'):\n        s = s[:-1]\n    parts = s.split('\\t')\n    if len(parts) != n_cells + 1:\n        return parts[0] if parts else '', [], False\n    nz = [(i, float(tok)) for i, tok in enumerate(parts[1:]) if tok not in ('0', '0.00')]\n    return parts[0], [(i, v) for i, v in nz if v != 0.0], True\n",
        "negative": "def parse_sparse_gene_row(line: str, n_cells: int, strip_trailing: bool = False) -> tuple[str, list[tuple[int, float]], bool]:\n    s = line.rstrip('\\r\\n')\n    if strip_trailing and s.endswith('\\t'):\n        s = s[:-1]\n    parts = s.split('\\t')\n    if len(parts) != n_cells + 1:\n        return parts[0] if parts else '', [], False\n    nz = [(i, float(tok)) for i, tok in enumerate(parts[1:]) if not tok.startswith('0')]\n    return parts[0], [(i, v) for i, v in nz if v != 0.0], True\n",
        "critique": "Skips tokens starting with '0', silently dropping all fractional expression values like 0.45.",
        "oracle_harness": "g, nz, ok = parse_sparse_gene_row('CD8A\\t0.00\\t0.45\\t0\\t2.5\\t\\n', 4, True)\nassert ok and g == 'CD8A' and nz == [(1, 0.45), (3, 2.5)]\nassert parse_sparse_gene_row('BAD\\t1\\t2\\n', 3, False)[2] is False\n"
    },
    {
        "id": "biob2_train_tcga_patient_dedup",
        "split": "train",
        "family": "clinical_curation",
        "source_loop": "Loop 10",
        "source_ref": "sim/clinical_pooled_crc_pancancer.py::load_tcga_pancancer_cohort",
        "prompt": "Write `dedup_tcga_barcodes(barcodes: list[str]) -> list[int]` using Python stdlib only: keep one column index per 12-char TCGA patient ID (preferring '-01' over others, preserving ascending index order).\n```python\ndef dedup_tcga_barcodes(barcodes: list[str]) -> list[int]:\n",
        "positive": "def dedup_tcga_barcodes(barcodes: list[str]) -> list[int]:\n    best: dict[str, tuple[int, int]] = {}\n    for idx, sid in enumerate(barcodes):\n        pid = sid[:12]\n        prio = 0 if sid.endswith('-01') else 1\n        if pid not in best or prio < best[pid][0]:\n            best[pid] = (prio, idx)\n    return sorted(idx for _, idx in best.values())\n",
        "negative": "def dedup_tcga_barcodes(barcodes: list[str]) -> list[int]:\n    best: dict[str, tuple[int, int]] = {}\n    for idx, sid in enumerate(barcodes):\n        pid = sid[:12]\n        prio = 1 if sid.endswith('-01') else 0\n        if pid not in best or prio < best[pid][0]:\n            best[pid] = (prio, idx)\n    return sorted(idx for _, idx in best.values())\n",
        "critique": "Inverts priority so metastatic '-06' overrides primary '-01' for duplicate patients.",
        "oracle_harness": "bcs = ['TCGA-ER-A19T-06', 'TCGA-AA-0001-01', 'TCGA-ER-A19T-01']\nassert dedup_tcga_barcodes(bcs) == [1, 2]\n"
    },
    {
        "id": "biob2_train_msi_mantis_call",
        "split": "train",
        "family": "molecular_subtype",
        "source_loop": "Loop 6/7/10",
        "source_ref": "sim/clinical_pooled_crc_pancancer.py::load_tcga_coadread_mss_full",
        "prompt": "Write `call_msi_status(mantis: str, subtype: str) -> bool | None` using Python stdlib only: if mantis numeric: True iff >= 0.4; else True if 'MSI' in subtype, False if subtype in {CIN,GS,POLE} suffixes, else None.\n```python\ndef call_msi_status(mantis: str, subtype: str) -> bool | None:\n",
        "positive": "def call_msi_status(mantis: str, subtype: str) -> bool | None:\n    ms = mantis.strip()\n    if ms not in ('', 'NA'):\n        return float(ms) >= 0.4\n    sub = subtype.strip().upper()\n    if 'MSI' in sub:\n        return True\n    if sub.endswith(('_CIN', '_GS', '_POLE')):\n        return False\n    return None\n",
        "negative": "def call_msi_status(mantis: str, subtype: str) -> bool | None:\n    ms = mantis.strip()\n    if ms not in ('', 'NA'):\n        return float(ms) > 0.4\n    sub = subtype.strip().upper()\n    if 'MSI' in sub:\n        return True\n    if sub.endswith(('_CIN', '_GS', '_POLE')):\n        return None\n    return False\n",
        "critique": "Uses strict '>' at 0.4 boundary and swaps False/None for unknown vs non-MSI subtypes.",
        "oracle_harness": "assert call_msi_status('0.40', '') is True\nassert call_msi_status('0.32', 'COAD_MSI') is False\nassert call_msi_status('NA', 'COAD_MSI') is True\nassert call_msi_status('', 'READ_CIN') is False\nassert call_msi_status('NA', '') is None\n"
    },
    {
        "id": "biob2_train_b2m_low_tertile",
        "split": "train",
        "family": "biomarker_strata",
        "source_loop": "Loop 8",
        "source_ref": "sim/icb_treated_b2m_cd40_response.py",
        "prompt": "Write `bottom_tertile_indices(values: list[float]) -> list[int]` using Python stdlib only: return ascending indices of the k = max(1, len(values) // 3) lowest values (tie-break by smaller index); [] if empty.\n```python\ndef bottom_tertile_indices(values: list[float]) -> list[int]:\n",
        "positive": "def bottom_tertile_indices(values: list[float]) -> list[int]:\n    n = len(values)\n    if n == 0:\n        return []\n    k = max(1, n // 3)\n    order = sorted(range(n), key=lambda i: (values[i], i))\n    return sorted(order[:k])\n",
        "negative": "def bottom_tertile_indices(values: list[float]) -> list[int]:\n    n = len(values)\n    if n == 0:\n        return []\n    k = max(1, n // 3)\n    order = sorted(range(n), key=lambda i: (values[i], i), reverse=True)\n    return sorted(order[:k])\n",
        "critique": "Sorts descending, selecting B2M-high patients instead of the bottom-third B2M-low stratum.",
        "oracle_harness": "assert bottom_tertile_indices([5.0, 1.0, 4.0, 2.0, 9.0, 3.0]) == [1, 3]\nassert bottom_tertile_indices([3.0, 1.0]) == [1]\nassert bottom_tertile_indices([]) == []\n"
    },
    {
        "id": "biob2_train_oncograph_leak_check",
        "split": "train",
        "family": "provenance_audit",
        "source_loop": "Loop 5-10",
        "source_ref": "ontology/oncograph.py",
        "prompt": "Write `check_population_leak(train_pops: list[str], test_pops: list[str], overlaps: dict[tuple[str, str], str]) -> str` using Python stdlib only: return 'error' if any pair matches or is labeled 'same'/'partial', 'warn' if any pair lacks a record, else 'ok'.\n```python\ndef check_population_leak(train_pops: list[str], test_pops: list[str], overlaps: dict[tuple[str, str], str]) -> str:\n",
        "positive": "def check_population_leak(train_pops: list[str], test_pops: list[str], overlaps: dict[tuple[str, str], str]) -> str:\n    status = 'ok'\n    for a in train_pops:\n        for b in test_pops:\n            if a == b:\n                return 'error'\n            rel = overlaps.get((a, b)) or overlaps.get((b, a))\n            if rel in ('same', 'partial'):\n                return 'error'\n            if rel != 'none_known':\n                status = 'warn'\n    return status\n",
        "negative": "def check_population_leak(train_pops: list[str], test_pops: list[str], overlaps: dict[tuple[str, str], str]) -> str:\n    status = 'ok'\n    for a in train_pops:\n        for b in test_pops:\n            rel = overlaps.get((a, b)) or overlaps.get((b, a))\n            if rel in ('same', 'partial'):\n                return 'error'\n            if rel != 'none_known':\n                status = 'warn'\n    return status\n",
        "critique": "Omits identical-population check (a == b), downgrading direct self-leakage to 'warn'.",
        "oracle_harness": "assert check_population_leak(['p1'], ['p1'], {}) == 'error'\nassert check_population_leak(['p1'], ['p2'], {('p2', 'p1'): 'partial'}) == 'error'\nassert check_population_leak(['p1'], ['p2'], {}) == 'warn'\nassert check_population_leak(['p1'], ['p2'], {('p1', 'p2'): 'none_known'}) == 'ok'\n"
    },
    {
        "id": "biob2_val_average_ranks",
        "split": "validation",
        "family": "rank_stats",
        "source_loop": "Loop 5-10",
        "source_ref": "sim/singlecell_crc_icb_compartments.py::auroc_score",
        "prompt": "Write `average_ranks(values: list[float]) -> list[float]` using Python stdlib only: return 1-based midranks with ties assigned their arithmetic mean rank.\n```python\ndef average_ranks(values: list[float]) -> list[float]:\n",
        "positive": "def average_ranks(values: list[float]) -> list[float]:\n    n = len(values)\n    order = sorted(range(n), key=lambda i: values[i])\n    ranks = [0.0] * n\n    i = 0\n    while i < n:\n        j = i\n        while j + 1 < n and values[order[j + 1]] == values[order[i]]:\n            j += 1\n        mid = 0.5 * (i + j) + 1.0\n        for k in range(i, j + 1):\n            ranks[order[k]] = mid\n        i = j + 1\n    return ranks\n",
        "negative": "def average_ranks(values: list[float]) -> list[float]:\n    n = len(values)\n    order = sorted(range(n), key=lambda i: values[i])\n    ranks = [0.0] * n\n    i = 0\n    while i < n:\n        j = i\n        while j + 1 < n and values[order[j + 1]] == values[order[i]]:\n            j += 1\n        mid = float(i + 1)\n        for k in range(i, j + 1):\n            ranks[order[k]] = mid\n        i = j + 1\n    return ranks\n",
        "critique": "Assigns competition min-rank (i+1) instead of averaged midrank on ties.",
        "oracle_harness": "assert average_ranks([10, 20, 20, 30]) == [1.0, 2.5, 2.5, 4.0]\nassert average_ranks([5, 5, 5]) == [2.0, 2.0, 2.0]\nassert average_ranks([3, 1, 2]) == [3.0, 1.0, 2.0]\n"
    },
    {
        "id": "biob2_val_auroc_mann_whitney",
        "split": "validation",
        "family": "classification_metrics",
        "source_loop": "Loop 5-9",
        "source_ref": "sim/singlecell_crc_icb_compartments.py::auroc_score",
        "prompt": "Write `auroc_mann_whitney(scores: list[float], labels: list[int]) -> float` using Python stdlib only: return tie-aware AUROC (0.5 credit for tied scores); return float('nan') if only one class is present.\n```python\ndef auroc_mann_whitney(scores: list[float], labels: list[int]) -> float:\n",
        "positive": "def auroc_mann_whitney(scores: list[float], labels: list[int]) -> float:\n    pos = [s for s, y in zip(scores, labels) if y == 1]\n    neg = [s for s, y in zip(scores, labels) if y == 0]\n    if not pos or not neg:\n        return float('nan')\n    wins = 0.0\n    for p in pos:\n        for q in neg:\n            wins += 1.0 if p > q else (0.5 if p == q else 0.0)\n    return wins / (len(pos) * len(neg))\n",
        "negative": "def auroc_mann_whitney(scores: list[float], labels: list[int]) -> float:\n    pos = [s for s, y in zip(scores, labels) if y == 1]\n    neg = [s for s, y in zip(scores, labels) if y == 0]\n    if not pos or not neg:\n        return float('nan')\n    wins = 0.0\n    for p in pos:\n        for q in neg:\n            wins += 1.0 if p >= q else 0.0\n    return wins / (len(pos) * len(neg))\n",
        "critique": "Awards full 1.0 credit on tied scores (p >= q), inflating constant-score AUROC to 1.0.",
        "oracle_harness": "import math\nassert abs(auroc_mann_whitney([0.5, 0.5, 0.5, 0.5], [0, 0, 1, 1]) - 0.5) < 1e-9\nassert abs(auroc_mann_whitney([0.1, 0.4, 0.4, 0.9], [0, 0, 1, 1]) - 0.875) < 1e-9\nassert math.isnan(auroc_mann_whitney([1.0, 2.0], [1, 1]))\n"
    },
    {
        "id": "biob2_val_auroc_trapezoid",
        "split": "validation",
        "family": "classification_metrics",
        "source_loop": "Loop 5-10",
        "source_ref": "sim/cross_cohort_crc_wnt_cyt.py",
        "prompt": "Write `auroc_trapezoid(scores: list[float], labels: list[int]) -> float` using Python stdlib only: group tied descending thresholds, compute (FPR, TPR) points from (0,0), and integrate by trapezoids.\n```python\ndef auroc_trapezoid(scores: list[float], labels: list[int]) -> float:\n",
        "positive": "def auroc_trapezoid(scores: list[float], labels: list[int]) -> float:\n    n1 = sum(1 for y in labels if y == 1)\n    n0 = sum(1 for y in labels if y == 0)\n    if n1 == 0 or n0 == 0:\n        return float('nan')\n    pairs = sorted(zip(scores, labels), key=lambda x: -x[0])\n    tp = fp = prev_fpr = prev_tpr = auc = i = 0.0\n    idx = 0\n    while idx < len(pairs):\n        thr = pairs[idx][0]\n        while idx < len(pairs) and pairs[idx][0] == thr:\n            tp += 1.0 if pairs[idx][1] == 1 else 0.0\n            fp += 1.0 if pairs[idx][1] == 0 else 0.0\n            idx += 1\n        fpr, tpr = fp / n0, tp / n1\n        auc += (fpr - prev_fpr) * 0.5 * (tpr + prev_tpr)\n        prev_fpr, prev_tpr = fpr, tpr\n    return auc\n",
        "negative": "def auroc_trapezoid(scores: list[float], labels: list[int]) -> float:\n    n1 = sum(1 for y in labels if y == 1)\n    n0 = sum(1 for y in labels if y == 0)\n    if n1 == 0 or n0 == 0:\n        return float('nan')\n    pairs = sorted(zip(scores, labels), key=lambda x: -x[0])\n    tp = fp = prev_fpr = prev_tpr = auc = i = 0.0\n    idx = 0\n    while idx < len(pairs):\n        thr = pairs[idx][0]\n        while idx < len(pairs) and pairs[idx][0] == thr:\n            tp += 1.0 if pairs[idx][1] == 1 else 0.0\n            fp += 1.0 if pairs[idx][1] == 0 else 0.0\n            idx += 1\n        fpr, tpr = fp / n0, tp / n1\n        auc += (fpr - prev_fpr) * tpr\n        prev_fpr, prev_tpr = fpr, tpr\n    return auc\n",
        "critique": "Uses right-rectangle area (dFPR * tpr) instead of trapezoidal average, inflating tied AUROC.",
        "oracle_harness": "assert abs(auroc_trapezoid([0.5, 0.5, 0.5, 0.5], [0, 0, 1, 1]) - 0.5) < 1e-12\nassert abs(auroc_trapezoid([0.1, 0.4, 0.4, 0.9], [0, 0, 1, 1]) - 0.875) < 1e-12\n"
    },
    {
        "id": "biob2_val_random_panel_null_share",
        "split": "validation",
        "family": "dual_null_stats",
        "source_loop": "Loop 5/7",
        "source_ref": "sim/crc_rnaseq_crossplatform_stroma.py",
        "prompt": "Write `random_panel_null_share_pct(obs_auroc: float, null_mean_auroc: float) -> float | None` using Python stdlib only: return 100.0 * (null_mean_auroc - 0.5) / (obs_auroc - 0.5), or None if |obs_auroc - 0.5| <= 1e-12.\n```python\ndef random_panel_null_share_pct(obs_auroc: float, null_mean_auroc: float) -> float | None:\n",
        "positive": "def random_panel_null_share_pct(obs_auroc: float, null_mean_auroc: float) -> float | None:\n    denom = obs_auroc - 0.5\n    if abs(denom) <= 1e-12:\n        return None\n    return 100.0 * (null_mean_auroc - 0.5) / denom\n",
        "negative": "def random_panel_null_share_pct(obs_auroc: float, null_mean_auroc: float) -> float | None:\n    denom = obs_auroc\n    if abs(denom) <= 1e-12:\n        return None\n    return 100.0 * null_mean_auroc / denom\n",
        "critique": "Omits subtracting the 0.5 chance baseline, reporting ~51% instead of -10% null share.",
        "oracle_harness": "assert abs(random_panel_null_share_pct(0.9, 0.46) - (-10.0)) < 1e-9\nassert abs(random_panel_null_share_pct(0.7, 0.6) - 50.0) < 1e-9\nassert random_panel_null_share_pct(0.5, 0.48) is None\n"
    },
    {
        "id": "biob2_val_cell_weighted_pseudobulk",
        "split": "validation",
        "family": "single_cell",
        "source_loop": "Loop 9",
        "source_ref": "sim/singlecell_crc_icb_compartments.py::build_crc_compartment_matrix",
        "prompt": "Write `cell_weighted_mean(buckets: list[tuple[float, int]], min_cells: int = 1) -> float | None` using Python stdlib only: given (sum_expr, n_cells) buckets, return sum(sum_expr)/sum(n_cells), or None if total cells < min_cells.\n```python\ndef cell_weighted_mean(buckets: list[tuple[float, int]], min_cells: int = 1) -> float | None:\n",
        "positive": "def cell_weighted_mean(buckets: list[tuple[float, int]], min_cells: int = 1) -> float | None:\n    tot_cells = sum(n for _, n in buckets if n > 0)\n    if tot_cells < min_cells:\n        return None\n    tot_sum = sum(s for s, n in buckets if n > 0)\n    return float(tot_sum) / float(tot_cells)\n",
        "negative": "def cell_weighted_mean(buckets: list[tuple[float, int]], min_cells: int = 1) -> float | None:\n    tot_cells = sum(n for _, n in buckets if n > 0)\n    if tot_cells < min_cells:\n        return None\n    means = [float(s) / float(n) for s, n in buckets if n > 0]\n    return sum(means) / float(len(means))\n",
        "critique": "Takes unweighted average of bucket means instead of cell-count-weighted union mean.",
        "oracle_harness": "assert abs(cell_weighted_mean([(20.0, 10), (120.0, 30)], 15) - 3.5) < 1e-9\nassert cell_weighted_mean([(20.0, 10)], 15) is None\n"
    },
    {
        "id": "biob2_val_matched_expr_pool",
        "split": "validation",
        "family": "dual_null_stats",
        "source_loop": "Loop 5-10",
        "source_ref": "sim/singlecell_crc_icb_compartments.py::build_matched_pools",
        "prompt": "Write `matched_gene_pool(gene_means: dict[str, float], target_val: float, exclude: set[str], k: int) -> list[str]` using Python stdlib only: return k nearest genes not in exclude sorted by (abs(mean - target_val), gene_name).\n```python\ndef matched_gene_pool(gene_means: dict[str, float], target_val: float, exclude: set[str], k: int) -> list[str]:\n",
        "positive": "def matched_gene_pool(gene_means: dict[str, float], target_val: float, exclude: set[str], k: int) -> list[str]:\n    cands = [g for g in gene_means if g not in exclude]\n    cands.sort(key=lambda g: (abs(gene_means[g] - target_val), g))\n    return cands[:k]\n",
        "negative": "def matched_gene_pool(gene_means: dict[str, float], target_val: float, exclude: set[str], k: int) -> list[str]:\n    cands = list(gene_means.keys())\n    cands.sort(key=lambda g: (abs(gene_means[g] - target_val), g))\n    return cands[:k]\n",
        "critique": "Forgets to exclude target genes, leaking target genes directly into the random-panel null.",
        "oracle_harness": "gm = {'CD8A': 5.0, 'G1': 5.1, 'G2': 4.8, 'G3': 9.0, 'G4': 4.9}\nassert matched_gene_pool(gm, 5.0, {'CD8A'}, 2) == ['G1', 'G4']\n"
    },
    {
        "id": "biob2_val_maf_nonsilent_drivers",
        "split": "validation",
        "family": "genomics_maf",
        "source_loop": "Loop 8/10",
        "source_ref": "sim/clinical_pooled_crc_pancancer.py::parse_maf_drivers",
        "prompt": "Write `nonsilent_driver_patients(rows: list[tuple[str, str, str]], driver_gene: str) -> list[str]` using Python stdlib only: from (gene, variant_class, barcode) rows, return sorted unique 12-char patient IDs for driver_gene excluding Silent/Intron/3'UTR/5'UTR/3'Flank/5'Flank/IGR/RNA.\n```python\ndef nonsilent_driver_patients(rows: list[tuple[str, str, str]], driver_gene: str) -> list[str]:\n",
        "positive": "def nonsilent_driver_patients(rows: list[tuple[str, str, str]], driver_gene: str) -> list[str]:\n    silent = {'Silent', 'Intron', \"3'UTR\", \"5'UTR\", \"3'Flank\", \"5'Flank\", 'IGR', 'RNA'}\n    hits = {bc[:12] for g, vc, bc in rows if g == driver_gene and vc not in silent}\n    return sorted(hits)\n",
        "negative": "def nonsilent_driver_patients(rows: list[tuple[str, str, str]], driver_gene: str) -> list[str]:\n    silent = {'Intron', \"3'UTR\", \"5'UTR\", \"3'Flank\", \"5'Flank\", 'IGR', 'RNA'}\n    hits = {bc[:12] for g, vc, bc in rows if g == driver_gene and vc not in silent}\n    return sorted(hits)\n",
        "critique": "Omits 'Silent' from the excluded MAF classes, mislabeling synonymous variants as driver mutations.",
        "oracle_harness": "rows = [('KRAS', 'Missense_Mutation', 'TCGA-AA-0001-01'), ('KRAS', 'Silent', 'TCGA-AA-0002-01'), ('KRAS', 'Missense_Mutation', 'TCGA-AA-0001-06'), ('BRAF', 'Missense_Mutation', 'TCGA-AA-0003-01')]\nassert nonsilent_driver_patients(rows, 'KRAS') == ['TCGA-AA-0001']\n"
    },
    {
        "id": "biob2_val_meta_fixed_effect",
        "split": "validation",
        "family": "meta_analysis",
        "source_loop": "Loop 10",
        "source_ref": "sim/clinical_pooled_crc_pancancer.py::meta_analyze_log_hr",
        "prompt": "Write `meta_fixed_effect(betas: list[float], ses: list[float]) -> tuple[float, float]` using Python stdlib only: compute w_i = 1/se_i**2, beta_fe = sum(w*b)/sum(w), se_fe = 1/sqrt(sum(w)).\n```python\ndef meta_fixed_effect(betas: list[float], ses: list[float]) -> tuple[float, float]:\n",
        "positive": "import math\ndef meta_fixed_effect(betas: list[float], ses: list[float]) -> tuple[float, float]:\n    ws = [1.0 / (s * s) for s in ses]\n    sw = sum(ws)\n    b_fe = sum(w * b for w, b in zip(ws, betas)) / sw\n    return b_fe, math.sqrt(1.0 / sw)\n",
        "negative": "import math\ndef meta_fixed_effect(betas: list[float], ses: list[float]) -> tuple[float, float]:\n    ws = [1.0 / s for s in ses]\n    sw = sum(ws)\n    b_fe = sum(w * b for w, b in zip(ws, betas)) / sw\n    return b_fe, math.sqrt(1.0 / sw)\n",
        "critique": "Weights by 1/SE instead of inverse variance 1/SE**2, distorting both pooled estimate and SE.",
        "oracle_harness": "b, se = meta_fixed_effect([0.0, 1.0], [0.5, 1.0])\nassert abs(b - 0.8 * 0.0 - 0.2 * 1.0) < 1e-9\nassert abs(se - (1.0 / 5.0) ** 0.5) < 1e-9\n"
    },
    {
        "id": "biob2_val_cochran_q_i2",
        "split": "validation",
        "family": "meta_analysis",
        "source_loop": "Loop 10",
        "source_ref": "sim/clinical_pooled_crc_pancancer.py::meta_analyze_log_hr",
        "prompt": "Write `cochran_q_and_i2(betas: list[float], ses: list[float]) -> tuple[float, float]` using Python stdlib only: return (Q, I2_pct) where I2_pct = max(0.0, (Q - (k - 1)) / Q) * 100.0 (0.0 if k <= 1 or Q <= 0).\n```python\ndef cochran_q_and_i2(betas: list[float], ses: list[float]) -> tuple[float, float]:\n",
        "positive": "def cochran_q_and_i2(betas: list[float], ses: list[float]) -> tuple[float, float]:\n    k = len(betas)\n    if k <= 1:\n        return 0.0, 0.0\n    ws = [1.0 / (s * s) for s in ses]\n    b_fe = sum(w * b for w, b in zip(ws, betas)) / sum(ws)\n    q = sum(w * (b - b_fe) ** 2 for w, b in zip(ws, betas))\n    i2 = max(0.0, (q - (k - 1)) / q) * 100.0 if q > 0.0 else 0.0\n    return q, i2\n",
        "negative": "def cochran_q_and_i2(betas: list[float], ses: list[float]) -> tuple[float, float]:\n    k = len(betas)\n    if k <= 1:\n        return 0.0, 0.0\n    ws = [1.0 / (s * s) for s in ses]\n    b_fe = sum(w * b for w, b in zip(ws, betas)) / sum(ws)\n    q = sum(w * (b - b_fe) ** 2 for w, b in zip(ws, betas))\n    i2 = max(0.0, (q - k) / q) * 100.0 if q > 0.0 else 0.0\n    return q, i2\n",
        "critique": "Uses k instead of k-1 degrees of freedom in Higgins I^2 numerator.",
        "oracle_harness": "q0, i20 = cochran_q_and_i2([-0.2, -0.2, -0.2], [0.1, 0.1, 0.1])\nassert abs(q0) < 1e-9 and abs(i20) < 1e-9\nq1, i21 = cochran_q_and_i2([-0.5, 0.0, 0.5], [0.1, 0.1, 0.1])\nassert abs(q1 - 50.0) < 1e-6 and abs(i21 - 96.0) < 1e-6\n"
    },
    {
        "id": "biob2_val_paired_sign_flip_stat",
        "split": "validation",
        "family": "dual_null_stats",
        "source_loop": "Loop 8/9",
        "source_ref": "sim/singlecell_crc_icb_compartments.py::paired_delta_dual_null",
        "prompt": "Write `paired_sign_flip_p(a: list[float], b: list[float], sign_rows: list[list[int]]) -> tuple[float, float]` using Python stdlib only: compute obs = mean(a_i - b_i) and p = (1 + count(mean(s_i * d_i) >= obs)) / (len(sign_rows) + 1).\n```python\ndef paired_sign_flip_p(a: list[float], b: list[float], sign_rows: list[list[int]]) -> tuple[float, float]:\n",
        "positive": "def paired_sign_flip_p(a: list[float], b: list[float], sign_rows: list[list[int]]) -> tuple[float, float]:\n    diffs = [x - y for x, y in zip(a, b)]\n    n = len(diffs)\n    obs = sum(diffs) / n\n    ge = 0\n    for srow in sign_rows:\n        if sum(s * d for s, d in zip(srow, diffs)) / n >= obs:\n            ge += 1\n    return obs, (1.0 + ge) / (len(sign_rows) + 1.0)\n",
        "negative": "def paired_sign_flip_p(a: list[float], b: list[float], sign_rows: list[list[int]]) -> tuple[float, float]:\n    diffs = [x - y for x, y in zip(a, b)]\n    n = len(diffs)\n    obs = sum(diffs) / n\n    ge = 0\n    for srow in sign_rows:\n        if abs(sum(s * d for s, d in zip(srow, diffs)) / n) >= obs:\n            ge += 1\n    return obs, (1.0 + ge) / (len(sign_rows) + 1.0)\n",
        "critique": "Wraps null statistic in abs(), turning a pre-registered one-sided directional test two-sided.",
        "oracle_harness": "signs = [[1, 1], [1, -1], [-1, 1], [-1, -1]]\nobs, p = paired_sign_flip_p([2.0, 4.0], [1.0, 1.0], signs)\nassert abs(obs - 2.0) < 1e-9 and abs(p - 0.4) < 1e-9\n"
    },
    {
        "id": "biob2_val_spearman_constant_guard",
        "split": "validation",
        "family": "rank_stats",
        "source_loop": "Loop 5/9",
        "source_ref": "sim/singlecell_crc_icb_compartments.py::spearman_r",
        "prompt": "Write `spearman_corr(x: list[float], y: list[float]) -> float` using Python stdlib only: compute tie-averaged Spearman rho; return 0.0 if len < 3 or either vector has zero variance.\n```python\ndef spearman_corr(x: list[float], y: list[float]) -> float:\n",
        "positive": "import math\ndef spearman_corr(x: list[float], y: list[float]) -> float:\n    n = len(x)\n    if n < 3:\n        return 0.0\n    def _rk(v):\n        ord_i = sorted(range(n), key=lambda i: v[i])\n        out, i = [0.0] * n, 0\n        while i < n:\n            j = i\n            while j + 1 < n and v[ord_i[j + 1]] == v[ord_i[i]]:\n                j += 1\n            m = 0.5 * (i + j) + 1.0\n            for k in range(i, j + 1):\n                out[ord_i[k]] = m\n            i = j + 1\n        return out\n    rx, ry = _rk(x), _rk(y)\n    mx, my = sum(rx) / n, sum(ry) / n\n    vx = sum((a - mx) ** 2 for a in rx)\n    vy = sum((b - my) ** 2 for b in ry)\n    return 0.0 if vx <= 1e-12 or vy <= 1e-12 else sum((a - mx) * (b - my) for a, b in zip(rx, ry)) / math.sqrt(vx * vy)\n",
        "negative": "import math\ndef spearman_corr(x: list[float], y: list[float]) -> float:\n    n = len(x)\n    if n < 3:\n        return 0.0\n    def _rk(v):\n        ord_i = sorted(range(n), key=lambda i: v[i])\n        out, i = [0.0] * n, 0\n        while i < n:\n            j = i\n            while j + 1 < n and v[ord_i[j + 1]] == v[ord_i[i]]:\n                j += 1\n            m = float(i + 1)\n            for k in range(i, j + 1):\n                out[ord_i[k]] = m\n            i = j + 1\n        return out\n    rx, ry = _rk(x), _rk(y)\n    mx, my = sum(rx) / n, sum(ry) / n\n    vx = sum((a - mx) ** 2 for a in rx)\n    vy = sum((b - my) ** 2 for b in ry)\n    return 0.0 if vx <= 1e-12 or vy <= 1e-12 else sum((a - mx) * (b - my) for a, b in zip(rx, ry)) / math.sqrt(vx * vy)\n",
        "critique": "Uses min-rank instead of midrank inside Spearman correlation, breaking tied observations.",
        "oracle_harness": "assert abs(spearman_corr([1, 2, 100, 1000], [1, 2, 3, 4]) - 1.0) < 1e-9\nassert spearman_corr([1, 1, 1], [1, 2, 3]) == 0.0\nr = spearman_corr([1, 2, 2, 4], [2, 1, 3, 4])\nassert abs(r - 3.0 / (22.5 ** 0.5)) < 1e-9\n"
    },
    {
        "id": "biob2_val_harrell_c_index",
        "split": "validation",
        "family": "survival_analysis",
        "source_loop": "Loop 6/10",
        "source_ref": "sim/pmmr_crc_rfs_prognostic.py::harrell_c_index",
        "prompt": "Write `harrell_c_index(risk: list[float], times: list[float], events: list[int]) -> float` using Python stdlib only: over comparable pairs (t_i < t_j and e_i == 1), score 1.0 if risk_i > risk_j and 0.5 on ties.\n```python\ndef harrell_c_index(risk: list[float], times: list[float], events: list[int]) -> float:\n",
        "positive": "def harrell_c_index(risk: list[float], times: list[float], events: list[int]) -> float:\n    n = len(risk)\n    conc = comp = 0.0\n    for i in range(n):\n        if events[i] != 1:\n            continue\n        for j in range(n):\n            if times[i] < times[j]:\n                comp += 1.0\n                conc += 1.0 if risk[i] > risk[j] else (0.5 if risk[i] == risk[j] else 0.0)\n    return float('nan') if comp == 0.0 else conc / comp\n",
        "negative": "def harrell_c_index(risk: list[float], times: list[float], events: list[int]) -> float:\n    n = len(risk)\n    conc = comp = 0.0\n    for i in range(n):\n        for j in range(n):\n            if times[i] < times[j]:\n                comp += 1.0\n                conc += 1.0 if risk[i] > risk[j] else (0.5 if risk[i] == risk[j] else 0.0)\n    return float('nan') if comp == 0.0 else conc / comp\n",
        "critique": "Ignores censoring indicator (events[i] != 1), counting censored earlier times as events.",
        "oracle_harness": "c = harrell_c_index([0.1, 0.9, 0.2], [1.0, 2.0, 5.0], [0, 1, 0])\nassert abs(c - 1.0) < 1e-9\nc2 = harrell_c_index([0.5, 0.5], [1.0, 2.0], [1, 1])\nassert abs(c2 - 0.5) < 1e-9\n"
    },
    {
        "id": "biob2_test_breslow_partial_ll",
        "split": "test_ext",
        "family": "survival_analysis",
        "source_loop": "Loop 6/8/10",
        "source_ref": "sim/clinical_pooled_crc_pancancer.py::fit_cox_breslow",
        "prompt": "Write `breslow_partial_ll(eta: list[float], times: list[float], events: list[int]) -> float` using Python stdlib only: sum eta_i - log(sum_{j: t_j >= t_i} exp(eta_j)) over all i with events[i] == 1.\n```python\ndef breslow_partial_ll(eta: list[float], times: list[float], events: list[int]) -> float:\n",
        "positive": "import math\ndef breslow_partial_ll(eta: list[float], times: list[float], events: list[int]) -> float:\n    ws = [math.exp(e) for e in eta]\n    ll = 0.0\n    for i, ev in enumerate(events):\n        if ev == 1:\n            s0 = sum(ws[j] for j in range(len(times)) if times[j] >= times[i])\n            ll += eta[i] - math.log(s0)\n    return ll\n",
        "negative": "import math\ndef breslow_partial_ll(eta: list[float], times: list[float], events: list[int]) -> float:\n    ws = [math.exp(e) for e in eta]\n    ll = 0.0\n    for i, ev in enumerate(events):\n        if ev == 1:\n            s0 = sum(ws[j] for j in range(len(times)) if times[j] > times[i] or j == i)\n            ll += eta[i] - math.log(s0)\n    return ll\n",
        "critique": "Drops tied simultaneous events (times[j] == times[i]) from the Breslow risk set.",
        "oracle_harness": "import math\nll = breslow_partial_ll([0.0, 0.0, 0.0], [2.0, 2.0, 5.0], [1, 1, 0])\nassert abs(ll - (-2.0 * math.log(3.0))) < 1e-9\n"
    },
    {
        "id": "biob2_test_breslow_baseline_hazard",
        "split": "test_ext",
        "family": "survival_analysis",
        "source_loop": "Loop 6/10",
        "source_ref": "sim/clinical_pooled_crc_pancancer.py::fit_cox_breslow",
        "prompt": "Write `breslow_cum_hazard(t_eval: float, eta: list[float], times: list[float], events: list[int]) -> float` using Python stdlib only: sum d_u / sum_{j: t_j >= u} exp(eta_j) over unique event times u <= t_eval.\n```python\ndef breslow_cum_hazard(t_eval: float, eta: list[float], times: list[float], events: list[int]) -> float:\n",
        "positive": "import math\ndef breslow_cum_hazard(t_eval: float, eta: list[float], times: list[float], events: list[int]) -> float:\n    ws = [math.exp(e) for e in eta]\n    u_times = sorted({t for t, ev in zip(times, events) if ev == 1 and t <= t_eval})\n    h0 = 0.0\n    for u in u_times:\n        d_u = sum(1 for t, ev in zip(times, events) if ev == 1 and t == u)\n        s0 = sum(w for t, w in zip(times, ws) if t >= u)\n        h0 += d_u / s0\n    return h0\n",
        "negative": "import math\ndef breslow_cum_hazard(t_eval: float, eta: list[float], times: list[float], events: list[int]) -> float:\n    ws = [math.exp(e) for e in eta]\n    u_times = sorted({t for t, ev in zip(times, events) if ev == 1 and t < t_eval})\n    h0 = 0.0\n    for u in u_times:\n        d_u = sum(1 for t, ev in zip(times, events) if ev == 1 and t == u)\n        s0 = sum(w for t, w in zip(times, ws) if t >= u)\n        h0 += d_u / s0\n    return h0\n",
        "critique": "Uses strict u < t_eval, missing the baseline hazard jump exactly at t_eval.",
        "oracle_harness": "h = breslow_cum_hazard(2.0, [0.0, 0.0, 0.0], [1.0, 2.0, 3.0], [1, 1, 0])\nassert abs(h - (1.0 / 3.0 + 1.0 / 2.0)) < 1e-9\n"
    },
    {
        "id": "biob2_test_cox_score_null_stat",
        "split": "test_ext",
        "family": "survival_analysis",
        "source_loop": "Loop 10",
        "source_ref": "sim/clinical_pooled_crc_pancancer.py::cox_score_uv_batch",
        "prompt": "Write `cox_null_score_uvz(x: list[float], times: list[float], events: list[int]) -> tuple[float, float, float]` using Python stdlib only: at beta=0, return (U, I, z = U / sqrt(I)) summing over events i with risk set {j: t_j >= t_i}.\n```python\ndef cox_null_score_uvz(x: list[float], times: list[float], events: list[int]) -> tuple[float, float, float]:\n",
        "positive": "import math\ndef cox_null_score_uvz(x: list[float], times: list[float], events: list[int]) -> tuple[float, float, float]:\n    u_tot = info = 0.0\n    for i, ev in enumerate(events):\n        if ev != 1:\n            continue\n        rs = [x[j] for j in range(len(x)) if times[j] >= times[i]]\n        mu = sum(rs) / len(rs)\n        u_tot += x[i] - mu\n        info += sum((v - mu) ** 2 for v in rs) / len(rs)\n    z = u_tot / math.sqrt(info) if info > 1e-12 else 0.0\n    return u_tot, info, z\n",
        "negative": "import math\ndef cox_null_score_uvz(x: list[float], times: list[float], events: list[int]) -> tuple[float, float, float]:\n    u_tot = info = 0.0\n    for i, ev in enumerate(events):\n        if ev != 1:\n            continue\n        rs = [x[j] for j in range(len(x)) if times[j] >= times[i]]\n        mu = sum(rs) / len(rs)\n        u_tot += x[i] - mu\n        info += sum((v - mu) ** 2 for v in rs) / len(rs)\n    z = u_tot / info if info > 1e-12 else 0.0\n    return u_tot, info, z\n",
        "critique": "Divides Rao score U by information I (one-step beta) instead of sqrt(I) (z-statistic).",
        "oracle_harness": "import math\nu, info, z = cox_null_score_uvz([1.0, 0.0, 0.0], [1.0, 2.0, 3.0], [1, 0, 0])\nassert abs(u - 2.0 / 3.0) < 1e-9 and abs(info - 2.0 / 9.0) < 1e-9\nassert abs(z - math.sqrt(2.0)) < 1e-9\n"
    },
    {
        "id": "biob2_test_stratified_score_pool",
        "split": "test_ext",
        "family": "meta_analysis",
        "source_loop": "Loop 10",
        "source_ref": "sim/clinical_pooled_crc_pancancer.py::evaluate_pooled_panel",
        "prompt": "Write `stratified_score_z(uv_pairs: list[tuple[float, float]]) -> float` using Python stdlib only: return sum(U_k) / sqrt(sum(V_k)), or 0.0 if sum(V_k) <= 1e-12.\n```python\ndef stratified_score_z(uv_pairs: list[tuple[float, float]]) -> float:\n",
        "positive": "import math\ndef stratified_score_z(uv_pairs: list[tuple[float, float]]) -> float:\n    tot_u = sum(u for u, _ in uv_pairs)\n    tot_v = sum(v for _, v in uv_pairs)\n    return tot_u / math.sqrt(tot_v) if tot_v > 1e-12 else 0.0\n",
        "negative": "import math\ndef stratified_score_z(uv_pairs: list[tuple[float, float]]) -> float:\n    zs = [u / math.sqrt(v) for u, v in uv_pairs if v > 1e-12]\n    return sum(zs) / len(zs) if zs else 0.0\n",
        "critique": "Takes mean of individual z_k instead of sum(U_k)/sqrt(sum(V_k)), throwing away pooled power.",
        "oracle_harness": "assert abs(stratified_score_z([(-2.0, 4.0), (-2.0, 4.0), (-4.0, 8.0)]) - (-2.0)) < 1e-9\nassert stratified_score_z([(0.0, 0.0)]) == 0.0\n"
    },
    {
        "id": "biob2_test_dersimonian_laird_re",
        "split": "test_ext",
        "family": "meta_analysis",
        "source_loop": "Loop 10",
        "source_ref": "sim/clinical_pooled_crc_pancancer.py::meta_analyze_log_hr",
        "prompt": "Write `meta_random_effects_dl(betas: list[float], ses: list[float]) -> tuple[float, float, float]` using Python stdlib only: compute tau2 = max(0, (Q - (k-1)) / (sw - sum(w^2)/sw)) and w*_i = 1 / (se_i**2 + tau2).\n```python\ndef meta_random_effects_dl(betas: list[float], ses: list[float]) -> tuple[float, float, float]:\n",
        "positive": "import math\ndef meta_random_effects_dl(betas: list[float], ses: list[float]) -> tuple[float, float, float]:\n    k = len(betas)\n    ws = [1.0 / (s * s) for s in ses]\n    sw = sum(ws)\n    b_fe = sum(w * b for w, b in zip(ws, betas)) / sw\n    q = sum(w * (b - b_fe) ** 2 for w, b in zip(ws, betas))\n    c = sw - sum(w * w for w in ws) / sw\n    tau2 = max(0.0, (q - (k - 1)) / c) if (k > 1 and c > 1e-12) else 0.0\n    wr = [1.0 / (s * s + tau2) for s in ses]\n    swr = sum(wr)\n    return sum(w * b for w, b in zip(wr, betas)) / swr, math.sqrt(1.0 / swr), tau2\n",
        "negative": "import math\ndef meta_random_effects_dl(betas: list[float], ses: list[float]) -> tuple[float, float, float]:\n    k = len(betas)\n    ws = [1.0 / (s * s) for s in ses]\n    sw = sum(ws)\n    b_fe = sum(w * b for w, b in zip(ws, betas)) / sw\n    q = sum(w * (b - b_fe) ** 2 for w, b in zip(ws, betas))\n    c = sw - sum(w * w for w in ws) / sw\n    tau2 = max(0.0, (q - (k - 1)) / c) if (k > 1 and c > 1e-12) else 0.0\n    wr = [1.0 / ((s + tau2) ** 2) for s in ses]\n    swr = sum(wr)\n    return sum(w * b for w, b in zip(wr, betas)) / swr, math.sqrt(1.0 / swr), tau2\n",
        "critique": "Adds tau2 to SE before squaring ((se+tau2)**2) instead of variance scale (se**2 + tau2).",
        "oracle_harness": "b, se, t2 = meta_random_effects_dl([-0.5, 0.0, 0.5], [0.1, 0.1, 0.1])\nassert abs(b) < 1e-9 and abs(t2 - 0.24) < 1e-9\nassert abs(se - (0.25 / 3.0) ** 0.5) < 1e-9\n"
    },
    {
        "id": "biob2_test_ols_residualize",
        "split": "test_ext",
        "family": "confounder_control",
        "source_loop": "Loop 7",
        "source_ref": "sim/crc_rnaseq_crossplatform_stroma.py",
        "prompt": "Write `ols_residualize(y: list[float], x: list[float]) -> list[float]` using Python stdlib only: return y_i - (a + b * x_i); if x has zero variance return y_i - mean(y).\n```python\ndef ols_residualize(y: list[float], x: list[float]) -> list[float]:\n",
        "positive": "def ols_residualize(y: list[float], x: list[float]) -> list[float]:\n    n = len(y)\n    my, mx = sum(y) / n, sum(x) / n\n    sxx = sum((xi - mx) ** 2 for xi in x)\n    if sxx <= 1e-12:\n        return [yi - my for yi in y]\n    slope = sum((xi - mx) * (yi - my) for xi, yi in zip(x, y)) / sxx\n    intercept = my - slope * mx\n    return [yi - (intercept + slope * xi) for xi, yi in zip(x, y)]\n",
        "negative": "def ols_residualize(y: list[float], x: list[float]) -> list[float]:\n    n = len(y)\n    my, mx = sum(y) / n, sum(x) / n\n    sxx = sum((xi - mx) ** 2 for xi in x)\n    if sxx <= 1e-12:\n        return [yi - my for yi in y]\n    slope = sum((xi - mx) * (yi - my) for xi, yi in zip(x, y)) / sxx\n    return [yi - slope * xi for xi, yi in zip(x, y)]\n",
        "critique": "Omits the OLS intercept term, leaving a nonzero constant offset in residuals.",
        "oracle_harness": "res = ols_residualize([3.0, 5.0, 7.0], [0.0, 1.0, 2.0])\nassert all(abs(r) < 1e-9 for r in res)\nassert ols_residualize([2.0, 4.0], [1.0, 1.0]) == [-1.0, 1.0]\n"
    },
    {
        "id": "biob2_test_deseq2_size_factors",
        "split": "test_ext",
        "family": "expression_norm",
        "source_loop": "Loop 4",
        "source_ref": "sim/mmrd_mhci_cicb_crc_replay.py",
        "prompt": "Write `deseq2_size_factors(matrix: list[list[float]]) -> list[float]` using Python stdlib only: using only gene rows where all sample counts > 0, compute per-sample median(c_ij / geomean(row_i)).\n```python\ndef deseq2_size_factors(matrix: list[list[float]]) -> list[float]:\n",
        "positive": "import math, statistics\ndef deseq2_size_factors(matrix: list[list[float]]) -> list[float]:\n    m = len(matrix[0])\n    pos_rows = [r for r in matrix if all(v > 0.0 for v in r)]\n    ratios = [[] for _ in range(m)]\n    for r in pos_rows:\n        gm = math.exp(sum(math.log(v) for v in r) / m)\n        for j, v in enumerate(r):\n            ratios[j].append(v / gm)\n    return [statistics.median(col) for col in ratios]\n",
        "negative": "import math, statistics\ndef deseq2_size_factors(matrix: list[list[float]]) -> list[float]:\n    m = len(matrix[0])\n    pos_rows = [r for r in matrix if all(v > 0.0 for v in r)]\n    ratios = [[] for _ in range(m)]\n    for r in pos_rows:\n        am = sum(r) / m\n        for j, v in enumerate(r):\n            ratios[j].append(v / am)\n    return [statistics.median(col) for col in ratios]\n",
        "critique": "Uses arithmetic row mean instead of geometric mean for the pseudo-reference sample.",
        "oracle_harness": "mat = [[10, 40], [20, 80], [0, 50]]\nsf = deseq2_size_factors(mat)\nassert abs(sf[0] - 0.5) < 1e-9 and abs(sf[1] - 2.0) < 1e-9\n"
    },
    {
        "id": "biob2_test_l2_logistic_logloss",
        "split": "test_ext",
        "family": "transfer_models",
        "source_loop": "Loop 5/7",
        "source_ref": "sim/cross_cohort_crc_wnt_cyt.py",
        "prompt": "Write `l2_logistic_loss(X: list[list[float]], y: list[int], w: list[float], b: float, lam: float) -> float` using Python stdlib only: return mean binary cross-entropy + 0.5 * lam * sum(wj^2) / n (do not penalize bias b).\n```python\ndef l2_logistic_loss(X: list[list[float]], y: list[int], w: list[float], b: float, lam: float) -> float:\n",
        "positive": "import math\ndef l2_logistic_loss(X: list[list[float]], y: list[int], w: list[float], b: float, lam: float) -> float:\n    n = len(y)\n    ce = 0.0\n    for row, yi in zip(X, y):\n        z = max(-30.0, min(30.0, sum(a * c for a, c in zip(row, w)) + b))\n        p = 1.0 / (1.0 + math.exp(-z))\n        ce -= yi * math.log(max(1e-12, p)) + (1 - yi) * math.log(max(1e-12, 1.0 - p))\n    return ce / n + 0.5 * lam * sum(wj * wj for wj in w) / n\n",
        "negative": "import math\ndef l2_logistic_loss(X: list[list[float]], y: list[int], w: list[float], b: float, lam: float) -> float:\n    n = len(y)\n    ce = 0.0\n    for row, yi in zip(X, y):\n        z = max(-30.0, min(30.0, sum(a * c for a, c in zip(row, w)) + b))\n        p = 1.0 / (1.0 + math.exp(-z))\n        ce -= yi * math.log(max(1e-12, p)) + (1 - yi) * math.log(max(1e-12, 1.0 - p))\n    return ce / n + 0.5 * lam * (sum(wj * wj for wj in w) + b * b) / n\n",
        "critique": "Incorrectly applies the L2 penalty to the intercept b as well as weights w.",
        "oracle_harness": "import math\nloss = l2_logistic_loss([[0.0], [0.0]], [0, 1], [2.0], 4.0, 1.0)\np = 1.0 / (1.0 + math.exp(-4.0))\nexp = 0.5 * (-math.log(1 - p) - math.log(p)) + 0.5 * 4.0 / 2.0\nassert abs(loss - exp) < 1e-9\n"
    },
    {
        "id": "biob2_test_d_brd9_differential",
        "split": "test_ext",
        "family": "biomarker_axis",
        "source_loop": "Loop 1/5/9",
        "source_ref": "sim/singlecell_crc_icb_compartments.py::_d_brd9_stats",
        "prompt": "Write `d_brd9_contrast(brd9: list[float], cdk4: list[float], cdkn1b: list[float]) -> float` using Python stdlib only: return Pearson-on-midranks rho(brd9, cdk4) - rho(brd9, cdkn1b) (each rho 0.0 if constant).\n```python\ndef d_brd9_contrast(brd9: list[float], cdk4: list[float], cdkn1b: list[float]) -> float:\n",
        "positive": "import math\ndef d_brd9_contrast(brd9: list[float], cdk4: list[float], cdkn1b: list[float]) -> float:\n    def _sp(a, b):\n        n = len(a)\n        ma, mb = sum(a) / n, sum(b) / n\n        va = sum((x - ma) ** 2 for x in a)\n        vb = sum((y - mb) ** 2 for y in b)\n        return 0.0 if va <= 1e-12 or vb <= 1e-12 else sum((x - ma) * (y - mb) for x, y in zip(a, b)) / math.sqrt(va * vb)\n    def _rk(v):\n        return [sum(1 for u in v if u < x) + 0.5 * (sum(1 for u in v if u == x) + 1) for x in v]\n    return _sp(_rk(brd9), _rk(cdk4)) - _sp(_rk(brd9), _rk(cdkn1b))\n",
        "negative": "import math\ndef d_brd9_contrast(brd9: list[float], cdk4: list[float], cdkn1b: list[float]) -> float:\n    def _sp(a, b):\n        n = len(a)\n        ma, mb = sum(a) / n, sum(b) / n\n        va = sum((x - ma) ** 2 for x in a)\n        vb = sum((y - mb) ** 2 for y in b)\n        return 0.0 if va <= 1e-12 or vb <= 1e-12 else sum((x - ma) * (y - mb) for x, y in zip(a, b)) / math.sqrt(va * vb)\n    def _rk(v):\n        return [sum(1 for u in v if u < x) + 0.5 * (sum(1 for u in v if u == x) + 1) for x in v]\n    return _sp(_rk(brd9), _rk(cdk4)) + _sp(_rk(brd9), _rk(cdkn1b))\n",
        "critique": "Adds rho(BRD9, CDKN1B) instead of subtracting the repressed target, yielding 0.0 instead of 2.0.",
        "oracle_harness": "assert abs(d_brd9_contrast([1, 2, 3, 4], [2, 4, 6, 8], [9, 7, 5, 1]) - 2.0) < 1e-9\nassert abs(d_brd9_contrast([1, 2, 3, 4], [4, 3, 2, 1], [4, 4, 4, 4]) - (-1.0)) < 1e-9\n"
    },
    {
        "id": "biob2_test_s_cross_composite",
        "split": "test_ext",
        "family": "biomarker_axis",
        "source_loop": "Loop 5/7",
        "source_ref": "sim/cross_cohort_crc_wnt_cyt.py",
        "prompt": "Write `s_cross_score(cyt_vals: list[float], wnt_vals: list[float]) -> list[float]` using Python stdlib only: standardize cyt_vals and wnt_vals separately (ddof=1, 0.0 if constant) and return z_cyt - z_wnt.\n```python\ndef s_cross_score(cyt_vals: list[float], wnt_vals: list[float]) -> list[float]:\n",
        "positive": "import math\ndef s_cross_score(cyt_vals: list[float], wnt_vals: list[float]) -> list[float]:\n    def _z(v):\n        n = len(v)\n        mu = sum(v) / n\n        sd = math.sqrt(sum((x - mu) ** 2 for x in v) / (n - 1)) if n > 1 else 0.0\n        return [0.0] * n if sd <= 1e-12 else [(x - mu) / sd for x in v]\n    return [c - w for c, w in zip(_z(cyt_vals), _z(wnt_vals))]\n",
        "negative": "import math\ndef s_cross_score(cyt_vals: list[float], wnt_vals: list[float]) -> list[float]:\n    def _z(v):\n        n = len(v)\n        mu = sum(v) / n\n        sd = math.sqrt(sum((x - mu) ** 2 for x in v) / (n - 1)) if n > 1 else 0.0\n        return [0.0] * n if sd <= 1e-12 else [(x - mu) / sd for x in v]\n    return [w - c for c, w in zip(_z(cyt_vals), _z(wnt_vals))]\n",
        "critique": "Inverts the composite sign to z(WNT_9) - z(CYT_8), flipping dMMR/MSI discrimination.",
        "oracle_harness": "sc = s_cross_score([10.0, 2.0, 6.0], [1.0, 9.0, 5.0])\nassert abs(sc[0] - 2.0) < 1e-9 and abs(sc[1] + 2.0) < 1e-9 and abs(sc[2]) < 1e-9\n"
    },
    {
        "id": "biob2_test_haldane_log_odds",
        "split": "test_ext",
        "family": "clinical_stats",
        "source_loop": "Loop 8",
        "source_ref": "sim/icb_treated_b2m_cd40_response.py",
        "prompt": "Write `haldane_log_odds(a: int, b: int, c: int, d: int) -> tuple[float, float]` using Python stdlib only: add 0.5 to all four 2x2 cells and return (log((a*d)/(b*c)), sqrt(1/a + 1/b + 1/c + 1/d)).\n```python\ndef haldane_log_odds(a: int, b: int, c: int, d: int) -> tuple[float, float]:\n",
        "positive": "import math\ndef haldane_log_odds(a: int, b: int, c: int, d: int) -> tuple[float, float]:\n    aa, bb, cc, dd = a + 0.5, b + 0.5, c + 0.5, d + 0.5\n    lor = math.log((aa * dd) / (bb * cc))\n    se = math.sqrt(1.0 / aa + 1.0 / bb + 1.0 / cc + 1.0 / dd)\n    return lor, se\n",
        "negative": "import math\ndef haldane_log_odds(a: int, b: int, c: int, d: int) -> tuple[float, float]:\n    aa, bb, cc, dd = a + 0.5, b + 0.5, c + 0.5, d + 0.5\n    lor = math.log((aa * cc) / (bb * dd))\n    se = math.sqrt(1.0 / aa + 1.0 / bb + 1.0 / cc + 1.0 / dd)\n    return lor, se\n",
        "critique": "Uses column product (a*c)/(b*d) instead of cross-product (a*d)/(b*c).",
        "oracle_harness": "import math\nlor, se = haldane_log_odds(10, 0, 1, 9)\nassert abs(lor - math.log((10.5 * 9.5) / (0.5 * 1.5))) < 1e-9\nassert abs(se - math.sqrt(1 / 10.5 + 1 / 0.5 + 1 / 1.5 + 1 / 9.5)) < 1e-9\n"
    },
    {
        "id": "biob2_test_char_ngram_jaccard",
        "split": "test_ext",
        "family": "dedup_hygiene",
        "source_loop": "Loop 8-10",
        "source_ref": "scripts/build_jepa_x2_oracle_candidates.py::jaccard",
        "prompt": "Write `char_ngram_jaccard(text_a: str, text_b: str, k: int = 5) -> float` using Python stdlib only: collapse whitespace to single spaces, build k-gram sets, and return |A & B| / |A | B|.\n```python\ndef char_ngram_jaccard(text_a: str, text_b: str, k: int = 5) -> float:\n",
        "positive": "import re\ndef char_ngram_jaccard(text_a: str, text_b: str, k: int = 5) -> float:\n    def _sh(s):\n        c = re.sub(r'\\s+', ' ', s).strip()\n        return {c[i : i + k] for i in range(max(1, len(c) - k + 1))}\n    sa, sb = _sh(text_a), _sh(text_b)\n    return len(sa & sb) / max(1, len(sa | sb))\n",
        "negative": "import re\ndef char_ngram_jaccard(text_a: str, text_b: str, k: int = 5) -> float:\n    def _sh(s):\n        c = re.sub(r'\\s+', ' ', s).strip()\n        return {c[i : i + k] for i in range(max(1, len(c) - k + 1))}\n    sa, sb = _sh(text_a), _sh(text_b)\n    return len(sa & sb) / max(1, min(len(sa), len(sb)))\n",
        "critique": "Divides by min(|A|, |B|) (Szymkiewicz-Simpson overlap) instead of union |A | B|.",
        "oracle_harness": "assert abs(char_ngram_jaccard('abcdef', 'abcdef', 3) - 1.0) < 1e-9\nassert abs(char_ngram_jaccard('abcdef', 'abcdefg', 5) - 2.0 / 3.0) < 1e-9\n"
    }
])

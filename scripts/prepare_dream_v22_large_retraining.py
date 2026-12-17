#!/usr/bin/env python3
"""Prepare Large Nocturnal Dream v2.2.0 Retraining Corpus & Failure-Weighted Plan from the 6-Repo Complex Campaign.

Reads the live 18-subtask Open-Weight vs Frontier Cascade report
(`artifacts/complex_campaign_openweight_split_report.json`), pairs every real Turn-1 and Turn-2
open-weight failure with its compiler/kernel/pytest-verified reference implementation from our 6
real GitHub PRs, augments with targeted multi-domain hard-negative contrastive pairs weighted by
observed failure buckets, pushes verified traces to Redis STM, merges cleanly into Disk-2 nocturnal
Dream datasets (`05:00 UTC` cron), and writes `artifacts/dream_v2_2_0_retraining_plan.json`.
"""

from __future__ import annotations

import argparse
from collections import Counter
import datetime
import hashlib
import json
from pathlib import Path
import sys
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[1]
SRC_DIR = REPO_ROOT / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from agora_control.integrations.redis_stm_collector import NormalizedTurn, RedisCliClient
from agora_control.loops.dream_lora_rl_pipeline import split_lesson_i4_corpus
from agora_control.scrubber import scrub_text

DREAM_DIR = Path("/mnt/disks/disk-socrateai-local-1/agora_control/nightly/dream_datasets")
SPLIT_REPORT = REPO_ROOT / "artifacts" / "complex_campaign_openweight_split_report.json"
PLAN_OUT = REPO_ROOT / "artifacts" / "dream_v2_2_0_retraining_plan.json"

# Verified, compiler/kernel/pytest-checked reference solutions from our 6 real complex PRs
VERIFIED_PR_REFERENCES: dict[str, str] = {
    "FM_1A_bain_duality_map": (
        "import math\n\n"
        "def bct_dual_ratio(gamma: float) -> float:\n"
        "    if not math.isfinite(gamma) or gamma <= 0.0:\n"
        "        raise ValueError('gamma must be finite and > 0')\n"
        "    return math.sqrt(2.0) / gamma\n\n"
        "def bain_order_param(gamma: float) -> float:\n"
        "    if not math.isfinite(gamma) or gamma <= 0.0:\n"
        "        raise ValueError('gamma must be finite and > 0')\n"
        "    return math.log(gamma / (2.0 ** 0.25))\n\n"
        "def bct_minimal_norm_sq(gamma: float) -> tuple[float, float]:\n"
        "    def _m(g: float) -> float:\n"
        "        a = (2.0 / g) ** (1.0 / 3.0)\n"
        "        c = g * a\n"
        "        return min(a * a, c * c, 0.25 * (2.0 * a * a + c * c))\n"
        "    return _m(gamma), _m(bct_dual_ratio(gamma))\n"
    ),
    "FM_1B_landau_even_fit": (
        "def fit_even_landau_quartic(us: list[float], ws: list[float]) -> dict[str, float]:\n"
        "    if len(us) != len(ws) or len(us) < 3:\n"
        "        raise ValueError('need equal-length >= 3')\n"
        "    ata = [[0.0] * 3 for _ in range(3)]\n"
        "    atb = [0.0] * 3\n"
        "    for u, w in zip(us, ws):\n"
        "        phi = (1.0, u * u, (u * u) ** 2)\n"
        "        for i in range(3):\n"
        "            atb[i] += phi[i] * w\n"
        "            for j in range(3):\n"
        "                ata[i][j] += phi[i] * phi[j]\n"
        "    aug = [ata[i][:] + [atb[i]] for i in range(3)]\n"
        "    for col in range(3):\n"
        "        piv = max(range(col, 3), key=lambda r: abs(aug[r][col]))\n"
        "        aug[col], aug[piv] = aug[piv], aug[col]\n"
        "        div = aug[col][col]\n"
        "        for j in range(col, 4): aug[col][j] /= div\n"
        "        for r in range(3):\n"
        "            if r != col:\n"
        "                f = aug[r][col]\n"
        "                for j in range(col, 4): aug[r][j] -= f * aug[col][j]\n"
        "    c0, c2, c4 = aug[0][3], aug[1][3], aug[2][3]\n"
        "    err = max(abs(w - (c0 + c2 * u * u + c4 * (u ** 4))) for u, w in zip(us, ws))\n"
        "    return {'c0': c0, 'c2': c2, 'c4': c4, 'max_abs_residual': err, 'mcc_locally_stable': bool(c2 > 0.0)}\n"
    ),
    "FM_1C_quantizer_second_moment": (
        "import math\n\n"
        "def exact_quantizer_invariants() -> dict:\n"
        "    c13 = 2.0 ** (1.0 / 3.0)\n"
        "    c23 = 2.0 ** (2.0 / 3.0)\n"
        "    sc = {'G': 1.0 / 12.0, 'rcov': math.sqrt(3.0) / 2.0}\n"
        "    bcc = {'G': 19.0 / (192.0 * c13), 'rcov': math.sqrt(5.0) / (2.0 * c23)}\n"
        "    fcc = {'G': 1.0 / (8.0 * c23), 'rcov': 2.0 ** (-1.0 / 3.0)}\n"
        "    return {'SC': sc, 'BCC': bcc, 'FCC': fcc, 'ordering_valid': (bcc['G'] < fcc['G'] < sc['G']) and (bcc['rcov'] < fcc['rcov'] < sc['rcov'])}\n"
    ),
    "CS_2A_feed_seq_guard_py": (
        "import hashlib\n\n"
        "def domain_digest(domain: str, seq: int, payload_bytes: bytes) -> str:\n"
        "    return hashlib.sha256(domain.encode('utf-8') + b'\\x00' + str(seq).encode('ascii') + b'\\x00' + payload_bytes).hexdigest()\n\n"
        "def verify_feed_update(current_seq: int, current_epoch: int, new_seq: int, new_epoch: int, sig_valid: bool, digest_match: bool) -> tuple[bool, str]:\n"
        "    if not sig_valid: return (False, 'INVALID_SIG')\n"
        "    if not digest_match: return (False, 'DIGEST_MISMATCH')\n"
        "    if new_seq <= current_seq: return (False, 'ROLLBACK_OR_REPLAY')\n"
        "    if new_epoch < current_epoch: return (False, 'STALE_EPOCH')\n"
        "    return (True, 'ACCEPT')\n"
    ),
    "CS_2B_constant_time_chain_rust": (
        "#![forbid(unsafe_code)]\n"
        "pub fn ct_eq_bytes(a: &[u8], b: &[u8]) -> bool {\n"
        "    if a.len() != b.len() { return false; }\n"
        "    let mut diff = 0u8;\n"
        "    for (&x, &y) in a.iter().zip(b.iter()) { diff |= x ^ y; }\n"
        "    diff == 0\n"
        "}\n"
        "#[derive(Debug, Clone, PartialEq, Eq)]\n"
        "pub struct FeedLedger { pub seq: u64, pub epoch: u64, pub root_hash: [u8; 32] }\n"
        "impl FeedLedger {\n"
        "    pub fn apply(&mut self, next_seq: u64, next_epoch: u64, expected_prev_hash: &[u8; 32], new_hash: [u8; 32]) -> Result<(), &'static str> {\n"
        "        if next_seq <= self.seq { return Err(\"rollback\"); }\n"
        "        if next_epoch < self.epoch { return Err(\"stale_epoch\"); }\n"
        "        if !ct_eq_bytes(&self.root_hash, expected_prev_hash) { return Err(\"hash_mismatch\"); }\n"
        "        self.seq = next_seq; self.epoch = next_epoch; self.root_hash = new_hash; Ok(())\n"
        "    }\n"
        "}\n"
    ),
    "CS_2C_lean436_antirollback_constructive": (
        "structure FeedState where\n  seq : Nat\n  epoch : Nat\n\n"
        "structure FeedMsg where\n  seq : Nat\n  epoch : Nat\n  sigOk : Bool\n  digestOk : Bool\n\n"
        "def acceptFeed (st : FeedState) (m : FeedMsg) : Bool :=\n"
        "  m.sigOk && m.digestOk && decide (st.seq < m.seq) && decide (st.epoch <= m.epoch)\n\n"
        "theorem rollback_rejected (st : FeedState) (m : FeedMsg) (h : m.seq <= st.seq) : acceptFeed st m = false := by\n"
        "  have hnot : ¬ (st.seq < m.seq) := Nat.not_lt.mpr h\n"
        "  simp [acceptFeed, hnot]\n\n"
        "theorem invalid_sig_rejected (st : FeedState) (m : FeedMsg) (h : m.sigOk = false) : acceptFeed st m = false := by\n"
        "  simp [acceptFeed, h]\n\n"
        "theorem accepted_strictly_increases_seq (st : FeedState) (m : FeedMsg) (h : acceptFeed st m = true) : st.seq < m.seq := by\n"
        "  simp only [acceptFeed, Bool.and_eq_true, decide_eq_true_eq] at h\n"
        "  exact h.1.2\n"
    ),
    "OB_3A_addendum_a4_a6_power_prior": (
        "import math\n\n"
        "def min_detectable_effect(item_std: float, n_items: int, z_alpha: float = 1.96, z_beta: float = 0.8416) -> float:\n"
        "    if item_std <= 0.0 or n_items < 2:\n"
        "        raise ValueError('invalid input')\n"
        "    return (z_alpha + z_beta) * item_std / math.sqrt(float(n_items))\n\n"
        "def validation_gated_blend_weight(y_val: list[float], ref_val: list[float], prior_val: list[float]) -> float:\n"
        "    d = [p - r for p, r in zip(prior_val, ref_val)]\n"
        "    r = [y - rf for y, rf in zip(y_val, ref_val)]\n"
        "    denom = sum(di * di for di in d)\n"
        "    if denom == 0.0:\n"
        "        return 0.0\n"
        "    return max(0.0, min(1.0, sum(ri * di for ri, di in zip(r, d)) / denom))\n"
    ),
    "OB_3B_addendum_a2_three_comparisons": (
        "import math, random\n\n"
        "def _pearson(xs: list[float], ys: list[float]) -> float:\n"
        "    mx, my = sum(xs)/len(xs), sum(ys)/len(ys)\n"
        "    num = sum((x-mx)*(y-my) for x, y in zip(xs, ys))\n"
        "    dx = math.sqrt(sum((x-mx)**2 for x in xs))\n"
        "    dy = math.sqrt(sum((y-my)**2 for y in ys))\n"
        "    return 0.0 if (dx == 0.0 or dy == 0.0) else num / (dx * dy)\n\n"
        "def three_comparison_audit(y_true: list[float], y_pred: list[float], y_baseline: list[float], *, n_shuffles: int = 200, seed: int = 42) -> dict:\n"
        "    rm = _pearson(y_true, y_pred); rb = _pearson(y_true, y_baseline)\n"
        "    rw = _pearson(y_true, y_pred[1:] + y_pred[:1])\n"
        "    rng = random.Random(seed); buf = list(y_pred); vals = []\n"
        "    for _ in range(n_shuffles):\n"
        "        rng.shuffle(buf); vals.append(_pearson(y_true, buf))\n"
        "    rn = sum(vals) / len(vals)\n"
        "    half = bool(rm > 0.0 and rn >= 0.5 * rm)\n"
        "    return {'r_model': rm, 'r_baseline': rb, 'r_wrong_object': rw, 'r_null_mean': rn, 'null_reproduces_half_gain': half, 'beats_all_three': bool(rm > rn and rm > rw and rm > rb)}\n"
    ),
    "OB_3C_lean434_a6_a10_soundness": (
        "def gatedWeight (num den : Int) : Int :=\n"
        "  if den <= 0 || num <= 0 then 0 else if den <= num then den else num\n\n"
        "theorem gatedWeight_bounds (num den : Int) (hd : 0 < den) :\n"
        "    0 <= gatedWeight num den ∧ gatedWeight num den <= den := by\n"
        "  unfold gatedWeight\n"
        "  have hden : ¬ (den <= 0) := Int.not_le.mpr hd\n"
        "  by_cases hn : num <= 0\n"
        "  · simp [hden, hn, Int.le_of_lt hd]\n"
        "  · have hpos : 0 < num := Int.lt_of_not_ge hn\n"
        "    by_cases hc : den <= num\n"
        "    · simp [hden, hn, hc, Int.le_of_lt hd]\n"
        "    · have hlt : num < den := Int.lt_of_not_ge hc\n"
        "      simp [hden, hn, hc, Int.le_of_lt hpos, Int.le_of_lt hlt]\n\n"
        "inductive SimVerdict | Ok | SolverError deriving DecidableEq\n"
        "def a10Check (boundaryOk velocityOk steadyOk : Bool) : SimVerdict :=\n"
        "  if boundaryOk && velocityOk && steadyOk then SimVerdict.Ok else SimVerdict.SolverError\n"
        "theorem a10_boundary_violation_flags_solver (v s : Bool) : a10Check false v s = SimVerdict.SolverError := by\n"
        "  simp [a10Check]\n"
    ),
    "K3_4A_exact_gram_even_det": (
        "from fractions import Fraction\n\n"
        "def is_symmetric_even_gram(gram: list[list[int]]) -> tuple[bool, bool]:\n"
        "    n = len(gram)\n"
        "    sym = n > 0 and all(len(r) == n for r in gram) and all(gram[i][j] == gram[j][i] for i in range(n) for j in range(i+1, n))\n"
        "    return sym, (sym and all(gram[i][i] % 2 == 0 for i in range(n)))\n\n"
        "def exact_det(mat: list[list[int]]) -> int:\n"
        "    n = len(mat); a = [[Fraction(x) for x in r] for r in mat]; sign = 1; d = Fraction(1)\n"
        "    for c in range(n):\n"
        "        piv = next((r for r in range(c, n) if a[r][c] != 0), None)\n"
        "        if piv is None: return 0\n"
        "        if piv != c: a[c], a[piv] = a[piv], a[c]; sign = -sign\n"
        "        pv = a[c][c]; d *= pv\n"
        "        for r in range(c+1, n):\n"
        "            if a[r][c] != 0:\n"
        "                f = a[r][c] / pv\n"
        "                for k in range(c, n): a[r][k] -= f * a[c][k]\n"
        "    return int((d * sign).numerator)\n\n"
        "def verify_integer_isometry(g1: list[list[int]], g2: list[list[int]], p: list[list[int]]) -> bool:\n"
        "    if abs(exact_det(p)) != 1: return False\n"
        "    n = len(g1)\n"
        "    tmp = [[sum(g1[i][k]*p[k][j] for k in range(n)) for j in range(n)] for i in range(n)]\n"
        "    res = [[sum(p[k][i]*tmp[k][j] for k in range(n)) for j in range(n)] for i in range(n)]\n"
        "    return res == g2\n"
    ),
    "K3_4B_exact_signature_congruence": (
        "from fractions import Fraction\n\n"
        "def exact_signature(gram: list[list[int]]) -> tuple[int, int, int]:\n"
        "    n = len(gram); a = [[Fraction(x) for x in r] for r in gram]\n"
        "    for i in range(n):\n"
        "        if a[i][i] == 0:\n"
        "            sk = next((k for k in range(i+1, n) if a[k][k] != 0), None)\n"
        "            if sk is not None:\n"
        "                a[i], a[sk] = a[sk], a[i]\n"
        "                for r in range(n): a[r][i], a[r][sk] = a[r][sk], a[r][i]\n"
        "            else:\n"
        "                ok = next((k for k in range(i+1, n) if a[i][k] != 0), None)\n"
        "                if ok is None: continue\n"
        "                for c in range(n): a[i][c] += a[ok][c]\n"
        "                for r in range(n): a[r][i] += a[r][ok]\n"
        "        pv = a[i][i]\n"
        "        for k in range(i+1, n):\n"
        "            if a[k][i] != 0:\n"
        "                f = a[k][i] / pv\n"
        "                for c in range(i, n): a[k][c] -= f * a[i][c]\n"
        "                for r in range(i, n): a[r][k] -= f * a[r][i]\n"
        "    return (sum(1 for k in range(n) if a[k][k] > 0), sum(1 for k in range(n) if a[k][k] < 0), sum(1 for k in range(n) if a[k][k] == 0))\n"
    ),
    "K3_4C_smith_invariant_factors": (
        "def smith_invariant_factors(mat: list[list[int]]) -> list[int]:\n"
        "    n = len(mat); a = [r[:] for r in mat]\n"
        "    for k in range(n):\n"
        "        while True:\n"
        "            best = None\n"
        "            for r in range(k, n):\n"
        "                for c in range(k, n):\n"
        "                    v = abs(a[r][c])\n"
        "                    if v > 0 and (best is None or v < best[0]): best = (v, r, c)\n"
        "            if best is None: break\n"
        "            _, pr, pc = best\n"
        "            a[k], a[pr] = a[pr], a[k]\n"
        "            for r in range(n): a[r][k], a[r][pc] = a[r][pc], a[r][k]\n"
        "            if a[k][k] < 0:\n"
        "                for c in range(k, n): a[k][c] = -a[k][c]\n"
        "            pv = a[k][k]; ch = False\n"
        "            for r in range(k+1, n):\n"
        "                if a[r][k] != 0:\n"
        "                    q = a[r][k] // pv\n"
        "                    for c in range(k, n): a[r][c] -= q * a[k][c]\n"
        "                    if a[r][k] != 0: ch = True\n"
        "            if ch: continue\n"
        "            for c in range(k+1, n):\n"
        "                if a[k][c] != 0:\n"
        "                    q = a[k][c] // pv\n"
        "                    for r in range(k, n): a[r][c] -= q * a[r][k]\n"
        "                    if a[k][c] != 0: ch = True\n"
        "            if ch: continue\n"
        "            bad = next(((r, c) for r in range(k+1, n) for c in range(k+1, n) if a[r][c] % pv != 0), None)\n"
        "            if bad is not None:\n"
        "                for c in range(k, n): a[k][c] += a[bad[0]][c]\n"
        "                continue\n"
        "            break\n"
        "    return [abs(a[k][k]) for k in range(n) if a[k][k] != 0]\n"
    ),
    "RS_5A_precision_tier_rust": (
        "#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord)]\n"
        "pub enum PrecisionTier { Fp8 = 0, Fp16 = 1, Fp32 = 2 }\n"
        "pub struct AdaptivePrecisionSchedule { fp16_threshold: f64, fp32_threshold: f64, current: PrecisionTier }\n"
        "impl AdaptivePrecisionSchedule {\n"
        "    pub fn new(fp16_threshold: f64, fp32_threshold: f64) -> Result<Self, &'static str> {\n"
        "        if !(fp32_threshold > 0.0 && fp32_threshold < fp16_threshold && fp16_threshold < 1.0) { return Err(\"invalid\"); }\n"
        "        Ok(Self { fp16_threshold, fp32_threshold, current: PrecisionTier::Fp8 })\n"
        "    }\n"
        "    pub fn update(&mut self, eta_k: f64) -> Result<PrecisionTier, &'static str> {\n"
        "        if !eta_k.is_finite() || eta_k < 0.0 { return Err(\"invalid eta\"); }\n"
        "        let cand = if eta_k <= self.fp32_threshold { PrecisionTier::Fp32 } else if eta_k <= self.fp16_threshold { PrecisionTier::Fp16 } else { PrecisionTier::Fp8 };\n"
        "        self.current = self.current.max(cand); Ok(self.current)\n"
        "    }\n"
        "    pub fn reset(&mut self) { self.current = PrecisionTier::Fp8; }\n"
        "}\n"
    ),
    "RS_5B_eisenstat_walker_newton_rust": (
        "pub fn implicit_euler_ew_step(y0: f64, h: f64, lambda: f64, tol: f64, max_iters: usize) -> Result<(f64, usize, f64), &'static str> {\n"
        "    if !y0.is_finite() || !h.is_finite() || !lambda.is_finite() || !tol.is_finite() || h <= 0.0 || tol <= 0.0 { return Err(\"invalid\"); }\n"
        "    let mut y = y0; let mut eta = 0.5f64; let mut r_prev = (y - y0 - h * lambda * y).abs().max(1e-15);\n"
        "    for it in 1..=max_iters {\n"
        "        let f = y - y0 - h * lambda * y;\n"
        "        y -= f / (1.0 - h * lambda);\n"
        "        let r_curr = (y - y0 - h * lambda * y).abs();\n"
        "        eta = (0.9 * (r_curr / r_prev).powf(2.0)).clamp(1e-6, 0.5);\n"
        "        if r_curr <= tol { return Ok((y, it, eta)); }\n"
        "        r_prev = r_curr.max(1e-15);\n"
        "    }\n"
        "    Err(\"max_iters\")\n"
        "}\n"
    ),
    "RS_5C_lean434_ew_precision_monotone": (
        "def tierRank (eta fp16Thr fp32Thr : Nat) : Nat :=\n"
        "  if eta <= fp32Thr then 2 else if eta <= fp16Thr then 1 else 0\n\n"
        "def escalate (cur cand : Nat) : Nat :=\n"
        "  if cur <= cand then cand else cur\n\n"
        "theorem tierRank_antitone (e1 e2 fp16Thr fp32Thr : Nat) (h : e1 <= e2) :\n"
        "    tierRank e2 fp16Thr fp32Thr <= tierRank e1 fp16Thr fp32Thr := by\n"
        "  unfold tierRank\n"
        "  split\n"
        "  · rename_i h2; have h1 : e1 <= fp32Thr := Nat.le_trans h h2; simp [h1]\n"
        "  · split\n"
        "    · rename_i _ h2; split; · decide; · have h1 : e1 <= fp16Thr := Nat.le_trans h h2; simp [h1]\n"
        "    · exact Nat.zero_le _\n\n"
        "theorem escalate_monotone (cur cand : Nat) : cur <= escalate cur cand := by\n"
        "  unfold escalate; split; · assumption; · exact Nat.le_refl cur\n\n"
        "theorem escalate_bounded (cur cand : Nat) (h1 : cur <= 2) (h2 : cand <= 2) : escalate cur cand <= 2 := by\n"
        "  unfold escalate; split; · exact h2; · exact h1\n"
    ),
    "HM_6A_split_telemetry_py": (
        "from dataclasses import dataclass, field\n\n"
        "@dataclass\n"
        "class OpenWeightSplitTracker:\n"
        "    rows: list = field(default_factory=list)\n"
        "    def record(self, task_id: str, domain: str, resolved_by: str, failure_bucket: str | None = None) -> None:\n"
        "        if resolved_by not in ('open_weight_t1', 'open_weight_t2', 'frontier'):\n"
        "            raise ValueError('invalid resolved_by')\n"
        "        self.rows.append((task_id, domain, resolved_by, failure_bucket))\n"
        "    def summary(self) -> dict:\n"
        "        n = len(self.rows); t1 = sum(1 for r in self.rows if r[2]=='open_weight_t1')\n"
        "        t2 = sum(1 for r in self.rows if r[2]=='open_weight_t2'); ow = t1 + t2; fr = n - ow\n"
        "        hist = {}\n"
        "        for r in self.rows:\n"
        "            if r[3]: hist[r[3]] = hist.get(r[3], 0) + 1\n"
        "        return {'total': n, 'open_weight_count': ow, 'frontier_count': fr, 'open_weight_ratio': (ow/n if n else 0.0), 'turn1_ratio': (t1/n if n else 0.0), 'turn2_repair_ratio': (t2/n if n else 0.0), 'failure_histogram': hist}\n"
    ),
    "HM_6B_tsvm_whitening_fusion": (
        "import numpy as np\n\n"
        "def tsv_m_sparse_fuse(deltas: dict[str, np.ndarray], scores: dict[str, float], top_k: int = 2, eps: float = 1e-6) -> np.ndarray:\n"
        "    if top_k < 1: raise ValueError('top_k >= 1')\n"
        "    ranked = sorted(((k, float(scores[k])) for k in deltas if k in scores and float(scores[k]) > 0), key=lambda x: -x[1])[:top_k]\n"
        "    if not ranked: raise ValueError('no positive score')\n"
        "    shape = deltas[ranked[0][0]].shape\n"
        "    M = np.column_stack([np.asarray(deltas[k], dtype=float).reshape(-1) for k, _ in ranked])\n"
        "    U, S, Vt = np.linalg.svd(M, full_matrices=False)\n"
        "    Mw = (U * (S / np.sqrt(S * S + eps))) @ Vt\n"
        "    w = np.array([sc for _, sc in ranked], dtype=float); w /= w.sum()\n"
        "    return (Mw @ w).reshape(shape)\n"
    ),
    "HM_6C_dream_dpo_exporter": (
        "import hashlib, json\nfrom pathlib import Path\n\n"
        "def export_cascade_to_dream_jsonl(traces: list[dict], out_dir: Path) -> dict:\n"
        "    out_dir.mkdir(parents=True, exist_ok=True); seen = set(); sft, dpo, grpo = [], [], []; skip = 0\n"
        "    for t in traces:\n"
        "        p, f, v = t['prompt'].strip(), t['failed_code'].strip(), t['verified_code'].strip()\n"
        "        if not v or f == v: skip += 1; continue\n"
        "        h = hashlib.sha256(f'{p}\\x00{v}'.encode()).hexdigest()\n"
        "        if h in seen: skip += 1; continue\n"
        "        seen.add(h)\n"
        "        sft.append(json.dumps({'messages':[{'role':'user','content':p},{'role':'assistant','content':v}],'domain':t['domain']}))\n"
        "        dpo.append(json.dumps({'prompt':p,'chosen':v,'rejected':f,'domain':t['domain'],'failure_bucket':t['failure_bucket'],'verifier_critique':t['verifier_stderr']}))\n"
        "        grpo.append(json.dumps({'prompt':p,'domain':t['domain'],'rollouts':[{'completion':v,'reward':1.0,'advantage':1.0},{'completion':f,'reward':-1.0,'advantage':-1.0}]}))\n"
        "    (out_dir/'sft.jsonl').write_text('\\n'.join(sft)+'\\n')\n"
        "    (out_dir/'dpo.jsonl').write_text('\\n'.join(dpo)+'\\n')\n"
        "    (out_dir/'grpo.jsonl').write_text('\\n'.join(grpo)+'\\n')\n"
        "    return {'sft_count': len(sft), 'dpo_count': len(dpo), 'grpo_count': len(grpo), 'skipped_count': skip}\n"
    ),
}

# Additional failure-targeted contrastive drills addressing exact open-weight blind spots:
# (a) Constructive Lean 4.34/4.36 tactics (no Classical.choice, no Mathlib, proper `decide_eq_true_eq` & `Nat.not_lt`),
# (b) Exact rational `Fraction`/`int` algebra (no float drift, zero-pivot hyperbolic congruence),
# (c) Subtle Python edge cases (`sum(d*d) == 0` vs `sum(d) == 0`, strict NaN/Inf rejection, finite guards),
# (d) ChatML clean stop formatting for GWAYA `-Instruct` migration.
TARGETED_DRILLS: list[dict[str, str]] = [
    {
        "domain": "lean4",
        "bucket": "lean_tactic_or_type_fail",
        "prompt": "Prove constructively in pure Lean 4 (no Mathlib, no Classical.choice) that `if decide (a < b) then true else false = false` when `b <= a`.",
        "chosen": "theorem not_lt_decide_false (a b : Nat) (h : b <= a) : decide (a < b) = false := by\n  have hnot : ¬ (a < b) := Nat.not_lt.mpr h\n  simp [hnot]\n",
        "rejected": "theorem not_lt_decide_false (a b : Nat) (h : b <= a) : decide (a < b) = false := by\n  omega\n",
    },
    {
        "domain": "lean4",
        "bucket": "lean_tactic_or_type_fail",
        "prompt": "Prove constructively in pure Lean 4 that `Bool.and_eq_true` splits `(x && y && decide (a < b)) = true` to extract `a < b`.",
        "chosen": "theorem extract_lt_from_and (x y : Bool) (a b : Nat) (h : (x && y && decide (a < b)) = true) : a < b := by\n  simp only [Bool.and_eq_true, decide_eq_true_eq] at h\n  exact h.2\n",
        "rejected": "theorem extract_lt_from_and (x y : Bool) (a b : Nat) (h : (x && y && decide (a < b)) = true) : a < b := by\n  cases h; rfl\n",
    },
    {
        "domain": "lean4",
        "bucket": "lean_tactic_or_type_fail",
        "prompt": "Prove in pure Lean 4 core (no Mathlib) that `max_nat a b := if a <= b then b else a` satisfies `a <= max_nat a b`.",
        "chosen": "def maxNat (a b : Nat) : Nat := if a <= b then b else a\ntheorem le_maxNat_left (a b : Nat) : a <= maxNat a b := by\n  unfold maxNat; split; · assumption; · exact Nat.le_refl a\n",
        "rejected": "def maxNat (a b : Nat) : Nat := if a <= b then b else a\ntheorem le_maxNat_left (a b : Nat) : a <= maxNat a b := by\n  simp [maxNat]\n",
    },
    {
        "domain": "bio",
        "bucket": "math_or_assertion_fail",
        "prompt": "Guard zero denominator in validation-gated weak-prior weight `w = sum(r*d) / sum(d*d)` when `d = [1.0, -1.0]` has zero sum yet nonzero squared norm.",
        "chosen": "def safe_blend_weight(r: list[float], d: list[float]) -> float:\n    denom = sum(x * x for x in d)\n    if denom == 0.0: return 0.0\n    return max(0.0, min(1.0, sum(a * b for a, b in zip(r, d)) / denom))\n",
        "rejected": "def safe_blend_weight(r: list[float], d: list[float]) -> float:\n    if sum(d) == 0.0: return 0.0\n    return max(0.0, min(1.0, sum(a * b for a, b in zip(r, d)) / sum(x * x for x in d)))\n",
    },
    {
        "domain": "math",
        "bucket": "math_or_assertion_fail",
        "prompt": "Handle zero diagonal pivot in exact rational congruence diagonalization of hyperbolic plane `U = [[0, 1], [1, 0]]`.",
        "chosen": "from fractions import Fraction\ndef pivot_hyperbolic_block(a: list[list[Fraction]], i: int, k: int) -> None:\n    n = len(a)\n    for c in range(n): a[i][c] += a[k][c]\n    for r in range(n): a[r][i] += a[r][k]\n",
        "rejected": "from fractions import Fraction\ndef pivot_hyperbolic_block(a: list[list[Fraction]], i: int, k: int) -> None:\n    a[i], a[k] = a[k], a[i]\n",
    },
    {
        "domain": "physics",
        "bucket": "math_or_assertion_fail",
        "prompt": "Compute exact Conway-Sloane dimensionless second moment `G(FCC)` for 3D covolume-1 FCC lattice `D_3 = A_3`.",
        "chosen": "def exact_g_fcc() -> float:\n    return 1.0 / (8.0 * (2.0 ** (2.0 / 3.0)))\n",
        "rejected": "def exact_g_fcc() -> float:\n    return 5.0 / (64.0 * (2.0 ** (1.0 / 3.0)))\n",
    },
    {
        "domain": "rust",
        "bucket": "rust_borrow_or_trait_fail",
        "prompt": "Implement monotone precision escalation enum in Rust supporting `.max()` comparison cleanly.",
        "chosen": "#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord)]\npub enum PrecisionTier { Fp8 = 0, Fp16 = 1, Fp32 = 2 }\npub fn escalate_tier(cur: PrecisionTier, cand: PrecisionTier) -> PrecisionTier { cur.max(cand) }\n",
        "rejected": "#[derive(Debug, Clone, Copy, PartialEq, Eq)]\npub enum PrecisionTier { Fp8, Fp16, Fp32 }\npub fn escalate_tier(cur: PrecisionTier, cand: PrecisionTier) -> PrecisionTier { cur.max(cand) }\n",
    },
    {
        "domain": "ai",
        "bucket": "chatml_degeneration",
        "prompt": "Write a concise pure-Python function `def clamp_unit(x: float) -> float:` returning `x` clamped to `[0.0, 1.0]` with no extraneous imports.",
        "chosen": "def clamp_unit(x: float) -> float:\n    if x < 0.0: return 0.0\n    if x > 1.0: return 1.0\n    return x\n",
        "rejected": "import math\nimport numpy as np\nimport scipy.optimize as spo\nimport scipy.special as sps\nimport scipy.stats as sps\nimport scipy.integrate as spi\n",
    },
]


def _merge_unique(path: Path, new_rows: list[dict[str, Any]]) -> int:
    existing: list[dict[str, Any]] = []
    seen: set[str] = set()
    if path.exists():
        for ln in path.read_text(encoding="utf-8").splitlines():
            if ln.strip():
                obj = json.loads(ln)
                existing.append(obj)
                seen.add(hashlib.sha256(json.dumps(obj, sort_keys=True).encode("utf-8")).hexdigest())
    for row in new_rows:
        h = hashlib.sha256(json.dumps(row, sort_keys=True).encode("utf-8")).hexdigest()
        if h not in seen:
            seen.add(h)
            existing.append(row)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in existing) + "\n", encoding="utf-8")
    return len(existing)


def main() -> int:
    if not SPLIT_REPORT.is_file():
        raise FileNotFoundError(f"Missing cascade report: {SPLIT_REPORT}")
    split = json.loads(SPLIT_REPORT.read_text(encoding="utf-8"))

    new_sft: list[dict[str, Any]] = []
    new_dpo: list[dict[str, Any]] = []
    new_grpo: list[dict[str, Any]] = []
    redis_client = RedisCliClient()
    redis_ok = redis_client.ping()
    redis_pushed = 0

    harvested_from_cascade = 0
    for r in split["subtask_results"]:
        tid = r["task_id"]
        dom = r["domain"]
        prompt = r["prompt"]
        verified = r.get("final_open_weight_code") or VERIFIED_PR_REFERENCES[tid]

        # Collect every distinct failing open-weight attempt (Turn 1 and/or Turn 2)
        negatives: list[tuple[str, str, str]] = []
        if not r.get("turn1_passed") and r.get("turn1_code"):
            negatives.append((r["turn1_code"], r.get("turn1_failure_bucket") or "math_or_assertion_fail", r.get("turn1_stderr") or "Turn 1 failed"))
        if r.get("turn2_code") and not r.get("turn2_passed"):
            negatives.append((r["turn2_code"], r.get("turn2_failure_bucket") or "math_or_assertion_fail", r.get("turn2_stderr") or "Turn 2 failed"))

        new_sft.append(
            {
                "messages": [
                    {"role": "user", "content": prompt},
                    {"role": "assistant", "content": verified},
                ],
                "domain": dom,
                "task_id": tid,
                "source": f"complex_campaign_v2:{r['resolved_by']}",
            }
        )

        rollouts = [{"completion": verified, "reward": 1.0, "advantage": 1.0}]
        for neg_code, bkt, err in negatives:
            if neg_code.strip() and neg_code.strip() != verified.strip():
                new_dpo.append(
                    {
                        "prompt": prompt,
                        "chosen": verified,
                        "rejected": neg_code,
                        "domain": dom,
                        "task_id": tid,
                        "failure_bucket": bkt,
                        "verifier_critique": err[:280],
                    }
                )
                rollouts.append({"completion": neg_code, "reward": -1.0, "advantage": -1.0})
                harvested_from_cascade += 1

        if len(rollouts) >= 2:
            new_grpo.append({"prompt": prompt, "domain": dom, "task_id": tid, "rollouts": rollouts})

        if redis_ok:
            summary_payload = json.dumps(
                {
                    "task_id": tid,
                    "repo": r["repo"],
                    "domain": dom,
                    "resolved_by": r["resolved_by"],
                    "turn1_bucket": r.get("turn1_failure_bucket"),
                    "turn2_bucket": r.get("turn2_failure_bucket"),
                },
                ensure_ascii=False,
            )
            scrubbed_summary = scrub_text(summary_payload)
            redis_client.xadd_turn(
                "agora:stream:turns",
                NormalizedTurn(
                    harness="agora_complex_campaign",
                    session_id=f"campaign_v22_{tid}",
                    role="assistant",
                    content=scrubbed_summary.scrubbed_text,
                    secret_hits=scrubbed_summary.secret_hits,
                ),
            )
            if negatives:
                rl_payload = json.dumps(
                    {
                        "task_id": tid,
                        "domain": dom,
                        "failure_bucket": negatives[-1][1],
                        "resolved_by": r["resolved_by"],
                        "prompt": prompt[:240],
                    },
                    ensure_ascii=False,
                )
                scrubbed_rl = scrub_text(rl_payload)
                redis_client.xadd_turn(
                    "stm:distill:queue",
                    NormalizedTurn(
                        harness="agora_complex_campaign_rl",
                        session_id=f"campaign_v22_{tid}",
                        role="assistant",
                        content=scrubbed_rl.scrubbed_text,
                        secret_hits=scrubbed_rl.secret_hits,
                    ),
                )
            redis_pushed += 1

    # Add targeted failure-bucket drills
    for idx, dr in enumerate(TARGETED_DRILLS, 1):
        new_sft.append(
            {
                "messages": [
                    {"role": "user", "content": dr["prompt"]},
                    {"role": "assistant", "content": dr["chosen"]},
                ],
                "domain": dr["domain"],
                "task_id": f"drill_v22_{idx:02d}",
                "source": f"failure_targeted_drill:{dr['bucket']}",
            }
        )
        new_dpo.append(
            {
                "prompt": dr["prompt"],
                "chosen": dr["chosen"],
                "rejected": dr["rejected"],
                "domain": dr["domain"],
                "task_id": f"drill_v22_{idx:02d}",
                "failure_bucket": dr["bucket"],
                "verifier_critique": f"Targeted drill for observed bucket: {dr['bucket']}",
            }
        )
        new_grpo.append(
            {
                "prompt": dr["prompt"],
                "domain": dr["domain"],
                "task_id": f"drill_v22_{idx:02d}",
                "rollouts": [
                    {"completion": dr["chosen"], "reward": 1.0, "advantage": 1.0},
                    {"completion": dr["rejected"], "reward": -1.0, "advantage": -1.0},
                ],
            }
        )

    # Merge into Disk-2 nocturnal 05:00 UTC Dream datasets
    c_jepa = _merge_unique(DREAM_DIR / "lora_sft_jepa_x.jsonl", new_sft)
    c_gwaya = _merge_unique(DREAM_DIR / "lora_sft_gwaya.jsonl", new_sft)
    c_gwen = _merge_unique(
        DREAM_DIR / "lora_sft_gwen.jsonl",
        [row for row in new_sft if row["domain"] in ("lean4", "rust", "math", "physics")],
    )
    c_dpo = _merge_unique(DREAM_DIR / "rl_dpo_cascade_pairs.jsonl", new_dpo)
    c_grpo = _merge_unique(DREAM_DIR / "rl_grpo_verifier_groups.jsonl", new_grpo)
    c_comb = _merge_unique(DREAM_DIR / "dream_combined_stream.jsonl", new_sft)
    i4_split = split_lesson_i4_corpus(DREAM_DIR / "dream_combined_stream.jsonl", output_dir=DREAM_DIR / "lesson_i4_split")

    hist = split["failure_taxonomy_histogram"]
    total_f = max(1, sum(hist.values()))
    sampling_weights = {k: round(v / total_f, 4) for k, v in hist.items()}

    plan = {
        "schema": "agora.dream.v2_2_0_retraining_plan/1.0",
        "generated_utc": datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds"),
        "scheduled_dream_window_utc": "05:00 UTC (cron: run_cron_agora_dream_posttrain.sh)",
        "campaign_empirical_split": split["overall_split"],
        "campaign_by_domain": split["by_domain"],
        "campaign_by_wave": split["by_wave"],
        "observed_failure_taxonomy": hist,
        "recommended_retraining_sampling_weights": sampling_weights,
        "redis_stm_sync": {"reachable": redis_ok, "traces_added": redis_pushed},
        "new_v2_2_0_trajectories_harvested": {
            "from_live_cascade_failures": harvested_from_cascade,
            "from_targeted_drills": len(TARGETED_DRILLS),
            "new_sft_rows": len(new_sft),
            "new_dpo_pairs": len(new_dpo),
            "new_grpo_groups": len(new_grpo),
        },
        "expanded_dream_dataset_totals": {
            "lora_sft_jepa_x": c_jepa,
            "lora_sft_gwaya": c_gwaya,
            "lora_sft_gwen": c_gwen,
            "rl_dpo_cascade_pairs": c_dpo,
            "rl_grpo_verifier_groups": c_grpo,
            "dream_combined_stream": c_comb,
            "shuffled_negative_control": i4_split["shuffled_control_count"],
        },
        "architectural_upgrades_for_tonight_v2_2_0": [
            {
                "target": "GWAYA Generation Backbone",
                "root_cause": "Base Qwen/Qwen2.5-3B exhibited ChatML import-loop degeneration on free-form generation despite 0.8434 DPO AUROC.",
                "action": "Migrate GWAYA generator adapter to locally cached Instruct backbone (Qwen/Qwen3-4B-Instruct-2507 or Qwen/Qwen2.5-1.5B-Instruct) while retaining Qwen2.5-3B P0-DPO as verifier/reranker.",
            },
            {
                "target": "JEPA-X 1.5B Turn-1 Multi-Function Reasoning",
                "root_cause": "1.5B succeeded on focused Rust Turn-1 (CS_2B) but failed multi-function Python/math specs on Turn-1 before 7B repaired them on Turn-2.",
                "action": "Train JEPA-X v2.2.0 on full multi-function Turn-1 failure -> Turn-2/Frontier verified repair DPO + Reference-Anchored GRPO inside ker(V_0) (max_k=384, prose_delta <= 0.002).",
            },
            {
                "target": "Constructive Lean 4 & Exact Rational Algebra (7B Spot T4 / Gwen)",
                "root_cause": "Lean 4.34/4.36 core constructive proofs (no Mathlib, no Classical.choice) and exact Fraction/SNF algebra had the highest Frontier escalation rate.",
                "action": "Run Stage-3 7B NF4 P0-GRPO (`Qwen/Qwen2.5-Coder-7B-Instruct` via Spot T4 auto-poweroff) specifically upweighting `lean_tactic_or_type_fail` and `math_or_assertion_fail` buckets.",
            },
        ],
    }
    PLAN_OUT.parent.mkdir(parents=True, exist_ok=True)
    PLAN_OUT.write_text(json.dumps(plan, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(json.dumps(plan, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

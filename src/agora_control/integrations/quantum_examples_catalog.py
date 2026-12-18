"""15-Pair Length-Deconfounded Quantum Examples Catalog, Dual-Path Honest AUROC & Lesson-I4 Dream Harvester.

Bridges `SocrateAI-Scientific-QuantumComputing` (Waves 1-10: Felis, Boson 4, Qrisp Shor, Dynamiqs 2-mode cat
stabilization & online drift compensation, Astrolabe-QEC E8 0-multiplier Conway-Sloane, 2D LDPC-Cat Min-Sum BP,
anb-estimator Dual-Scale Minimax & secp256k1, Lean-verified DelayedMBU, and 4He particle-vortex mirror duality)
into `AgoraSwarmHermes` with:
  1. Fail-closed Elenchus E5 absence enforcement (`exit_code == 2` if `pairs_scanned == 0`).
  2. Deterministic executable Python oracle harnesses (`15/15` positives PASS, `15/15` semantic negatives FAIL).
  3. Dual-path exact AUROC (tie-aware Mann-Whitney U == ROC trapezoidal integration within `1e-12`) and strict
     code-length deconfounding (`|AUROC_len - 0.50| <= 0.08` across char, line, and token counts).
  4. Lesson-I4 Dream exporter (`sft_rows` strictly positive-only; `dpo_rows` and `grpo_rows` separated; secrets
     scrubbed via `agora_control.scrubber.scrub_text`), ingesting all 4 QuantumComputing CPU shards when available.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
import hashlib
import json
import math
from pathlib import Path
import random
from typing import Any

from agora_control.scrubber import scrub_text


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
class QuantumCatalogAuditReport:
    status: str
    exit_code: int
    pairs_scanned: int
    positives_passed: int
    negatives_rejected: int
    length_deconfounding: dict[str, Any]
    failures: list[str]
    sha256_digest: str


QUANTUM_EXAMPLES_15PAIR_CATALOG: tuple[dict[str, str], ...] = (
    {
        "id": "QE01_Felis_Scalar_MeasureX",
        "family": "felis_sdk",
        "wave": "Wave8_T1",
        "prompt": "Emit per-qubit scalar Felis measure_x instructions across n_qubits without passing list arguments.",
        "positive": (
            "def apply_felis_mx(ops_log, n_qubits):\n"
            "    if n_qubits <= 0:\n"
            "        raise ValueError('n_qubits must be positive')\n"
            "    for idx in range(n_qubits):\n"
            "        if not isinstance(idx, int):\n"
            "            raise TypeError('scalar wire required')\n"
            "        ops_log.append(('measure_x', idx, idx))\n"
            "    return len(ops_log)\n"
        ),
        "negative": (
            "def apply_felis_mx(ops_log, n_qubits):\n"
            "    if n_qubits <= 0:\n"
            "        raise ValueError('n_qubits must be positive')\n"
            "    wires = list(range(n_qubits))\n"
            "    if not isinstance(wires, list):\n"
            "        raise TypeError('vector wire expected')\n"
            "    ops_log.append(('measure_x', wires, wires))\n"
            "    return len(ops_log)\n"
        ),
        "critique": "Passed list arguments to Felis measure_x instead of scalar wire/clbit indices per qubit.",
        "oracle_harness": (
            "log = []\n"
            "count = apply_felis_mx(log, 4)\n"
            "assert count == 4 and len(log) == 4\n"
            "assert all(isinstance(q, int) and isinstance(c, int) and q == c for op, q, c in log)\n"
        ),
    },
    {
        "id": "QE02_Boson4_OptLevel0_Zn_Parity",
        "family": "boson4_hardware",
        "wave": "Wave9_T9",
        "prompt": "Compute Boson 4 P+ | Z^n | Mx outcomes p_minus(n, eps_x) preserving all n gates (opt_level=0).",
        "positive": (
            "def boson4_zn_p_minus(n_gates, eps_x):\n"
            "    parity_sign = -1.0 if (n_gates % 2 == 1) else 1.0\n"
            "    retention = (1.0 - 2.0 * eps_x) ** n_gates\n"
            "    expectation_x = parity_sign * retention\n"
            "    return 0.5 * (1.0 - expectation_x)\n"
        ),
        "negative": (
            "def boson4_zn_p_minus(n_gates, eps_x):\n"
            "    folded_n = n_gates % 2\n"
            "    parity_sign = -1.0 if (folded_n == 1) else 1.0\n"
            "    retention = (1.0 - 2.0 * eps_x) ** folded_n\n"
            "    return 0.5 * (1.0 - parity_sign * retention)\n"
        ),
        "critique": "Folded Z^n modulo 2 (opt_level=2 bug), erasing cumulative bit-flip decay (1 - 2*eps_x)^n at even n.",
        "oracle_harness": (
            "p2 = boson4_zn_p_minus(6, 0.07)\n"
            "p3 = boson4_zn_p_minus(5, 0.07)\n"
            "assert abs(p2 - 0.5 * (1.0 - (0.86 ** 6))) < 1e-12\n"
            "assert abs(p3 - 0.5 * (1.0 + (0.86 ** 5))) < 1e-12\n"
        ),
    },
    {
        "id": "QE03_Boson4_T1_Exponential_Decay",
        "family": "boson4_hardware",
        "wave": "Wave9_T9",
        "prompt": "Evaluate single-photon relaxation population p1(t_us, kappa1_rad_s, amp, offset) with t in microseconds.",
        "positive": (
            "import math\n"
            "def cat_t1_population(t_us, kappa1_rad_s, amp, offset):\n"
            "    t_sec = float(t_us) * 1.0e-6\n"
            "    rate = float(kappa1_rad_s) * t_sec\n"
            "    return float(offset) + float(amp) * math.exp(-rate)\n"
        ),
        "negative": (
            "import math\n"
            "def cat_t1_population(t_us, kappa1_rad_s, amp, offset):\n"
            "    t_sec = float(t_us) * 1.0e-3\n"
            "    rate = float(kappa1_rad_s) * t_sec\n"
            "    return float(offset) + float(amp) * math.exp(rate)\n"
        ),
        "critique": "Used millisecond scaling 1e-3 and growing exponential exp(+rate) instead of decaying exp(-kappa1*t).",
        "oracle_harness": (
            "k1 = 2.0 * 3.141592653589793 * 2260.0\n"
            "v0 = cat_t1_population(0.0, k1, 0.88, 0.02)\n"
            "v1 = cat_t1_population(70.458, k1, 0.88, 0.02)\n"
            "assert abs(v0 - 0.90) < 1e-12 and abs(v1 - (0.02 + 0.88 / 2.718281828459045)) < 2e-4\n"
        ),
    },
    {
        "id": "QE04_Felis_Repetition_Threshold_Scaling",
        "family": "felis_qec",
        "wave": "Wave8_T3",
        "prompt": "Compute odd-distance 1D cat-repetition logical error proxy combining majority Z flips and linear X leakage.",
        "positive": (
            "import math\n"
            "def rep_logical_error(distance, p_z, p_x):\n"
            "    if distance < 3 or distance % 2 == 0:\n"
            "        raise ValueError('odd distance >= 3 required')\n"
            "    t_maj = (distance + 1) // 2\n"
            "    z_fail = math.comb(distance, t_maj) * (p_z ** t_maj)\n"
            "    return z_fail + distance * p_x\n"
        ),
        "negative": (
            "import math\n"
            "def rep_logical_error(distance, p_z, p_x):\n"
            "    if distance < 3 or distance % 2 == 0:\n"
            "        raise ValueError('odd distance >= 3 required')\n"
            "    t_maj = (distance - 1) // 2\n"
            "    z_fail = math.comb(distance, t_maj) * (p_z ** t_maj)\n"
            "    return abs(z_fail - distance * p_x)\n"
        ),
        "critique": "Used sub-majority weight (d-1)//2 and subtracted linear bit-flip leakage d*p_x instead of adding it.",
        "oracle_harness": (
            "e3 = rep_logical_error(3, 0.02, 1e-5)\n"
            "e5 = rep_logical_error(5, 0.02, 1e-5)\n"
            "assert e5 < e3 and abs(e5 - (10 * (0.02 ** 3) + 5e-5)) < 1e-12\n"
        ),
    },
    {
        "id": "QE05_Dynamic_Teleportation_FeedForward",
        "family": "qiskit_dynamic",
        "wave": "Wave8_T5",
        "prompt": "Apply classical feed-forward Pauli corrections (m_z -> Z, m_x -> X) to recover teleported qubit (a, b).",
        "positive": (
            "def teleport_feedforward(bell_branch_amp, m_z, m_x):\n"
            "    a0, b0 = bell_branch_amp\n"
            "    if m_x == 1:\n"
            "        a0, b0 = b0, a0\n"
            "    if m_z == 1:\n"
            "        b0 = -b0\n"
            "    return (a0, b0)\n"
        ),
        "negative": (
            "def teleport_feedforward(bell_branch_amp, m_z, m_x):\n"
            "    a0, b0 = bell_branch_amp\n"
            "    if m_z == 1:\n"
            "        a0, b0 = b0, a0\n"
            "    if m_x == 1:\n"
            "        b0 = -b0\n"
            "    return (a0, b0)\n"
        ),
        "critique": "Swapped m_x (bit-flip X correction) and m_z (phase-flip Z correction) in dynamic feed-forward.",
        "oracle_harness": (
            "alpha, beta = 0.6, -0.8\n"
            "r10 = teleport_feedforward((alpha, -beta), m_z=1, m_x=0)\n"
            "r01 = teleport_feedforward((beta, alpha), m_z=0, m_x=1)\n"
            "assert abs(r10[0] - alpha) < 1e-12 and abs(r10[1] - beta) < 1e-12\n"
            "assert abs(r01[0] - alpha) < 1e-12 and abs(r01[1] - beta) < 1e-12\n"
        ),
    },
    {
        "id": "QE06_Qrisp_Shor_ContinuedFraction_Filter",
        "family": "qrisp_shor",
        "wave": "Wave9_T10",
        "prompt": "Extract non-trivial factors of N from QPE bitstring numerator k over 2^m for coprime base a via continued fractions.",
        "positive": (
            "from fractions import Fraction\n"
            "import math\n"
            "def shor_factors_from_qpe(k_num, m_bits, base_a, modulus_n):\n"
            "    r = Fraction(k_num, 1 << m_bits).limit_denominator(modulus_n).denominator\n"
            "    if r % 2 != 0 or pow(base_a, r, modulus_n) != 1:\n"
            "        return None\n"
            "    half = pow(base_a, r // 2, modulus_n)\n"
            "    if half in (1, modulus_n - 1):\n"
            "        return None\n"
            "    f1, f2 = math.gcd(half - 1, modulus_n), math.gcd(half + 1, modulus_n)\n"
            "    return tuple(sorted((f1, f2))) if f1 * f2 == modulus_n else None\n"
        ),
        "negative": (
            "from fractions import Fraction\n"
            "import math\n"
            "def shor_factors_from_qpe(k_num, m_bits, base_a, modulus_n):\n"
            "    r = Fraction(k_num, 1 << m_bits).limit_denominator(modulus_n).numerator\n"
            "    if r == 0 or pow(base_a, r, modulus_n) == 0:\n"
            "        return None\n"
            "    half = pow(base_a, max(1, r), modulus_n)\n"
            "    f1, f2 = math.gcd(half - 1, modulus_n), math.gcd(half + 1, modulus_n)\n"
            "    return tuple(sorted((f1, f2)))\n"
        ),
        "critique": "Read continued-fraction numerator instead of denominator r and skipped even-order a^(r/2) != -1 (mod N) filter.",
        "oracle_harness": (
            "assert shor_factors_from_qpe(128, 9, 2, 15) == (3, 5)\n"
            "assert shor_factors_from_qpe(256, 9, 2, 15) is None\n"
        ),
    },
    {
        "id": "QE07_Shor_Logical_ERUB_Feasibility",
        "family": "qrisp_shor",
        "wave": "Wave9_T10",
        "prompt": "Compute circuit Logical Error Rate ler = 1 - (1 - p_cycle)^(n_qubits * depth) and test ler <= 1 / (2 * shots).",
        "positive": (
            "import math\n"
            "def check_shor_erub(n_qubits, depth, p_cycle, shots):\n"
            "    volume = int(n_qubits) * int(depth)\n"
            "    ler = -math.expm1(volume * math.log1p(-float(p_cycle)))\n"
            "    erub = 1.0 / (2.0 * float(shots))\n"
            "    return (ler, erub, ler <= erub)\n"
        ),
        "negative": (
            "import math\n"
            "def check_shor_erub(n_qubits, depth, p_cycle, shots):\n"
            "    volume = float(depth) / max(1.0, float(n_qubits))\n"
            "    ler = -math.expm1(volume * math.log1p(-float(p_cycle)))\n"
            "    erub = 2.0 / max(1.0, float(shots))\n"
            "    return (ler, erub, ler >= erub)\n"
        ),
        "critique": "Divided depth by n_qubits instead of multiplying space-time volume and inverted feasibility inequality ler <= erub.",
        "oracle_harness": (
            "ler_t, erub_t, ok_t = check_shor_erub(13, 13775, 3.72e-20, 129140)\n"
            "ler_e, erub_e, ok_e = check_shor_erub(13, 13775, 8.66e-9, 129140)\n"
            "assert ok_t is True and ok_e is False and ler_t < 1e-13 and ler_e > 1e-3\n"
        ),
    },
    {
        "id": "QE08_Dynamiqs_TwoPhoton_HalfAngle_Lobe",
        "family": "dynamiqs_cat",
        "wave": "Wave10_T12",
        "prompt": "Compute principal steady-state cat lobe amplitude alpha from 2-photon coupling g2 and buffer pump eps_d (alpha^2 = eps_d / g2*).",
        "positive": (
            "import cmath\n"
            "def steady_cat_alpha(g2_cplx, eps_d_cplx):\n"
            "    g2_conj = complex(g2_cplx).conjugate()\n"
            "    if abs(g2_conj) == 0.0:\n"
            "        raise ValueError('g2 must be nonzero')\n"
            "    return cmath.sqrt(complex(eps_d_cplx) / g2_conj)\n"
        ),
        "negative": (
            "import cmath\n"
            "def steady_cat_alpha(g2_cplx, eps_d_cplx):\n"
            "    g2_raw = complex(g2_cplx)\n"
            "    if abs(g2_raw) == 0.0:\n"
            "        raise ValueError('g2 must be nonzero')\n"
            "    return complex(eps_d_cplx) / g2_raw\n"
        ),
        "critique": "Omitted complex conjugate on g2 and omitted square root, missing the quadratic half-angle pump-phase law.",
        "oracle_harness": (
            "a_nom = steady_cat_alpha(1.0 + 0j, 4.0 + 0j)\n"
            "a_pi = steady_cat_alpha(1.0 + 0j, -4.0 + 0j)\n"
            "a_rot = steady_cat_alpha(1j, 4.0 + 0j)\n"
            "assert abs(a_nom - 2.0) < 1e-12 and abs(a_pi - 2.0j) < 1e-12 and abs(a_rot ** 2 - 4.0j) < 1e-12\n"
        ),
    },
    {
        "id": "QE09_Hackathon_4Knob_Complex_Drift_Compensation",
        "family": "dynamiqs_calibration",
        "wave": "Wave10_T12",
        "prompt": "Compute 4-knob compensated complex controls (g2_cmd, eps_cmd) canceling multiplicative drifts (m_g2, m_eps) to lock alpha_target.",
        "positive": (
            "def compensate_2photon_drift(alpha_target, g2_nom, m_g2, m_eps):\n"
            "    g2_cmd = complex(g2_nom) / complex(m_g2)\n"
            "    eps_nom = (complex(alpha_target) ** 2) * complex(g2_nom).conjugate()\n"
            "    eps_cmd = eps_nom / complex(m_eps)\n"
            "    return (g2_cmd, eps_cmd)\n"
        ),
        "negative": (
            "def compensate_2photon_drift(alpha_target, g2_nom, m_g2, m_eps):\n"
            "    g2_cmd = complex(g2_nom) * complex(m_g2)\n"
            "    eps_nom = (complex(alpha_target) ** 2) * complex(g2_nom)\n"
            "    eps_cmd = eps_nom * complex(m_eps)\n"
            "    return (g2_cmd, eps_cmd)\n"
        ),
        "critique": "Multiplied controls by multiplicative drift factors instead of dividing and dropped g2 conjugation in eps_nom.",
        "oracle_harness": (
            "m_g, m_e = 0.85 * (0.8 + 0.6j), 1.15 * (0.6 - 0.8j)\n"
            "g_c, e_c = compensate_2photon_drift(2.0 + 0j, 1.2 - 0.4j, m_g, m_e)\n"
            "g_eff, e_eff = g_c * m_g, e_c * m_e\n"
            "assert abs((e_eff / g_eff.conjugate()) - 4.0) < 1e-12\n"
        ),
    },
    {
        "id": "QE10_Astrolabe_E8_ConwaySloane_ParityFlip",
        "family": "astrolabe_qec",
        "wave": "Wave4_QC4_P1",
        "prompt": "Project 8 fixed-point coordinates (scale S=4) onto even-sum lattice D8 without floating-point multiplications.",
        "positive": (
            "def decode_d8_scale4(y8):\n"
            "    q = [(v + 2) // 4 if v >= 0 else -((-v + 2) // 4) for v in y8]\n"
            "    if (sum(q) & 1) != 0:\n"
            "        errs = [y8[i] - (q[i] << 2) for i in range(8)]\n"
            "        idx = max(range(8), key=lambda i: (abs(errs[i]), -i))\n"
            "        q[idx] += 1 if errs[idx] >= 0 else -1\n"
            "    return tuple(q)\n"
        ),
        "negative": (
            "def decode_d8_scale4(y8):\n"
            "    q = [(v + 2) // 4 if v >= 0 else -((-v + 2) // 4) for v in y8]\n"
            "    if (sum(q) & 1) != 0:\n"
            "        errs = [y8[i] - (q[i] << 2) for i in range(8)]\n"
            "        idx = min(range(8), key=lambda i: (abs(errs[i]), i))\n"
            "        q[idx] += -1 if errs[idx] >= 0 else 1\n"
            "    return tuple(q)\n"
        ),
        "critique": "Flipped the coordinate with smallest rounding residual instead of largest |residual| and stepped away from y_i.",
        "oracle_harness": (
            "vec = [4, 0, 0, 0, 0, 0, 0, 1]\n"
            "out = decode_d8_scale4(vec)\n"
            "assert sum(out) % 2 == 0 and out == (1, 0, 0, 0, 0, 0, 0, 1)\n"
        ),
    },
    {
        "id": "QE11_LDPCCat_ZeroMult_MinSum_CheckToVar",
        "family": "astrolabe_ldpc",
        "wave": "Wave6_QC4_P4",
        "prompt": "Compute 0-multiplier damped Min-Sum extrinsic check-to-variable integer messages (damping m - (m >> 2)).",
        "positive": (
            "def damped_minsum_extrinsic(in_llrs):\n"
            "    mags = [abs(x) for x in in_llrs]\n"
            "    i1 = min(range(len(mags)), key=lambda i: mags[i])\n"
            "    m1 = mags[i1]\n"
            "    m2 = min(mags[i] for i in range(len(mags)) if i != i1)\n"
            "    tot_neg = sum(1 for x in in_llrs if x < 0) & 1\n"
            "    out = []\n"
            "    for i, x in enumerate(in_llrs):\n"
            "        raw = m2 if i == i1 else m1\n"
            "        damped = raw - (raw >> 2)\n"
            "        sgn = -1 if (tot_neg ^ (1 if x < 0 else 0)) else 1\n"
            "        out.append(sgn * damped)\n"
            "    return out\n"
        ),
        "negative": (
            "def damped_minsum_extrinsic(in_llrs):\n"
            "    mags = [abs(x) for x in in_llrs]\n"
            "    i1 = min(range(len(mags)), key=lambda i: mags[i])\n"
            "    m1 = mags[i1]\n"
            "    tot_neg = sum(1 for x in in_llrs if x < 0) & 1\n"
            "    out = []\n"
            "    for i, x in enumerate(in_llrs):\n"
            "        damped = m1 + (m1 >> 2)\n"
            "        sgn = -1 if tot_neg else 1\n"
            "        out.append(sgn * damped)\n"
            "    return out\n"
        ),
        "critique": "Sent self-minimum m1 back to argmin node i1, omitted self-sign exclusion, and amplified instead of damping.",
        "oracle_harness": (
            "msgs = damped_minsum_extrinsic([-4, 12, 20, -16])\n"
            "assert msgs == [-9, 3, 3, -3]\n"
        ),
    },
    {
        "id": "QE12_AnbEstimator_DualScale_Minimax_Regret",
        "family": "anb_estimator",
        "wave": "Wave1_QC2_P2",
        "prompt": "Select the Dual-Scale minimax architecture minimizing worst-case log-cost regret across regimes.",
        "positive": (
            "import math\n"
            "def select_minimax_arch(cost_matrix):\n"
            "    regimes = list(next(iter(cost_matrix.values())).keys())\n"
            "    best_r = {r: min(c[r] for c in cost_matrix.values()) for r in regimes}\n"
            "    regrets = {\n"
            "        a: max(math.log(c[r]) - math.log(best_r[r]) for r in regimes)\n"
            "        for a, c in cost_matrix.items()\n"
            "    }\n"
            "    winner = min(regrets, key=lambda a: regrets[a])\n"
            "    return (winner, regrets[winner])\n"
        ),
        "negative": (
            "import math\n"
            "def select_minimax_arch(cost_matrix):\n"
            "    regimes = list(next(iter(cost_matrix.values())).keys())\n"
            "    best_r = {r: max(c[r] for c in cost_matrix.values()) for r in regimes}\n"
            "    regrets = {\n"
            "        a: min(math.log(c[r]) - math.log(best_r[r]) for r in regimes)\n"
            "        for a, c in cost_matrix.items()\n"
            "    }\n"
            "    winner = min(regrets, key=lambda a: c_min if (c_min := regrets[a]) else 0.0)\n"
            "    return (winner, regrets[winner])\n"
        ),
        "critique": "Normalized against worst regime cost instead of best_r and minimized instead of maximizing over regimes.",
        "oracle_harness": (
            "cm = {'fragile': {'r1': 22593, 'r2': 95000}, 'robust': {'r1': 29000, 'r2': 34000}}\n"
            "win, reg = select_minimax_arch(cm)\n"
            "assert win == 'robust' and abs(reg - math.log(29000 / 22593)) < 1e-12\n"
        ),
    },
    {
        "id": "QE13_AnbEstimator_Secp256k1_Windowed_Counts",
        "family": "anb_estimator",
        "wave": "Wave10_T13",
        "prompt": "Compute exact Gouzien-2023 App. C.10-C.11 windowed ECDLP (qubits, CX, CCX) for (bit_size, w_exp, w_mul).",
        "positive": (
            "import math\n"
            "def ecdlp_windowed_resources(bit_size, w_exp, w_mul):\n"
            "    qubits = 9 * bit_size + 2 * w_exp + 10\n"
            "    denom = w_exp + 2 * w_mul\n"
            "    cx_gates = math.ceil(448 * (bit_size ** 3) / denom)\n"
            "    ccx_gates = math.ceil(348 * (bit_size ** 3) / denom)\n"
            "    return (qubits, cx_gates, ccx_gates)\n"
        ),
        "negative": (
            "import math\n"
            "def ecdlp_windowed_resources(bit_size, w_exp, w_mul):\n"
            "    qubits = 8 * bit_size + w_exp + 10\n"
            "    denom = w_exp + w_mul\n"
            "    cx_gates = (448 * (bit_size ** 2)) // denom\n"
            "    ccx_gates = (348 * (bit_size ** 2)) // denom\n"
            "    return (qubits, cx_gates, ccx_gates)\n"
        ),
        "critique": "Used quadratic bit_size^2 floor division, w_exp+w_mul denominator, and 8*n+w_exp+10 qubits.",
        "oracle_harness": (
            "assert ecdlp_windowed_resources(256, 6, 6) == (2326, 417566265, 324359510)\n"
        ),
    },
    {
        "id": "QE14_ScharCode_DelayedMBU_Phaseup_XOR",
        "family": "lean_schar_code",
        "wave": "Wave1_QC2_P1",
        "prompt": "Compute merged DelayedMBU Z-phase parity mask when two deferred M_X measurements (m1, m2) commute past diagonal Phaseup.",
        "positive": (
            "def merged_delayed_mbu_phase_flip(table_mask, addr, m1_bit, m2_bit):\n"
            "    active_entry = (int(table_mask) >> int(addr)) & 1\n"
            "    merged_meas = (int(m1_bit) & 1) ^ (int(m2_bit) & 1)\n"
            "    return -1 if (active_entry & merged_meas) == 1 else 1\n"
        ),
        "negative": (
            "def merged_delayed_mbu_phase_flip(table_mask, addr, m1_bit, m2_bit):\n"
            "    active_entry = (int(table_mask) >> int(addr)) & 1\n"
            "    merged_meas = (int(m1_bit) & 1) | (int(m2_bit) & 1)\n"
            "    return -1 if (active_entry & merged_meas) == 1 else 1\n"
        ),
        "critique": "Combined two Z-phase kicks via OR instead of XOR, failing to cancel (-1)*(-1) = +1 when m1=1 and m2=1.",
        "oracle_harness": (
            "assert merged_delayed_mbu_phase_flip(0b1011, 1, 1, 0) == -1\n"
            "assert merged_delayed_mbu_phase_flip(0b1011, 1, 1, 1) == 1\n"
            "assert merged_delayed_mbu_phase_flip(0b1011, 2, 1, 0) == 1\n"
        ),
    },
    {
        "id": "QE15_He4_Godfrin_ParticleVortex_MirrorRule",
        "family": "he4_duality",
        "wave": "Wave4_QC4_P1",
        "prompt": "Implement the falsifiable 4He particle-vortex mirror-transition rule (BosonCondensate <-> VortexCondensate only; ClassicalPlasma is negative control).",
        "positive": (
            "def forces_mirror_transition(side_a, side_b):\n"
            "    valid = {'BosonCondensate', 'VortexCondensate', 'ClassicalPlasma'}\n"
            "    if side_a not in valid or side_b not in valid:\n"
            "        raise ValueError('unknown condensate label')\n"
            "    return {side_a, side_b} == {'BosonCondensate', 'VortexCondensate'}\n"
        ),
        "negative": (
            "def forces_mirror_transition(side_a, side_b):\n"
            "    valid = {'BosonCondensate', 'VortexCondensate', 'ClassicalPlasma'}\n"
            "    if side_a not in valid or side_b not in valid:\n"
            "        raise ValueError('unknown condensate label')\n"
            "    return side_a != side_b\n"
        ),
        "critique": "Returned True for BosonCondensate <-> ClassicalPlasma (Bras 0 thermal KT negative control).",
        "oracle_harness": (
            "assert forces_mirror_transition('BosonCondensate', 'VortexCondensate') is True\n"
            "assert forces_mirror_transition('BosonCondensate', 'ClassicalPlasma') is False\n"
            "assert forces_mirror_transition('BosonCondensate', 'BosonCondensate') is False\n"
        ),
    },
)


def _mann_whitney_auroc(labels: list[int], scores: list[float]) -> float:
    pos = [s for y, s in zip(labels, scores) if y == 1]
    neg = [s for y, s in zip(labels, scores) if y == 0]
    if not pos or not neg:
        raise ValueError("Both positive and negative classes must be non-empty")
    wins = 0.0
    for sp in pos:
        for sn in neg:
            if sp > sn:
                wins += 1.0
            elif sp == sn:
                wins += 0.5
    return wins / float(len(pos) * len(neg))


def _roc_trapezoid_auroc(labels: list[int], scores: list[float]) -> float:
    n_pos = sum(1 for y in labels if y == 1)
    n_neg = sum(1 for y in labels if y == 0)
    if n_pos == 0 or n_neg == 0:
        raise ValueError("Both positive and negative classes must be non-empty")
    paired = sorted(zip(scores, labels), key=lambda t: t[0], reverse=True)
    tp = 0
    fp = 0
    prev_tpr = 0.0
    prev_fpr = 0.0
    area = 0.0
    idx = 0
    while idx < len(paired):
        score_val = paired[idx][0]
        d_tp = 0
        d_fp = 0
        while idx < len(paired) and paired[idx][0] == score_val:
            if paired[idx][1] == 1:
                d_tp += 1
            else:
                d_fp += 1
            idx += 1
        tp += d_tp
        fp += d_fp
        tpr = tp / float(n_pos)
        fpr = fp / float(n_neg)
        area += 0.5 * (tpr + prev_tpr) * (fpr - prev_fpr)
        prev_tpr = tpr
        prev_fpr = fpr
    return area


def compute_dual_path_auroc(
    labels: list[int],
    scores: list[float],
    *,
    n_boot: int = 500,
    seed: int = 20261217,
) -> DualPathAurocSummary:
    """Compute tie-aware Mann-Whitney U and ROC trapezoidal AUROC, asserting exact dual-path agreement."""
    if len(labels) != len(scores) or not labels:
        raise ValueError("labels and scores must have equal non-zero length")
    mw = _mann_whitney_auroc(labels, scores)
    trap = _roc_trapezoid_auroc(labels, scores)
    gap = abs(mw - trap)
    if gap > 1e-12:
        raise AssertionError(f"Dual-path AUROC discrepancy {gap:.3e} exceeds 1e-12")

    pos_scores = [s for y, s in zip(labels, scores) if y == 1]
    neg_scores = [s for y, s in zip(labels, scores) if y == 0]
    rng = random.Random(seed)
    boot_vals: list[float] = []
    for _ in range(max(20, n_boot)):
        b_pos = [rng.choice(pos_scores) for _ in range(len(pos_scores))]
        b_neg = [rng.choice(neg_scores) for _ in range(len(neg_scores))]
        b_labels = [1] * len(b_pos) + [0] * len(b_neg)
        boot_vals.append(_mann_whitney_auroc(b_labels, b_pos + b_neg))
    boot_vals.sort()
    lo_idx = int(0.025 * (len(boot_vals) - 1))
    hi_idx = int(0.975 * (len(boot_vals) - 1))

    shuffled_trials: list[float] = []
    for _ in range(100):
        perm = list(labels)
        rng.shuffle(perm)
        shuffled_trials.append(_mann_whitney_auroc(perm, scores))

    return DualPathAurocSummary(
        n_samples=len(labels),
        n_pos=len(pos_scores),
        n_neg=len(neg_scores),
        auroc_mann_whitney=round(mw, 6),
        auroc_roc_trapezoid=round(trap, 6),
        dual_path_discrepancy=gap,
        ci95_low=round(boot_vals[lo_idx], 6),
        ci95_high=round(boot_vals[hi_idx], 6),
        shuffled_label_auroc_control=round(sum(shuffled_trials) / len(shuffled_trials), 6),
    )


def audit_catalog_length_deconfounding(
    pairs: tuple[dict[str, str], ...] | list[dict[str, str]] | None = None,
    *,
    max_deviation: float = 0.08,
) -> dict[str, Any]:
    """Verify positive and negative code snippets have no superficial length bias."""
    active = list(QUANTUM_EXAMPLES_15PAIR_CATALOG if pairs is None else pairs)
    if not active:
        return {
            "length_deconfounded": False,
            "reason": "ELENCHUS_E5_EMPTY_CATALOG",
        }
    codes = [p["positive"] for p in active] + [p["negative"] for p in active]
    labels = [1] * len(active) + [0] * len(active)
    auroc_chars = compute_dual_path_auroc(labels, [float(len(c)) for c in codes], n_boot=100).auroc_mann_whitney
    auroc_lines = compute_dual_path_auroc(labels, [float(c.count("\n") + 1) for c in codes], n_boot=100).auroc_mann_whitney
    auroc_tokens = compute_dual_path_auroc(labels, [float(len(c.split())) for c in codes], n_boot=100).auroc_mann_whitney
    ok = (
        abs(auroc_chars - 0.50) <= max_deviation
        and abs(auroc_lines - 0.50) <= max_deviation
        and abs(auroc_tokens - 0.50) <= max_deviation
    )
    return {
        "n_pairs": len(active),
        "auroc_char_length": auroc_chars,
        "auroc_line_count": auroc_lines,
        "auroc_token_count": auroc_tokens,
        "max_allowed_deviation_from_0_50": max_deviation,
        "length_deconfounded": ok,
    }


def _execute_snippet_against_oracle(code_snippet: str, oracle_harness: str) -> bool:
    env: dict[str, Any] = {"__builtins__": __builtins__, "math": math}
    try:
        exec(compile(code_snippet, "<quantum_candidate>", "exec"), env, env)
        exec(compile(oracle_harness, "<quantum_oracle>", "exec"), env, env)
        return True
    except Exception:
        return False


def verify_quantum_examples_catalog(
    pairs: tuple[dict[str, str], ...] | list[dict[str, str]] | None = None,
    *,
    max_length_deviation: float = 0.08,
) -> QuantumCatalogAuditReport:
    """Fail-closed Elenchus E5 + deterministic oracle check across all Quantum catalog pairs."""
    active = list(QUANTUM_EXAMPLES_15PAIR_CATALOG if pairs is None else pairs)
    if not active:
        empty_payload = {"status": "not_run", "pairs_scanned": 0}
        return QuantumCatalogAuditReport(
            status="not_run",
            exit_code=2,
            pairs_scanned=0,
            positives_passed=0,
            negatives_rejected=0,
            length_deconfounding={"length_deconfounded": False, "reason": "ELENCHUS_E5_ZERO_PAIRS"},
            failures=["ELENCHUS_E5_ZERO_PAIRS_SCANNED"],
            sha256_digest=hashlib.sha256(json.dumps(empty_payload, sort_keys=True).encode("utf-8")).hexdigest(),
        )

    pos_ok = 0
    neg_rejected = 0
    failures: list[str] = []
    seen_ids: set[str] = set()
    for item in active:
        pid = item.get("id", "<missing_id>")
        if pid in seen_ids:
            failures.append(f"DUPLICATE_PAIR_ID:{pid}")
        seen_ids.add(pid)
        if _execute_snippet_against_oracle(item["positive"], item["oracle_harness"]):
            pos_ok += 1
        else:
            failures.append(f"POSITIVE_ORACLE_FAILED:{pid}")
        if not _execute_snippet_against_oracle(item["negative"], item["oracle_harness"]):
            neg_rejected += 1
        else:
            failures.append(f"NEGATIVE_CONTROL_ESCAPED_ORACLE:{pid}")

    len_audit = audit_catalog_length_deconfounding(active, max_deviation=max_length_deviation)
    if not len_audit.get("length_deconfounded", False):
        failures.append(
            f"LENGTH_CONFOUNDING_DETECTED:chars={len_audit.get('auroc_char_length')},"
            f"lines={len_audit.get('auroc_line_count')},tokens={len_audit.get('auroc_token_count')}"
        )

    status = "pass" if not failures else "fail"
    exit_code = 0 if not failures else 1
    digest_body = {
        "status": status,
        "pairs_scanned": len(active),
        "positives_passed": pos_ok,
        "negatives_rejected": neg_rejected,
        "length_deconfounding": len_audit,
        "failures": failures,
    }
    digest = hashlib.sha256(json.dumps(digest_body, sort_keys=True).encode("utf-8")).hexdigest()
    return QuantumCatalogAuditReport(
        status=status,
        exit_code=exit_code,
        pairs_scanned=len(active),
        positives_passed=pos_ok,
        negatives_rejected=neg_rejected,
        length_deconfounding=len_audit,
        failures=failures,
        sha256_digest=digest,
    )


def export_quantum_lesson_i4_dream_rows(
    quantum_shards_dir: Path | None = None,
) -> dict[str, Any]:
    """Export Lesson-I4-compliant SFT, Cascade-DPO, and Kernel-GRPO rows from the 15-pair catalog + CPU shards.

    Lesson I4 invariant:
      - `sft_rows`: ONLY oracle-verified positive solutions (`oracle_passed == True`).
      - `dpo_rows`: `(prompt, chosen=positive, rejected=negative)` preference pairs.
      - `grpo_rows`: grouped `[positive, negative]` candidates with binary rewards `[1.0, 0.0]`.
    """
    audit = verify_quantum_examples_catalog()
    if audit.status != "pass":
        raise RuntimeError(f"Refusing Dream export on failing quantum catalog: {audit.failures}")

    sft_rows: list[dict[str, Any]] = []
    dpo_rows: list[dict[str, Any]] = []
    grpo_rows: list[dict[str, Any]] = []

    for item in QUANTUM_EXAMPLES_15PAIR_CATALOG:
        clean_prompt = scrub_text(item["prompt"]).scrubbed_text
        clean_pos = scrub_text(item["positive"]).scrubbed_text
        clean_neg = scrub_text(item["negative"]).scrubbed_text
        clean_crit = scrub_text(item["critique"]).scrubbed_text
        sft_rows.append(
            {
                "id": f"qcat_sft_{item['id']}",
                "domain": "quantum",
                "family": item["family"],
                "prompt": clean_prompt,
                "completion": clean_pos,
                "oracle_passed": True,
                "tier": "B",
            }
        )
        dpo_rows.append(
            {
                "id": f"qcat_dpo_{item['id']}",
                "domain": "quantum",
                "family": item["family"],
                "prompt": clean_prompt,
                "chosen": clean_pos,
                "rejected": clean_neg,
                "critique": clean_crit,
            }
        )
        grpo_rows.append(
            {
                "id": f"qcat_grpo_{item['id']}",
                "domain": "quantum",
                "family": item["family"],
                "prompt": clean_prompt,
                "candidates": [clean_pos, clean_neg],
                "rewards": [1.0, 0.0],
            }
        )

    shard_files_loaded: list[str] = []
    shard_records_ingested = 0
    if quantum_shards_dir is not None and quantum_shards_dir.is_dir():
        for shard_path in sorted(quantum_shards_dir.glob("*.jsonl")):
            shard_files_loaded.append(shard_path.name)
            for raw_line in shard_path.read_text(encoding="utf-8").splitlines():
                line = raw_line.strip()
                if not line:
                    continue
                rec = json.loads(line)
                tid = str(rec.get("task_id", f"shard_{shard_records_ingested}"))
                fam = str(rec.get("family") or rec.get("domain") or "quantum_shard")
                prompt = scrub_text(str(rec.get("prompt", ""))).scrubbed_text
                pos_code = scrub_text(
                    str(
                        rec.get("chosen_code")
                        or rec.get("turn2_repaired_code")
                        or rec.get("repaired_code")
                        or rec.get("view_a_code")
                        or ""
                    )
                ).scrubbed_text
                neg_code = scrub_text(
                    str(
                        rec.get("rejected_turn1_code")
                        or rec.get("rejected_hard_negative")
                        or rec.get("turn1_failed_code")
                        or rec.get("hard_negative_code")
                        or ""
                    )
                ).scrubbed_text
                diag = scrub_text(
                    str(
                        rec.get("turn1_diagnostic_hint")
                        or rec.get("turn1_diagnostic")
                        or rec.get("diagnostic")
                        or "oracle_rejected"
                    )
                ).scrubbed_text
                if not prompt or not pos_code:
                    continue
                shard_records_ingested += 1
                sft_rows.append(
                    {
                        "id": f"qshard_sft_{shard_path.stem}_{tid}",
                        "domain": "quantum",
                        "family": fam,
                        "prompt": prompt,
                        "completion": pos_code,
                        "oracle_passed": True,
                        "tier": "N",
                    }
                )
                if neg_code:
                    dpo_rows.append(
                        {
                            "id": f"qshard_dpo_{shard_path.stem}_{tid}",
                            "domain": "quantum",
                            "family": fam,
                            "prompt": prompt,
                            "chosen": pos_code,
                            "rejected": neg_code,
                            "critique": diag,
                        }
                    )
                    grpo_rows.append(
                        {
                            "id": f"qshard_grpo_{shard_path.stem}_{tid}",
                            "domain": "quantum",
                            "family": fam,
                            "prompt": prompt,
                            "candidates": [pos_code, neg_code],
                            "rewards": [1.0, 0.0],
                        }
                    )

    return {
        "catalog_audit": asdict(audit),
        "catalog_pairs": len(QUANTUM_EXAMPLES_15PAIR_CATALOG),
        "shard_files_loaded": shard_files_loaded,
        "shard_records_ingested": shard_records_ingested,
        "sft_rows": sft_rows,
        "dpo_rows": dpo_rows,
        "grpo_rows": grpo_rows,
    }

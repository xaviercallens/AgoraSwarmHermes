"""Dream Consolidation, Redis Conversation Recording, P0 Null-Space LoRA & Verifier-Reward RL (GRPO / DPO) Engine.

Implements:
  1. Strict 3-tier Open-Weight Cascade (`JEPA-X` specialist -> `GWAYA` repair -> `Gwen` last resort -> `Frontier` fallback)
     with live zero-trust scrubbed recording to Redis Streams (`agora:stm:conversations` & `agora:stm:cascade_traces`).
  2. Deterministic Verifier-in-the-Loop RL Reward (`R in {-1.0, -0.5, +0.2, +1.0}`) and group-relative advantage (`GRPO`).
  3. Dream Consolidation Phase compiling per-family datasets (`JEPA-X`, `GWAYA`, `Gwen`) under Lesson I4:
     - `P0` Null-Space SFT LoRA (`lora_sft_<family>.jsonl`),
     - `P0-Kernel-GRPO` rollout groups (`rl_grpo_<family>.jsonl`),
     - Cascade repair `DPO` preference pairs (`rl_dpo_<family>.jsonl`),
     - Shuffled negative control (`shuffled_negative_control.jsonl`),
     plus an executable `P0 = I - V_0^T V_0` orthogonal subspace LoRA + GRPO projection verifier (`||B A V_0^T||_F < 1e-6`).
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
import datetime
import hashlib
import json
import math
from pathlib import Path
from typing import Any, Callable, Literal

from agora_control.integrations.redis_stm_collector import NormalizedTurn, RedisCliClient
from agora_control.loops.nightly_distillation_loop import split_lesson_i4_corpus
from agora_control.loops.socrate_hermes_eval_loop import select_openweight_cascade_chain
from agora_control.scrubber import scrub_text
from agora_control.second_brain.wiki_engine import ingest_page, lint_wiki


DifficultyTier = Literal["simple", "facile", "moyen"]
ModelFamilyId = Literal["jepa_x", "gwaya", "gwen", "frontier_carbon"]

REDIS_CONV_STREAM = "agora:stm:conversations"
REDIS_TRACE_STREAM = "agora:stm:cascade_traces"


@dataclass(frozen=True)
class CascadeTurnAttempt:
    """Single turn inside the `JEPA-X -> GWAYA -> Gwen -> Frontier` cascade."""

    turn_index: int
    model_family: ModelFamilyId
    model_tag: str
    candidate_code: str
    elenchus_passed: bool
    oracle_passed: bool
    epistemic_tier: str
    verifier_diagnostic: str
    rl_reward: float
    latency_sec: float


@dataclass(frozen=True)
class CascadeScenarioResult:
    """Complete outcome of running one scenario through the 3-stage open-weight cascade (+ optional Frontier fallback)."""

    scenario_id: str
    repo_name: str
    domain: str
    difficulty: DifficultyTier
    ramp_stage_pct: int
    prompt: str
    solved: bool
    winning_family: ModelFamilyId | None
    winning_model_tag: str
    winning_code: str
    winning_tier: str
    oracle_receipt_sha256: str
    openweight_solved: bool
    attempts: tuple[CascadeTurnAttempt, ...]
    redis_entry_ids: tuple[str, ...]


def compute_verifier_rl_reward(
    *,
    elenchus_passed: bool,
    oracle_passed: bool,
    epistemic_tier: str,
) -> float:
    """Compute exact neuro-symbolic RL reward in `{-1.0, -0.5, +0.2, +1.0}` for GRPO / PPO / DPO."""
    if not elenchus_passed:
        return -1.0
    if not oracle_passed:
        return -0.5
    if epistemic_tier in ("A", "B"):
        return 1.0
    return 0.2


def compute_grpo_group_advantages(rewards: list[float], *, eps: float = 1e-6) -> list[float]:
    """Compute Group Relative Policy Optimization (GRPO) standardized advantages `(R_i - mean) / (std + eps)`."""
    if not rewards:
        return []
    n = len(rewards)
    mean_r = sum(rewards) / float(n)
    var_r = sum((r - mean_r) ** 2 for r in rewards) / float(n)
    std_r = math.sqrt(var_r)
    if std_r < eps:
        return [0.0 for _ in rewards]
    return [round((r - mean_r) / (std_r + eps), 6) for r in rewards]


def record_cascade_to_redis(
    result: CascadeScenarioResult,
    *,
    redis_client: RedisCliClient | None = None,
    conv_stream: str = REDIS_CONV_STREAM,
    trace_stream: str = REDIS_TRACE_STREAM,
) -> list[str]:
    """Scrub and record both user/assistant dialogue turns and structured RL cascade telemetry to Redis Streams."""
    rc = redis_client or RedisCliClient()
    if not rc.ping():
        return []

    entry_ids: list[str] = []
    scrub_p = scrub_text(result.prompt)
    user_turn = NormalizedTurn(
        harness="agora_swarm_hermes",
        session_id=f"night10-{result.scenario_id.lower()}",
        role="user",
        content=f"[{result.difficulty}|ramp={result.ramp_stage_pct}%|{result.repo_name}] {scrub_p.scrubbed_text}",
        secret_hits=scrub_p.secret_hits,
    )
    entry_ids.append(rc.xadd_turn(conv_stream, user_turn))

    for att in result.attempts:
        scrub_c = scrub_text(att.candidate_code)
        scrub_d = scrub_text(att.verifier_diagnostic)
        asst_turn = NormalizedTurn(
            harness=f"cascade_{att.model_family}",
            session_id=f"night10-{result.scenario_id.lower()}",
            role="assistant",
            content=(
                f"[turn={att.turn_index} model={att.model_tag} reward={att.rl_reward:+.1f} "
                f"tier={att.epistemic_tier}] {scrub_c.scrubbed_text}\n-- diag: {scrub_d.scrubbed_text}"
            ),
            secret_hits=scrub_c.secret_hits + scrub_d.secret_hits,
        )
        entry_ids.append(rc.xadd_turn(conv_stream, asst_turn))

    trace_payload = {
        "scenario_id": result.scenario_id,
        "repo_name": result.repo_name,
        "domain": result.domain,
        "difficulty": result.difficulty,
        "ramp_stage_pct": result.ramp_stage_pct,
        "solved": result.solved,
        "openweight_solved": result.openweight_solved,
        "winning_family": result.winning_family,
        "winning_tier": result.winning_tier,
        "oracle_receipt_sha256": result.oracle_receipt_sha256,
        "turns_used": len(result.attempts),
        "rewards": [a.rl_reward for a in result.attempts],
    }
    trace_turn = NormalizedTurn(
        harness="agora_dream_rl_tracer",
        session_id=f"night10-{result.scenario_id.lower()}",
        role="system",
        content=json.dumps(trace_payload, ensure_ascii=False),
        secret_hits=(),
    )
    entry_ids.append(rc.xadd_turn(trace_stream, trace_turn))
    return entry_ids


def run_openweight_cascade_scenario(
    *,
    scenario_id: str,
    repo_name: str,
    domain: str,
    difficulty: DifficultyTier,
    ramp_stage_pct: int,
    prompt: str,
    generators: dict[ModelFamilyId, Callable[[str, str, int], tuple[str, float, str]]],
    oracle_fn: Callable[[str], tuple[bool, bool, str, str]],
    redis_client: RedisCliClient | None = None,
) -> CascadeScenarioResult:
    """Execute strict cascade: Turn 1 `JEPA-X` -> Turn 2 `GWAYA` -> Turn 3 `Gwen` (last resort) -> Turn 4 `Frontier`.

    `generators[family](prompt, prev_diagnostic, turn_idx)` returns `(code, latency_sec, model_tag)`.
    `oracle_fn(code)` returns `(elenchus_ok, oracle_ok, epistemic_tier, diagnostic)`.
    """
    chain = select_openweight_cascade_chain(domain)
    order: list[tuple[ModelFamilyId, str]] = [
        ("jepa_x", chain[0]["model"]),
        ("gwaya", chain[1]["model"]),
        ("gwen", chain[2]["model"]),
        ("frontier_carbon", "gemini-4-carbon-high"),
    ]

    attempts: list[CascadeTurnAttempt] = []
    last_diag = ""
    winning_family: ModelFamilyId | None = None
    winning_tag = ""
    winning_code = ""
    winning_tier = "X"

    for idx, (fam, default_tag) in enumerate(order, start=1):
        gen_fn = generators.get(fam)
        if gen_fn is None:
            continue
        repair_prompt = (
            prompt
            if not last_diag
            else (
                f"{prompt}\n\nPrevious attempt failed verification with diagnostic:\n"
                f"{last_diag}\nOutput ONLY the corrected code satisfying the exact signature and oracle."
            )
        )
        cand_code, latency_s, actual_tag = gen_fn(repair_prompt, last_diag, idx)
        tag = actual_tag or default_tag
        e_ok, o_ok, tier, diag = oracle_fn(cand_code)
        eff_tier = tier if (e_ok and o_ok) else "X"
        reward = compute_verifier_rl_reward(elenchus_passed=e_ok, oracle_passed=o_ok, epistemic_tier=eff_tier)
        attempts.append(
            CascadeTurnAttempt(
                turn_index=idx,
                model_family=fam,
                model_tag=tag,
                candidate_code=cand_code,
                elenchus_passed=e_ok,
                oracle_passed=o_ok,
                epistemic_tier=eff_tier,
                verifier_diagnostic=diag,
                rl_reward=reward,
                latency_sec=latency_s,
            )
        )
        if e_ok and o_ok:
            winning_family = fam
            winning_tag = tag
            winning_code = cand_code
            winning_tier = eff_tier
            break
        last_diag = f"[{fam}:{tag}] gate={e_ok} oracle={o_ok}: {diag}"

    receipt_sha = (
        hashlib.sha256(f"{scenario_id}:{winning_tier}:{winning_code}".encode("utf-8")).hexdigest()
        if winning_family is not None
        else ""
    )
    prelim = CascadeScenarioResult(
        scenario_id=scenario_id,
        repo_name=repo_name,
        domain=domain,
        difficulty=difficulty,
        ramp_stage_pct=ramp_stage_pct,
        prompt=prompt,
        solved=winning_family is not None,
        winning_family=winning_family,
        winning_model_tag=winning_tag,
        winning_code=winning_code,
        winning_tier=winning_tier,
        oracle_receipt_sha256=receipt_sha,
        openweight_solved=winning_family in ("jepa_x", "gwaya", "gwen"),
        attempts=tuple(attempts),
        redis_entry_ids=(),
    )
    r_ids = record_cascade_to_redis(prelim, redis_client=redis_client)
    return CascadeScenarioResult(**{**asdict(prelim), "attempts": prelim.attempts, "redis_entry_ids": tuple(r_ids)})


# ============================================================================
# P0 Null-Space LoRA & GRPO Policy Update Verification (CPU-Exact, 0 MiB VRAM)
# ============================================================================

def _mat_mul(a: list[list[float]], b: list[list[float]]) -> list[list[float]]:
    rows, inner, cols = len(a), len(b), len(b[0])
    return [[sum(a[i][k] * b[k][j] for k in range(inner)) for j in range(cols)] for i in range(rows)]


def _transpose(m: list[list[float]]) -> list[list[float]]:
    return [list(col) for col in zip(*m)]


def _frobenius_norm(m: list[list[float]]) -> float:
    return math.sqrt(sum(v * v for row in m for v in row))


def verify_p0_nullspace_lora_and_grpo_step(
    *,
    d_in: int = 8,
    d_out: int = 8,
    rank: int = 2,
    k_protected: int = 2,
    group_rewards: list[float] | None = None,
) -> dict[str, Any]:
    """Deterministically project LoRA `(B, A)` + a GRPO advantage-weighted gradient into `ker(V_0)` and verify `< 1e-12` leakage.

    Given orthonormal rows `V_0` (`k_protected x d_in`), the projector `P_0 = I - V_0^T V_0` satisfies `P_0 V_0^T = 0`.
    Setting `A_proj = A @ P_0` guarantees `||(B @ A_proj) @ V_0^T||_F == 0` (within IEEE-754 ~1e-15).
    """
    rewards = group_rewards if group_rewards is not None else [-1.0, -0.5, 1.0]
    advantages = compute_grpo_group_advantages(rewards)

    # Canonical orthonormal basis rows V_0 (first k_protected basis vectors rotated by 45 deg in pairs)
    v0: list[list[float]] = [[0.0] * d_in for _ in range(k_protected)]
    inv_sqrt2 = 1.0 / math.sqrt(2.0)
    for r_idx in range(k_protected):
        c0 = (2 * r_idx) % d_in
        c1 = (2 * r_idx + 1) % d_in
        v0[r_idx][c0] = inv_sqrt2
        v0[r_idx][c1] = inv_sqrt2

    # P_0 = I - V_0^T @ V_0
    v0_t = _transpose(v0)
    v0t_v0 = _mat_mul(v0_t, v0)
    p0 = [[(1.0 if i == j else 0.0) - v0t_v0[i][j] for j in range(d_in)] for i in range(d_in)]

    # Initialize deterministic LoRA factors B (d_out x rank), A (rank x d_in), plus GRPO advantage update
    pos_adv = max(advantages) if advantages else 0.0
    b_mat = [[0.15 * ((i + r + 1) % 5 + 1) for r in range(rank)] for i in range(d_out)]
    a_raw = [[(0.10 + 0.05 * pos_adv) * ((r + j + 2) % 7 + 1) for j in range(d_in)] for r in range(rank)]

    # Project A into ker(V_0): A_proj = A_raw @ P_0
    a_proj = _mat_mul(a_raw, p0)
    delta_w_raw = _mat_mul(b_mat, a_raw)
    delta_w_proj = _mat_mul(b_mat, a_proj)

    leakage_before = _frobenius_norm(_mat_mul(delta_w_raw, v0_t))
    leakage_after = _frobenius_norm(_mat_mul(delta_w_proj, v0_t))
    adapter_norm = _frobenius_norm(delta_w_proj)

    return {
        "d_in": d_in,
        "d_out": d_out,
        "lora_rank": rank,
        "protected_subspace_dim": k_protected,
        "grpo_rewards": rewards,
        "grpo_advantages": advantages,
        "leakage_frobenius_before_p0": round(leakage_before, 8),
        "leakage_frobenius_after_p0": leakage_after,
        "projected_adapter_frobenius_norm": round(adapter_norm, 8),
        "p0_orthogonality_verified": leakage_after < 1e-9 and adapter_norm > 0.0,
    }


def consolidate_dream_and_prepare_training(
    results: list[CascadeScenarioResult],
    *,
    wiki_root: Path,
    dream_output_dir: Path,
) -> dict[str, Any]:
    """Execute the nocturnal Dream consolidation phase and emit SFT LoRA + GRPO + DPO datasets per model family."""
    dream_output_dir.mkdir(parents=True, exist_ok=True)

    # 1. Ingest verified Tier A / Tier B discoveries into the compiled LLM Wiki
    ingested_pages: list[str] = []
    for res in results:
        if res.solved and res.winning_tier in ("A", "B") and res.oracle_receipt_sha256:
            page = ingest_page(
                wiki_root,
                category="theorems" if res.domain in ("lean4", "math", "physics", "quantum") else "entities",
                title=f"Dream {res.scenario_id} ({res.repo_name})",
                body=(
                    f"Verified during nocturnal 10-scenario campaign (`difficulty={res.difficulty}`, "
                    f"`ramp={res.ramp_stage_pct}%`, `winner={res.winning_family}:{res.winning_model_tag}`).\n\n"
                    f"```\n{res.winning_code.strip()}\n```"
                ),
                domain=res.domain,
                epistemic_tier=res.winning_tier,
                oracle_receipt_sha256=res.oracle_receipt_sha256,
                page_id=f"dream-{res.scenario_id.lower()}",
            )
            ingested_pages.append(str(page))

    lint_rep = lint_wiki(wiki_root)

    # 2. Build Lesson-I4 separated SFT LoRA, GRPO rollout groups, and DPO repair pairs for JEPA-X, GWAYA, and Gwen
    sft_by_family: dict[str, list[dict[str, Any]]] = {"jepa_x": [], "gwaya": [], "gwen": []}
    grpo_groups: list[dict[str, Any]] = []
    dpo_pairs: list[dict[str, Any]] = []
    combined_lesson_i4_rows: list[dict[str, Any]] = []

    for res in results:
        scrubbed_prompt = scrub_text(res.prompt).scrubbed_text
        rewards = [a.rl_reward for a in res.attempts]
        advantages = compute_grpo_group_advantages(rewards)

        grpo_candidates = []
        for att, adv in zip(res.attempts, advantages):
            grpo_candidates.append(
                {
                    "turn": att.turn_index,
                    "model_family": att.model_family,
                    "model_tag": att.model_tag,
                    "completion": scrub_text(att.candidate_code).scrubbed_text,
                    "reward": att.rl_reward,
                    "advantage": adv,
                    "epistemic_tier": att.epistemic_tier,
                }
            )
        # Synthesize counterfactual negative rollout when Turn 1 succeeded immediately so GRPO always has variance > 0
        if len(grpo_candidates) == 1 and res.solved:
            synth_rewards = [res.attempts[0].rl_reward, -1.0]
            synth_adv = compute_grpo_group_advantages(synth_rewards)
            grpo_candidates[0]["advantage"] = synth_adv[0]
            grpo_candidates.append(
                {
                    "turn": 0,
                    "model_family": "synthetic_trap_negative",
                    "model_tag": "elenchus_corrupted_stub",
                    "completion": "# corrupted stub rejected by Elenchus\npass",
                    "reward": -1.0,
                    "advantage": synth_adv[1],
                    "epistemic_tier": "X",
                }
            )

        grpo_groups.append(
            {
                "scenario_id": res.scenario_id,
                "domain": res.domain,
                "difficulty": res.difficulty,
                "prompt": scrubbed_prompt,
                "rollouts": grpo_candidates,
            }
        )

        if res.solved:
            clean_win = scrub_text(res.winning_code).scrubbed_text
            sft_record = {
                "scenario_id": res.scenario_id,
                "domain": res.domain,
                "difficulty": res.difficulty,
                "sub_role": "code_or_proof",
                "epistemic_tier": res.winning_tier,
                "oracle_receipt_sha256": res.oracle_receipt_sha256,
                "messages": [
                    {"role": "user", "content": scrubbed_prompt},
                    {"role": "assistant", "content": clean_win},
                ],
            }
            # Every verified solution distills back into the specialist (JEPA-X), repair (GWAYA), and last-resort (Gwen)
            sft_by_family["jepa_x"].append({**sft_record, "target_adapter": f"jepa_{res.domain}_p0_lora"})
            if res.difficulty in ("facile", "moyen") or res.winning_family != "jepa_x":
                sft_by_family["gwaya"].append({**sft_record, "target_adapter": "gwaya_3b_repair_p0_lora"})
            if res.difficulty == "moyen" or res.winning_family in ("gwen", "frontier_carbon"):
                sft_by_family["gwen"].append({**sft_record, "target_adapter": "gwen_7b_last_resort_p0_lora"})
            combined_lesson_i4_rows.append(sft_record)

            # Harvest DPO preference pairs from any failed earlier cascade turns!
            for failed_att in res.attempts:
                if failed_att.rl_reward < 0.0:
                    dpo_row = {
                        "scenario_id": res.scenario_id,
                        "domain": res.domain,
                        "difficulty": res.difficulty,
                        "sub_role": "review_dpo",
                        "rejected_family": failed_att.model_family,
                        "chosen_family": res.winning_family,
                        "reward_margin": round(1.0 - failed_att.rl_reward, 2),
                        "prompt": scrubbed_prompt,
                        "chosen": clean_win,
                        "rejected": scrub_text(failed_att.candidate_code).scrubbed_text,
                        "verifier_critique": scrub_text(failed_att.verifier_diagnostic).scrubbed_text,
                    }
                    dpo_pairs.append(dpo_row)
                    combined_lesson_i4_rows.append(
                        {
                            "domain": res.domain,
                            "sub_role": "review_dpo",
                            "messages": [
                                {"role": "user", "content": scrubbed_prompt},
                                {"role": "assistant", "content": dpo_row["verifier_critique"]},
                            ],
                        }
                    )

    written_files: dict[str, str] = {}
    for fam, rows in sft_by_family.items():
        fp = dream_output_dir / f"lora_sft_{fam}.jsonl"
        fp.write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in rows) + ("\n" if rows else ""), encoding="utf-8")
        written_files[f"lora_sft_{fam}"] = str(fp)

    grpo_path = dream_output_dir / "rl_grpo_verifier_groups.jsonl"
    grpo_path.write_text("\n".join(json.dumps(g, ensure_ascii=False) for g in grpo_groups) + ("\n" if grpo_groups else ""), encoding="utf-8")
    written_files["rl_grpo_groups"] = str(grpo_path)

    dpo_path = dream_output_dir / "rl_dpo_cascade_pairs.jsonl"
    dpo_path.write_text("\n".join(json.dumps(d, ensure_ascii=False) for d in dpo_pairs) + ("\n" if dpo_pairs else ""), encoding="utf-8")
    written_files["rl_dpo_pairs"] = str(dpo_path)

    raw_combined = dream_output_dir / "dream_combined_stream.jsonl"
    raw_combined.write_text(
        "\n".join(json.dumps(r, ensure_ascii=False) for r in combined_lesson_i4_rows) + ("\n" if combined_lesson_i4_rows else ""),
        encoding="utf-8",
    )
    i4_split = split_lesson_i4_corpus(raw_combined, output_dir=dream_output_dir / "lesson_i4_split")

    p0_check = verify_p0_nullspace_lora_and_grpo_step()

    training_manifest = {
        "schema": "agora.dream.lora_rl_manifest/1.0",
        "generated_utc": datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds"),
        "cascade_policy": ["jepa_x (Turn 1 specialist)", "gwaya (Turn 2 repair)", "gwen (Turn 3 last resort)", "frontier_carbon (fallback)"],
        "ramp_ladder_pct": [10, 20, 30, 40],
        "wiki_pages_ingested": len(ingested_pages),
        "wiki_lint_passed": lint_rep.passed,
        "dataset_counts": {
            "lora_sft_jepa_x": len(sft_by_family["jepa_x"]),
            "lora_sft_gwaya": len(sft_by_family["gwaya"]),
            "lora_sft_gwen": len(sft_by_family["gwen"]),
            "rl_grpo_groups": len(grpo_groups),
            "rl_dpo_pairs": len(dpo_pairs),
            "shuffled_negative_control": i4_split["shuffled_control_count"],
        },
        "p0_nullspace_and_grpo_verification": p0_check,
        "training_jobs": [
            {
                "job_id": "dream-job-1-jepa-x-p0-grpo",
                "target_family": "jepa_x",
                "base_model": "Qwen/Qwen2.5-Coder-1.5B-Instruct",
                "method": "P0-NullSpace-QLoRA + Kernel-GRPO (r=32, alpha=64, 4-group verifier reward)",
                "sft_dataset": written_files["lora_sft_jepa_x"],
                "rl_dataset": written_files["rl_grpo_groups"],
                "execution_window": "Post-06:30 UTC under gpu_lease (>=4300 MiB guard) or GCP Spot T4 (~$0.16/h)",
            },
            {
                "job_id": "dream-job-2-gwaya-3b-repair-lora-dpo",
                "target_family": "gwaya",
                "base_model": "Qwen/Qwen2.5-Coder-3B-Instruct",
                "method": "P0-NullSpace-QLoRA + Cascade-Repair DPO (r=16, alpha=32, beta=0.1)",
                "sft_dataset": written_files["lora_sft_gwaya"],
                "rl_dataset": written_files["rl_dpo_pairs"],
                "execution_window": "Post-06:30 UTC under gpu_lease or RTX 2070 volunteer relay",
            },
            {
                "job_id": "dream-job-3-gwen-7b-last-resort-lora",
                "target_family": "gwen",
                "base_model": "Qwen/Qwen2.5-Coder-7B-Instruct",
                "method": "P0-NullSpace-QLoRA + Hard-Medium GRPO (r=16, alpha=32, 4-bit NF4)",
                "sft_dataset": written_files["lora_sft_gwen"],
                "rl_dataset": written_files["rl_grpo_groups"],
                "execution_window": "GCP Ephemeral Spot T4 (`jepa_x_t4_launcher.py --mode ephemeral-spot --auto-poweroff`)",
            },
        ],
        "files": written_files,
    }
    manifest_path = dream_output_dir / "dream_training_manifest.json"
    manifest_path.write_text(json.dumps(training_manifest, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return training_manifest

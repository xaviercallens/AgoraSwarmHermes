/-
  AgoraSpec — Root Umbrella Specification & Complete Kernel Axiom Audit
  =====================================================================
  Imports all 6 formal specification modules of the Agora-Hermes Control Center
  and prints the exact Lean 4 kernel axiom footprint of every single theorem.
  Zero `sorry`, zero custom axioms.
-/

import AgoraSpec.EpistemicElenchus
import AgoraSpec.Routing4060
import AgoraSpec.SecondBrainWiki
import AgoraSpec.GovernanceAmcp
import AgoraSpec.HardwareFinOpsNightly
import AgoraSpec.QuantumVerificationGate
import AgoraSpec.MemoryContextVersionC

-- Module 1: EpistemicElenchus (13 theorems)
#print axioms AgoraSpec.EpistemicElenchus.tier_chain_strict
#print axioms AgoraSpec.EpistemicElenchus.tier_le_trans
#print axioms AgoraSpec.EpistemicElenchus.llm_output_capped_at_X
#print axioms AgoraSpec.EpistemicElenchus.tierA_requires_kernel_and_axioms_clean
#print axioms AgoraSpec.EpistemicElenchus.constructive_crypto_forbids_classical_choice
#print axioms AgoraSpec.EpistemicElenchus.tierB_requires_negative_control_failure
#print axioms AgoraSpec.EpistemicElenchus.tierB_ball_requires_negative_control_failure
#print axioms AgoraSpec.EpistemicElenchus.ball_and_exact_arithmetic_qualify_alike
#print axioms AgoraSpec.EpistemicElenchus.absence_check_e5_refuses_zero_subjects
#print axioms AgoraSpec.EpistemicElenchus.absence_check_e5_refuses_missing_tool
#print axioms AgoraSpec.EpistemicElenchus.gate_pass_guarantees_evidence
#print axioms AgoraSpec.EpistemicElenchus.ledger_transitive_tier_cap
#print axioms AgoraSpec.EpistemicElenchus.statement_lock_blocks_theorem_substitution

-- Module 2: Routing4060 (13 theorems)
#print axioms AgoraSpec.Routing4060.local_ratio_40pct_bound
#print axioms AgoraSpec.Routing4060.local_40pct_iff_3_to_2
#print axioms AgoraSpec.Routing4060.ten_scenarios_baseline_meets_40pct
#print axioms AgoraSpec.Routing4060.producer_neq_verifier_strict
#print axioms AgoraSpec.Routing4060.lesson_i4_strict_adapter_disjointness
#print axioms AgoraSpec.Routing4060.tsv_m_required_above_six_specialists
#print axioms AgoraSpec.Routing4060.repair_loop_bounded_termination
#print axioms AgoraSpec.Routing4060.stage1_10pct_start_sound
#print axioms AgoraSpec.Routing4060.progressive_ramp_10_25_40_monotone
#print axioms AgoraSpec.Routing4060.progressive_ramp_10_20_30_40_monotone
#print axioms AgoraSpec.Routing4060.gwen_strictly_last_resort_in_openweight_cascade
#print axioms AgoraSpec.Routing4060.curriculum_difficulty_order_strict
#print axioms AgoraSpec.Routing4060.grpo_verifier_reward_strict_separation

-- Module 3: SecondBrainWiki (5 theorems)
#print axioms AgoraSpec.SecondBrainWiki.raw_source_immutability
#print axioms AgoraSpec.SecondBrainWiki.raw_source_immutability_batch
#print axioms AgoraSpec.SecondBrainWiki.tierAB_wiki_page_requires_receipt
#print axioms AgoraSpec.SecondBrainWiki.wiki_lint_implies_zero_defects
#print axioms AgoraSpec.SecondBrainWiki.scrubber_blocks_remaining_secrets

-- Module 4: GovernanceAmcp (8 theorems)
#print axioms AgoraSpec.GovernanceAmcp.human_only_decision_sovereignty
#print axioms AgoraSpec.GovernanceAmcp.amcp_accepts_implies_full_security
#print axioms AgoraSpec.GovernanceAmcp.amcp_rejects_forged_signature
#print axioms AgoraSpec.GovernanceAmcp.rule_r82_protected_paths_immutable
#print axioms AgoraSpec.GovernanceAmcp.manifest_append_only_monotone
#print axioms AgoraSpec.GovernanceAmcp.pr_tierA_always_requires_human_merge
#print axioms AgoraSpec.GovernanceAmcp.pr_github_workflow_requires_human_merge
#print axioms AgoraSpec.GovernanceAmcp.goal_requires_kill_criterion

-- Module 5: HardwareFinOpsNightly (7 theorems)
#print axioms AgoraSpec.HardwareFinOpsNightly.t4_vram_headroom_preserved
#print axioms AgoraSpec.HardwareFinOpsNightly.cellgemma_lock_prevents_t4_preemption
#print axioms AgoraSpec.HardwareFinOpsNightly.t4_local_training_requires_unlock_and_headroom
#print axioms AgoraSpec.HardwareFinOpsNightly.nightly_ratchet_5gate_sound
#print axioms AgoraSpec.HardwareFinOpsNightly.reachy_cbf_non_clamping_safety
#print axioms AgoraSpec.HardwareFinOpsNightly.gcp_finops_compliance_sound
#print axioms AgoraSpec.HardwareFinOpsNightly.audited_fleet_finops_verified

-- Module 6: QuantumVerificationGate (12 theorems)
#print axioms AgoraSpec.QuantumVerificationGate.quantum_gate_accepts_implies_full_hygiene
#print axioms AgoraSpec.QuantumVerificationGate.quantum_gate_e5_rejects_empty_benchmark
#print axioms AgoraSpec.QuantumVerificationGate.quantum_gate_rejects_length_confounded
#print axioms AgoraSpec.QuantumVerificationGate.quantum_gate_rejects_escaped_negative_control
#print axioms AgoraSpec.QuantumVerificationGate.transpiler_folding_gate_blocks_opt2_on_noise_bench
#print axioms AgoraSpec.QuantumVerificationGate.cat_1d_saturation_monotone_in_distance
#print axioms AgoraSpec.QuantumVerificationGate.cat_1d_saturation_obstruction_forces_2d_code
#print axioms AgoraSpec.QuantumVerificationGate.dual_scale_minimax_dominates_single_regime
#print axioms AgoraSpec.QuantumVerificationGate.certified_quantum_pruning_zero_false_rejection
#print axioms AgoraSpec.QuantumVerificationGate.underestimated_eps_permits_false_rejection
#print axioms AgoraSpec.QuantumVerificationGate.quantum_swarm_wave_soundness
#print axioms AgoraSpec.QuantumVerificationGate.lesson_i4_quantum_sft_excludes_turn1_failures

-- Module 7: MemoryContextVersionC (18 theorems — Version C Light Sovereign + RunuX/rusty-leveldb + AttentionMatter v2 + IP/CLA + End-to-End)
#print axioms AgoraSpec.MemoryContextVersionC.runux_single_writer_step
#print axioms AgoraSpec.MemoryContextVersionC.runux_single_writer_trace_invariant
#print axioms AgoraSpec.MemoryContextVersionC.runux_capability_blocks_replay_and_forgery
#print axioms AgoraSpec.MemoryContextVersionC.leveldb_writebatch_crc_fail_closed
#print axioms AgoraSpec.MemoryContextVersionC.leveldb_snapshot_mvcc_isolation
#print axioms AgoraSpec.MemoryContextVersionC.leveldb_snapshot_mvcc_batch_isolation
#print axioms AgoraSpec.MemoryContextVersionC.durable_planes_zero_decay
#print axioms AgoraSpec.MemoryContextVersionC.bitemporal_invalid_or_unsafe_excluded
#print axioms AgoraSpec.MemoryContextVersionC.xsurvival_ltm_hygiene_and_forget_sound
#print axioms AgoraSpec.MemoryContextVersionC.multiresolution_degradation_sound
#print axioms AgoraSpec.MemoryContextVersionC.lane0_governance_never_evicted
#print axioms AgoraSpec.MemoryContextVersionC.prefix_cache_stable_under_stm_update
#print axioms AgoraSpec.MemoryContextVersionC.context_assembly_respects_num_ctx
#print axioms AgoraSpec.MemoryContextVersionC.stm_reassembly_always_chronological
#print axioms AgoraSpec.MemoryContextVersionC.feedback_learner_anti_wireheading
#print axioms AgoraSpec.MemoryContextVersionC.cross_agent_handoff_security_and_isolation
#print axioms AgoraSpec.MemoryContextVersionC.ip_core_encapsulation_and_scientific_license_sound
#print axioms AgoraSpec.MemoryContextVersionC.version_c_end_to_end_certification

# Version C — Light Sovereign Multi-Project Memory & Context Architecture

**Status:** Stage 0 Formal Specification & IP/CLA Foundation (Tier A Lean 4 Certified)  
**Target Repositories:** `xaviercallens/AgoraSwarmHermes` + `xaviercallens/HiveMind` (v3.11.0+ bridge) + `xaviercallens/rusty-leveldb` + `xaviercallens/runux-ai-runtime` (private protected core)  
**FinOps & Hardware Envelope:** `+$0/mo` incremental GCP spend (within `$150/mo` cap), `< 180 MiB` live RAM, `0 MiB` live GPU VRAM (preserves `>= 4,300 MiB` free VRAM on `socreateai-agora-hermes-node1` Tesla T4; Option 2 Spot VM stays `TERMINATED` at `$0.00/hr` unless explicitly started for Burst indexing).

---

## 1. Architecture Overview (4-Plane Memory + RunuX Broker + Protected Core)

Version C complements Option 1 (local + T4 Qdrant) and Option 2 (`HiveMind v3.11.0` Qdrant + Neo4j 5.26 Spot VM) with a **100% sovereign, offline-capable light stack** maximizing reuse of Xavier Callens's own repositories:

1. **Plan 1 — Short-Term Memory (STM) & Hot Embedding Cache:**
   - Stored in `rusty-leveldb` (`v4.0.1`, MIT, `memmap2` zero-copy `~413K reads/s`, Snappy, CRC32C) under `stm:<agent>:<session>:<turn:08d>` and `emb:<model_hash>:<text_sha256>`.
   - Eliminates the `77 ms` single-embedding bottleneck measured in `attentionmatter` benchmarks (`1.1 ms` scoring on 200 pre-embedded candidates).
   - Complements `src/agora_control/integrations/redis_stm_collector.py` with crash-safe WAL persistence.
2. **Plan 2 — Long-Term Episodic & Bi-Temporal Memory (LTM):**
   - Immutable episode & failure-memory log in `rusty-leveldb` (`ep:*`, `fail:*`) with MVCC `Snapshot` reads for reversible `brain_expand` and atomic `WriteBatch` commits.
   - Bi-temporal validity (`valid_at` / `invalid_at` / `SUPERSEDES`) synced optionally via AMCP to `HiveMind v3.11.0` Neo4j 5.26 in Burst mode.
   - Human-editable `agora-wiki/` hardened with deterministic `Xsurvival-llm` hygiene (`fsync` atomic writes, `NOTHING`/`TODAY` ephemeral filters, deterministic `forgets()` invalidation).
3. **Plan 3 — Multi-Language Semantic & Structural Code Memory (`Python` + `Rust` + `Lean 4`):**
   - Content-addressed `CodeNib` manifests in `rusty-leveldb` (`code:py:*`, `code:rs:*`, `lean:*`) storing multi-resolution views (`L1` signature + contract, `L2` AST skeleton / Lean statement + `USES_LEMMA`, `L3` full source/proof) and lightweight adjacency lists (`graph:adj:*`) for sub-10ms in-memory HippoRAG 2 PPR without a 24/7 Neo4j daemon.
   - Integrates `SocrateAI-Lean-Lib` (`dag/theorems.jsonl`), `HiveMind` (`lean4_large_corpus.py`, `swarm_nectar_cache.py`), `GWAYA` (`ast_audit.py`), and Rust scientific targets (`rusty-SUNDIALS`, `rusty-Fenris-CMRR`).
4. **Plan 4 — Epistemic Elenchus Sovereignty:**
   - Fail-closed `Tier A > B > L > C > X` enforcement (`elenchus_gate.py`, `lean4_oracle.py`, `AEGIS-JEPA-X` `#print axioms`, `GWAYA` `decontaminate.py` / `grounding.py`), local CRC32C receipt store (`receipt:*`), zero secrets (`remainingSecretHits == 0`), zero anchor holdout leakage.

---

## 2. RunuX Single-Writer Coupling (`fs2`) & IP Encapsulation

- **Single-Writer Daemon (`runux-brain-kv`):** Holds the exclusive `fs2` lock on `rusty-leveldb` via `AsyncDB` (Tokio), exposing a `0600` Unix domain socket / `runux-ai-runtime/crates/ai_bridge` C-ABI guarded by the `AEGIS-JEPA-X` `FastMcpActuatorBroker` capability protocol (HMAC-SHA256 + strictly monotonic `nonce` + active `AGORA_SPEC_CERTIFICATE.json` SHA-256 digest).
- **Protected Core Encapsulation (`AttentionMatter v2 Core`):**
  - Public open-source repos (`AgoraSwarmHermes`, `HiveMind`) expose ONLY the public adapter (`AttentionMatterAdapter`), MCP tools (`agora-brain-mcp`), `BaselineWindowFallback` for public CI, and all Lean 4 formal specifications.
  - The proprietary scoring/compression kernel (`attention_matter_core`, 14-feature classifier weights, 0/1 multi-resolution `L3 -> L2 -> L1` knapsack, bounded `FeedbackLearner v2`) resides privately in `xaviercallens/runux-ai-runtime` and is distributed as a compiled binary under [`LICENSE_ATTENTION_MATTER_SCIENTIFIC.md`](../LICENSE_ATTENTION_MATTER_SCIENTIFIC.md) (`SSRL-1.0`, inspired by the Mistral 5 Ecosystem Open-Weight License) alongside [`CLA.md`](../CLA.md).

---

## 3. Formal Lean 4 End-to-End Certification (`AgoraSpec.MemoryContextVersionC`)

- **Source:** [`lean4/AgoraSpec/MemoryContextVersionC.lean`](../lean4/AgoraSpec/MemoryContextVersionC.lean) (18 constructive theorems + 1 positive witness + 3 fail-closed negative-control witnesses).
- **Umbrella Audit:** [`lean4/AgoraSpec.lean`](../lean4/AgoraSpec.lean) (76 theorems total) -> [`lean4/AGORA_SPEC_CERTIFICATE.json`](../lean4/AGORA_SPEC_CERTIFICATE.json).
- **Axiom Hygiene:** Every theorem in Module 7 is strictly constructive (`0 Classical.choice`, `0 sorryAx`, `0 native_decide`, `0` custom axioms — only `[]`, `[propext]`, or `[propext, Quot.sound]`).
- **Honest Epistemic Boundary:** Tier A proofs certify the discrete formal model (single-writer lock exclusivity, capability anti-replay, MVCC snapshot read invariance, CRC32C fail-closed atomicity, durable-plane zero-decay, bi-temporal exclusion, Voie 0 anti-governance-decay, `num_ctx` budget compliance, `L3 -> L2 -> L1` monotonicity, Prefix-Cache stability, chronological STM reassembly, anti-wireheading feedback clamp, `Producer != Verifier` handoff isolation, and IP/SSRL-1.0 license gating). Physical OS/filesystem behavior, real embedding recall, and P95 latency remain subject to Tier B/X empirical verification (`cargo test`, `pytest`, pre-registered gates `CE-1..CE-5`).

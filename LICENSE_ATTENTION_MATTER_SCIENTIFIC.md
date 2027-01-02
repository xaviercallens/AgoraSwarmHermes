# SocrateAI Scientific & Ecosystem License (`SSRL-1.0`) — `AttentionMatter v2 Core`

**Version 1.0 — December 2026**  
**Copyright (c) 2026 Xavier Callens / SocrateAI Lab. All Rights Reserved.**  
**Scope:** Applies to the compiled runtime core, calibrated scoring parameters, multi-resolution compression heuristics, and private Rust crate (`attention_matter_core` / `libattention_matter_core.*` / `runux-brain-kv`) integrated via ABI/IPC with `AgoraSwarmHermes` and `Project HiveMind`.

> **Design Model:** Inspired by the **Mistral 5 Ecosystem Open-Weight License** (December 2026) — permissive for scientific research, academic reproducibility, personal developers, and small organizations, while protecting core intellectual property against unlicensed hosted SaaS / Context-as-a-Service exploitation and large-enterprise production deployment. Obtain legal counsel review before commercial contracting.

---

## 1. Architecture Separation (Open Verification vs. Protected Core)

To ensure both **scientific verifiability** and **intellectual property protection**:

1. **Public Open-Source Layer (MIT / AGPL-3.0 per repository):**
   - Public Python/Rust adapter interfaces (`AttentionMatterAdapter`), MCP schemas (`agora-brain-mcp`), `rusty-leveldb` storage engine (`MIT`), RunuX IPC protocol schemas, benchmark harnesses, and **all Lean 4 formal specifications (`AgoraSpec.MemoryContextVersionC`) & cryptographic certificates (`AGORA_SPEC_CERTIFICATE.json`)**.
2. **Protected Core Layer (Governed by this `SSRL-1.0` License):**
   - The compiled binary / private crate **`AttentionMatter v2 Core`** (`runux-ai-runtime/crates/attention_matter_core`), containing the proprietary 14-feature relevance classifier weights, multi-resolution 0/1 knapsack optimizer (`L3 -> L2 -> L1`), bounded `FeedbackLearner v2` calibration kernel, and adaptive compression heuristics.

---

## 2. Permitted Uses (Free of Charge)

Subject to compliance with Section 3 and Section 4, Xavier Callens / SocrateAI Lab grants You a worldwide, non-exclusive, royalty-free, revocable-upon-breach license to download, run, integrate (via its published ABI/IPC interface), and evaluate the `AttentionMatter v2 Core` binary for:

1. **Scientific & Academic Research:** University research, peer-reviewed publications, formal verification studies, reproducible benchmarks (including publication of benchmark scores with mandatory attribution and exact version hash);
2. **Personal & Open-Source Ecosystem Use:** Individual developers, non-profit research labs, and integration within personal or community deployments of `AgoraSwarmHermes` and `Project HiveMind`;
3. **Small & Mid-Size Internal Commercial Use (Optional Ecosystem Tier — Adjustable by Owner):** Internal commercial R&D and internal engineering workflows for organizations whose **total consolidated annual gross revenue (including affiliates) does not exceed EUR 10,000,000** (ten million euros) in the preceding 12 months, provided the deployment is NOT a Restricted Hosted Service under Section 3.1. *(Note: Owner may tighten Section 2.3 to strict Non-Commercial Research Only prior to v1.0 GA release if desired.)*
4. **Temporary Internal Evaluation:** Any enterprise, regardless of revenue, may perform temporary internal non-production benchmarking for up to 30 days.

---

## 3. Restrictions Requiring a Separate Commercial License

Without a separate signed **Commercial License Agreement** from Xavier Callens / SocrateAI Lab (`callensxavier@gmail.com`), You may **NOT**:

1. **Hosted / Context-as-a-Service (CaaS / SaaS / API Resale):** Offer `AttentionMatter v2 Core`, or any hosted API, cloud memory service, agent orchestration SaaS, or Model-as-a-Service product that exposes its context scoring/compression capabilities to third parties;
2. **Large-Enterprise Production Deployment:** Deploy `AttentionMatter v2 Core` in production if Your organization (including parent, subsidiary, and affiliated entities) exceeded **EUR 10,000,000** in annual revenue over any rolling 12-month period;
3. **Reverse Engineering & Weight/Heuristic Extraction:** Decompile, disassemble, reverse-engineer, or attempt to extract the proprietary source code, feature weights, or calibration heuristics from the compiled `AttentionMatter v2 Core` binary, or use its outputs to train/distill a competing context-compression engine;
4. **License Stripping or Sublicensing:** Remove copyright/provenance notices, bypass ABI license-class checks, or sublicense the binary to third parties.

---

## 4. Mandatory Attribution & Provenance

Any academic paper, software release, or benchmark using `AttentionMatter v2 Core` must include:
- Attribution: *"Uses AttentionMatter v2 Core (c) 2026 Xavier Callens / SocrateAI Lab, licensed under SSRL-1.0"*;
- Reference to the public Lean 4 verification specification (`AgoraSpec.MemoryContextVersionC`) and `certificate_sha256` where formal properties are cited.

---

## 5. Warranty Disclaimer & Governing Law

THE SOFTWARE IS PROVIDED **"AS IS"**, WITHOUT WARRANTY OF ANY KIND, EXPRESS OR IMPLIED. This License is governed by the **laws of France**, with exclusive jurisdiction in the competent courts of **Nice / Marseille, France**.

For commercial, OEM, SaaS, or large-enterprise licensing inquiries, contact **`callensxavier@gmail.com`**.

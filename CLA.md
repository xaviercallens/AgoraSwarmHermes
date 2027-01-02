# AgoraSwarmHermes & SocrateAI Memory Suite — Individual & Entity Contributor License Agreement (CLA) & IP Protection Charter

**Version 1.0 — December 2026**  
**Project Owner & Copyright Steward:** Xavier Callens (`callensxavier@gmail.com`)  
**Repositories Covered:** `https://github.com/xaviercallens/AgoraSwarmHermes`, `https://github.com/xaviercallens/rusty-leveldb`, `https://github.com/xaviercallens/attentionmatter`, `https://github.com/xaviercallens/AEGIS-JEPA-X`, `https://github.com/xaviercallens/GWAYA-GwenLayaOpenModel`, and companion `SocrateAI Lab / Project HiveMind` integration adapters (harmonized with [`HiveMind/CLA.md`](https://github.com/xaviercallens/HiveMind/blob/main/CLA.md)).

> **Legal Notice:** This operational charter mirrors the structure of `HiveMind/CLA.md` (French law, Nice/Marseille jurisdiction) and defines dual-licensing, protected-core encapsulation, and scientific-use governance. Obtain formal legal counsel review prior to commercial enforcement or enterprise contracting.

Thank you for contributing to **AgoraSwarmHermes** and the **SocrateAI / HiveMind Sovereign Memory Suite** ("the Project"), maintained by **Xavier Callens** ("the Project Owner", including any legal entity, successor, or assign designated by him to maintain, protect, or commercialize the Project).

To protect both Contributors and the Project Owner's intellectual property — including the ability to maintain open-source interfaces, Lean 4 formal specifications, and scientific access alongside proprietary or commercially licensed runtime cores (such as **`AttentionMatter v2 Core`** and **`RunuX AI Runtime`**) — every Contributor must sign or digitally accept this CLA prior to merge.

---

## 1. Definitions

- **"You" (or "Your")** means the copyright owner or legal entity authorized by the copyright owner entering into this Agreement with the Project Owner. Entities under common control (>= 50% ownership or management authority) constitute a single Contributor.
- **"Contribution"** means any original work of authorship intentionally submitted to the Project Owner for inclusion in any Project repository — including source code (Python, Rust, C/C++), Lean 4 specifications and proofs, RunuX IPC schemas, MCP tools, evaluation harnesses, datasets, benchmarks, or documentation — via Pull Requests, commits, issues, or discussions, excluding communications explicitly marked *"Not a Contribution."*
- **"Protected Core Components"** means closed-source or source-available runtime engines owned by the Project Owner (specifically `AttentionMatter v2 Core` / `attention_matter_core` and `runux-ai-runtime` crates) exposed to public repositories solely through versioned ABI/IPC interfaces.

---

## 2. Grant of Copyright License & Dual-Licensing Rights

Subject to this Agreement, You grant the Project Owner and recipients of software distributed by the Project Owner a **perpetual, worldwide, non-exclusive, no-charge, royalty-free, irrevocable copyright license** to reproduce, prepare derivative works of, publicly display, publicly perform, sublicense, and distribute Your Contributions under **any license terms** selected by the Project Owner.

**Explicit Acknowledgment of Multi-Tier / Dual Licensing:** You expressly acknowledge and agree that:
1. Public interfaces, adapters, `rusty-leveldb`, and Lean 4 formal specifications may be distributed under open-source licenses (`MIT`, `Apache-2.0`, or `AGPL-3.0` depending on repository);
2. **Protected Core Components** (including compiled binaries or private crates of **`AttentionMatter v2 Core`** and **`RunuX AI Runtime`**) may be distributed under the **SocrateAI Scientific & Ecosystem License (`SSRL-1.0`, see [`LICENSE_ATTENTION_MATTER_SCIENTIFIC.md`](./LICENSE_ATTENTION_MATTER_SCIENTIFIC.md))** and/or separate proprietary commercial licenses without accounting, royalty, or further obligation to You;
3. To the fullest extent permitted by applicable law — including **Article L. 121-7 of the French Intellectual Property Code** (*Code de la propriété intellectuelle*) regarding software — You waive and agree not to assert moral rights of withdrawal or modification against the Project Owner, his successors, assigns, or licensees with respect to Your Contributions.

---

## 3. Grant of Patent License & Defensive Termination

You grant the Project Owner and downstream recipients a **perpetual, worldwide, non-exclusive, no-charge, royalty-free, irrevocable (except as below) patent license** covering patent claims licensable by You that are necessarily infringed by Your Contribution alone or in combination with the Project.

**Defensive Patent Termination:** If any entity initiates patent litigation (including a cross-claim or counterclaim) alleging that the Project or any Contribution infringes a patent, all patent and copyright licenses granted to that entity under this CLA and the Project's public or scientific licenses terminate immediately on the date such litigation is filed.

---

## 4. Representations, Clean-Room Provenance & Employer Clearance

You represent and warrant that:
1. **Right to Grant:** You have full legal authority to grant the licenses above.
2. **Employer / Academic Clearance:** If an employer, university, or client holds IP rights over software You author, You have obtained written permission, a formal IP waiver, or an executed Corporate CLA prior to submitting Your Contribution.
3. **Originality & No Contaminated Third-Party Code:** Your Contribution is Your original work, does not embed third-party proprietary code, and does not introduce copyleft or restricted dependencies incompatible with the Project's dual-licensing model without prior written approval from the Project Owner.
4. **No Extraction of Protected Cores:** Contributions to public repositories must strictly respect the public ABI/IPC boundary and may not reverse-engineer, decompile, or copy source code from private `Protected Core Components`.
5. **Voluntary Submission:** Contributions are submitted voluntarily without expectation of wages, fiat payment, or token remuneration (`0.00 EUR / 0.00 USD`), consistent with `HiveMind/LEGAL_DISCLAIMER_AND_COMPUTE_RECIPROCITY.md`.

---

## 5. No Warranty

Unless required by applicable law or agreed in writing, Contributions are provided **"AS IS"**, WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND (including title, non-infringement, merchantability, or fitness for a particular purpose).

---

## 6. Assignment, Trademarks & Governing Law

- **Assignment:** The Project Owner may freely assign this Agreement and its granted licenses to any successor, affiliate, foundation, or commercial entity (SAS/corporation) established to maintain, protect, or commercialize the Project.
- **Trademarks:** **"AgoraSwarmHermes"**, **"AttentionMatter"**, **"RunuX"**, **"SocrateAI Lab"**, **"Project HiveMind"**, and **"Elenchus"** are brand designations of the Project Owner. Neither open-source licenses nor this CLA grant trademark endorsement rights.
- **Governing Law & Jurisdiction:** Governed by the **laws of France**. Exclusive jurisdiction lies with the competent courts of **Nice / Marseille, France** (or the competent French *Tribunal judiciaire* for intellectual property matters), unless waived by the Project Owner.

---

## How to Sign / Accept this CLA

### Option A — Automated GitHub Pull Request Acceptance
Add the following exact line as a comment on your Pull Request:

> `I have read the CLA Document and I hereby sign the CLA`

### Option B — Individual / Corporate Offline Signature
Email a signed copy to **`callensxavier@gmail.com`**:

- **Full Legal Name:** `________________________________________________`
- **GitHub Username:** `________________________________________________`
- **Email Address:** `________________________________________________`
- **Organization / University / Company (if applicable):** `________________________________________________`
- **Date:** `________________________________________________`
- **Signature:** `________________________________________________`

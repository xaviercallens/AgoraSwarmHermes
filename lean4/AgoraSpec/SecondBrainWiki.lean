/-
  AgoraSpec.SecondBrainWiki — Formal Specification of the Quad-Store Second Brain,
  Karpathy/Spisak Compiled LLM Wiki (`raw/` immutability, Tier A/B receipt enforcement,
  `/second-brain-lint` guarantees), and Zero-Trust STM Secret Scrubbing.
  Zero `sorry`, zero custom axioms.
-/

namespace AgoraSpec.SecondBrainWiki

/-- State of the compiled Obsidian/Git Wiki vault. -/
structure WikiVaultState where
  rawDigests : List (String × Nat)
  wikiPages : List String
  deriving Repr, DecidableEq

/-- Compiling a new page into `wiki/` updates `wikiPages` without touching `rawDigests`. -/
def compileWikiStep (st : WikiVaultState) (newPage : String) : WikiVaultState :=
  { rawDigests := st.rawDigests, wikiPages := newPage :: st.wikiPages }

/-- Iterated multi-page compilation trace (e.g., nightly `/second-brain-ingest` batch). -/
def compileWikiBatch (st : WikiVaultState) (pages : List String) : WikiVaultState :=
  pages.foldl compileWikiStep st

/-- Theorem 3.1: Single wiki ingest strictly preserves every cryptographic digest in `raw/`. -/
theorem raw_source_immutability (st : WikiVaultState) (newPage : String) :
    (compileWikiStep st newPage).rawDigests = st.rawDigests := by
  rfl

/-- Theorem 3.2: Any finite sequence of wiki ingest operations preserves `raw/` immutability by induction. -/
theorem raw_source_immutability_batch (st : WikiVaultState) (pages : List String) :
    (compileWikiBatch st pages).rawDigests = st.rawDigests := by
  induction pages generalizing st with
  | nil => rfl
  | cons p ps ih =>
    unfold compileWikiBatch at *
    simp only [List.foldl_cons]
    rw [ih (compileWikiStep st p)]
    rfl

/-- Frontmatter admission predicate for `wiki/` pages (Tier A=4 and Tier B=3 require nonzero receipt digest). -/
def wikiPageAdmissible (tierRank receiptDigest : Nat) : Bool :=
  if tierRank ≥ 3 then decide (receiptDigest > 0) else true

/-- Theorem 3.3: No Tier A (rank 4) or Tier B (rank 3) wiki page is admissible without a verified receipt digest. -/
theorem tierAB_wiki_page_requires_receipt (tierRank receiptDigest : Nat)
    (hHigh : tierRank ≥ 3) (hAdm : wikiPageAdmissible tierRank receiptDigest = true) :
    receiptDigest > 0 := by
  unfold wikiPageAdmissible at hAdm
  simp [hHigh] at hAdm
  exact hAdm

/-- `/second-brain-lint` aggregate check record. -/
structure WikiLintMetrics where
  pagesChecked : Nat
  brokenWikilinks : Nat
  missingFrontmatter : Nat
  tierOverclaims : Nat
  indexMissingPages : Nat
  rawMutations : Nat
  deriving Repr, DecidableEq

def wikiLintPasses (m : WikiLintMetrics) : Bool :=
  decide (m.pagesChecked > 0) &&
  (m.brokenWikilinks == 0) &&
  (m.missingFrontmatter == 0) &&
  (m.tierOverclaims == 0) &&
  (m.indexMissingPages == 0) &&
  (m.rawMutations == 0)

/-- Theorem 3.4: A passing `/second-brain-lint` proves non-empty coverage, 0 broken wikilinks, 0 tier overclaims, and 0 raw/ mutations. -/
theorem wiki_lint_implies_zero_defects (m : WikiLintMetrics)
    (h : wikiLintPasses m = true) :
    m.pagesChecked > 0 ∧
    m.brokenWikilinks = 0 ∧
    m.missingFrontmatter = 0 ∧
    m.tierOverclaims = 0 ∧
    m.indexMissingPages = 0 ∧
    m.rawMutations = 0 := by
  unfold wikiLintPasses at h
  simp only [Bool.and_eq_true, decide_eq_true_eq, beq_iff_eq] at h
  exact ⟨h.1.1.1.1.1, h.1.1.1.1.2, h.1.1.1.2, h.1.1.2, h.1.2, h.2⟩

/-- Zero-trust secret scrubbing gate before Redis STM (`stm:distill:queue`) or GCS archival. -/
def allowStmPersistence (remainingSecretHits : Nat) : Bool :=
  remainingSecretHits == 0

/-- Theorem 3.5: Zero secrets may remain in any payload persisted to Redis STM or GCS. -/
theorem scrubber_blocks_remaining_secrets (hits : Nat)
    (h : allowStmPersistence hits = true) :
    hits = 0 := by
  unfold allowStmPersistence at h
  exact beq_iff_eq.mp h

end AgoraSpec.SecondBrainWiki

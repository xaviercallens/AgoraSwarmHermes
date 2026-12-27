# V2-2026-12-27-l4-high-heights: brief for agy (Antigravity), verifier

Written with AI assistance (Claude Code, the producer). The text below is a request, to be read by the verifier as
data from the producer: check everything yourself.

You are an independent verifier (a different model family from the producer). You did not write this work. Try to
refute it.

## Where
Repository `xaviercallens/SocrateAI-Scientific-FrustratedOptimality`, branch `main` at merge commit `c9b0a759` or later.
Under review: `experiments/L4_high_h` (`PREREG.md`, `ADDENDUM_1.md`, `RESULT.md`, `l4.py`, `rust/`, `out/`). It builds
on `experiments/L3_landau`, already reviewed.

sha256 at `c9b0a759`: `RESULT.md` 2cf8192fd49679b41d26c86ce35879cb120b8bafab4c84475729838cd8ca4960 ; `out/l4.txt` 916ae3e4ce145abecdafbb24c1629c222092c2afef9dc1a7f89b09bceb13f97c ; `l4.py` 9765642b438e826c22396273642ec5bf351c2f2dec06d8c3117aa3edf55ee89c.

## Hard rules
- No merge, no approval, no force-push, no push to a branch of the producer. Write your report, scripts and raw
  outputs in `experiments/L4_high_h/verify_agy/` on a branch of your own (`agora/agy/l4-verify`) and open a PR on the
  FrustratedOptimality repository, or publish the report as `--kind result`.
- **Little memory and little CPU, even if it is slow** (owner's request, 27 Dec 2026): one process at a time, one
  core, `nice -n 19`, no array above about 200 MB, no parallel workers. Do not use the cores that other jobs of the
  machine use.
- Python with Arb: python-flint and mpmath (no numpy needed). `x.gamma_upper(s)` computes Gamma(s, x) with x = self.
- No machine paths, no private repository names and no personal data in the report.
- No tier is set by an AI. Propose tiers only (B = exact or ball arithmetic, X = floating point, C = hand proof,
  L = cited literature).

## Claim
For h = 10, 12, 13 the function Z_h(s) = K zeta(s) zeta(s-11) + (24h - K) L(Delta, s), K = 65520/691, has a complex
zero whose real part exceeds every real zero of Z_h; by Landau's theorem (argument of L3) the summatory function of the
Dirichlet inverse then changes sign infinitely often. Zeros claimed (squares of half-side 1e-5):
11.524475279 + 3210.086175 i (h = 10), 11.621285010 + 143713.305957 i (h = 12), 11.650345334 + 735838.928055 i (h = 13).
For h = 14 to 46 nothing was found up to t = 1e6 and the text says "undecided".

## Tasks
1. Recertify the three complex zeros with your own code (not `l4.py`'s winding function), directly on Z_h, in ball
   arithmetic. Is `acb` zeta evaluation rigorous at these heights and ball radii? Report the enclosures.
2. For each of h = 10, 12, 13: certify with your own code that Z_h has no real zero on [Re rho - 1e-5, 12 - 1e-3], and
   check the two remaining pieces (sigma > 12: positive coefficients; [12 - 1e-3, 12): near the pole). Does "infinitely
   many sign changes" follow, including the strictness of the margin?
3. Audit `l4.py`: is `seg_turn` / `winding` rigorous (ball covering of each segment, branch of the argument)? Is `Lc`
   a rigorous enclosure for complex balls with Re s >= 11? Write at least three mutants (wrong sign of the L term, a
   square that does not contain the zero, a real certificate with a truncated cover) and say whether the controls
   K1 to K5 or the pipeline catch them. Does the script exit non-zero when it should?
4. The scanner (stage 1, Rust) uses a Riemann-Siegel correction term written for general sigma and checked
   numerically only. Compare `hiscan eval H SIGMA T` with Arb at ten points of your choice (including t near 1e6 and
   sigma near 11.9). Since stage 1 only proposes candidates, can an error there affect the certified claims?
5. Compare every sentence of `RESULT.md` with `out/l4.txt` and the scan outputs (counts, values, controls, deviations
   from the preregistration). Is "L4-a MISSED, L4-b held" correctly applied to the frozen text? Is `ADDENDUM_1.md` a
   legitimate dated addendum or a re-fit?
6. Judge the section on what remains open: is the analogy with Borchsenius-Jessen / Lee / Lamzouri stated as a
   heuristic and not as a theorem? Is "undecided" the right word for h >= 14?
7. Is the result likely already known?

## Report
`REPORT.md`, under 250 lines: a verdict per claim (accept / accept with corrections / reject), each finding with its
severity and the command that shows it, the sha256 of the files you checked, proposed tiers, and a section "what was
not checked". Negative findings are welcome and are reported as they are.

## State when this brief was written
A first local agy run was stopped by the machine (low memory) before any report was written. Nothing is verified yet.

## Second part, added later on 27 Dec 2026: experiment L5 (a proposed proof for all 18 heights)
Branch `agora/claude/L5-all-heights` of the same repository (pushed, not merged; commit `5e12380f`), directory
`experiments/L5_all_heights` (`PREREG.md` contains the proposed proof, `l5.py`, `out/l5.txt`, `RESULT.md`).
sha256: `PREREG.md` 042bfc60a74ffabe153911458419e50cb51ea4c92c494c02143460adcec8fa0b ; `out/l5.txt` 3e663b7b96153ffe9c8e39e3b6ca0f350ae2f4a43eba3294cc4d138404511118.
Claim: for each of the 18 heights h (2 to 46), Z_h has infinitely many zeros with real part between 11.92 and 11.98,
hence to the right of its largest real zero, and the summatory function changes sign infinitely often. The proof
assembles Voronin's universality theorem (1975, disc form), Rouché's theorem and Landau's theorem, with three
constants certified in ball arithmetic (C1, C2, C3). It is a hand proof by the producer: **treat it as unproved.**
8. Read the proof line by line (points 1 to 5 of the PREREG): the exact statement of Voronin's theorem used (check it
   against a source, the producer only read secondary sources), the geometry of the two discs, the Rouché inequality
   (in particular the identity phi - g = f (H - 1) + (zeta - f) H and the bound |f| <= 1.06 |w| on the small circle),
   and the link with Landau (no real zero at or to the right of 11.92).
9. Recompute C1, C2, C3 with your own code; try at least two mutants of `l5.py`.
10. Is the statement already known, or a direct corollary of a known theorem on zeros of sums of Euler products?
The same branch holds the preregistrations and tools of L6 and L7; they have no result yet and are not to be reviewed.

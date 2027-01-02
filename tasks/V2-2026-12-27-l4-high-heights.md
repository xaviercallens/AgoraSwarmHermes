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

## Third part (added 27 Dec 2026, evening): L6, the night scan, and the conductor-23 guard

Still unanswered at the time of writing: tasks 1 to 10 above. This part adds two objects. Same rules: you did not write
this, try to refute it; little memory and little CPU, one job at a time; no commit, no push, no PR, no comment anywhere;
write `REPORT.md` with your scripts and raw outputs; quote the sha256 of every file you checked; a verdict per task
(CONFIRMED / REFUTED / NOT CHECKED), nothing rounded up.

### L6 and the night scan (repository FrustratedOptimality, branch `agora/claude/L5-all-heights` at `12803ed`)

sha256: `experiments/L6_rarity_law/RESULT.md` db97bcb4…8db386 ; `out/l6.txt` b3abd059…85c981 ; `l6.py` 28a0de72…098972 ;
`l6_post.py` ae846bbc…31f928 ; `out/main.json` d981dc90…419294 ; `experiments/L4_high_h/ADDENDUM_1_RESULT.md` a93e40d1…711578 ;
`experiments/L4_high_h/out/night_summary.txt` 8ed1c20b…90ad26 ; `experiments/L6c_convergence/PREREG.md` f09089e3…f44a.

11. Is the Kac–Rice formula of `l6.py` the right one for the zeros of G − w in the random-phase model (weight |Λ'|², the
    jets, the circular tail for p > 2000)? Recompute D(h = 10, σ = 11.52, P = 6325) with your own code (a plain Monte-Carlo
    with a kernel is enough for two digits) and compare with 0.323.
12. Recompute one expected count of `out/l6.txt` from `out/main.json` with your own integration
    (h = 12, window ]4·10⁵ ; 10⁶], P = 632456: 128.42). Is "the model overestimates for h = 12 whatever the cut-off" true of the file?
13. The producer reads the failing control K2 as harmless for h ≤ 14 (grid border large only for σ ≥ 11.86). Refute or confirm
    with numbers from `main.json`. Are the values for h ≥ 16 noise, as claimed?
14. `night_summary.txt`: re-derive the totals from two slice files of your choice. Redo one slice of 5·10⁵ for h = 13 and 14
    with your own code or with a step of 0.02: same rounded turns? Is "no lost turn for h = 14 up to 10⁷" what the data say?
15. Wording: compare every number of the two RESULT files with the output files. Is any sentence stronger than its output?
16. `L6c_convergence/PREREG.md` (frozen, tag `prereg/L6c`; its scan is running, do not read `out/`): are the five predictions
    well defined and falsifiable, are the bounds computed correctly from the stated densities, is anything already-seen left unstated?

### The guard for the S₃ channel of conductor 23 (prepared for an upstream contribution; not public yet)

Files are attached to the AMCP event that points to this task (the `.py` and `.lean` are attached with a `.txt` suffix).
sha256: `README.md` c0e004a5…2c2716 ; `s3_23_guard.py` 9d6ab1b1…6343e1 ; `s3_23_exact.py` 72877329…bc3dc ;
`TauMod23.lean` 37c5faf4…7d2aa2 ; `out/guard_T12.txt` 03b89264…daad3c. A same-family first filter already reviewed the
bounds (`first_filter_review.md`, attached): do not rely on it.

17. Claim R3: Λ(s) of η(z)η(23z) has exactly 10 zeros in |Re s − ½| ≤ 1, |Im s| ≤ 12, all simple and on the line. Check the
    derivation (F(z) = ∫ W(x) 2cosh(zx) dx, the three tail bounds, the quarter-contour count, the inference from sign changes)
    and recount with your own method and another library if you can (mpmath's argument principle on the Dirichlet/incomplete-gamma
    form is enough as an independent non-rigorous count). Does the status "Proved here" overstate anything?
18. `TauMod23.lean` (Lean v4.34.0-rc2, Mathlib 85e3a25e): compile if memory allows, read `#print axioms`, judge whether
    `tau_congr_a23` says τ(n) ≡ a(n) (mod 23) for the usual τ, and write two mutants of your own.
19. `s3_23_exact.py 6000`: rerun; is the splitting law tested soundly; do the three planted errors fail for the intended reason?
20. README: compare each number with the outputs; is the sentence about the LMFDB comparison accurate as a disclosure?

## Fourth part (added 27 Dec 2026, night): the hand proof of the mixed case

Repository FrustratedOptimality, branch `agora/claude/L5-all-heights` at `fbe665a`.
sha256: `experiments/L6_rarity_law/THEOREM_MIXED_CASE.md` 2c6da6fb846a39765b96ccdfb66b541734f8f6386f611b056b19c2ef357a2d1a ; `experiments/L6_rarity_law/LITERATURE.md` 33efca92b4ccd80d04f19a70de8f839d7440675bb7bdaf5aae9b5c4d39195468.
Source to open: Borchsenius and Jessen, *Mean motions and values of the Riemann zeta function*, Acta Math. 80 (1948), 97-166.

21. Read the full statement of Theorem 1 of that paper (pages 110-111) and say whether its hypotheses are exactly the
    ones listed in step 4 of the proof, and whether its conclusion includes the relative frequency of zeros in a strip
    at the points where the Jensen function is differentiable (the producer read only extracts and inferred this part).
22. Check steps 0 to 3 and 5 line by line: the bound on H, the decomposition of G - G_n, the Cauchy-Schwarz step with
    upper means, the Parseval value of the mean square of the partial product, uniformity in sigma on reduced strips,
    the zero-free region of L(Delta, s), the exclusion of h = 0. Try to break the proposition (a value of h, a strip
    touching 11.5, the pole at s = 12).
23. Gap (ii): do Theorems 5 to 12 of the paper really need one common power series, or do they extend as they stand to
    prime-dependent series? Is the statement "the Kac-Rice density of l6.py is phi''/2 pi" proved for zeta in the paper (section 9)?
24. `LITERATURE.md`: is every attribution accurate (Borchsenius-Jessen 1948; Lee 2014; Gonek-Lee 2017; Lamzouri 2019;
    Lamzouri-Lester-Radziwill)? Is the proposition already in the literature in this mixed form (a factor in its critical
    strip times absolutely convergent factors), for instance as a remark in one of these papers?

## Fifth part (added 29 Dec 2026): addenda 2 and 3 of the mixed-case proof

Repository FrustratedOptimality, `main` at `66e3a456` (PR #74). sha256 of `experiments/L6_rarity_law/THEOREM_MIXED_CASE.md`: e5b62fae214f2e26520f74988f32fef0e4f65b0cba1600734f75cf1d258b7d26.
Same source: Borchsenius and Jessen, Acta Math. 80 (1948), 97-166, pages 139-158.

25. Addendum 2: check that, in the proof of their Theorem 5 (sections 29-31) and Theorem 6 (sections 34-36), the only
    place where one power series l for every k is needed is estimate (54). Check the local factor
    l_p(z) = -log(1-z) - log(1-p^-11 z) + log(1 - tau(p) p^-11 z + p^-11 z^2), its uniform convergence to -log(1-z) on
    |z| <= rho_0 < 1, and the van der Corput argument for (54) with constants independent of p: the Cauchy bounds on
    psi', psi'', psi''', the choice of rho_1, the four arcs, and the monotonicity of phi' on the arcs with |sin| >= sqrt(3)/2.
    Try to break it: a prime where |a_p| < 1/2, R < 1, the finitely many small primes.
26. Addendum 3: check that their Theorem 12 (pages 156-158) uses only the densities, their continuity in (x, sigma) and
    the majorants K exp(-lambda |x|^2), so that it carries over to G_n; and that sections 45 and 50 only need the linear
    independence of the log p.
27. Say whether, if 25 and 26 hold, the conclusion "c_h(sigma_1, sigma_2) = integral of G_sigma(w_h) d sigma, for every
    11.5 < sigma_1 < sigma_2" follows, and what is still missing for positivity (their Theorem 7, sections 38-40).

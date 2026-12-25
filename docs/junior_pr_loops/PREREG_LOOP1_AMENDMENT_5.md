# Loop 1 pre-registration: Amendment 5 (25 December 2026, before the loop file is frozen)

Written on 25 December 2026, about 14:10 UTC, by the coordinating session, **before the loop-1 file is frozen and before
any loop-1 draw**. It adds to `PREREG_LOOP1.md` and Amendments 1 to 4, and changes no definition of success, no target
and no review rule. Source: the closing of the cross-repository validation run (`CROSSREPO_REPORT_2026-12-25.md`).

## (a) A check that GitHub stopped itself is not a failed check

Kill criterion 1 ("a loop PR breaks a target repository's checks") and the merge rule read a check's conclusion. In the
cross-repository run one PR's macOS job was cancelled four times because GitHub could not give it a runner (annotation
"The job was not acquired by Runner of type hosted even after multiple attempts"); the runner counted it as failed, and the
sealed receipt raised the kill flag for a change that broke nothing.

From loop 1 on, a check is **`infra`** when its conclusion is `cancelled`, `startup_failure` or `stale`, when it is
`timed_out` without having run a step, or when its annotations say that the job was not acquired by a runner.

- An `infra` check **blocks a merge** exactly like a pending one: a PR merges only when every check passed.
- It is **not a failed check** for kill criterion 1. The receipt lists such PRs under `kill.prs_with_ci_infra`.
- The runner records a suggested re-run; it never runs it. The supervisor waits for it within its time limits.
- Limit, stated now: if GitHub reports a job that exceeded its own time limit as `cancelled`, a change that hangs would not
  raise the kill flag. It still cannot be merged, since the check did not pass.

## (b) A base-branch merge into a loop PR ("Update branch")

A loop PR whose head moved only because the base branch was merged into it (each later commit a merge whose first parent
is the previous head and whose second parent is a commit of the base branch, and the PR's diff against the base equal,
file by file, to the diff the loop pushed) can be merged by `merge-reviewed`, after a new merge review of the new head and
with every check of the new head passed. Any other change of the head stays refused. Two PRs of the cross-repository run
were in this case and were merged by hand under the same conditions, as its report says.

## (c) Harness fingerprint

`junior_loop.py` and `run_junior_pr_loop.py` changed. The harness fingerprint moves from `e24eb520925a…` (Amendment 4) to
`d3886c847a81…`. Loop 1 is frozen from the commit that holds this amendment, so the pilot and the other 90 tasks run on
one harness. A trial freeze and `selfcheck` of the loop file made at 13:49 UTC on the earlier harness, in a separate run
directory, only checked the task records; it is not the loop's run.

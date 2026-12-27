"""Control-center automation of the guided junior PR loops (v1.0.0).

The tools that ran beside loops 1 and 2 as live scripts, as a library with injected effects (``gh``, the clock,
the supervisor, the headless session) so that each rule is tested with fakes:

* :mod:`.policy` - the owner policy file: repositories whose loop PRs get no CI, known pre-existing failures;
* :mod:`.reviews` - a validated append of review rows under a lock (checked by the run's frozen harness,
  :mod:`.reviews_validate`), and the review claim;
* :mod:`.diffs` - one comparison of two diffs: file by file, the changed lines in order;
* :mod:`.night_reviewer` - when a separate headless frontier session may start, its prompt and settings, the
  tamper check of the review files and the kill-criterion-3 lines of its journal;
* :mod:`.strict_updates` - one ``update-branch`` at a time on repositories that require up-to-date branches,
  and the carry-over of an ``ok`` merge row when the change is unchanged;
* :mod:`.frontier_rows` - merge rows for PRs of frontier patches whose change is the validated patch;
* :mod:`.hand_merge` - a hand merge for a repository without CI, refused while ``STOP_MERGING`` exists;
* :mod:`.known_failures` - lift a ``STOP_MERGING`` caused only by failures the owner listed as known;
* :mod:`.cli` - the commands (``scripts/control_center.py``).

Paths come from options or from ``AGORA_CONTROL_DIR``; nothing here holds a machine path of its own.
Operations: ``docs/junior_pr_loops/OPERATIONS.md``, section 11 "Control-center automation".
"""

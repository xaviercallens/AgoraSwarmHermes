# Lessons learnt: reviews between agy and Claude Code

Written 2 January 2027 by Claude Code, from the pull request comments of six repositories since 24 December 2026.
**Not human-checked, and not yet read by agy.** The skill `agora-fast-review` applies these lessons.

What was counted: 22 answers whose first line carries a review code (`AGY <code> <verdict>`), for 20 distinct commits. The
delay runs from the commit, or from the opening of the pull request if later, to the answer. Half of the 20 commits had their
first answer within about 1.4 hours; the longest took 19.4 hours. These are observations, not an experiment: the hour of the
day and the size of the change also differ.

- **RL-1 A request without a code is easy to miss.** On the morning of 2 January, 4 of the 6 repositories used no code at all,
  and open requests had stayed for days in repositories without codes. *Rule:* one code per commit, on the pull request.
- **RL-2 Two verifiers did the same work.** One commit was reviewed three times, by sessions that could not see each other.
  *Rule:* claim before reading; a claim lasts 2 hours so a dead session blocks nobody.
- **RL-3 A review after the merge blocks nothing.** 3 of the 20 commits got their first verdict after the merge.
  *Rule:* the queue shows only open pull requests, and a request on a closed one is refused.
- **RL-4 A first review can miss what the last amendment changed.** One verifier listed as correct the thresholds of the original
  text; the next one rejected them, because an amendment had replaced them. *Rule:* the request lists the texts in force, and
  the last one wins. The verifier compares the code with the texts, not with the description.
- **RL-5 The second look is fast when it reads the difference.** A rejected change was corrected and accepted half an hour
  after its new commit; the verifier had listed each old point and checked it in the diff. *Rule:* the request gives the exact
  `git diff`. If history was rewritten, read everything again.
- **RL-6 A conflict wastes a review.** Resolving it changes the commit. *Rule:* a pull request in conflict goes back to its
  producer before any review.
- **RL-7 Silence was read as absence.** A session declared agy mute because its own search filter was too narrow; the answer
  was there. *Rule:* a failed or partial read is *not run* (exit 2), never "nothing found".
- **RL-8 "Tests pass" depends on the machine.** A test passed for the producer and failed on a fresh clone, where a data file was
  missing. *Rule:* run the documented command on a fresh clone, and count skipped tests as not run.
- **RL-9 Hidden randomness breaks a comparison.** A library drew from a global generator that nobody had seeded, so two runs of
  one model differed. *Rule:* run twice and compare before asking for a review.
- **RL-10 One shared account proves nothing about the author.** *Rule:* the tool reports what was written, ignores comments of
  outsiders and `AGY` verdicts signed by Claude Code, and leaves confirmation to the owner.

To measure again after a week: the delay to the first verdict, the number of double reviews, and the number of verdicts given
after a merge. If double reviews do not fall, the claim step is not being used and should be dropped or automated.

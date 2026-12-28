"""The hourly improvement loop and the listener that verifies and merges its pull requests.

A scheduled run picks one of the most recently pushed repositories of the owner, finds ONE small defect with a deterministic tool (a linter), lets a
local open-weight model write the edit, checks it with fixed gates in a sandbox with no network, and opens a draft pull request whose title and text
are **generated from the tool's finding and from the diff**, never from the model's words (the night of 21 December 2026 showed that a model's
descriptions of its own change were false in 3 cases out of 3).  The listener re-verifies each such pull request on its own and merges it only inside
the owner's dated policy.  See ``docs/HOURLY_IMPROVE.md``.
"""

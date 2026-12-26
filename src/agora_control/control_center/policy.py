"""The owner policy file of the control center: what the owner approved, for which runs, and until when.

One JSON object, every list empty by default (an absent file means the same as an empty policy)::

    {
      "schema": "agora.control_center.owner_policy/1",
      "no_ci_repos": [
        {"repo": "owner/name", "approved_by": "owner", "approved_at": "2026-12-25T18:00:00+00:00",
         "until": "2026-12-29T00:00:00+00:00", "runs": ["junior_loop_L2"],
         "note": "the paths the loop touches run no CI"}
      ],
      "known_failures": [
        {"repo": "owner/name", "workflow": ".github/workflows/nightly.yml", "check": "roadmap-pr",
         "approved_by": "owner", "approved_at": "2026-12-26T17:40:00+00:00", "until": "2026-12-29T00:00:00+00:00",
         "note": "fails on every run since a repository setting changed"}
      ]
    }

* ``no_ci_repos``: ``merge-reviewed --owner-policy FILE`` merges a loop PR of such a repository that has an ``ok``
  merge row, passing sandbox gates and no check at all (after the no-CI grace counted from its head's push), instead
  of refusing ``ci_has_reported_no_check_yet`` - unless the repository shows that it does run CI for PRs.
* ``known_failures``: (repository, workflow, job) checks that failed before the loop and that the owner approved as
  not caused by it; :mod:`agora_control.control_center.known_failures` lifts a ``STOP_MERGING`` caused by them only.
  ``workflow`` is the workflow file (``.github/workflows/x.yml``) or the workflow's name; ``check`` the job's check
  name.

Every entry names who approved it, when, and **until when** (``until``, required): after it the entry allows
nothing.  ``runs`` (optional) limits an entry to the named run directories.  An unknown key, a malformed
repository name or a missing approval is refused: a typo must not widen what is allowed.
"""

from __future__ import annotations

import datetime as dt
import json
import re
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from agora_control import junior_loop as jl

SCHEMA = "agora.control_center.owner_policy/1"
REPO_RE = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")
_ENTRY_KEYS = {"no_ci_repos": ("repo",), "known_failures": ("repo", "workflow", "check")}
_COMMON = ("approved_by", "approved_at", "until", "runs", "note")


class PolicyError(ValueError):
    """The owner policy file is malformed."""


@dataclass(frozen=True)
class Entry:
    kind: str
    repo: str
    until: dt.datetime
    runs: tuple[str, ...] = ()
    workflow: str = ""
    check: str = ""

    def applies(self, now: dt.datetime, run: str | None) -> bool:
        return now < self.until and (not self.runs or (run is not None and run in self.runs))


@dataclass(frozen=True)
class OwnerPolicy:
    entries: tuple[Entry, ...] = ()
    raw: tuple[dict[str, Any], ...] = field(default=(), compare=False)

    def allows_no_ci(self, repo: str, *, now: dt.datetime, run: str | None = None) -> bool:
        return any(e.kind == "no_ci_repos" and e.repo == repo and e.applies(now, run) for e in self.entries)

    def is_known_failure(self, repo: str, workflow: str | Sequence[str], check: str, *, now: dt.datetime,
                         run: str | None = None) -> bool:
        """``workflow``: what the check's workflow run says (its file, its name); one of them must match."""
        names = {workflow} if isinstance(workflow, str) else set(workflow)
        return any(e.kind == "known_failures" and e.repo == repo and e.check == check and e.workflow in names
                   and e.applies(now, run) for e in self.entries)


EMPTY = OwnerPolicy()


def parse_policy(obj: Any) -> OwnerPolicy:
    if not isinstance(obj, dict):
        raise PolicyError("the owner policy must be a JSON object")
    unknown = sorted(set(obj) - {"schema", *_ENTRY_KEYS})
    if unknown:
        raise PolicyError(f"unknown keys: {unknown}")
    if obj.get("schema", SCHEMA) != SCHEMA:
        raise PolicyError(f"schema must be {SCHEMA}")
    entries: list[Entry] = []
    raw: list[dict[str, Any]] = []
    for kind, keys in _ENTRY_KEYS.items():
        rows = obj.get(kind, [])
        if not isinstance(rows, list):
            raise PolicyError(f"{kind} must be a list")
        for n, row in enumerate(rows, 1):
            where = f"{kind}[{n}]"
            if not isinstance(row, dict):
                raise PolicyError(f"{where}: not an object")
            bad = sorted(set(row) - {*keys, *_COMMON})
            if bad:
                raise PolicyError(f"{where}: unknown keys {bad}")
            if not isinstance(row.get("repo"), str) or not REPO_RE.match(row["repo"]):
                raise PolicyError(f"{where}: repo must be owner/name")
            for key in ("workflow", "check"):
                if key in keys and not (isinstance(row.get(key), str) and row[key].strip()):
                    raise PolicyError(f"{where}: {key} must be a non-empty {'workflow file or name' if key == 'workflow' else 'check name'}")
            if not (isinstance(row.get("approved_by"), str) and row["approved_by"].strip()):
                raise PolicyError(f"{where}: approved_by is needed (who approved it)")
            times = {}
            for key in ("approved_at", "until"):
                try:
                    times[key] = jl.parse_utc(str(row.get(key)))
                except ValueError as exc:
                    raise PolicyError(f"{where}: {key} is needed, ISO-8601 UTC ending with +00:00") from exc
            if times["until"] <= times["approved_at"]:
                raise PolicyError(f"{where}: until must come after approved_at")
            runs = row.get("runs", [])
            if not isinstance(runs, list) or not all(isinstance(r, str) and r.strip() for r in runs):
                raise PolicyError(f"{where}: runs must be a list of run directory names")
            entries.append(Entry(kind, row["repo"], times["until"], tuple(runs), str(row.get("workflow") or ""),
                                 str(row.get("check") or "")))
            raw.append({"kind": kind, **row})
    return OwnerPolicy(tuple(entries), tuple(raw))


def load_policy(path: str | Path | None) -> OwnerPolicy:
    """The policy of a file; ``EMPTY`` without a path.  A path that does not exist is refused, not read as an
    empty policy: a typo in a unit file must be seen."""
    if not path:
        return EMPTY
    p = Path(path)
    try:
        return parse_policy(json.loads(p.read_text()))
    except OSError as exc:
        raise PolicyError(f"{p}: {exc.strerror or exc}") from exc
    except ValueError as exc:  # PolicyError and a JSON error alike
        raise PolicyError(f"{p.name}: {exc}") from exc

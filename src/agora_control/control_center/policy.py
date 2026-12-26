"""The owner policy file of the control center: what the owner approved, and until when.

One JSON object, every list empty by default (an absent file means the same as an empty policy)::

    {
      "schema": "agora.control_center.owner_policy/1",
      "no_ci_repos": [
        {"repo": "owner/name", "approved_by": "owner", "approved_at": "2026-12-25T18:00:00+00:00",
         "note": "the paths the loop touches run no CI"}
      ],
      "known_failures": [
        {"repo": "owner/name", "check": "Nightly roadmap PR", "approved_by": "owner",
         "approved_at": "2026-12-26T17:40:00+00:00", "note": "fails on every run since a setting changed"}
      ]
    }

* ``no_ci_repos``: ``merge-reviewed --owner-policy FILE`` merges a loop PR of such a repository that has an ``ok``
  merge row, passing sandbox gates and no check at all (after the no-CI grace), instead of refusing
  ``ci_has_reported_no_check_yet``.
* ``known_failures``: (repository, check name) pairs that failed before the loop and that the owner approved as
  not caused by it; :mod:`agora_control.control_center.known_failures` lifts a ``STOP_MERGING`` caused by them only.

Every entry names who approved it and when.  An unknown key, a malformed repository name or a missing
approval is refused: a typo must not widen what is allowed.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from agora_control import junior_loop as jl

SCHEMA = "agora.control_center.owner_policy/1"
REPO_RE = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")
_ENTRY_KEYS = {"no_ci_repos": ("repo",), "known_failures": ("repo", "check")}
_COMMON = ("approved_by", "approved_at", "note")


class PolicyError(ValueError):
    """The owner policy file is malformed."""


@dataclass(frozen=True)
class OwnerPolicy:
    no_ci_repos: frozenset[str] = frozenset()
    known_failures: frozenset[tuple[str, str]] = frozenset()
    entries: tuple[dict[str, Any], ...] = field(default=(), compare=False)

    def allows_no_ci(self, repo: str) -> bool:
        return repo in self.no_ci_repos

    def is_known_failure(self, repo: str, check: str) -> bool:
        return (repo, check) in self.known_failures


EMPTY = OwnerPolicy()


def parse_policy(obj: Any) -> OwnerPolicy:
    if not isinstance(obj, dict):
        raise PolicyError("the owner policy must be a JSON object")
    unknown = sorted(set(obj) - {"schema", *_ENTRY_KEYS})
    if unknown:
        raise PolicyError(f"unknown keys: {unknown}")
    if obj.get("schema", SCHEMA) != SCHEMA:
        raise PolicyError(f"schema must be {SCHEMA}")
    no_ci: set[str] = set()
    known: set[tuple[str, str]] = set()
    entries: list[dict[str, Any]] = []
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
            if "check" in keys and not (isinstance(row.get("check"), str) and row["check"].strip()):
                raise PolicyError(f"{where}: check must be a non-empty check name")
            if not (isinstance(row.get("approved_by"), str) and row["approved_by"].strip()):
                raise PolicyError(f"{where}: approved_by is needed (who approved it)")
            try:
                jl.parse_utc(str(row.get("approved_at")))
            except ValueError as exc:
                raise PolicyError(f"{where}: approved_at must be ISO-8601 UTC ending with +00:00") from exc
            if kind == "no_ci_repos":
                no_ci.add(row["repo"])
            else:
                known.add((row["repo"], row["check"]))
            entries.append({"kind": kind, **row})
    return OwnerPolicy(frozenset(no_ci), frozenset(known), tuple(entries))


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

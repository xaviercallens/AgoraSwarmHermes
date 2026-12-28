"""The owner's policy for the hourly loop: what is allowed, for whom, and until when.

One JSON object.  ``authorised_until`` is required and must be in the future: after it nothing runs and nothing merges, and only the owner can
extend it by editing the file.  An unknown key, a malformed repository name or a value out of range is refused: a typo must not widen what is allowed.
"""

from __future__ import annotations

import datetime as dt
import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

SCHEMA = "agora.hourly_improve.policy/1"
REPO_RE = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")
RULE_RE = re.compile(r"^[A-Z]{1,4}[0-9]{1,4}$")
# Ruff rules whose safe fix cannot change what the program does.  F401 (unused import) is NOT here: an import can be a re-export or a side effect.
DEFAULT_RULES = ("F541", "E703", "PIE790", "C408")
ALLOWED = {
    "schema", "approved_by", "approved_at", "authorised_until", "owner", "excluded_repos", "draft_only_repos", "rules", "recent_repos",
    "max_repos_per_run", "max_prs_per_day", "max_open_prs", "max_prs_per_repo_per_day", "max_merges_per_day", "cooldown_minutes",
    "no_ci_grace_minutes", "max_changed_lines", "model", "num_ctx", "draws", "ruff_bin", "ollama_url", "note", "dream_hours_utc", "review_only_repos", "ignore_ci", "public_only",
}
# Frozen or special repositories, excluded unless the owner removes them from the list on purpose.
DEFAULT_EXCLUDED = (
    "xaviercallens/HiveMind",  # frozen for deployments and live services
    "xaviercallens/AgoraSwarmHermes",  # the verifier does not improve itself
    "xaviercallens/webwarcybergame",
    "xaviercallens/wazair",
    # research repositories with a ledger of frozen scripts, receipts and hashes (a "cosmetic" edit can invalidate what a receipt cites)
    "xaviercallens/SocrateAI-Scientific-FrustratedOptimality",
    "xaviercallens/SocrateAI-Scientific-FrustratedMatter",
    "xaviercallens/SocrateAI-Scientific-Agora-K3-DarkMatter",
    "xaviercallens/SocrateAI-Scientific-Agora-LeanMaster",
    "xaviercallens/SocrateAI-Scientific-Agora-RamanujanNeuroSymbolic",
    "xaviercallens/SocrateAI-Scientific-DualScaleSimulator",
    "xaviercallens/SocrateAI-DualScaleTopologicalUniverseModel-LeanProposal",
    "xaviercallens/triangular-universal-optimality-lean",
    "xaviercallens/xaviercallens-SocrateAI-Scientific-LeanMaster-StringTheoryFormalization",
)
# Repositories where a pull request is verified but never merged by the listener: physical-safety code, where the owner decides.
DEFAULT_DRAFT_ONLY = ("xaviercallens/OpenCycloInitiative", "xaviercallens/symbioticfactory")


class PolicyError(ValueError):
    """The policy file is missing, malformed or expired."""


@dataclass(frozen=True)
class Policy:
    approved_by: str
    approved_at: str
    authorised_until: dt.datetime
    owner: str = "xaviercallens"
    excluded_repos: tuple[str, ...] = DEFAULT_EXCLUDED
    draft_only_repos: tuple[str, ...] = DEFAULT_DRAFT_ONLY
    rules: tuple[str, ...] = DEFAULT_RULES
    recent_repos: int = 10
    max_repos_per_run: int = 3
    max_prs_per_day: int = 12
    max_open_prs: int = 4
    max_prs_per_repo_per_day: int = 2
    max_merges_per_day: int = 12
    cooldown_minutes: int = 30
    no_ci_grace_minutes: int = 15
    max_changed_lines: int = 20
    model: str = "qwen3.5:9b"
    num_ctx: int = 8192
    draws: int = 2
    ruff_bin: str = "ruff"
    ollama_url: str = "http://127.0.0.1:11434"
    dream_hours_utc: tuple[int, int] = (0, 5)  # the T4 is kept for the night retraining: no junior run in this window
    review_only_repos: tuple[str, ...] = ("xaviercallens/AgoraSwarmHermes",)
    ignore_ci: bool = False  # owner, 28 Dec 2026: GitHub CI is not considered; the sandboxed checks of the listener and the coach decide
    public_only: bool = False  # the hourly loop works on public repositories only


def _int(doc: dict[str, Any], key: str, default: int, low: int, high: int) -> int:
    value = doc.get(key, default)
    if isinstance(value, bool) or not isinstance(value, int) or not low <= value <= high:
        raise PolicyError(f"{key} must be an integer between {low} and {high}")
    return value


def _bool(doc: dict[str, Any], key: str) -> bool:
    value = doc.get(key, False)
    if not isinstance(value, bool):
        raise PolicyError(f"{key} must be true or false")
    return value


def _repos(doc: dict[str, Any], key: str, default: tuple[str, ...]) -> tuple[str, ...]:
    raw = doc.get(key, list(default))
    if not isinstance(raw, list) or not all(isinstance(r, str) and REPO_RE.match(r) for r in raw):
        raise PolicyError(f"{key} must be a list of owner/name")
    return tuple(raw)


def _time(text: Any, key: str) -> dt.datetime:
    try:
        t = dt.datetime.fromisoformat(str(text))
    except ValueError as exc:
        raise PolicyError(f"{key} is not an ISO date") from exc
    if t.tzinfo is None:
        raise PolicyError(f"{key} needs a UTC offset")
    return t


def parse_policy(doc: Any, now: dt.datetime) -> Policy:
    """Check a policy document. ``now`` must be timezone-aware."""
    if not isinstance(doc, dict) or doc.get("schema") != SCHEMA:
        raise PolicyError(f"the policy must be an object with schema {SCHEMA}")
    unknown = sorted(set(doc) - ALLOWED)
    if unknown:
        raise PolicyError(f"unknown key(s): {unknown}")
    for key in ("approved_by", "approved_at", "authorised_until"):
        if not doc.get(key):
            raise PolicyError(f"{key} is required: who approved, when, and until when")
    until = _time(doc["authorised_until"], "authorised_until")
    _time(doc["approved_at"], "approved_at")
    if until <= now:
        raise PolicyError(f"the authorisation ended at {until.isoformat()}: nothing runs until the owner extends it")
    rules = doc.get("rules", list(DEFAULT_RULES))
    if not isinstance(rules, list) or not rules or not all(isinstance(r, str) and RULE_RE.match(r) for r in rules):
        raise PolicyError("rules must be a non-empty list of rule codes such as F541")
    owner = str(doc.get("owner", "xaviercallens"))
    if not re.match(r"^[A-Za-z0-9_-]+$", owner):
        raise PolicyError("owner must be a user name")
    model = str(doc.get("model", Policy.model))
    ollama_url = str(doc.get("ollama_url", Policy.ollama_url))
    if not re.match(r"^http://(127\.0\.0\.1|localhost|\[::1\]):\d+$", ollama_url):
        raise PolicyError("ollama_url must be a loopback http URL")
    dream = doc.get("dream_hours_utc", [0, 5])
    if not (isinstance(dream, list) and len(dream) == 2 and all(isinstance(h, int) and not isinstance(h, bool) and 0 <= h <= 24 for h in dream) and dream[0] <= dream[1]):
        raise PolicyError("dream_hours_utc must be [start, end] with 0 <= start <= end <= 24")
    return Policy(
        approved_by=str(doc["approved_by"]), approved_at=str(doc["approved_at"]), authorised_until=until, owner=owner,
        excluded_repos=_repos(doc, "excluded_repos", DEFAULT_EXCLUDED), draft_only_repos=_repos(doc, "draft_only_repos", DEFAULT_DRAFT_ONLY), rules=tuple(rules),
        recent_repos=_int(doc, "recent_repos", 10, 1, 30), max_repos_per_run=_int(doc, "max_repos_per_run", 3, 1, 10),
        max_prs_per_day=_int(doc, "max_prs_per_day", 12, 1, 48), max_open_prs=_int(doc, "max_open_prs", 4, 1, 20),
        max_prs_per_repo_per_day=_int(doc, "max_prs_per_repo_per_day", 2, 1, 10), max_merges_per_day=_int(doc, "max_merges_per_day", 12, 1, 48),
        cooldown_minutes=_int(doc, "cooldown_minutes", 30, 0, 1440), no_ci_grace_minutes=_int(doc, "no_ci_grace_minutes", 15, 0, 1440),
        max_changed_lines=_int(doc, "max_changed_lines", 20, 1, 100), model=model, num_ctx=_int(doc, "num_ctx", 8192, 2048, 32768),
        draws=_int(doc, "draws", 2, 1, 5), ruff_bin=str(doc.get("ruff_bin", "ruff")), ollama_url=ollama_url, dream_hours_utc=(dream[0], dream[1]),
        review_only_repos=_repos(doc, "review_only_repos", ("xaviercallens/AgoraSwarmHermes",)), ignore_ci=_bool(doc, "ignore_ci"), public_only=_bool(doc, "public_only"),
    )


def load_policy(path: Path, now: dt.datetime) -> Policy:
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError as exc:
        raise PolicyError(f"no policy file at {path}: nothing is authorised") from exc
    except (OSError, json.JSONDecodeError) as exc:
        raise PolicyError(f"the policy file cannot be read: {exc}") from exc
    return parse_policy(doc, now)

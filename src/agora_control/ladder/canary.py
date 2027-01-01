"""Sealed canary errors and per-verifier detection rates (rule 8).

Each verification lot carries one known defect. Its commitment is written to an
append-only JSONL ledger before the review; the salt and the description are
written only with the outcome. Identifiers must be in canonical form: a name
variant is refused, never normalised. Specification: docs/PLAN_VERIFICATION_LADDER.md (WP4).

Known limit: a (commitment, salt, description) tuple is not bound to a lot, a repository or a
verifier, because ``seal`` hashes only the salt and the description (the plan fixes it). A ledger
refuses an outcome whose salt was already revealed for another lot of the same ledger, but it
cannot tell that a revealed tuple was copied into another ledger or onto another lot, repository
or verifier: such a replay is not detected by this module.
"""

import hashlib
import hmac
import json
import re
import secrets
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from agora_control.ladder._validate import parse_utc, require_name, require_path, require_text

SALT_BYTES = 32


class Refusal(ValueError):
    """A reveal that the ledger refuses on its own rules: an unknown lot, a second outcome, a salt
    shown before or a reveal that does not open the commitment. Any other ``ValueError`` is a
    malformed argument or an unreadable ledger; a command-line front end maps the two differently."""


_HEX_64 = re.compile(r"[0-9a-f]{64}")
# ASCII letters and digits joined by single separators, e.g. "qwen2.5-coder:7b".
_VERIFIER = re.compile(r"[a-z0-9]+(?:[._:/-][a-z0-9]+)*")
_LOT_ID = re.compile(r"[A-Za-z0-9]+(?:[._:/-][A-Za-z0-9]+)*")
_PLANT_KEYS = frozenset({"kind", "lot_id", "repo", "verifier", "commitment", "utc"})
_OUTCOME_KEYS = frozenset({"kind", "lot_id", "found", "salt", "description", "utc"})


@dataclass(frozen=True)
class ReviewAlone:
    """Verdict of may_review_alone; its truth value is `allowed`."""

    allowed: bool
    reason: str

    def __bool__(self) -> bool:
        return self.allowed


def new_salt() -> bytes:
    """Return 32 fresh random bytes."""
    return secrets.token_bytes(SALT_BYTES)


def seal(description: str, salt: bytes) -> str:
    """Return the hex SHA-256 of salt, a newline and the description."""
    # A fixed salt length keeps the salt/description boundary unambiguous.
    if not isinstance(salt, bytes) or len(salt) != SALT_BYTES:
        raise ValueError(f"salt must be exactly {SALT_BYTES} bytes")
    require_text(description, "description")
    return hashlib.sha256(salt + b"\n" + description.encode("utf-8")).hexdigest()


def verify_reveal(commitment: str, salt: bytes, description: str) -> bool:
    """True only if salt and description open the commitment (constant-time compare)."""
    if not isinstance(commitment, str) or not _HEX_64.fullmatch(commitment):
        return False
    try:
        expected = seal(description, salt)
    except ValueError:
        return False
    return hmac.compare_digest(commitment, expected)


def _require_lot_id(value: object) -> None:
    if not isinstance(value, str) or not _LOT_ID.fullmatch(value):
        raise ValueError("lot_id must be ASCII letters and digits joined by . _ : / or -")


def _require_verifier(value: object) -> None:
    if not isinstance(value, str) or not _VERIFIER.fullmatch(value):
        raise ValueError("verifier must be lowercase ASCII letters or digits joined by . _ : / -")


def _require_utc(value: object) -> datetime:
    return parse_utc(value, "utc")


def _check_plant(entry: dict) -> None:
    _require_lot_id(entry["lot_id"])
    require_name(entry["repo"], "repo")
    _require_verifier(entry["verifier"])
    commitment = entry["commitment"]
    if not isinstance(commitment, str) or not _HEX_64.fullmatch(commitment):
        raise ValueError("commitment must be 64 lowercase hex characters")
    _require_utc(entry["utc"])


def _check_outcome(entry: dict, plant: dict, outcomes: dict) -> None:
    if not isinstance(entry["found"], bool):
        raise ValueError("found must be True or False")
    if _require_utc(entry["utc"]) < _require_utc(plant["utc"]):
        raise ValueError("outcome is dated before its plant")
    salt_hex = entry["salt"]
    if not isinstance(salt_hex, str) or not _HEX_64.fullmatch(salt_hex):
        raise ValueError("salt must be 64 lowercase hex characters")
    # A salt shown once is public: reusing it for another lot would let anyone seal a copy of a canary.
    if any(other["salt"] == salt_hex for other in outcomes.values()):
        raise Refusal("this salt was already revealed for another lot")
    if not verify_reveal(plant["commitment"], bytes.fromhex(salt_hex), entry["description"]):
        raise Refusal("reveal does not match the commitment")


def _committed(plants: dict, commitment: str) -> bool:
    return any(plant["commitment"] == commitment for plant in plants.values())


def _planted(plants: dict, lot_id: str) -> bool:
    # Ids differing only by case name the same lot.
    return any(known.casefold() == lot_id.casefold() for known in plants)


def _unique_keys(pairs: list[tuple[str, object]]) -> dict:
    entry = dict(pairs)
    if len(entry) != len(pairs):
        raise ValueError("duplicate key in a ledger line")
    return entry


def _load(ledger: str | Path) -> tuple[dict, dict]:
    """Read and validate the ledger: (plants by lot, outcomes by lot in append order).

    A missing file is an empty ledger. Any inconsistent line refuses the whole file.
    """
    path = require_path(ledger, "ledger")
    plants: dict = {}
    outcomes: dict = {}
    if not path.exists():
        return plants, outcomes
    try:
        text = path.read_bytes().decode("utf-8")
    except OSError as exc:  # a directory, or a file that cannot be read
        raise ValueError(f"cannot read the ledger: {exc.strerror or type(exc).__name__}") from None
    if text and not text.endswith("\n"):
        raise ValueError("ledger ends with a truncated line")
    for number, line in enumerate(text.split("\n")[:-1], start=1):
        try:
            entry = json.loads(line, object_pairs_hook=_unique_keys)
        except json.JSONDecodeError:
            raise ValueError(f"ledger line {number} is not JSON") from None
        except RecursionError:
            raise ValueError(f"ledger line {number} is nested too deeply") from None
        if not isinstance(entry, dict):
            raise ValueError(f"ledger line {number} is not an object")
        keys = set(entry)
        if entry.get("kind") == "plant" and keys == _PLANT_KEYS:
            _check_plant(entry)
            if _planted(plants, entry["lot_id"]):
                raise ValueError(f"ledger line {number}: second plant for one lot")
            if _committed(plants, entry["commitment"]):
                raise ValueError(f"ledger line {number}: commitment reused")
            plants[entry["lot_id"]] = entry
        elif entry.get("kind") == "outcome" and keys == _OUTCOME_KEYS:
            _require_lot_id(entry["lot_id"])
            if entry["lot_id"] not in plants:
                raise ValueError(f"ledger line {number}: outcome for an unknown lot")
            if entry["lot_id"] in outcomes:
                raise ValueError(f"ledger line {number}: second outcome for one lot")
            try:
                _check_outcome(entry, plants[entry["lot_id"]], outcomes)
            except Refusal as exc:  # inside a ledger this is corruption, not a refused reveal
                raise ValueError(f"ledger line {number}: {exc}") from None
            outcomes[entry["lot_id"]] = entry
        else:
            raise ValueError(f"ledger line {number} has an unknown kind or wrong fields")
    return plants, outcomes


def _append(ledger: str | Path, entry: dict) -> None:
    line = (json.dumps(entry, sort_keys=True) + "\n").encode("utf-8")
    try:
        with require_path(ledger, "ledger").open("ab") as handle:
            handle.write(line)
    except OSError as exc:
        raise ValueError(f"cannot append to the ledger: {exc.strerror or type(exc).__name__}") from None


def record_plant(
    ledger: str | Path, lot_id: str, repo: str, verifier: str, commitment: str, utc: str
) -> None:
    """Append the commitment of a lot's canary. One plant per lot_id, across all repos.

    A commitment already in the ledger is refused: closing one lot would reveal the other.
    Seal every lot with a fresh new_salt(); the ledger cannot see a salt before the outcome.
    """
    entry = {
        "kind": "plant",
        "lot_id": lot_id,
        "repo": repo,
        "verifier": verifier,
        "commitment": commitment,
        "utc": utc,
    }
    _check_plant(entry)
    plants, _ = _load(ledger)
    if _planted(plants, lot_id):
        raise ValueError("a canary is already planted for this lot")
    if _committed(plants, commitment):
        raise ValueError("this commitment is already used by another lot")
    _append(ledger, entry)


def record_outcome(
    ledger: str | Path, lot_id: str, found: bool, salt: bytes, description: str, utc: str
) -> None:
    """Append whether the verifier found the canary, revealing salt and description."""
    _require_lot_id(lot_id)
    plants, outcomes = _load(ledger)
    if lot_id not in plants:
        raise Refusal("no canary was planted for this lot")
    if lot_id in outcomes:
        raise Refusal("this lot already has an outcome")
    if not isinstance(salt, bytes):
        raise ValueError("salt must be bytes")
    entry = {
        "kind": "outcome",
        "lot_id": lot_id,
        "found": found,
        "salt": salt.hex(),
        "description": description,
        "utc": utc,
    }
    _check_outcome(entry, plants[lot_id], outcomes)
    _append(ledger, entry)


def _closed_by_verifier(ledger: str | Path) -> dict[str, list[bool]]:
    plants, outcomes = _load(ledger)
    closed: dict[str, list[bool]] = {}
    for lot_id, outcome in outcomes.items():
        closed.setdefault(plants[lot_id]["verifier"], []).append(outcome["found"])
    return closed


def detection_rates(ledger: str | Path) -> dict[str, dict[str, int]]:
    """Per verifier: canaries found and lots closed."""
    return {
        verifier: {"found": sum(results), "closed": len(results)}
        for verifier, results in _closed_by_verifier(ledger).items()
    }


def report_counts(ledger: str | Path, lot_id: str) -> bool:
    """True only if the lot is closed and its canary was found."""
    _require_lot_id(lot_id)
    _, outcomes = _load(ledger)
    return lot_id in outcomes and outcomes[lot_id]["found"]


def may_review_alone(
    ledger: str | Path, verifier: str, min_found: int = 2, window: int = 5
) -> ReviewAlone:
    """Whether the verifier found at least min_found canaries in its last `window` closed lots.

    Lots are ordered by when their outcome was appended. With fewer than `window`
    closed lots the answer is yes, with the reason `not enough lots`.
    """
    _require_verifier(verifier)
    # Exact int: a float window would fail open, and True is not a count.
    if type(window) is not int or type(min_found) is not int or not 1 <= min_found <= window:
        raise ValueError("need integers with window >= 1 and 1 <= min_found <= window")
    results = _closed_by_verifier(ledger).get(verifier, [])
    if len(results) < window:
        return ReviewAlone(True, "not enough lots")
    found = sum(results[-window:])
    return ReviewAlone(
        found >= min_found,
        f"found {found} of the last {window} canaries, {min_found} required",
    )

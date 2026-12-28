"""4-Plane Memory Store & Deterministic LTM Hygiene (`Xsurvival-llm` patterns + Elenchus Tier caps).

Implements:
- Crash-safe atomic writes (`.part` + `os.fsync` + `os.replace`)
- Deterministic anti-noise / anti-ephemeral LTM filters (`NOTHING`, `QUESTION`, `TODAY`)
- Deterministic `forget` invalidation (never appends "Does not have X" noise) + `undo` ledger
- Fail-closed `Tier A/B` receipt enforcement (`receipt_sha256` mandatory) & zero-secret scrubbing
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
import hashlib
import json
import os
from pathlib import Path
import re
import time
from typing import Any

from agora_control.scrubber import scan_secrets, scrub_text
from agora_control.second_brain.version_c.runux_kv_client import InProcessRunuxKvStore, RunuxKvClient


VALID_PLANES = ("short_term", "long_term", "semantic", "epistemic")
TIER_RANKS: dict[str, int] = {"X": 0, "C": 1, "L": 2, "B": 3, "A": 4}

_NOTHING_RE = re.compile(
    r"^(?:none|nothing|unknown|n/?a|not\s+(?:specified|known|given|stored|recorded)|"
    r"no\s+\w+(?:\s+\w+)?\s+(?:stored|known|given|specified|recorded|saved|on\s+file))\.?$",
    re.IGNORECASE,
)
_QUESTION_RE = re.compile(
    r"^(?:asked|asks|is\s+asking|wants\s+to\s+know|wanted\s+to\s+know)\s+"
    r"(?:about|how|what|whether|if|why|when|where|which)\b",
    re.IGNORECASE,
)
_EPHEMERAL_TODAY_RE = re.compile(
    r"\b(?:right\s+now|today|tonight|this\s+(?:morning|afternoon|evening)|currently|at\s+the\s+moment)\W*$",
    re.IGNORECASE,
)


def atomic_write_text(path: Path, text: str) -> None:
    """Crash-safe atomic file write (`.part` + `fsync` + `os.replace`, adapted from `Xsurvival-llm`)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    part = path.with_name(path.name + ".part")
    with part.open("w", encoding="utf-8", newline="\n") as fh:
        fh.write(text)
        fh.flush()
        os.fsync(fh.fileno())
    os.replace(part, path)


def check_note_hygiene(content: str, *, plane: str = "long_term") -> tuple[bool, str]:
    """Deterministically reject empty, meaningless, question-echo, or transient LTM notes."""
    cleaned = re.sub(r"\s+", " ", content).strip()
    if not cleaned:
        return False, "empty_or_whitespace"
    if _NOTHING_RE.match(cleaned):
        return False, "empty_noise_note"
    if plane in ("long_term", "epistemic"):
        if _QUESTION_RE.match(cleaned):
            return False, "question_not_fact"
        if _EPHEMERAL_TODAY_RE.search(cleaned):
            return False, "ephemeral_today_note"
    return True, "ok"


@dataclass(frozen=True)
class MemoryRecord:
    """Bi-temporal, epistemically tiered record persisted across the 4 memory planes."""

    record_id: str
    plane: str
    content: str
    epistemic_tier: str = "X"
    receipt_sha256: str = ""
    valid_at: int = 0
    invalid_at: int | None = None
    superseded: bool = False
    superseded_by: str = ""
    is_anchor_holdout: bool = False
    domain: str = "general"
    topic: str = ""
    owner_agent: str = "agora"
    turn: int = -1

    def is_admissible_at(self, now_ts: int) -> bool:
        if self.valid_at > now_ts:
            return False
        if self.invalid_at is not None and now_ts >= self.invalid_at:
            return False
        if self.superseded or self.is_anchor_holdout:
            return False
        return len(scan_secrets(self.content)) == 0


class VersionCMemoryStore:
    """4-Plane memory persistence engine backed by `RunuxKvClient` or `InProcessRunuxKvStore`."""

    PLANE_PREFIX: dict[str, str] = {
        "short_term": "stm:",
        "long_term": "ep:",
        "semantic": "sem:",
        "epistemic": "receipt:",
    }

    def __init__(self, kv: RunuxKvClient | InProcessRunuxKvStore) -> None:
        self._kv = kv

    def _record_key(self, plane: str, record_id: str) -> bytes:
        return f"{self.PLANE_PREFIX[plane]}{record_id}".encode("utf-8")

    def _undo_key(self, mutation_id: str) -> bytes:
        return f"undo:{mutation_id}".encode("utf-8")

    def mutate(
        self,
        *,
        op: str,
        plane: str,
        content: str = "",
        record_id: str = "",
        epistemic_tier: str = "X",
        receipt_sha256: str = "",
        domain: str = "general",
        topic: str = "",
        owner_agent: str = "agora",
        turn: int = -1,
        now_ts: int | None = None,
        supersedes_id: str = "",
        mutation_id: str = "",
    ) -> dict[str, Any]:
        """Perform an audited, fail-closed `add`, `supersede`, `forget`, or `undo` mutation."""
        if plane not in VALID_PLANES:
            raise ValueError(f"Unknown plane '{plane}'; expected one of {VALID_PLANES}")
        ts = int(now_ts if now_ts is not None else time.time())

        if op == "undo":
            if not mutation_id:
                raise ValueError("mutation_id required for undo")
            raw_undo = self._kv.get(self._undo_key(mutation_id))
            if raw_undo is None:
                return {"ok": False, "reason": "unknown_mutation_id", "mutation_id": mutation_id}
            undo_entry = json.loads(raw_undo.decode("utf-8"))
            target_key = undo_entry["key"].encode("utf-8")
            prev_payload = undo_entry["previous"]
            if prev_payload is None:
                self._kv.delete(target_key)
            else:
                self._kv.put(target_key, json.dumps(prev_payload, sort_keys=True).encode("utf-8"))
            return {"ok": True, "op": "undo", "mutation_id": mutation_id, "restored": prev_payload is not None}

        if op == "forget":
            if not record_id:
                raise ValueError("record_id required for forget")
            key = self._record_key(plane, record_id)
            raw = self._kv.get(key)
            if raw is None:
                return {"ok": False, "reason": "record_not_found", "record_id": record_id}
            prev = json.loads(raw.decode("utf-8"))
            mut_id = mutation_id or hashlib.sha256(f"forget|{plane}|{record_id}|{ts}".encode()).hexdigest()[:16]
            updated = dict(prev)
            updated["superseded"] = True
            updated["invalid_at"] = ts
            self._kv.write_batch(
                [
                    ("put", key, json.dumps(updated, sort_keys=True).encode("utf-8")),
                    ("put", self._undo_key(mut_id), json.dumps({"key": key.decode(), "previous": prev}).encode("utf-8")),
                ]
            )
            return {"ok": True, "op": "forget", "record_id": record_id, "mutation_id": mut_id, "invalid_at": ts}

        if op not in ("add", "supersede"):
            raise ValueError(f"Unsupported mutation op '{op}'")

        tier = epistemic_tier.upper()
        if tier not in TIER_RANKS:
            raise ValueError(f"Unknown epistemic_tier '{tier}'")
        if TIER_RANKS[tier] >= TIER_RANKS["B"] and not receipt_sha256.strip():
            return {"ok": False, "reason": "ELENCHUS_TIER_AB_REQUIRES_RECEIPT", "epistemic_tier": tier}

        hygiene_ok, hygiene_reason = check_note_hygiene(content, plane=plane)
        if not hygiene_ok:
            return {"ok": False, "reason": f"HYGIENE_REJECTED:{hygiene_reason}"}

        scrubbed = scrub_text(content)
        if scan_secrets(scrubbed.scrubbed_text):
            return {"ok": False, "reason": "SCRUBBER_REMAINING_SECRETS"}

        rid = record_id or hashlib.sha256(f"{plane}|{scrubbed.scrubbed_text}|{ts}".encode()).hexdigest()[:16]
        rec = MemoryRecord(
            record_id=rid,
            plane=plane,
            content=scrubbed.scrubbed_text,
            epistemic_tier=tier,
            receipt_sha256=receipt_sha256.strip(),
            valid_at=ts,
            invalid_at=None,
            superseded=False,
            superseded_by="",
            is_anchor_holdout=False,
            domain=domain,
            topic=topic,
            owner_agent=owner_agent,
            turn=turn,
        )
        key = self._record_key(plane, rid)
        prev_raw = self._kv.get(key)
        prev_obj = json.loads(prev_raw.decode("utf-8")) if prev_raw else None
        mut_id = mutation_id or hashlib.sha256(f"{op}|{plane}|{rid}|{ts}".encode()).hexdigest()[:16]

        batch_ops: list[tuple[str, bytes, bytes | None]] = [
            ("put", key, json.dumps(asdict(rec), sort_keys=True).encode("utf-8")),
            ("put", self._undo_key(mut_id), json.dumps({"key": key.decode(), "previous": prev_obj}).encode("utf-8")),
        ]
        if op == "supersede" and supersedes_id:
            old_key = self._record_key(plane, supersedes_id)
            old_raw = self._kv.get(old_key)
            if old_raw is not None:
                old_obj = json.loads(old_raw.decode("utf-8"))
                old_obj["superseded"] = True
                old_obj["invalid_at"] = ts
                old_obj["superseded_by"] = rid
                batch_ops.append(("put", old_key, json.dumps(old_obj, sort_keys=True).encode("utf-8")))

        self._kv.write_batch(batch_ops)
        return {
            "ok": True,
            "op": op,
            "record_id": rid,
            "plane": plane,
            "epistemic_tier": tier,
            "mutation_id": mut_id,
            "secrets_scrubbed": list(scrubbed.secret_hits),
        }

    def list_plane(self, plane: str, *, now_ts: int | None = None, include_invalid: bool = False, limit: int = 256) -> list[MemoryRecord]:
        if plane not in VALID_PLANES:
            raise ValueError(f"Unknown plane '{plane}'")
        ts = int(now_ts if now_ts is not None else time.time())
        prefix = self.PLANE_PREFIX[plane].encode("utf-8")
        out: list[MemoryRecord] = []
        for _k, v in self._kv.scan_prefix(prefix, limit=limit):
            rec = MemoryRecord(**json.loads(v.decode("utf-8")))
            if include_invalid or rec.is_admissible_at(ts):
                out.append(rec)
        return out

    def get_record(self, plane: str, record_id: str) -> MemoryRecord | None:
        raw = self._kv.get(self._record_key(plane, record_id))
        if raw is None:
            return None
        return MemoryRecord(**json.loads(raw.decode("utf-8")))

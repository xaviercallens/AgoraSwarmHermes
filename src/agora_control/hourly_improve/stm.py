"""Short-term memory: every decision of the loop, the listener and the coach is written, scrubbed, into the Redis stream the night dream reads.

Writing is best effort: Redis being down never stops a decision, and the ledger stays the record of truth.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from typing import Any

from agora_control.integrations.redis_stm_collector import NormalizedTurn, RedisCliClient
from agora_control.scrubber import scrub_text

STREAM = "agora:stm:conversations"


def record(harness: str, session_id: str, event: dict[str, Any], *, client_factory: Callable[[], Any] = RedisCliClient) -> bool:
    """Append one event as an assistant turn of `harness`. Returns False (and swallows the error) when Redis cannot be written."""
    text = scrub_text(json.dumps(event, ensure_ascii=False, sort_keys=True, default=str)).scrubbed_text
    try:
        client_factory().xadd_turn(STREAM, NormalizedTurn(harness=harness, session_id=session_id, role="assistant", content=text, secret_hits=()))
    except Exception:  # noqa: BLE001 - memory is best effort; the ledger is the record
        return False
    return True

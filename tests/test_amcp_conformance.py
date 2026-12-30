"""The Python verifier of AMCP events against its Lean model (`amcpAccepts` in lean4/AgoraSpec/GovernanceAmcp.lean)."""

from __future__ import annotations

import hashlib
import hmac
import itertools
import math

import pytest

from agora_control.integrations.amcp_kafka_bridge import SENDER_KINDS, SignedAMCPEnvelope, verify_amcp_event

KEY = b"unit-test-hmac-secret-key-2026"
DECISION = "io.hivemind.amcp.dev.decision"
NOW = 1_000_000


def _signed(*, ttl_s: float = 300, issued_at: float = NOW, sender_kind: str = "ai_agent", event_type: str = "agora.task.claim",
            kid: str = "k1") -> SignedAMCPEnvelope:
    """An event signed by a key holder that does not go through `sign_amcp_event` and its own checks."""
    fields = dict(specversion="1.0", event_id="amcp-0", topic="agora.amcp.tasks.v1", event_type=event_type, sender_id="s",
                  sender_kind=sender_kind, issued_at=issued_at, ttl_s=ttl_s, payload={}, kid=kid)
    unsigned = SignedAMCPEnvelope(**fields, signature="")  # type: ignore[arg-type]
    return SignedAMCPEnvelope(**fields, signature=hmac.new(KEY, unsigned.canonical_bytes(), hashlib.sha256).hexdigest())  # type: ignore[arg-type]


def _amcp_accepts(signature_valid: bool, kid_known: bool, issued_at: int, ttl: int, now: int, sender: str, event_type: str) -> bool:
    """`amcpAccepts`, transcribed line by line from the Lean file."""
    return (signature_valid and kid_known and (ttl > 0 and ttl <= 3600) and now <= issued_at + ttl
            and (sender == "human_researcher" if event_type == DECISION else True))


def test_the_verifier_agrees_with_the_lean_model_for_events_not_dated_in_the_future() -> None:
    cases = itertools.product(
        (True, False), ("k1", "other"), (NOW, NOW - 300, NOW - 3600, NOW - 90_000), (-1, 0, 1, 300, 3600, 3601, 86_400, 100_000),
        sorted(SENDER_KINDS), (DECISION, "agora.task.claim"),
    )
    accepted = refused = 0
    for good_signature, kid, issued_at, ttl, sender, event_type in cases:
        env = _signed(ttl_s=ttl, issued_at=issued_at, sender_kind=sender, event_type=event_type, kid=kid)
        if not good_signature:
            env = SignedAMCPEnvelope(**{**env.__dict__, "signature": "0" * 64})
        verdict = verify_amcp_event(env, keyring={"k1": KEY}, now_ts=NOW)
        assert verdict.valid == _amcp_accepts(good_signature, kid == "k1", issued_at, ttl, NOW, sender, event_type), env
        accepted, refused = accepted + verdict.valid, refused + (not verdict.valid)
    assert accepted > 0 and refused > 0  # neither side of the comparison is empty


@pytest.mark.parametrize(("changes", "reason"), [
    ({"ttl_s": 10 * 365 * 86_400}, "bad_ttl"),
    ({"ttl_s": math.nan}, "bad_ttl"),
    ({"ttl_s": math.inf}, "bad_ttl"),
    ({"ttl_s": 0}, "bad_ttl"),
    ({"issued_at": math.nan}, "bad_ttl"),
    ({"issued_at": NOW + 31}, "future_dated"),
    ({"sender_kind": "Human_Researcher"}, "unknown_sender_kind"),
])
def test_a_validly_signed_event_outside_the_rules_goes_to_the_dead_letters(changes: dict, reason: str) -> None:
    verdict = verify_amcp_event(_signed(**changes), keyring={"k1": KEY}, now_ts=NOW)
    assert (verdict.valid, verdict.dlq_reason, verdict.framed_event) == (False, reason, None)


def test_a_small_clock_difference_is_tolerated() -> None:
    assert verify_amcp_event(_signed(issued_at=NOW + 30), keyring={"k1": KEY}, now_ts=NOW).valid

from __future__ import annotations

import importlib.util
import json
from pathlib import Path

import pytest

_spec = importlib.util.spec_from_file_location("agora_share", Path(__file__).resolve().parents[1] / "scripts" / "agora_share.py")
s = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(s)


def test_refuses_credentials_binaries_and_uploads_nothing(tmp_path: Path, monkeypatch) -> None:
    good, bad = tmp_path / "a.md", tmp_path / "b.md"
    good.write_text("fine")
    bad.write_text("token ghp_" + "a" * 36)
    calls: list = []
    monkeypatch.setattr(s.subprocess, "run", lambda *a, **k: calls.append(a))
    with pytest.raises(ValueError, match="credential"):
        s.publish("me", "doc", "x", [good, bad])
    assert calls == []
    with pytest.raises(ValueError):
        s.check_file(tmp_path / "w.bin")


def test_only_signed_events_are_listed(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("AGORA_CONTROL_ROOT", str(tmp_path))
    env = s.sign_amcp_event(topic_key=s.TOPIC, event_type="io.hivemind.amcp.dev.share", sender_id="me", sender_kind="ai_agent",
                            payload={"kind": "doc", "summary": "s", "files": []}, secret_key=s.key())
    forged = env.__dict__ | {"sender_id": "other"}
    monkeypatch.setattr(s, "kafka", lambda *a, **k: "\n".join([json.dumps(env.__dict__), json.dumps(forged), "junk"]))
    assert [e.event_id for e in s.events()] == [env.event_id]
    assert (tmp_path / "amcp_keys" / "share.key").stat().st_mode & 0o777 == 0o600


def test_pull_refuses_foreign_uri(tmp_path: Path) -> None:
    env = s.sign_amcp_event(topic_key=s.TOPIC, event_type="x", sender_id="me", sender_kind="ai_agent",
                            payload={"files": [{"name": "a.md", "uri": "gs://elsewhere/a.md", "sha256": "0"}]}, secret_key=b"k")
    with pytest.raises(ValueError, match="outside"):
        s.pull(env, tmp_path)

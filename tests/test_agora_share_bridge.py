from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path

import pytest

_scripts = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(_scripts))
_spec = importlib.util.spec_from_file_location("agora_share_bridge", _scripts / "agora_share_bridge.py")
b = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(b)
share = b.share

NOW = 2_000_000_000.0


@pytest.fixture()
def world(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("AGORA_CONTROL_ROOT", str(tmp_path))
    monkeypatch.delenv("AGORA_SHARE_KEY_FILE", raising=False)
    monkeypatch.setattr(share, "on_home_vm", lambda: True)
    w = {"kafka": [], "gcs": {}, "produced": []}

    def kafka(tool, args, stdin=None):
        assert tool == "kafka-console-producer.sh"
        w["produced"].append(stdin)
        w["kafka"].extend(stdin.splitlines())
        return ""

    def write_gcs_event(env):
        w["gcs"][env.event_id] = json.dumps(env.__dict__)
        return True

    monkeypatch.setattr(share, "raw_kafka", lambda: list(w["kafka"]))
    monkeypatch.setattr(share, "raw_gcs", lambda since=None: list(w["gcs"].values()))
    monkeypatch.setattr(share, "kafka", kafka)
    monkeypatch.setattr(share, "write_gcs_event", write_gcs_event)
    return w


def _ev(secret: bytes, at: float = NOW - 60, sender: str = "me"):
    return share.sign_amcp_event(topic_key=share.TOPIC, event_type="io.hivemind.amcp.dev.share", sender_id=sender,
                                 sender_kind="ai_agent", payload={"kind": "doc", "summary": "s", "files": []},
                                 secret_key=secret, ttl_s=3600, now_ts=at)


def test_mirrors_both_ways_unchanged_and_only_once(world) -> None:
    secret = share.key()
    local, remote, old = _ev(secret, sender="claude-code-hermes"), _ev(secret, sender="agy-remote"), _ev(secret, at=NOW - 30 * 86400)
    forged = remote.__dict__ | {"sender_id": "owner"}
    world["kafka"] += [json.dumps(local.__dict__), "junk"]
    world["gcs"].update({remote.event_id: json.dumps(remote.__dict__), "f": json.dumps(forged), old.event_id: json.dumps(old.__dict__)})

    rep = b.run_once(now=NOW)
    assert rep["to_gcs"] == [local.event_id] and rep["to_kafka"] == [remote.event_id]
    assert json.loads(world["gcs"][local.event_id]) == local.__dict__  # never re-signed
    assert [json.loads(x) for x in world["produced"][0].splitlines()] == [remote.__dict__]
    # second run: nothing to copy; even after Kafka forgets, the state file stops a re-push
    assert b.run_once(now=NOW + 60)["to_kafka"] == [] and b.run_once(now=NOW + 60)["to_gcs"] == []
    world["kafka"].clear()
    assert b.run_once(now=NOW + 120)["to_kafka"] == []
    assert len(world["produced"]) == 1


def test_dry_run_changes_nothing(world, tmp_path: Path) -> None:
    secret = share.key()
    world["kafka"].append(json.dumps(_ev(secret).__dict__))
    rep = b.run_once(now=NOW, dry_run=True)
    assert len(rep["to_gcs"]) == 1 and world["gcs"] == {} and not b.state_path().exists()


def test_state_file_is_pruned_and_tolerates_junk(world, tmp_path: Path) -> None:
    p = b.state_path()
    p.parent.mkdir(parents=True)
    p.write_text("{not json")
    assert b.load_state(p) == {"to_gcs": {}, "to_kafka": {}}
    b.save_state(p, {"to_gcs": {"a": 1.0, "b": NOW}, "to_kafka": {}}, keep_after=NOW - 10)
    assert b.load_state(p) == {"to_gcs": {"b": NOW}, "to_kafka": {}}


def test_main_refuses_off_vm(world, monkeypatch, capsys) -> None:
    monkeypatch.setattr(share, "resolve_transport", lambda choice=None: "gcs")
    assert b.main(["--once"]) == 2
    assert "control-center VM" in capsys.readouterr().err
    monkeypatch.setattr(share, "resolve_transport", lambda choice=None: "kafka")
    assert b.main(["--once", "--dry-run"]) == 0

from __future__ import annotations

import fnmatch
import importlib.util
import json
import subprocess
from pathlib import Path

import pytest

_spec = importlib.util.spec_from_file_location("agora_share", Path(__file__).resolve().parents[1] / "scripts" / "agora_share.py")
s = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(s)


@pytest.fixture(autouse=True)
def _isolated(tmp_path: Path, monkeypatch) -> None:
    """No test reaches the real broker, gcloud or key: transport is pinned, the key lives in tmp_path."""
    monkeypatch.setenv("AGORA_CONTROL_ROOT", str(tmp_path))
    monkeypatch.delenv("AGORA_SHARE_KEY_FILE", raising=False)
    monkeypatch.delenv("AGORA_SHARE_INBOX", raising=False)
    monkeypatch.setenv("AGORA_SHARE_TRANSPORT", "kafka")
    monkeypatch.setattr(s, "on_home_vm", lambda: True)


def _signed(secret: bytes, **kw):
    return s.sign_amcp_event(topic_key=s.TOPIC, event_type="io.hivemind.amcp.dev.share", sender_id=kw.get("sender", "me"),
                             sender_kind="ai_agent", payload={"kind": "doc", "summary": "s", "files": []}, secret_key=secret,
                             ttl_s=3600, now_ts=kw.get("at"))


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
    env = _signed(s.key())
    forged = env.__dict__ | {"sender_id": "other"}
    monkeypatch.setattr(s, "kafka", lambda *a, **k: "\n".join([json.dumps(env.__dict__), json.dumps(forged), "junk"]))
    assert [e.event_id for e in s.events("kafka")] == [env.event_id]
    assert (tmp_path / "amcp_keys" / "share.key").stat().st_mode & 0o777 == 0o600


def test_pull_refuses_foreign_uri(tmp_path: Path) -> None:
    env = s.sign_amcp_event(topic_key=s.TOPIC, event_type="x", sender_id="me", sender_kind="ai_agent",
                            payload={"files": [{"name": "a.md", "uri": "gs://elsewhere/a.md", "sha256": "0"}]}, secret_key=b"k")
    with pytest.raises(ValueError, match="outside"):
        s.pull(env, tmp_path)


# --- key handling for remote sessions -------------------------------------------------------------------------------

def test_remote_session_without_key_fails_and_creates_nothing(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr(s, "on_home_vm", lambda: False)
    with pytest.raises(ValueError, match="secrets versions access"):
        s.key()
    assert not (tmp_path / "amcp_keys").exists()


def test_key_file_env_is_used_and_never_created(tmp_path: Path, monkeypatch) -> None:
    kf = tmp_path / "share.key"
    monkeypatch.setenv("AGORA_SHARE_KEY_FILE", str(kf))
    with pytest.raises(ValueError, match="does not exist"):
        s.key()
    assert not kf.exists()
    kf.write_text("abc\n")
    kf.chmod(0o644)
    with pytest.raises(ValueError, match="chmod 600"):
        s.key()
    kf.chmod(0o600)
    assert s.key() == b"abc"
    kf.write_text("")
    with pytest.raises(ValueError, match="empty"):
        s.key()


def test_publish_fails_before_upload_without_key(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr(s, "on_home_vm", lambda: False)
    f = tmp_path / "a.md"
    f.write_text("fine")
    calls: list = []
    monkeypatch.setattr(s.subprocess, "run", lambda *a, **k: calls.append(a))
    with pytest.raises(ValueError, match="no AMCP share key"):
        s.publish("me", "doc", "x", [f], "gcs")
    assert calls == []


# --- transport -------------------------------------------------------------------------------------------------------

def test_resolve_transport(tmp_path: Path, monkeypatch) -> None:
    assert s.resolve_transport("gcs") == "gcs"
    assert s.resolve_transport(None) == "kafka"  # env pinned by the fixture
    with pytest.raises(ValueError):
        s.resolve_transport("smoke")
    monkeypatch.setattr(s, "KAFKA", tmp_path)  # no kafka tools here
    assert s.resolve_transport("auto") == "gcs"
    (tmp_path / "bin").mkdir()
    (tmp_path / "bin" / "kafka-console-producer.sh").write_text("")
    monkeypatch.setattr(s, "check_kafka_broker_ready", lambda host, port: (host, port) == ("127.0.0.1", 9092))
    assert s.resolve_transport("auto") == "kafka"
    monkeypatch.setattr(s, "check_kafka_broker_ready", lambda host, port: False)
    assert s.resolve_transport("auto") == "gcs"


class FakeGCS:
    """Stands in for `gcloud storage` (ls, cp file->gs, cp -I gs->dir)."""

    def __init__(self) -> None:
        self.objects: dict[str, str] = {}
        self.calls: list[list[str]] = []

    def __call__(self, args: list[str], stdin: str | None = None) -> subprocess.CompletedProcess:
        ok = lambda out="", err="": subprocess.CompletedProcess(args, 0, out, err)  # noqa: E731
        self.calls.append(list(args))
        if args[0] == "cat":
            return ok(self.objects[args[1]]) if args[1] in self.objects else subprocess.CompletedProcess(args, 1, "", "not found")
        if args[0] == "ls":
            match = fnmatch.fnmatchcase if "*" in args[1] else str.startswith
            names = [u for u in self.objects if match(u, args[1])]
            return ok("\n".join(names)) if names else subprocess.CompletedProcess(args, 1, "", "ERROR: One or more URLs matched no objects.")
        if args[:2] == ["cp", "-I"]:
            for uri in stdin.split():
                (Path(args[2]) / uri.rsplit("/", 1)[-1]).write_text(self.objects[uri])
            return ok()
        if args[:2] == ["cp", "--no-clobber"]:
            if args[3] in self.objects:
                return ok(err=f"Skipping existing destination item (no-clobber): {args[3]}")
            self.objects[args[3]] = Path(args[2]).read_text()
            return ok()
        raise AssertionError(args)


def test_gcs_transport_round_trip_verifies_and_orders(tmp_path: Path, monkeypatch) -> None:
    fake = FakeGCS()
    monkeypatch.setattr(s, "gcloud", fake)
    secret = s.key()
    late, early = _signed(secret, at=2_000_000_000.0), _signed(secret, at=1_900_000_000.0)
    assert s.write_gcs_event(late) is True
    s.publish_event(early, "gcs")
    assert s.write_gcs_event(late) is False  # no-clobber: never overwritten
    obj = s.event_object(early)
    assert obj.startswith(s.EVENTS + "/1900000000000_amcp-")
    assert json.loads(fake.objects[obj]) == early.__dict__  # stored unchanged, one line
    # a forged body under a plausible name, a junk object and a nested path are all dropped
    forged = late.__dict__ | {"payload": {"kind": "doc", "summary": "evil", "files": []}}
    fake.objects[f"{s.EVENTS}/2100000000000_amcp-{'0' * 16}.json"] = json.dumps(forged)
    fake.objects[f"{s.EVENTS}/2100000000001_amcp-{'1' * 16}.json"] = "not json"
    fake.objects[f"{s.EVENTS}/x/readme.txt"] = "x"
    assert [e.event_id for e in s.events("gcs")] == [early.event_id, late.event_id]
    assert [e.event_id for e in s.events("gcs", since=1_950_000_000.0)] == [late.event_id]


def test_gcs_empty_prefix_is_empty_and_other_errors_raise(monkeypatch) -> None:
    monkeypatch.setattr(s, "gcloud", FakeGCS())
    assert s.raw_gcs() == []
    monkeypatch.setattr(s, "gcloud", lambda args, stdin=None: subprocess.CompletedProcess(args, 1, "", "403 denied"))
    with pytest.raises(RuntimeError, match="403"):
        s.gcs_names()


def test_parse_since() -> None:
    assert s.parse_since("1700000000") == 1700000000.0
    assert s.parse_since("2026-12-24") == s.parse_since("2026-12-24T00:00:00+00:00")
    with pytest.raises(Exception):
        s.parse_since("yesterday")


def test_cli_inbox_and_pull_over_gcs(tmp_path: Path, monkeypatch, capsys) -> None:
    fake = FakeGCS()
    monkeypatch.setattr(s, "gcloud", fake)
    env = _signed(s.key())
    s.write_gcs_event(env)
    assert s.main(["--transport", "gcs", "inbox", "--kind", "doc"]) == 0
    row = json.loads(capsys.readouterr().out)
    assert row["id"] == env.event_id and row["files"] == []
    monkeypatch.setenv("AGORA_SHARE_INBOX", str(tmp_path / "in"))
    assert s.main(["--transport", "gcs", "pull", env.event_id]) == 0
    assert (tmp_path / "in" / env.event_id).is_dir()
    assert s.main(["--transport", "gcs", "pull", "amcp-nope"]) == 1
    monkeypatch.setattr(s, "on_home_vm", lambda: False)
    (tmp_path / "amcp_keys" / "share.key").unlink()
    assert s.main(["--transport", "gcs", "inbox"]) == 2
    assert "secrets versions access" in capsys.readouterr().err


# --- events of the guided junior PR loop: new kinds and a small JSON object in the signed event -----------------------

def test_event_data_round_trip_new_kinds_and_refusals(tmp_path: Path, monkeypatch, capsys) -> None:
    fake = FakeGCS()
    monkeypatch.setattr(s, "gcloud", fake)
    calls: list = []
    monkeypatch.setattr(s.subprocess, "run", lambda *a, **k: calls.append(a))  # an upload would land here
    data = {"schema": "agora.junior_loop_status/1.0", "loop": 1, "state": "WAITING_FRONTIER"}
    event_id = s.publish("junior-loop-supervisor", "loop", "loop 1: waiting", [], "gcs", data=data)
    assert calls == []  # no file, so nothing was uploaded: the event itself carries the data
    (env,) = s.events("gcs")
    assert env.event_id == event_id and env.payload == {"kind": "loop", "summary": "loop 1: waiting", "files": [], "data": data}
    # an event without data is written exactly as before (no "data" key in the signed payload)
    doc = tmp_path / "a.md"
    doc.write_text("fine")
    s.publish("me", "doc", "x", [doc], "gcs")
    plain = [e for e in s.events("gcs") if e.payload["kind"] == "doc"][0]
    assert set(plain.payload) == {"kind", "summary", "files"} and len(calls) == 1
    # refusals: before anything is uploaded or signed
    for kw, match in (({"kind": "decision"}, "unknown kind"), ({"data": None, "files": []}, "nothing to publish"),
                      ({"data": ["a"]}, "must be a JSON object"), ({"data": {"k": "x" * s.MAX_DATA_BYTES}}, "larger than"),
                      ({"data": {"token": "ghp_" + "a" * 36}}, "credential")):
        args = {"kind": "loop", "data": {"ok": 1}, "files": [], **kw}
        with pytest.raises(ValueError, match=match):
            s.publish("me", args["kind"], "x", args["files"], "gcs", data=args["data"])
    assert len(s.events("gcs")) == 2

    # the command line: --data FILE, inbox shows the data, pull writes it next to the files
    verdict = tmp_path / "verdict.json"
    verdict.write_text(json.dumps({"task_id": "t1", "attempt": 1, "verdict": "defect"}))
    assert s.main(["--transport", "gcs", "publish", "--from", "agy-x", "--kind", "review_verdict", "--summary", "t1: defect",
                   "--data", str(verdict)]) == 0
    verdict_id = capsys.readouterr().out.strip()
    assert s.main(["--transport", "gcs", "inbox", "--kind", "review_verdict"]) == 0
    row = json.loads(capsys.readouterr().out)
    assert row["id"] == verdict_id and row["from"] == "agy-x" and row["data"]["verdict"] == "defect" and row["files"] == []
    assert s.main(["--transport", "gcs", "inbox", "--kind", "doc"]) == 0
    assert "data" not in json.loads(capsys.readouterr().out)
    monkeypatch.setenv("AGORA_SHARE_INBOX", str(tmp_path / "in"))
    assert s.main(["--transport", "gcs", "pull", verdict_id]) == 0
    assert json.loads((tmp_path / "in" / verdict_id / "data.json").read_text())["task_id"] == "t1"
    assert s.main(["--transport", "gcs", "publish", "--from", "agy-x", "--kind", "review_verdict", "--summary", "x"]) == 2
    assert "nothing to publish" in capsys.readouterr().err


# --- replies linked to the event they answer, and a pull that reads one object -------------------------------------

def test_reply_to_is_signed_listed_and_filtered(tmp_path: Path, monkeypatch, capsys) -> None:
    fake = FakeGCS()
    monkeypatch.setattr(s, "gcloud", fake)
    monkeypatch.setattr(s.subprocess, "run", lambda *a, **k: None)
    request = s.publish("claude-code-x", "review_request", "please review", [], "gcs", data={"pr": 1})
    other = s.publish("claude-code-x", "review_request", "another", [], "gcs", data={"pr": 2})
    verdict = tmp_path / "v.json"
    verdict.write_text(json.dumps({"verdict": "accept"}))
    assert s.main(["--transport", "gcs", "publish", "--from", "agy-x", "--kind", "result", "--summary", "ACCEPT",
                   "--data", str(verdict), "--reply-to", request]) == 0
    answer = capsys.readouterr().out.strip()
    (env,) = [e for e in s.events("gcs") if e.event_id == answer]
    assert env.payload["in_reply_to"] == request  # inside the signed payload
    forged = env.__dict__ | {"payload": env.payload | {"in_reply_to": other}}
    fake.objects[f"{s.EVENTS}/2100000000000_amcp-{'2' * 16}.json"] = json.dumps(forged)  # a moved link fails the signature
    assert s.main(["--transport", "gcs", "inbox", "--replies-to", request]) == 0
    rows = [json.loads(line) for line in capsys.readouterr().out.splitlines()]
    assert [(r["id"], r["in_reply_to"]) for r in rows] == [(answer, request)]
    assert s.main(["--transport", "gcs", "inbox", "--replies-to", other]) == 0
    assert capsys.readouterr().out == ""
    assert s.main(["--transport", "gcs", "inbox", "--kind", "review_request"]) == 0
    assert all("in_reply_to" not in json.loads(line) for line in capsys.readouterr().out.splitlines())
    # a malformed id is refused before anything is signed or listed
    before = len(fake.objects)
    assert s.main(["--transport", "gcs", "publish", "--from", "agy-x", "--kind", "result", "--summary", "x",
                   "--data", str(verdict), "--reply-to", "PR-99"]) == 2
    assert s.main(["--transport", "gcs", "inbox", "--replies-to", "amcp-1"]) == 2
    assert len(fake.objects) == before and "amcp-<16 hex digits>" in capsys.readouterr().err
    # an event without --reply-to has no in_reply_to key at all (the payload is unchanged)
    assert "in_reply_to" not in [e for e in s.events("gcs") if e.event_id == other][0].payload


def test_pull_over_gcs_reads_only_the_named_object(tmp_path: Path, monkeypatch) -> None:
    fake = FakeGCS()
    monkeypatch.setattr(s, "gcloud", fake)
    secret = s.key()
    envs = [_signed(secret, at=1_900_000_000.0 + i) for i in range(30)]
    for env in envs:
        s.write_gcs_event(env)
    fake.calls.clear()
    wanted = envs[7]
    assert s.find_event(wanted.event_id, "gcs").event_id == wanted.event_id
    assert fake.calls == [["ls", f"{s.EVENTS}/*_{wanted.event_id}.json"], ["cat", s.event_object(wanted)]]
    # the name is a hint only: a forged body under the right name is dropped, and the full scan finds nothing either
    ghost = f"amcp-{'3' * 16}"
    forged = wanted.__dict__ | {"event_id": ghost}
    fake.objects[f"{s.EVENTS}/2100000000000_{ghost}.json"] = json.dumps(forged)
    assert s.find_event(ghost, "gcs") is None
    # an id that is in no object name falls back to the full listing; an odd id never takes the fast path
    fake.calls.clear()
    assert s.find_event(f"amcp-{'4' * 16}", "gcs") is None
    assert [c[:2] for c in fake.calls] == [["ls", f"{s.EVENTS}/*_amcp-{'4' * 16}.json"], ["ls", s.EVENTS + "/"], ["cp", "-I"]]
    fake.calls.clear()
    assert s.find_event("amcp-nope", "gcs") is None and fake.calls[0] == ["ls", s.EVENTS + "/"]
    monkeypatch.setattr(s, "gcloud", lambda args, stdin=None: subprocess.CompletedProcess(args, 1, "", "403 denied"))
    with pytest.raises(RuntimeError, match="403"):
        s.gcs_event_by_id(wanted.event_id)

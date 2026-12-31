"""KEPA jobs of the T4 PR watcher (design PR 86): pinned clone, fixed parameters, cut-off time, honest verdict."""

from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import importlib.util
import json
import subprocess
from pathlib import Path

import pytest

from agora_control import kepa_t4 as k

_spec = importlib.util.spec_from_file_location("t4_pr_watcher_k", Path(__file__).resolve().parents[1] / "scripts" / "t4_pr_watcher.py")
w = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(w)

NOON = dt.datetime(2026, 12, 31, 12, 0, tzinfo=dt.timezone.utc)
COMMIT = "a" * 40
SCRIPT = "#!/bin/bash\necho run\n"
BODY = """```yaml
agora_task:
  id: T
  goal_id: G5
  repo: o/r
  t4_job: kepa_k2_seeds
  touched_paths: ["docs/kepa/x.md"]
```
ALPHAS="9.9" SEEDS="666" TAG=../../etc
"""


def _clone(tmp_path: Path, script: str = SCRIPT) -> tuple[Path, Path]:
    clone = tmp_path / "kepa"
    (clone / "scripts").mkdir(parents=True)
    (clone / "scripts" / "run_k2_t4.sh").write_text(script)
    pin = tmp_path / "pin.json"
    pin.write_text(json.dumps({"repo": "o/kepa", "commit": COMMIT, "script": "scripts/run_k2_t4.sh",
                               "script_sha256": hashlib.sha256(SCRIPT.encode()).hexdigest()}))
    return clone, pin


def _outputs(clone: Path, tag: str, rows: list[dict], cuda: bool = True, gpu: str = "Tesla T4") -> None:
    out = clone / "pilot" / tag
    out.mkdir(parents=True, exist_ok=True)
    (out / "env.json").write_text(json.dumps({"cuda_available": cuda, "gpus": [{"name": gpu}]}))
    (out / "results.jsonl").write_text("\n".join(json.dumps(r) for r in rows) + "\nnot json\n")


def _rows(job: str, exit_code: int = 0) -> list[dict]:
    p = k.KEPA_JOBS[job]
    return [{"kind": kind, "alpha": float(a), "seed": int(s), "exit": exit_code, "pred": 0.1, "secondes": 470, "vram_max_mio": 1163}
            for a in p["ALPHAS"].split() for s in p["SEEDS"].split() for kind in p["KINDS"].split()]


class Runner:
    def __init__(self, head: str = COMMIT, body: str = BODY, job_rc: int = 0, on_run=None) -> None:
        self.head, self.body, self.job_rc, self.on_run, self.calls = head, body, job_rc, on_run, []

    def __call__(self, cmd: list[str], timeout: int = 0) -> subprocess.CompletedProcess[str]:
        self.calls.append(cmd)
        if cmd[:1] == ["git"]:
            return subprocess.CompletedProcess(cmd, 0, self.head + "\n", "")
        if cmd[1:3] == ["pr", "list"]:
            return subprocess.CompletedProcess(cmd, 0, json.dumps([{"number": 3, "headRefOid": "h1", "body": self.body}]), "")
        if cmd[:1] == ["env"]:
            if self.on_run:
                self.on_run()
            return subprocess.CompletedProcess(cmd, self.job_rc, "text, not json", "")
        return subprocess.CompletedProcess(cmd, 0, "{}", "")


def _args(tmp_path: Path, clone: Path, pin: Path) -> argparse.Namespace:
    (tmp_path / "state").mkdir(exist_ok=True)
    return argparse.Namespace(repo=["o/r"], author="me", state_dir=tmp_path / "state", timeout=5, dry_run=False,
                              kepa_clone=clone, kepa_pin=pin)


def _free(required_mib: int = 0) -> tuple[bool, str]:
    assert required_mib == k.KEPA_REQUIRED_FREE_MIB
    return True, "free"


def test_jobs_are_enum_values_with_fixed_parameters() -> None:
    assert w.t4_job_of(BODY) == "kepa_k2_seeds" and "kepa_k2_knee" in w.JOBS
    assert k.expected_epochs("kepa_k2_seeds") == 16 and k.expected_epochs("kepa_k2_knee") == 18
    assert w.JOB_REQUIRED_FREE_MIB["kepa_k2_knee"] == 4300


def test_pin_must_be_well_formed(tmp_path: Path) -> None:
    with pytest.raises(k.KepaPinError):
        k.load_pin(tmp_path / "missing.json")
    bad = tmp_path / "bad.json"
    for pin in ({"commit": "abc", "script_sha256": "0" * 64, "script": "scripts/x.sh"},
                {"commit": COMMIT, "script_sha256": "0" * 64, "script": "../x.sh"}, ["not", "a", "dict"]):
        bad.write_text(json.dumps(pin))
        with pytest.raises(k.KepaPinError):
            k.load_pin(bad)
    assert k.load_pin(k.PIN_FILE)["commit"] == "fa056bc148f6c82cc45d6ed8b29a7425dcf4f62b"


def test_runs_the_pinned_script_with_enum_parameters_and_posts_a_pass(tmp_path: Path) -> None:
    clone, pin = _clone(tmp_path)
    r = Runner(on_run=lambda: _outputs(clone, "t4-k2b", _rows("kepa_k2_seeds")))
    ev = w.one_pass(_args(tmp_path, clone, pin), runner=r, gpu=_free, now=NOON)
    assert ev[0]["status"] == "ran" and ev[0]["verdict"] == "pass" and ev[0]["commented"]
    run = [c for c in r.calls if c[:1] == ["env"]][0]
    assert run[:3] == ["env", "-C", str(clone)] and "ALPHAS=0.25 0.125" in run and "SEEDS=4 5" in run and "TAG=t4-k2b" in run
    assert not any("9.9" in x or "666" in x or "etc" in x for x in run)  # nothing from the PR body
    assert not any("t4-exec" in c or "egm-verify" in c for c in r.calls)
    comment = [c for c in r.calls if "comment" in c][0][-1]
    assert "epochs completed: 16 of 16" in comment and "`e8` step 0.125: pred 0.1000" in comment
    assert w.one_pass(_args(tmp_path, clone, pin), runner=r, gpu=_free, now=NOON) == []  # one attempt per head


@pytest.mark.parametrize(
    ("head", "script", "now", "status", "reason"),
    [
        ("b" * 40, SCRIPT, NOON, "not_run", "not the pinned commit"),
        (COMMIT, SCRIPT + "rm -rf ~\n", NOON, "not_run", "hash differs"),
        (COMMIT, SCRIPT, NOON.replace(hour=15, minute=11), "waiting", "15, 10"),
        (COMMIT, SCRIPT, NOON.replace(hour=18), "waiting", "outside UTC window"),
    ],
)
def test_nothing_runs_unless_pinned_and_in_time(tmp_path: Path, head: str, script: str, now: dt.datetime, status: str, reason: str) -> None:
    clone, pin = _clone(tmp_path)
    (clone / "scripts" / "run_k2_t4.sh").write_text(script)
    r = Runner(head=head)
    ev = w.one_pass(_args(tmp_path, clone, pin), runner=r, gpu=_free, now=now)
    assert ev[0]["status"] == status and reason in ev[0]["reason"]
    assert not any(c[:1] == ["env"] or "comment" in c for c in r.calls)


def test_missing_script_unreadable_clone_and_bad_pin_do_not_run(tmp_path: Path) -> None:
    clone, pin = _clone(tmp_path)
    (clone / "scripts" / "run_k2_t4.sh").unlink()
    assert k.check_clone(clone, k.load_pin(pin), Runner()) == (False, "KEPA script scripts/run_k2_t4.sh absent from the clone")

    def broken(cmd, timeout=0):
        raise OSError("no git")
    assert k.check_clone(clone, k.load_pin(pin), broken)[0] is False
    pin.write_text("{")
    ev = w.one_pass(_args(tmp_path, clone, pin), runner=Runner(), gpu=_free, now=NOON)
    assert ev[0]["status"] == "not_run" and "unreadable" in ev[0]["reason"]


def test_verdict_is_never_pass_without_t4_cuda_or_with_a_missing_epoch(tmp_path: Path) -> None:
    clone = tmp_path / "c"
    _outputs(clone, "t4-k2c", _rows("kepa_k2_knee"), cuda=False)
    assert k.verdict("kepa_k2_knee", 0, clone)[0] == "not_run"
    _outputs(clone, "t4-k2c", _rows("kepa_k2_knee"), gpu="NVIDIA GeForce RTX 2070")
    assert k.verdict("kepa_k2_knee", 0, clone)[0] == "not_run"
    _outputs(clone, "t4-k2c", _rows("kepa_k2_knee")[:-1])
    st, lines = k.verdict("kepa_k2_knee", 0, clone)
    assert st == "fail" and "17 of 18" in lines[2]
    _outputs(clone, "t4-k2c", _rows("kepa_k2_knee", exit_code=1))
    assert k.verdict("kepa_k2_knee", 0, clone)[0] == "fail"
    _outputs(clone, "t4-k2c", _rows("kepa_k2_knee"))
    assert k.verdict("kepa_k2_knee", 1, clone)[0] == "fail"
    assert k.verdict("kepa_k2_seeds", 0, tmp_path / "nothing")[0] == "not_run"


def test_a_timeout_is_an_error_and_keeps_no_result(tmp_path: Path) -> None:
    clone, pin = _clone(tmp_path)

    class Slow(Runner):
        def __call__(self, cmd, timeout=0):
            if cmd[:1] == ["env"]:
                assert timeout == k.KEPA_TIMEOUT_S
                raise subprocess.TimeoutExpired(cmd, timeout)
            return super().__call__(cmd, timeout)
    ev = w.one_pass(_args(tmp_path, clone, pin), runner=Slow(), gpu=_free, now=NOON)
    assert ev[0]["verdict"] == "error"


def test_too_late_boundary() -> None:
    assert not k.too_late(NOON.replace(hour=15, minute=10)) and k.too_late(NOON.replace(hour=15, minute=11))

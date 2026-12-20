from __future__ import annotations

import argparse
import datetime as dt
import importlib.util
import json
import subprocess
from pathlib import Path

import pytest

_spec = importlib.util.spec_from_file_location("t4_pr_watcher", Path(__file__).resolve().parents[1] / "scripts" / "t4_pr_watcher.py")
w = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(w)

NOON = dt.datetime(2026, 12, 20, 12, 0, tzinfo=dt.timezone.utc)
BODY = """```yaml
agora_task:
  id: T
  goal_id: G5
  repo: o/r
  t4_job: jepa_x
  touched_paths: ["src/x.py"]
```"""


class FakeRunner:
    def __init__(self, body: str) -> None:
        self.body, self.calls = body, []

    def __call__(self, cmd: list[str], timeout: int = 0) -> subprocess.CompletedProcess[str]:
        self.calls.append(cmd)
        out = json.dumps([{"number": 7, "headRefOid": "abc", "body": self.body}]) if cmd[1:3] == ["pr", "list"] else "{}"
        return subprocess.CompletedProcess(cmd, 0, out, "")


def _args(tmp_path: Path, dry: bool = False) -> argparse.Namespace:
    return argparse.Namespace(repo=["o/r"], author="me", state_dir=tmp_path, timeout=5, dry_run=dry)


def _free() -> tuple[bool, str]:
    return True, "free"


def test_job_is_an_allow_listed_enum() -> None:
    assert w.t4_job_of(BODY) == "jepa_x"
    assert w.t4_job_of(BODY.replace("\n", "\r\n")) == "jepa_x"
    for bad in ("all", "jepa_x; rm -rf /", ""):
        with pytest.raises(ValueError):
            w.t4_job_of(BODY.replace("t4_job: jepa_x", f"t4_job: '{bad}'"))


def test_runs_once_per_head_and_comments(tmp_path: Path) -> None:
    r = FakeRunner(BODY)
    ev = w.one_pass(_args(tmp_path), runner=r, gpu=_free, now=NOON)
    assert ev[0]["status"] == "ran" and ev[0]["commented"]
    execs = [c for c in r.calls if "t4-exec" in c]
    assert len(execs) == 1 and execs[0][-2:] == ["--job", "jepa_x"]
    assert not any("merge" in c or "push" in c for c in r.calls)
    assert w.one_pass(_args(tmp_path), runner=r, gpu=_free, now=NOON) == []


@pytest.mark.parametrize(
    ("body", "gpu", "now", "dry", "status"),
    [
        (BODY, lambda: (False, "gpu lease held"), NOON, False, "waiting"),
        (BODY, _free, NOON.replace(hour=18), False, "waiting"),
        (BODY, _free, NOON, True, "would-run"),
        (BODY.replace("goal_id: G5", "goal_id: G99"), _free, NOON, False, "rejected"),
        (BODY.replace('"src/x.py"', '"/opt/hivemind/t4/m"'), _free, NOON, False, "rejected"),
        ("no contract", _free, NOON, False, "rejected"),
    ],
)
def test_nothing_executes_when_not_admitted(tmp_path: Path, body: str, gpu, now: dt.datetime, dry: bool, status: str) -> None:
    r = FakeRunner(body)
    ev = w.one_pass(_args(tmp_path, dry), runner=r, gpu=gpu, now=now)
    assert ev[0]["status"] == status
    assert not any("t4-exec" in c or "egm-verify" in c or "comment" in c for c in r.calls)


def test_egm_quantum_w25_dispatches_egm_verify(tmp_path: Path) -> None:
    egm_body = BODY.replace("goal_id: G5", "goal_id: G4").replace("t4_job: jepa_x", "t4_job: egm_quantum_w25")
    r = FakeRunner(egm_body)
    ev = w.one_pass(_args(tmp_path), runner=r, gpu=_free, now=NOON)
    assert ev[0]["status"] == "ran" and ev[0]["job"] == "egm_quantum_w25" and ev[0]["commented"]
    egm_cmds = [c for c in r.calls if "egm-verify" in c]
    assert len(egm_cmds) == 1
    assert "--prereg" in egm_cmds[0] and "prereg/QC-W25-CODE-AUDIT-COVERAGE95.json" in egm_cmds[0]
    assert "xaviercallens/SocrateAI-Scientific-QuantumComputing" in w.REPOS


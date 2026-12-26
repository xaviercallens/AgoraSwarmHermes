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



# --- Honesty (audit of 26 Dec 2026): CUDA preflight and the watcher's own verdict ---------------------------------

CUDA_REPORT = {
    "status": "pass",
    "exit_code": 0,
    "execution_backend": "cuda_t4",
    "job_kind": "p0_nullspace_proxy_step",
    "job_description": "P0 null-space proxy step: a 2,048-parameter adapter. No base model is loaded.",
    "ratchet_status": "not_evaluated",
    "receipt_path": "/srv/agora_control/nightly/receipts/t4_exec/t4_exec_jepa_x_X_abcd1234.json",
    "receipt_sha256": "abcd1234" * 8,
    "reason": "ran",
    "jobs_executed": [
        {
            "job_id": "dream-job-1-jepa-x-p0-proxy-grpo",
            "model_declared": "Qwen/Qwen2.5-Coder-1.5B-Instruct",
            "model_loaded": None,
            "trained_params": 2048,
            "wall_seconds": 0.8,
            "min_free_vram_mib_observed": 14800,
            "metrics": {"backend": "pytorch_cuda_fp16_t4", "peak_cuda_allocated_mib": 16.7, "initial_loss": 0.9, "final_loss": 0.4},
        }
    ],
}
# The 20 Dec receipt shape: says pass and cuda_t4, but its only job ran the CPU fallback with 0 MiB of CUDA
FALSE_PASS_REPORT = CUDA_REPORT | {
    "jobs_executed": [{"job_id": "q", "metrics": {"backend": "cpu_exact_p0_fallback", "peak_cuda_allocated_mib": 0.0}}]
}


class ReportRunner(FakeRunner):
    def __init__(self, body: str, report: str, rc: int = 0) -> None:
        super().__init__(body)
        self.report, self.rc = report, rc

    def __call__(self, cmd: list[str], timeout: int = 0) -> subprocess.CompletedProcess[str]:
        if "t4-exec" in cmd or "egm-verify" in cmd:
            self.calls.append(cmd)
            return subprocess.CompletedProcess(cmd, self.rc, self.report, "")
        return super().__call__(cmd, timeout)


def _no_cuda() -> tuple[bool, str]:
    return False, "no CUDA torch in the watcher's interpreter (preflight exit 1: ModuleNotFoundError: No module named 'torch')"


def _comments(r: FakeRunner) -> list[str]:
    return [c[c.index("--body") + 1] for c in r.calls if c[1:3] == ["pr", "comment"]]


def test_no_cuda_torch_means_not_run_without_spending_the_attempt(tmp_path: Path) -> None:
    r = FakeRunner(BODY)
    ev = w.one_pass(_args(tmp_path), runner=r, gpu=_free, now=NOON, preflight=_no_cuda)
    assert ev[0]["status"] == "not_run" and "no CUDA torch" in ev[0]["reason"] and ev[0]["commented"]
    assert not any("t4-exec" in c for c in r.calls)
    state = json.loads((tmp_path / "state.json").read_text())
    assert "o/r#7@abc" not in state and "preflight:o/r#7@abc" in state
    assert "not run" in _comments(r)[0] and "keeps its attempt" in _comments(r)[0]

    # next cron pass: still no CUDA -> not_run again, but no second comment on the same head
    r2 = FakeRunner(BODY)
    ev2 = w.one_pass(_args(tmp_path), runner=r2, gpu=_free, now=NOON, preflight=_no_cuda)
    assert ev2[0]["status"] == "not_run" and ev2[0]["commented"] is False and _comments(r2) == []

    # once CUDA torch is there, the same head commit still gets its one run
    r3 = ReportRunner(BODY, json.dumps(CUDA_REPORT))
    ev3 = w.one_pass(_args(tmp_path), runner=r3, gpu=_free, now=NOON, preflight=lambda: (True, "torch 2.5 cuda 12.1"))
    assert ev3[0]["status"] == "ran" and ev3[0]["verdict"] == "pass"


def test_preflight_runs_before_dry_run_and_posts_nothing_in_dry_run(tmp_path: Path) -> None:
    r = FakeRunner(BODY)
    ev = w.one_pass(_args(tmp_path, dry=True), runner=r, gpu=_free, now=NOON, preflight=_no_cuda)
    assert ev[0]["status"] == "not_run" and _comments(r) == []
    assert not (tmp_path / "state.json").exists()


def test_cuda_preflight_runs_torch_in_this_interpreter() -> None:
    seen: list[list[str]] = []

    def ok(cmd: list[str], timeout: int = 0) -> subprocess.CompletedProcess[str]:
        seen.append(cmd)
        return subprocess.CompletedProcess(cmd, 0, "torch 2.5.1 cuda 12.1 available True\n", "")

    assert w.cuda_preflight(ok) == (True, "torch 2.5.1 cuda 12.1 available True")
    assert seen[0][0] == w.sys.executable and "torch.cuda.is_available()" in seen[0][2]

    def missing(cmd: list[str], timeout: int = 0) -> subprocess.CompletedProcess[str]:
        err = f"Traceback\n  File \"{Path.home()}/x.py\"\nModuleNotFoundError: No module named 'torch'\n"
        return subprocess.CompletedProcess(cmd, 1, "", err)

    good, why = w.cuda_preflight(missing)
    assert good is False and "No module named 'torch'" in why and "exit 1" in why
    good, why = w.cuda_preflight(lambda cmd, timeout=0: subprocess.CompletedProcess(cmd, 3, "torch 2.5 cuda None available False", ""))
    assert good is False and "available False" in why


@pytest.mark.parametrize(
    ("report", "rc", "verdict"),
    [
        (json.dumps(CUDA_REPORT), 0, "pass"),
        (json.dumps(FALSE_PASS_REPORT), 0, "not_run"),
        (json.dumps(CUDA_REPORT | {"execution_backend": "cpu_fallback"}), 0, "not_run"),
        (json.dumps(CUDA_REPORT), 1, "not_run"),
        (json.dumps(CUDA_REPORT | {"status": "not_run", "exit_code": 2}), 2, "not_run"),
        ("Traceback (most recent call last): boom", 1, "unverified"),
        ("{}", 0, "unverified"),
    ],
)
def test_watcher_never_posts_pass_for_a_fallback(tmp_path: Path, report: str, rc: int, verdict: str) -> None:
    r = ReportRunner(BODY, report, rc)
    ev = w.one_pass(_args(tmp_path), runner=r, gpu=_free, now=NOON, preflight=lambda: (True, "ok"))
    assert ev[0]["status"] == "ran" and ev[0]["verdict"] == verdict
    body = _comments(r)[0]
    assert f"verdict **{verdict}**" in body and "```json" not in body, "a summary, not the raw receipt"
    assert str(Path.home()) not in body
    state = json.loads((tmp_path / "state.json").read_text())
    assert state["o/r#7@abc"]["verdict"] == verdict
    if verdict == "pass":
        assert "t4_exec_jepa_x_X_abcd1234.json" in body and "model loaded none" in body and "ratchet: `not_evaluated`" in body


def test_egm_verdict_does_not_trust_the_admission_label() -> None:
    stages = [{"stage_name": "s1", "llm_model_used": "qwen2.5-coder:7b"}, {"stage_name": "s2", "llm_model_used": "qwen2.5-coder:7b"}]
    egm = {"status": "pass", "execution_backend": "ollama_device_unverified", "subjects_scanned": 3, "verdict": "PASS",
           "goldfish_stages": stages}
    verdict, lines = w.verdict_of("egm_quantum_w25", 0, json.dumps(egm))
    assert verdict == "pass" and any("not measured" in line for line in lines)
    verdict, _ = w.verdict_of("egm_quantum_w25", 0, json.dumps(egm | {"execution_backend": "cpu_dry_run"}))
    assert verdict == "not_run"
    # Ollama did not answer a stage: only the deterministic oracles ran, so the GPU verifier is not a pass
    silent = [stages[0], {"stage_name": "s2", "llm_model_used": None}]
    verdict, lines = w.verdict_of("egm_quantum_w25", 0, json.dumps(egm | {"goldfish_stages": silent}))
    assert verdict == "not_run" and any("Ollama answered every stage: False" in line for line in lines)


def test_failed_notice_post_is_retried_next_pass(tmp_path: Path) -> None:
    class FailingComment(FakeRunner):
        def __call__(self, cmd: list[str], timeout: int = 0) -> subprocess.CompletedProcess[str]:
            if cmd[1:3] == ["pr", "comment"]:
                self.calls.append(cmd)
                return subprocess.CompletedProcess(cmd, 1, "", "gh: network")
            return super().__call__(cmd, timeout)

    ev = w.one_pass(_args(tmp_path), runner=FailingComment(BODY), gpu=_free, now=NOON, preflight=_no_cuda)
    assert ev[0]["status"] == "not_run" and ev[0]["commented"] is False
    assert not (tmp_path / "state.json").exists() or "preflight:o/r#7@abc" not in json.loads((tmp_path / "state.json").read_text())
    r = FakeRunner(BODY)
    assert w.one_pass(_args(tmp_path), runner=r, gpu=_free, now=NOON, preflight=_no_cuda)[0]["commented"] is True

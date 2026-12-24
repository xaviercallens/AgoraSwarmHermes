from __future__ import annotations

import importlib.util
import json
import subprocess
from pathlib import Path

import pytest

from agora_control.goals import load_goal_register
from agora_control.loops.pr_swarm_loop import parse_pr_task_contract, plan_pr_dispatch

_root = Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location("agora_pr_loop", _root / "scripts" / "agora_pr_loop.py")
L = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(L)

REPO = "xaviercallens/AgoraSwarmHermes"


def _body(stage: str, owner: str, **kw) -> str:
    return L.render_body(task_id="T-1", repo=REPO, goal="G4", stage=stage, owner=owner, previous=kw.get("previous", "#1"),
                         producer=kw.get("producer", ""), touched=["docs/x.md"])


def test_generated_body_passes_loop_plan_parser_and_dispatch(tmp_path: Path) -> None:
    body = _body("design", "claude")
    c = parse_pr_task_contract(body)
    assert (c.task_id, c.goal_id, c.preferred_harness, c.auto_merge_eligible) == ("T-1-design", "G4", "claude", False)
    reg, errs = load_goal_register(_root / "goals" / "goals.yaml")
    assert not errs
    assert plan_pr_dispatch(c, goal_register=reg, worktrees_root=tmp_path).accepted
    assert L.check_body(body) == []
    # owner stage maps to the 'auto' harness, still accepted
    assert parse_pr_task_contract(_body("demande", "owner", previous="")).preferred_harness == "auto"


def test_legacy_contract_without_stage_fields_still_parses() -> None:
    legacy = "```yaml\nagora_task:\n  id: X\n  repo: a/b\n  goal_id: G4\n  t4_job: jepa_x\n```\n"
    assert parse_pr_task_contract(legacy).task_id == "X"
    extended = legacy.replace("  t4_job: jepa_x\n", "  agora_stage: review\n  stage_owner: agy\n")
    assert parse_pr_task_contract(extended).task_id == "X"


def test_rules() -> None:
    assert any("previous_stage" in e for e in L.check_body(_body("design", "claude", previous="")))
    assert L.check_body(_body("demande", "owner", previous="")) == []
    assert any("name the implementing" in e for e in L.check_body(_body("review", "agy")))
    assert any("other harness" in e for e in L.check_body(_body("review", "claude", producer="claude")))
    assert L.check_body(_body("review", "agy", producer="claude")) == []
    assert L.check_body(_body("review", "agy"), producer="claude") == []
    t = _body("test", "claude")
    assert any("test output" in e for e in L.check_body(t))
    assert L.check_body(t + "\n```text\n=== 412 passed, 3 skipped in 30.1s ===\n```\n") == []
    v = _body("verification", "agy", producer="claude")
    assert any("sha256" in e for e in L.check_body(v))
    assert L.check_body(v + "\nreceipt.json " + "a" * 64 + "\n") == []
    bad = _body("design", "claude").replace("auto_merge_eligible: false", "auto_merge_eligible: true")
    bad = bad.replace("agora_stage: design", "agora_stage: deploy").replace("stage_owner: claude", "stage_owner: bot")
    errs = L.check_body(bad)
    assert len(errs) == 3
    with pytest.raises(ValueError):
        L.render_body(task_id="T", repo=REPO, goal="G4", stage="deploy", owner="claude")
    with pytest.raises(ValueError):
        L.check_body("no contract here")


def test_issue_checklist_round_trip_and_advance_rules() -> None:
    done: dict = {}
    for stage, owner in [("demande", "owner"), ("design", "claude"), ("architecture", "claude"), ("implementation", "claude")]:
        done = L.advance_state(done, stage, owner, f"#{len(done) + 10}")
    body = L.render_issue("T-1", done)
    assert L.parse_issue(body) == done
    assert "- [ ] review" in body
    with pytest.raises(ValueError, match="other harness"):
        L.advance_state(done, "review", "claude", "#20")
    with pytest.raises(ValueError, match="earlier stages"):
        L.advance_state(done, "test", "claude", "#20")
    done = L.advance_state(done, "review", "agy", "#20")
    done = L.advance_state(done, "test", "claude", "#21")
    with pytest.raises(ValueError, match="other harness"):
        L.advance_state(done, "verification", "claude", "#22")
    assert "verification" in L.advance_state(done, "verification", "agy", "#22")
    with pytest.raises(ValueError):
        L.advance_state({}, "nope", "claude", "#1")


class FakeGH:
    def __init__(self, issues: list[dict] | None = None) -> None:
        self.calls: list[list[str]] = []
        self.issues = issues or []
        self.bodies: list[str] = []

    def __call__(self, cmd, **kw) -> subprocess.CompletedProcess:
        assert cmd[0] == "gh"
        args = cmd[1:]
        self.calls.append(args)
        if "--body-file" in args:
            self.bodies.append(Path(args[args.index("--body-file") + 1]).read_text())
        out = ""
        if args[:2] == ["issue", "list"]:
            out = json.dumps(self.issues)
        elif args[:2] == ["issue", "create"]:
            out = "https://github.com/xaviercallens/AgoraSwarmHermes/issues/77\n"
        return subprocess.CompletedProcess(cmd, 0, out, "")


def test_issue_create_then_advance_with_fake_gh(monkeypatch) -> None:
    fake = FakeGH()
    monkeypatch.setattr(L, "run", fake)
    assert L.ensure_issue(REPO, "T-1") == 77
    labels = [a[2] for a in fake.calls if a[:2] == ["label", "create"]]
    assert labels == ["agora:loop"] + [f"agora:stage/{s}" for s in L.STAGES]
    create = next(a for a in fake.calls if a[:2] == ["issue", "create"])
    assert "[agora-loop] T-1" in create and "agora:stage/demande" in create
    assert "- [ ] demande" in fake.bodies[0]

    issue = {"number": 77, "title": "[agora-loop] T-1", "body": fake.bodies[0], "labels": [{"name": "agora:loop"}, {"name": "agora:stage/demande"}]}
    fake2 = FakeGH([issue, {"number": 5, "title": "[agora-loop] T-10", "body": "", "labels": []}])
    monkeypatch.setattr(L, "run", fake2)
    assert L.ensure_issue(REPO, "T-1") == 77 and not any(a[:2] == ["issue", "create"] for a in fake2.calls)
    assert L.advance(REPO, "T-1", "demande", "owner", "#3") == 77
    edit = next(a for a in fake2.calls if a[:2] == ["issue", "edit"])
    assert edit[edit.index("--add-label") + 1] == "agora:stage/design"
    assert edit[edit.index("--remove-label") + 1] == "agora:stage/demande"
    assert "- [x] demande — #3 (stage_owner: owner)" in fake2.bodies[-1]


def test_advance_without_issue_and_gh_failure(monkeypatch) -> None:
    monkeypatch.setattr(L, "run", FakeGH([]))
    with pytest.raises(ValueError, match="no open tracking issue"):
        L.advance(REPO, "T-9", "demande", "owner", "#1")
    monkeypatch.setattr(L, "run", lambda cmd, **kw: subprocess.CompletedProcess(cmd, 1, "", "HTTP 401"))
    with pytest.raises(RuntimeError, match="401"):
        L.find_issue(REPO, "T-9")


def test_cli(tmp_path: Path, monkeypatch, capsys) -> None:
    assert L.main(["body", "--task-id", "T-1", "--repo", REPO, "--goal", "G4", "--stage", "implementation", "--owner", "claude",
                   "--previous", "#2", "--touched", "a.py"]) == 0
    f = tmp_path / "b.md"
    f.write_text(capsys.readouterr().out)
    assert L.main(["check", "--pr-body", str(f)]) == 0
    f.write_text(f.read_text().replace("previous_stage: '#2'", "previous_stage: ''"))
    assert L.main(["check", "--pr-body", str(f)]) == 1
    assert L.main(["check", "--pr-body", str(tmp_path / "missing.md")]) == 2
    monkeypatch.setattr(L, "run", FakeGH())
    assert L.main(["issue", "--task-id", "T-1", "--repo", REPO]) == 0
    assert L.main(["advance", "--task-id", "T-1", "--repo", REPO, "--stage", "demande", "--owner", "owner", "--ref", "#1"]) == 2

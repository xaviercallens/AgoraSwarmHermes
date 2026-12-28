"""Hourly improvement loop: the listener (verification, merge, watch of the default branch) and the `agora-ctl autonomy` commands."""

from __future__ import annotations

import datetime as dt
import hashlib
import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from agora_control.cli import main
from agora_control.hourly_improve import cli as acli
from agora_control.hourly_improve import listener, runner
from agora_control.hourly_improve.policy import SCHEMA
from hourly_world import GOOD, MOD, NOW, make_deps, make_remote, policy, repo_row

NWO = "xaviercallens/proj"
LATER = NOW + dt.timedelta(hours=2)


@pytest.fixture()
def opened(tmp_path: Path) -> tuple[Path, dict[str, Any]]:
    """A world where the loop has opened PR #41; returns the root and the ledger row."""
    make_remote(tmp_path, NWO, {"pkg/mod.py": MOD, "pkg/__init__.py": ""})
    deps, _, _ = make_deps(tmp_path)
    runner.run_once(deps, policy(), [repo_row(NWO)])
    row = deps.ledger.rows("attempt")[0]
    assert row["outcome"] == "draft_pr_opened"
    return tmp_path, row


def view_of(root: Path, row: dict[str, Any], **over: Any) -> dict[str, Any]:
    body = (root / "state" / "runs" / row["run_id"] / "pr_body.md").read_text(encoding="utf-8")
    base = {"number": row["pr_number"], "state": "OPEN", "isDraft": True, "headRefOid": row["head_sha"], "headRefName": row["branch"], "baseRefName": "main",
            "createdAt": (NOW - dt.timedelta(minutes=1)).strftime("%Y-%m-%dT%H:%M:%SZ"), "body": body, "labels": [{"name": runner.LABEL}],
            "statusCheckRollup": [{"name": "ci", "status": "COMPLETED", "conclusion": "SUCCESS"}], "mergeable": "MERGEABLE", "author": {"login": "xaviercallens"},
            "additions": 1, "deletions": 1, "files": [{"path": "pkg/mod.py"}]}
    return {**base, **over}


def listen(root: Path, row: dict[str, Any], *, now: dt.datetime = LATER, pol: Any = None, dry_run: bool = False, view: dict[str, Any] | None = None, routes: dict | None = None,
          **deps_kw: Any) -> tuple[dict[str, Any], Any, Any]:
    deps, gh, _ = make_deps(root, now=now, **deps_kw)
    gh.routes[("search", "prs")] = (0, json.dumps([{"repository": {"nameWithOwner": NWO}, "number": row["pr_number"]}]), "")
    gh.routes[("pr", "view")] = (0, json.dumps(view or view_of(root, row)), "")
    gh.routes[("repo", "view")] = (0, json.dumps({"squashMergeAllowed": True, "mergeCommitAllowed": True}), "")
    for k, v in (routes or {}).items():
        gh.routes[k] = v
    return listener.listen_once(deps, pol or policy(), dry_run=dry_run), deps, gh


# ---------------------------------------------------------------------------------------------- small pieces
@pytest.mark.parametrize("rollup, state", [([], "none"), ([{"status": "COMPLETED", "conclusion": "SUCCESS"}, {"status": "COMPLETED", "conclusion": "SKIPPED"}], "green"),
                                           ([{"status": "IN_PROGRESS", "conclusion": ""}], "pending"), ([{"state": "PENDING"}], "pending"),
                                           ([{"status": "COMPLETED", "conclusion": "FAILURE"}, {"status": "IN_PROGRESS"}], "failed"),
                                           ([{"status": "IN_PROGRESS"}, {"status": "COMPLETED", "conclusion": "FAILURE"}], "failed"), ([{"state": "SUCCESS"}], "green")])
def test_ci_state(rollup: list[dict], state: str) -> None:
    assert listener.ci_state(rollup) == state


def test_merge_method_prefers_squash(tmp_path: Path) -> None:
    deps, gh, _ = make_deps(tmp_path)
    gh.routes[("repo", "view")] = (0, json.dumps({"squashMergeAllowed": False, "mergeCommitAllowed": True}), "")
    assert listener.merge_method(deps, NWO) == "--merge"
    gh.routes[("repo", "view")] = (0, json.dumps({}), "")
    assert listener.merge_method(deps, NWO) == ""
    gh.routes[("repo", "view")] = (1, "", "x")
    assert listener.merge_method(deps, NWO) == ""
    gh.routes[("repo", "view")] = (0, json.dumps({"squashMergeAllowed": True}), "")
    assert listener.merge_method(deps, NWO) == "--squash"


# ---------------------------------------------------------------------------------------------- the decisions
def test_a_verified_pull_request_past_its_cool_down_is_marked_ready_and_merged_at_its_pinned_head(opened: tuple[Path, dict]) -> None:
    root, row = opened
    merged = json.dumps({"state": "MERGED", "mergeCommit": {"oid": "c" * 40}})
    out, deps, gh = listen(root, row, routes={("pr", "view", "41", "-R", NWO, "--json", "state,mergeCommit"): (0, merged, "")})
    d = out["decisions"][0]
    assert d["verdict"] == "merge" and d["merged"] == {"ok": True, "method": "--squash"} and d["ci"] == "green"
    assert gh.called("pr", "ready") and "--match-head-commit" in gh.called("pr", "merge")[0] and row["head_sha"] in gh.called("pr", "merge")[0]
    assert "--admin" not in gh.called("pr", "merge")[0] and "--squash" in gh.called("pr", "merge")[0]
    comment = gh.called("pr", "comment")[0][-1]
    assert "Verified by the AgoraSwarmHermes listener" in comment and "py_compile" in comment
    m = deps.ledger.rows("merge")[0]
    assert m["merge_commit"] == "c" * 40 and m["repo"] == NWO
    assert deps.ledger.rows("verify")[0]["det_ok"] is True
    status = json.loads((deps.state_dir / "listener_status.json").read_text(encoding="utf-8"))
    assert status["decisions"][0]["verdict"] == "merge"


def test_the_expensive_checks_are_not_repeated_for_the_same_head(opened: tuple[Path, dict]) -> None:
    root, row = opened
    pending = view_of(root, row, statusCheckRollup=[{"name": "ci", "status": "IN_PROGRESS"}])
    out, deps, gh = listen(root, row, view=pending)
    assert out["decisions"][0]["verdict"] == "wait" and "CI is still running" in out["decisions"][0]["reasons"]
    calls = []
    deps.wave.run_checks = lambda *a, **k: calls.append(1) or []
    deps2, gh2, _ = make_deps(root, now=LATER)
    deps2.wave.run_checks = lambda *a, **k: calls.append(1) or []
    gh2.routes[("search", "prs")] = (0, json.dumps([{"repository": {"nameWithOwner": NWO}, "number": 41}]), "")
    gh2.routes[("pr", "view")] = (0, json.dumps(pending), "")
    listener.listen_once(deps2, policy())
    assert calls == [] and len(deps2.ledger.rows("verify")) == 1  # same head, same verdict: no new row, no new sandbox run


@pytest.mark.parametrize("over, verdict, why", [
    ({"statusCheckRollup": [{"status": "COMPLETED", "conclusion": "FAILURE"}]}, "refused", "CI failed"),
    ({"statusCheckRollup": [{"status": "IN_PROGRESS"}]}, "wait", "CI is still running"),
    ({"statusCheckRollup": [], "createdAt": "2026-12-28T13:55:00Z"}, "wait", "no CI reported yet"),
    ({"createdAt": "2026-12-28T13:50:00Z"}, "wait", "cool-down"),
])
def test_ci_and_cool_down_decide_between_merge_and_wait(opened: tuple[Path, dict], over: dict, verdict: str, why: str) -> None:
    root, row = opened
    out, deps, gh = listen(root, row, view=view_of(root, row, **over), now=dt.datetime(2026, 12, 28, 14, 0, tzinfo=dt.timezone.utc))
    d = out["decisions"][0]
    assert d["verdict"] == verdict and why in d["reasons"][0] and gh.called("pr", "merge") == []


def test_a_repository_with_no_ci_is_merged_after_the_grace_period_on_local_checks_alone(opened: tuple[Path, dict]) -> None:
    root, row = opened
    out, deps, gh = listen(root, row, view=view_of(root, row, statusCheckRollup=[], createdAt="2026-12-28T11:00:00Z"))
    assert out["decisions"][0]["verdict"] == "merge" and out["decisions"][0]["ci"] == "none"


@pytest.mark.parametrize("make_view, reason", [
    (lambda r, v: {"headRefOid": "0" * 40}, "not the commit the loop recorded"),
    (lambda r, v: {"body": v["body"] + "\nedited"}, "text of the pull request was edited"),
    (lambda r, v: {"author": {"login": "somebody-else"}}, "not opened by the owner"),
])
def test_a_pull_request_that_is_not_what_the_loop_wrote_is_refused(opened: tuple[Path, dict], make_view: Any, reason: str) -> None:
    root, row = opened
    base = view_of(root, row)
    out, deps, gh = listen(root, row, view={**base, **make_view(row, base)})
    d = out["decisions"][0]
    assert d["verdict"] == "refused" and reason in d["reasons"][0] and gh.called("pr", "ready") == [] and gh.called("pr", "merge") == []


def test_a_commit_pushed_to_the_branch_after_the_loop_is_refused(opened: tuple[Path, dict]) -> None:
    from hourly_world import git

    root, row = opened
    bare = root / "remote" / f"{NWO}.git"
    work = root / "tamper"
    git("clone", "-q", str(bare), str(work), cwd=root)
    git("checkout", "-q", row["branch"], cwd=work)
    (work / "pkg/mod.py").write_text(MOD + "# extra\n", encoding="utf-8")
    git("commit", "-q", "-am", "extra", cwd=work)
    git("push", "-q", "origin", row["branch"], cwd=work)
    out, _, gh = listen(root, row)
    assert "does not hold exactly the recorded commit" in out["decisions"][0]["reasons"][0] and gh.called("pr", "merge") == []


def test_a_recorded_diff_that_does_not_match_or_breaks_the_policy_is_refused(opened: tuple[Path, dict], tmp_path: Path) -> None:
    root, row = opened
    led = runner.Ledger(root / "state")
    rows = led.path.read_text(encoding="utf-8").splitlines()
    doc = json.loads(rows[0])
    doc["diff_sha256"] = "0" * 64
    led.path.write_text(json.dumps(doc) + "\n", encoding="utf-8")
    out, _, _ = listen(root, row)
    assert "diff is not the one recorded" in out["decisions"][0]["reasons"][0]
    doc["diff_sha256"] = hashlib.sha256(__import__("subprocess").run(["git", "diff", "--no-color", "--no-ext-diff", row["base_sha"], row["head_sha"]], cwd=root / "remote" / f"{NWO}.git",
                                                                       capture_output=True, text=True).stdout.encode()).hexdigest()
    doc["finding"]["file"] = "pkg/other.py"
    led.path.write_text(json.dumps(doc) + "\n", encoding="utf-8")
    out2, _, _ = listen(root, row)
    assert "another file than the one the finding named" in out2["decisions"][0]["reasons"][0]
    out3, _, _ = listen(root, row, pol=policy(max_changed_lines=1))
    assert "breaks the policy" in out3["decisions"][0]["reasons"][0]


def test_when_the_linter_no_longer_sees_what_the_loop_saw_nothing_is_merged(opened: tuple[Path, dict]) -> None:
    root, row = opened
    deps, gh, _ = make_deps(root, now=LATER)
    deps.ruff = lambda args, cwd: (0, "[]")  # the linter now reports nothing, even on the base commit
    gh.routes[("search", "prs")] = (0, json.dumps([{"repository": {"nameWithOwner": NWO}, "number": 41}]), "")
    gh.routes[("pr", "view")] = (0, json.dumps(view_of(root, row)), "")
    out = listener.listen_once(deps, policy())
    assert "does not report the recorded finding" in out["decisions"][0]["reasons"][0] and gh.called("pr", "merge") == []


def test_failing_sandbox_checks_stop_the_merge(opened: tuple[Path, dict]) -> None:
    root, row = opened
    out, _, gh = listen(root, row, checks=[{"name": "pytest(related)", "status": "failed", "detail": "x"}])
    assert "sandboxed checks do not pass" in out["decisions"][0]["reasons"][0] and gh.called("pr", "merge") == []


def test_a_draft_only_repository_is_verified_and_never_merged(opened: tuple[Path, dict]) -> None:
    root, row = opened
    out, _, gh = listen(root, row, pol=policy(draft_only_repos=[NWO]))
    assert out["decisions"][0]["verdict"] == "verified_draft_only" and gh.called("pr", "ready") == [] and gh.called("pr", "merge") == []


def test_the_daily_merge_cap_holds(opened: tuple[Path, dict]) -> None:
    root, row = opened
    led = runner.Ledger(root / "state")
    led.append("merge", LATER - dt.timedelta(hours=1), repo="o/r", number=1, head="a", method="--squash", merge_commit="b", base_branch="main")
    out, _, gh = listen(root, row, pol=policy(max_merges_per_day=1))
    assert out["decisions"][0]["verdict"] == "capped" and gh.called("pr", "merge") == []


@pytest.mark.parametrize("routes, why", [
    ({("pr", "ready"): (1, "", "cannot")}, "gh pr ready failed"), ({("repo", "view"): (0, "{}", "")}, "neither squash nor merge"),
    ({("pr", "merge"): (1, "", "head changed")}, "gh pr merge refused"),
])
def test_merge_failures_are_reported_and_nothing_is_recorded_as_merged(opened: tuple[Path, dict], routes: dict, why: str) -> None:
    root, row = opened
    out, deps, _ = listen(root, row, routes=routes)
    assert out["decisions"][0]["merged"]["ok"] is False and why in out["decisions"][0]["merged"]["why"] and deps.ledger.rows("merge") == []


def test_a_comment_that_would_leak_a_path_blocks_the_merge(opened: tuple[Path, dict], monkeypatch: pytest.MonkeyPatch) -> None:
    root, row = opened
    monkeypatch.setattr(listener, "receipt_comment", lambda *a, **k: "see /mnt/disks/x")
    out, _, gh = listen(root, row)
    assert "private path" in out["decisions"][0]["merged"]["why"] and gh.called("pr", "ready") == []


def test_dry_run_decides_but_changes_nothing(opened: tuple[Path, dict]) -> None:
    root, row = opened
    out, deps, gh = listen(root, row, dry_run=True)
    assert out["decisions"][0]["verdict"] == "merge" and "merged" not in out["decisions"][0] and gh.called("pr", "merge") == [] and deps.ledger.rows("merge") == []


def test_other_pull_requests_and_odd_states_are_left_alone(opened: tuple[Path, dict]) -> None:
    root, row = opened
    deps, gh, _ = make_deps(root, now=LATER)
    gh.routes[("search", "prs")] = (0, json.dumps([{"repository": {"nameWithOwner": NWO}, "number": 99}, {"repository": {"nameWithOwner": NWO}, "number": 41}]), "")
    gh.routes[("pr", "view", "41")] = (0, json.dumps(view_of(root, row, state="MERGED")), "")
    out = listener.listen_once(deps, policy())
    assert "no ledger record" in out["decisions"][0]["reasons"][0] and out["decisions"][1]["reasons"] == ["not open"]
    gh.routes[("pr", "view", "41")] = (1, "", "gone")
    assert listener.listen_once(deps, policy())["decisions"][1]["verdict"] == "error"
    gh.routes[("search", "prs")] = (1, "", "rate limited")
    assert "gh search prs failed" in listener.listen_once(deps, policy())["skipped"]
    (deps.home / "ops").mkdir()
    (deps.home / "ops" / "PAUSE").write_text("")
    assert "PAUSE" in listener.listen_once(deps, policy())["skipped"]


# ---------------------------------------------------------------------------------------------- the watch of the default branch
def test_a_default_branch_that_turns_red_after_a_merge_stops_everything(tmp_path: Path) -> None:
    deps, gh, _ = make_deps(tmp_path, now=LATER)
    deps.ledger.append("merge", LATER - dt.timedelta(hours=1), repo="o/r", number=7, head="h", method="--squash", merge_commit="m" * 40, base_branch="main")
    runs = lambda outcome_after, outcome_before: json.dumps([{"headSha": "m" * 40, "conclusion": outcome_after, "status": "completed"},  # noqa: E731
                                                              {"headSha": "z" * 40, "conclusion": outcome_before, "status": "completed"}])
    gh.routes[("run", "list")] = (0, runs("success", "success"), "")
    assert listener.watch_default_branches(deps, policy()) == [{"repo": "o/r", "state": "ok"}]
    gh.routes[("run", "list")] = (0, runs("failure", "failure"), "")
    assert listener.watch_default_branches(deps, policy())[0]["state"] == "red_before_too" and not (deps.state_dir / "STOP").exists()
    gh.routes[("run", "list")] = (1, "", "boom")
    assert listener.watch_default_branches(deps, policy())[0]["state"] == "unknown"
    gh.routes[("run", "list")] = (0, runs("failure", "success"), "")
    assert listener.watch_default_branches(deps, policy(), dry_run=True)[0]["state"] == "red_after_merge" and not (deps.state_dir / "STOP").exists()
    assert listener.watch_default_branches(deps, policy())[0]["state"] == "red_after_merge"
    assert (deps.state_dir / "STOP").exists() and deps.ledger.rows("stop")
    out = listener.listen_once(deps, policy())  # with STOP present the listener merges nothing
    assert "STOP" in out["skipped"]


def test_listen_stops_when_the_watch_writes_stop(tmp_path: Path) -> None:
    deps, gh, _ = make_deps(tmp_path, now=LATER)
    deps.ledger.append("merge", LATER, repo="o/r", number=7, head="h", method="--squash", merge_commit="m" * 40, base_branch="main")
    gh.routes[("run", "list")] = (0, json.dumps([{"headSha": "m" * 40, "conclusion": "failure", "status": "completed"}]), "")
    out = listener.listen_once(deps, policy())
    assert out["skipped"].startswith("STOP written") and out["watch"][0]["state"] == "red_after_merge"


# ---------------------------------------------------------------------------------------------- the commands
def write_policy(state: Path, **over: Any) -> None:
    state.mkdir(parents=True, exist_ok=True)
    doc = {"schema": SCHEMA, "approved_by": "owner", "approved_at": "2026-12-28T10:00:00+00:00", "authorised_until": "2099-01-01T00:00:00+00:00", **over}
    (state / "policy.json").write_text(json.dumps(doc), encoding="utf-8")


def test_policy_init_writes_once_and_refuses_a_past_date(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    s = tmp_path / "s"
    assert main(["autonomy", "policy-init", "--state-dir", str(s), "--approved-by", "owner, test", "--until", "2099-01-01T00:00:00+00:00", "--ruff-bin", "/x/ruff"]) == 0
    assert json.loads((s / "policy.json").read_text(encoding="utf-8"))["ruff_bin"] == "/x/ruff"
    capsys.readouterr()
    assert main(["autonomy", "policy-init", "--state-dir", str(s), "--approved-by", "o", "--until", "2099-01-01T00:00:00+00:00"]) == 2  # never overwrites
    assert main(["autonomy", "policy-init", "--state-dir", str(tmp_path / "t"), "--approved-by", "o", "--until", "2020-01-01T00:00:00+00:00"]) == 2
    assert "ended" in json.loads(capsys.readouterr().out.split("}\n", 1)[1])["why"]


def test_without_a_valid_policy_nothing_runs(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    for cmd in ("status", "hourly-run", "listen"):
        assert main(["autonomy", cmd, "--state-dir", str(tmp_path / "none")]) == 2
    assert json.loads(capsys.readouterr().out.split("}\n")[0] + "}")["status"] == "not_authorised"
    write_policy(tmp_path / "old", authorised_until="2020-01-01T00:00:00+00:00")
    assert main(["autonomy", "listen", "--state-dir", str(tmp_path / "old")]) == 2


def test_status_reports_caps_outcomes_and_the_last_runs(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    s = tmp_path / "s"
    write_policy(s)
    led = runner.Ledger(s)
    now = dt.datetime.now(dt.timezone.utc)
    led.append("attempt", now, repo="o/r", outcome="draft_pr_opened", finding={"key": "k"})
    led.append("attempt", now, repo="o/q", outcome="no_finding", finding=None)
    (s / "last_run.json").write_text("{}", encoding="utf-8")
    assert main(["autonomy", "status", "--state-dir", str(s)]) == 0
    out = json.loads(capsys.readouterr().out)
    assert out["attempts_24h"] == 2 and out["prs_opened_24h"] == 1 and out["outcomes"] == {"draft_pr_opened": 1, "no_finding": 1} and out["last_run"] == {} and out["listener"] is None


def test_hourly_run_and_listen_build_their_dependencies_from_the_policy(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    s = tmp_path / "s"
    write_policy(s, ruff_bin="/nonexistent/ruff")
    seen: dict[str, Any] = {}
    monkeypatch.setattr(acli.runner, "run_once", lambda deps, pol: seen.update(run=deps) or {"ran": True})
    monkeypatch.setattr(acli.listener, "listen_once", lambda deps, pol, dry_run=False: seen.update(listen=(deps, dry_run)) or {"listened": True})
    monkeypatch.setattr(acli.coach, "coach_once", lambda deps, pol, dry_run=False: seen.setdefault("coach", []).append(dry_run) or {"coached": True})
    monkeypatch.setattr(acli.subprocess, "run", lambda *a, **k: SimpleNamespace(stdout="ruff 0.9.9\n", returncode=0))
    assert main(["autonomy", "hourly-run", "--dry-run", "--state-dir", str(s), "--cache-dir", str(tmp_path / "c")]) == 0
    assert main(["autonomy", "listen", "--state-dir", str(s), "--cache-dir", str(tmp_path / "c")]) == 0
    assert main(["autonomy", "listen", "--skip-coach", "--state-dir", str(s), "--cache-dir", str(tmp_path / "c")]) == 0
    assert seen["coach"] == [False]  # once: the second listen skipped the coach
    deps = seen["run"]
    assert deps.dry_run is True and deps.ruff_version == "0.9.9" and deps.state_dir == s and seen["listen"][1] is False
    client = deps.client_factory(policy(), tmp_path / "log.jsonl")
    assert client.model == "qwen3.5:9b" and client.base_url.startswith("http://127.0.0.1")
    assert deps.ruff(["--version"], tmp_path) == (0, "ruff 0.9.9\n")
    assert json.loads(capsys.readouterr().out.split("}\n")[0] + "}") == {"ran": True}


def _listen_with(root: Path, row: dict[str, Any], mutate: Any) -> dict[str, Any]:
    deps, gh, _ = make_deps(root, now=LATER)
    mutate(deps)
    gh.routes[("search", "prs")] = (0, json.dumps([{"repository": {"nameWithOwner": NWO}, "number": 41}]), "")
    gh.routes[("pr", "view")] = (0, json.dumps(view_of(root, row)), "")
    return listener.listen_once(deps, policy())["decisions"][0]


def test_the_branch_must_exist_the_text_must_be_public_and_the_linter_must_agree_on_the_head(opened: tuple[Path, dict], monkeypatch: pytest.MonkeyPatch) -> None:
    from hourly_world import fake_ruff

    root, row = opened
    led = runner.Ledger(root / "state")
    doc = json.loads(led.path.read_text(encoding="utf-8").splitlines()[0])
    led.path.write_text(json.dumps({**doc, "branch": "auto/ow-19990101-1"}) + "\n", encoding="utf-8")
    assert "cannot be fetched" in _listen_with(root, row, lambda d: None)["reasons"][0]
    led.path.write_text(json.dumps(doc) + "\n", encoding="utf-8")
    assert "holds a home path" in _listen_with(root, row, lambda d: setattr(d, "home", Path("Provenance")))["reasons"][0]

    def sticky(which: str):
        cache: dict[str, Any] = {}

        def ruff(args: list[str], cwd: Path) -> tuple[int, str]:
            key = "sel" if "--select" in args else "all"
            if key == which and key in cache:  # the answer of the first call (on the base commit), as if the edit had changed nothing
                old, (rc, text) = cache[key]
                return rc, text.replace(str(old), str(cwd))
            cache[key] = (cwd, fake_ruff(args, cwd))
            return cache[key][1]
        return ruff

    assert "did not go down" in _listen_with(root, row, lambda d: setattr(d, "ruff", sticky("all")))["reasons"][0]
    monkeypatch.setattr(listener.fnd, "target_gone", lambda before, after: False)  # the linter still flags the same text on the head
    assert "still reports the finding" in _listen_with(root, row, lambda d: None)["reasons"][0]


def test_a_dry_run_of_the_listener_writes_no_verdict(opened: tuple[Path, dict]) -> None:
    root, row = opened
    out, deps, _ = listen(root, row, dry_run=True)
    assert out["decisions"][0]["verdict"] == "merge" and deps.ledger.rows("verify") == []


def test_void_command(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    s = tmp_path / "s"
    led = runner.Ledger(s)
    r = led.append("coach", NOW, repo="o/r", number=1, head="h", verdict="changes")
    assert main(["autonomy", "void", "--state-dir", str(s), "--seq", str(r["seq"]), "--reason", "dry run"]) == 0
    assert json.loads(capsys.readouterr().out)["row"]["seqs"] == [r["seq"]] and led.rows("coach") == []
    assert main(["autonomy", "void", "--state-dir", str(s), "--seq", "999", "--reason", "x"]) == 2


def test_checks_that_github_never_started_for_billing_count_as_no_ci(tmp_path: Path) -> None:
    deps, gh, _ = make_deps(tmp_path)
    rollup = [{"name": "t", "status": "COMPLETED", "conclusion": "FAILURE", "detailsUrl": "https://github.com/o/r/actions/runs/1/job/11"}]
    gh.routes[("api",)] = (0, '["The job was not started because recent account payments have failed or your spending limit needs to be increased."]', "")
    assert listener.effective_ci(deps, "o/r", rollup) == "none"
    gh.routes[("api",)] = (0, '["Process completed with exit code 1."]', "")
    assert listener.effective_ci(deps, "o/r", rollup) == "failed"
    assert listener.effective_ci(deps, "o/r", [{"status": "COMPLETED", "conclusion": "FAILURE"}]) == "failed"  # no job link: a real failure
    gh.routes[("api",)] = (0, '["The job was not started because recent account payments have failed or your spending limit needs to be increased."]', "")
    assert listener.effective_ci(deps, "o/r", rollup * 7) == "none" and listener.effective_ci(deps, "o/r", rollup * 13) == "failed"
    assert listener.effective_ci(deps, "o/r", []) == "none"


def test_when_the_policy_ignores_ci_a_red_ci_does_not_block_a_verified_pull_request(opened: tuple[Path, dict]) -> None:
    root, row = opened
    red = view_of(root, row, statusCheckRollup=[{"status": "COMPLETED", "conclusion": "FAILURE"}], createdAt="2026-12-28T13:00:00Z")
    out, _, _ = listen(root, row, view=red, pol=policy(ignore_ci=True))
    assert out["decisions"][0]["verdict"] == "merge" and out["decisions"][0]["ci"] == "none"

"""Hourly improvement loop: policy, ledger, findings and the runner (real git on disk, fakes for ruff, Ollama, gh, the lease and the sandbox)."""

from __future__ import annotations

import datetime as dt
import json
from pathlib import Path

import pytest

from agora_control.hourly_improve import findings as fnd
from agora_control.hourly_improve import runner
from agora_control.hourly_improve.ledger import Ledger
from agora_control.hourly_improve.policy import SCHEMA, PolicyError, load_policy, parse_policy
from hourly_world import GOOD, MOD, NOOP, NOW, OTHER_FILE, FakeLease, git, make_deps, make_remote, policy, repo_row

NWO = "xaviercallens/proj"


@pytest.fixture()
def world(tmp_path: Path) -> Path:
    make_remote(tmp_path, NWO, {"pkg/mod.py": MOD, "pkg/__init__.py": "", "README.md": "# proj\n"})
    return tmp_path


# ---------------------------------------------------------------------------------------------- policy
BASE = {"schema": SCHEMA, "approved_by": "owner", "approved_at": "2026-12-28T10:00:00+00:00", "authorised_until": "2027-01-04T00:00:00+00:00"}


def test_policy_defaults_exclude_frozen_and_ledger_repositories_and_keep_safety_repos_draft_only() -> None:
    p = parse_policy(BASE, NOW)
    assert "xaviercallens/HiveMind" in p.excluded_repos and "xaviercallens/AgoraSwarmHermes" in p.excluded_repos
    assert "xaviercallens/SocrateAI-Scientific-FrustratedOptimality" in p.excluded_repos
    assert "xaviercallens/OpenCycloInitiative" in p.draft_only_repos and p.rules == ("F541", "E703", "PIE790", "C408")
    assert p.model == "qwen3.5:9b" and p.cooldown_minutes == 30 and p.authorised_until.tzinfo is not None


@pytest.mark.parametrize("change, message", [
    ({"schema": "other"}, "schema"), ({"typo_key": 1}, "unknown key"), ({"approved_by": ""}, "approved_by"), ({"authorised_until": "2026-12-01T00:00:00+00:00"}, "ended"),
    ({"authorised_until": "not a date"}, "ISO"), ({"authorised_until": "2027-01-04T00:00:00"}, "UTC offset"), ({"rules": []}, "rules"), ({"rules": ["f541"]}, "rules"),
    ({"excluded_repos": ["bad name"]}, "owner/name"), ({"draft_only_repos": "x"}, "owner/name"), ({"draws": 0}, "draws"), ({"draws": True}, "draws"),
    ({"max_prs_per_day": 100}, "max_prs_per_day"), ({"owner": "a b"}, "owner"), ({"ollama_url": "http://example.com:11434"}, "loopback"),
])
def test_policy_refuses(change: dict, message: str) -> None:
    with pytest.raises(PolicyError, match=message):
        parse_policy({**BASE, **change}, NOW)


def test_policy_must_be_an_object_and_files_are_read_with_care(tmp_path: Path) -> None:
    with pytest.raises(PolicyError):
        parse_policy([], NOW)
    with pytest.raises(PolicyError, match="nothing is authorised"):
        load_policy(tmp_path / "none.json", NOW)
    (tmp_path / "p.json").write_text("{bad", encoding="utf-8")
    with pytest.raises(PolicyError, match="cannot be read"):
        load_policy(tmp_path / "p.json", NOW)
    (tmp_path / "p.json").write_text(json.dumps(BASE), encoding="utf-8")
    assert load_policy(tmp_path / "p.json", NOW).approved_by == "owner"


# ---------------------------------------------------------------------------------------------- ledger
def test_ledger_is_append_only_and_answers_the_questions_the_caps_ask(tmp_path: Path) -> None:
    led = Ledger(tmp_path / "s")
    assert led.rows() == [] and led.tried() == {} and led.pr_record("a/b", 1) is None
    led.append("attempt", NOW - dt.timedelta(hours=30), repo="a/b", outcome="draft_pr_opened", finding={"key": "k1"}, pr_number=1)
    led.append("attempt", NOW - dt.timedelta(hours=1), repo="a/b", outcome="junior_failed", finding={"key": "k1"})
    led.append("attempt", NOW, repo="a/c", outcome="gpu_busy", finding={"key": "k2"})
    led.append("attempt", NOW, repo="a/d", outcome="no_finding", finding=None)
    led.append("merge", NOW, repo="a/b", number=1)
    assert [r["seq"] for r in led.rows()] == [1, 2, 3, 4, 5]
    assert dict(led.tried()) == {"k1": 2}  # gpu_busy spends no model call, no finding is no attempt
    assert len(led.since("attempt", NOW, 24)) == 3 and len(led.since("attempt", NOW, 24, repo="a/b")) == 1
    assert led.last_attempt()["a/b"] > led.last_attempt().get("zzz", "")
    assert led.pr_record("a/b", 1)["pr_number"] == 1 and led.pr_record("a/b", 2) is None


# ---------------------------------------------------------------------------------------------- findings
def ruff_item(root: Path, rel: str, **over: object) -> dict:
    base = {"code": "F541", "message": "f-string without any placeholders", "filename": str(root / rel), "location": {"row": 2, "column": 11},
            "end_location": {"row": 2, "column": 20}, "fix": {"applicability": "safe"}}
    return {**base, **over}


def test_parse_ruff_keeps_only_safe_fixes_of_allowed_rules_in_allowed_files(world: Path) -> None:
    root = world / "r"
    (root / "pkg").mkdir(parents=True)
    (root / "pkg/mod.py").write_text(MOD, encoding="utf-8")
    (root / "pkg/__init__.py").write_text(MOD, encoding="utf-8")
    (root / "verify").mkdir()
    (root / "verify/a.py").write_text(MOD, encoding="utf-8")
    (root / ".github").mkdir()
    (root / ".github/x.py").write_text(MOD, encoding="utf-8")
    (root / "pkg/bad.py").write_bytes(b"\xff\xfe\x00")
    items = [ruff_item(root, "pkg/mod.py"), ruff_item(root, "pkg/mod.py", code="F401"), ruff_item(root, "pkg/mod.py", fix={"applicability": "unsafe"}),
             ruff_item(root, "pkg/mod.py", fix=None), ruff_item(root, "pkg/__init__.py"), ruff_item(root, "verify/a.py"), ruff_item(root, ".github/x.py"),
             ruff_item(root, "pkg/mod.py", location={"row": 99, "column": 1}), ruff_item(root, "pkg/bad.py"), {"code": "F541", "fix": {"applicability": "safe"}},
             ruff_item(root, "pkg/mod.py", filename="/elsewhere/x.py"), ruff_item(root, "pkg/mod.rs")]
    got = fnd.parse_ruff(json.dumps(items), root, ["F541"])
    assert [(f.file, f.line, f.code) for f in got] == [("pkg/mod.py", 2, "F541")]
    assert got[0].flagged == 'print(f"hello")' and got[0].key.startswith("pkg/mod.py:F541:")
    assert fnd.parse_ruff("{bad", root, ["F541"]) == [] and fnd.parse_ruff("{}", root, ["F541"]) == []
    assert fnd.parse_ruff("", root, ["F541"]) == []


@pytest.mark.parametrize("rel, frozen", [("a/verify_agy/x.py", True), ("src/check_x.py", True), ("data/x.py", True), ("results/t.py", True), ("x/receipt_a.py", True),
                                         ("src/mod.py", False), ("tests/test_a.py", False), ("pkg/results_table.py", False)])
def test_frozen_paths(rel: str, frozen: bool) -> None:
    assert fnd.frozen_path(rel) is frozen


def test_scan_count_choose_and_target_gone(world: Path) -> None:
    root = world / "r"
    (root / "pkg").mkdir(parents=True)
    (root / "pkg/mod.py").write_text(MOD + "y = 1;\n", encoding="utf-8")
    from hourly_world import fake_ruff

    found = fnd.scan(fake_ruff, root, ["F541", "E703"])
    assert sorted(f.code for f in found) == ["E703", "F541"] and fnd.count_all(fake_ruff, root, ["pkg/mod.py"]) == 2
    assert fnd.scan(lambda a, c: (2, ""), root, ["F541"]) == [] and fnd.count_all(lambda a, c: (2, ""), root, ["x"]) is None
    assert fnd.count_all(lambda a, c: (0, "{bad"), root, ["x"]) is None
    from collections import Counter

    first = fnd.choose(found, ["F541", "E703"], Counter())
    assert first and first.code == "F541"  # rule priority
    assert fnd.choose(found, ["E703", "F541"], Counter()).code == "E703"
    assert fnd.choose(found, ["F541", "E703"], Counter({first.key: 2})).code == "E703"
    assert fnd.choose(found, ["F541", "E703"], Counter({f.key: 2 for f in found})) is None
    assert not fnd.target_gone(first, found) and fnd.target_gone(first, [f for f in found if f.code != "F541"])
    assert "greet" in fnd.excerpt(root, first) and "f-string" in fnd.prompt("o/r", first, "TEXT", "9.9.9") and "ruff 9.9.9" in fnd.prompt("o/r", first, "T", "9.9.9")


# ---------------------------------------------------------------------------------------------- runner: small pieces
def test_stop_reason(tmp_path: Path) -> None:
    deps, _, _ = make_deps(tmp_path)
    assert runner.stop_reason(deps) is None
    (deps.home / "ops").mkdir()
    (deps.home / "ops" / "PAUSE").write_text("")
    assert "PAUSE" in runner.stop_reason(deps)
    (deps.home / "ops" / "PAUSE").unlink()
    (deps.home / "ops" / "NO_AUTONOMY").write_text("")
    assert "NO_AUTONOMY" in runner.stop_reason(deps)
    (deps.home / "ops" / "NO_AUTONOMY").unlink()
    deps.state_dir.mkdir()
    (deps.state_dir / "STOP").write_text("x")
    assert "STOP" in runner.stop_reason(deps)
    (deps.state_dir / "STOP").unlink()
    deps.env["ANTHROPIC_API_KEY"] = "x"
    assert "ANTHROPIC_API_KEY" in runner.stop_reason(deps)


def test_candidate_repos_are_the_recent_allowed_ones_least_recently_tried_first(tmp_path: Path) -> None:
    led = Ledger(tmp_path / "s")
    pol = policy(excluded_repos=["xaviercallens/frozen"], max_prs_per_repo_per_day=1, recent_repos=7)
    rows = [repo_row("xaviercallens/a", "2026-12-28T11:00:00Z"), repo_row("xaviercallens/b", "2026-12-28T10:00:00Z"), repo_row("xaviercallens/frozen", "2026-12-28T09:00:00Z"),
            repo_row("xaviercallens/busy", "2026-12-28T08:00:00Z"), repo_row("xaviercallens/capped", "2026-12-28T07:00:00Z"), repo_row("xaviercallens/c", "2026-12-28T06:00:00Z"),
            {**repo_row("xaviercallens/fork", "2026-12-28T12:00:00Z"), "isFork": True}, {**repo_row("xaviercallens/nobranch"), "defaultBranchRef": None},
            repo_row("xaviercallens/old", "2020-01-01T00:00:00Z")]
    led.append("attempt", NOW - dt.timedelta(hours=2), repo="xaviercallens/capped", outcome="draft_pr_opened", finding={"key": "k"})
    led.append("attempt", NOW - dt.timedelta(hours=5), repo="xaviercallens/a", outcome="junior_failed", finding={"key": "k2"})
    open_prs = [{"repository": {"nameWithOwner": "xaviercallens/busy"}, "number": 1}]
    got = [r["nameWithOwner"] for r in runner.candidate_repos(rows, pol, led, open_prs, NOW)]
    assert got == ["xaviercallens/b", "xaviercallens/c", "xaviercallens/a"]  # never tried first, then the oldest attempt; old is outside the 7 most recent
    # a repository row without nameWithOwner is completed from the owner's name
    no_nwo = {k: v for k, v in repo_row("xaviercallens/z").items() if k != "nameWithOwner"}
    assert runner.candidate_repos([no_nwo], pol, led, [], NOW)[0]["nameWithOwner"] == "xaviercallens/z"


def test_public_text_and_pr_text(tmp_path: Path) -> None:
    home = tmp_path / "me"
    assert runner.public_text_problem(f"see {home}/x", home) == "home path"
    assert runner.public_text_problem("at /mnt/disks/disk-1/x", home) == "machine path"
    assert runner.public_text_problem("in /home/someone/x", home) == "home path"
    assert runner.public_text_problem("write to a@b.com", home) == "e-mail address"
    assert runner.public_text_problem("clean text", home) is None
    f = fnd.Finding("pkg/mod.py", 2, 2, "F541", "f-string without any placeholders", 'print(f"hello")')
    from agora_control import ow_autonomy as ow

    stats = ow.DiffStats(files=["pkg/mod.py"], added=1, removed=1)
    title, body = runner.pr_text("o/r", f, stats, "diff --git a/x b/x\n" + "+x\n" * 80, [{"name": "py_compile", "status": "passed", "detail": "a|b"}], model="m", digest="d", prompt_sha="p" * 64,
                                 ruff_version="9", attempt_id="A1", base_sha="b" * 40)
    assert title == "Fix F541 in pkg/mod.py: f-string without any placeholders" and "not by the model" in body and "```diff" in body and "a/b" in body
    assert body.count("\n+x") <= 60 and "py_compile" in body
    _, body2 = runner.pr_text("o/r", f, stats, "d", [], model="m", digest="d", prompt_sha="p" * 64, ruff_version="9", attempt_id="A1", base_sha="b" * 40)
    assert "(none) | not_run" in body2


# ---------------------------------------------------------------------------------------------- runner: whole runs
def repos_json(*names: str) -> list[dict]:
    return [repo_row(n) for n in names]


def test_a_good_run_opens_a_draft_pr_from_a_checked_diff_and_records_it(world: Path) -> None:
    deps, gh, client = make_deps(world)
    summary = runner.run_once(deps, policy(), repos_json(NWO))
    assert summary["outcome"] == "done" and summary["attempts"][0]["outcome"] == "draft_pr_opened"
    row = deps.ledger.rows("attempt")[0]
    assert row["pr_number"] == 41 and row["finding"]["code"] == "F541" and row["finding"]["file"] == "pkg/mod.py" and row["agreed"] is True
    create = gh.called("pr", "create")[0]
    assert "--draft" in create and create.count("--label") == 2 and runner.LABEL in create and "open-weight-autonomy" in create
    title = create[create.index("--title") + 1]
    assert title == "Fix F541 in pkg/mod.py: f-string without any placeholders" and "hello" not in title
    # the branch really is on the remote with exactly one commit on the base, and its diff is the recorded one
    bare = world / "remote" / f"{NWO}.git"
    branches = git("branch", "--list", "auto/ow-*", cwd=bare)
    assert row["branch"] in branches
    assert git("rev-parse", row["branch"], cwd=bare) == row["head_sha"] and git("rev-parse", f"{row['head_sha']}^", cwd=bare) == row["base_sha"]
    assert 'print("hello")' in git("show", f"{row['head_sha']}:pkg/mod.py", cwd=bare)
    assert client.unloaded and FakeLease.held == [] and not list((world / "cache" / "wt").iterdir())
    last = json.loads((deps.state_dir / "last_run.json").read_text(encoding="utf-8"))
    assert last["run_id"] == summary["run_id"]
    assert (deps.state_dir / "runs" / summary["run_id"] / "pr_body.md").exists() and len(gh.called("label", "create")) == 2
    author = git("log", "-1", "--format=%an <%ae>", row["head_sha"], cwd=bare)
    assert author == "ow-autonomy-hourly (qwen3.5:9b) <ow-autonomy-hourly@users.noreply.github.com>"


def test_the_junior_gets_a_second_try_and_a_disagreeing_second_draw_is_recorded(world: Path) -> None:
    alt = GOOD.replace('print("hello")', 'print( "hello" )')
    deps, gh, client = make_deps(world, answers=[GOOD, alt])
    runner.run_once(deps, policy(), repos_json(NWO))
    assert deps.ledger.rows("attempt")[0]["agreed"] is False and len(client.calls) == 2
    deps2, _, c2 = make_deps(world / "second_world_unused" if False else world, answers=[NOOP, GOOD])  # a no-op answer, then a good one
    # the first run left a branch and an open PR on the remote: a new world is needed
    assert c2 is not client


def test_bad_answers_fail_closed_with_the_reason_of_each_gate(tmp_path: Path) -> None:
    make_remote(tmp_path, NWO, {"pkg/mod.py": MOD})
    deps, gh, _ = make_deps(tmp_path, answers=[NOOP, OTHER_FILE, "not a proposal", GOOD.replace("print(f", "print(g")])
    pol = policy(draws=4)
    runner.run_once(deps, pol, repos_json(NWO))
    row = deps.ledger.rows("attempt")[0]
    assert row["outcome"] == "junior_failed" and gh.called("pr", "create") == []
    reasons = [d["reason"] for d in row["draws"]]
    assert "empty diff" in reasons[0] and "other than the one the linter named" in reasons[1] and "no TITLE" in reasons[2] and "SEARCH text not found" in reasons[3]
    # a finding that failed twice is not tried a third time
    runner.run_once(deps, pol, repos_json(NWO))
    runner.run_once(deps, pol, repos_json(NWO))
    assert deps.ledger.rows("attempt")[-1]["outcome"] == "no_finding"


def test_the_checks_of_the_sandbox_decide_and_a_failed_check_opens_nothing(tmp_path: Path) -> None:
    make_remote(tmp_path, NWO, {"pkg/mod.py": MOD})
    deps, gh, _ = make_deps(tmp_path, checks=[{"name": "py_compile", "status": "failed", "detail": "boom"}])
    runner.run_once(deps, policy(draws=1), repos_json(NWO))
    row = deps.ledger.rows("attempt")[0]
    assert row["outcome"] == "junior_failed" and "checks failed" in row["draws"][0]["reason"] and gh.called("pr", "create") == []


def test_the_gpu_and_the_models_of_others_are_respected(tmp_path: Path) -> None:
    make_remote(tmp_path, NWO, {"pkg/mod.py": MOD})
    for kw, outcome in (({"lease_free": False}, "gpu_busy"), ({"resident": ["someone-elses:7b"]}, "other_model_resident"), ({"vram": 3000}, "vram_floor")):
        deps, gh, client = make_deps(tmp_path / outcome, **kw) if False else make_deps(tmp_path, **kw)
        deps.state_dir = tmp_path / f"state_{outcome}"
        runner.run_once(deps, policy(), repos_json(NWO))
        assert deps.ledger.rows("attempt")[0]["outcome"] == outcome and gh.called("pr", "create") == []
        assert FakeLease.held == []
        if outcome == "other_model_resident":
            assert client.calls == [] and "never evicted" in deps.ledger.rows("attempt")[0]["reason"]
        assert dict(deps.ledger.tried()) == ({} if outcome == "gpu_busy" else {deps.ledger.rows("attempt")[0]["finding"]["key"]: 1})


def test_a_model_that_cannot_be_unloaded_keeps_the_lease(tmp_path: Path) -> None:
    make_remote(tmp_path, NWO, {"pkg/mod.py": MOD})
    deps, _, _ = make_deps(tmp_path, unload_fails=True)
    runner.run_once(deps, policy(), repos_json(NWO))
    assert deps.ledger.rows("attempt")[0]["unload_failed"] is True and FakeLease.held == ["hourly-improve"]
    FakeLease.held = []


def test_no_finding_hash_pinned_repository_and_a_repository_without_python(tmp_path: Path) -> None:
    make_remote(tmp_path, "xaviercallens/clean", {"pkg/mod.py": 'def f():\n    return 1\n'})
    make_remote(tmp_path, "xaviercallens/pinned", {"pkg/mod.py": MOD, "SHA256SUMS": "x  pkg/mod.py\n"})
    deps, gh, client = make_deps(tmp_path)
    runner.run_once(deps, policy(), repos_json("xaviercallens/clean", "xaviercallens/pinned"))
    outs = {r["repo"]: (r["outcome"], r["reason"]) for r in deps.ledger.rows("attempt")}
    assert outs["xaviercallens/clean"][0] == "no_finding" and "SHA256SUMS" in outs["xaviercallens/pinned"][1] and client.calls == []


def test_public_text_integrity_push_and_pr_failures(tmp_path: Path) -> None:
    make_remote(tmp_path, NWO, {"pkg/mod.py": MOD})
    # 1. the diff holds a home path: refused, nothing pushed
    deps, gh, _ = make_deps(tmp_path, answers=[GOOD.replace('print("hello")', 'print("/home/someone/x")')])
    runner.run_once(deps, policy(draws=1), repos_json(NWO))
    row = deps.ledger.rows("attempt")[0]
    assert row["outcome"] == "public_text_refused" and gh.called("pr", "create") == [] and "home path" in row["reason"]
    # 2. gh pr create fails after the push
    deps2, gh2, _ = make_deps(tmp_path)
    deps2.state_dir = tmp_path / "s2"
    gh2.routes[("pr", "create")] = (1, "", "GraphQL: boom")
    runner.run_once(deps2, policy(draws=1), repos_json(NWO))
    assert deps2.ledger.rows("attempt")[0]["outcome"] == "pr_create_failed"
    # 3. the branch already exists on the remote
    deps3, gh3, _ = make_deps(tmp_path)
    deps3.state_dir = tmp_path / "s3"
    runner.run_once(deps3, policy(draws=1), repos_json(NWO))
    assert deps3.ledger.rows("attempt")[0]["outcome"] == "push_refused"


def test_dry_run_commits_locally_and_pushes_nothing(tmp_path: Path) -> None:
    make_remote(tmp_path, NWO, {"pkg/mod.py": MOD})
    deps, gh, _ = make_deps(tmp_path, dry_run=True)
    runner.run_once(deps, policy(), repos_json(NWO, "xaviercallens/second"))
    outcomes = [r["outcome"] for r in deps.ledger.rows("attempt")]
    assert outcomes[-1] == "dry_run_committed" and outcomes.count("dry_run_committed") == 1  # stops at the first success ("second" does not exist: an error)
    assert git("branch", "--list", "auto/*", cwd=tmp_path / "remote" / f"{NWO}.git") == "" and gh.called("pr", "create") == []


def test_errors_become_ledger_rows(tmp_path: Path) -> None:
    deps, _, _ = make_deps(tmp_path)  # the repository does not exist: the clone fails
    runner.run_once(deps, policy(), repos_json("xaviercallens/ghost"))
    row = deps.ledger.rows("attempt")[0]
    assert row["outcome"] == "error" and row["reason"] and FakeLease.held == []


def test_run_once_skips_for_every_guard(tmp_path: Path) -> None:
    deps, gh, _ = make_deps(tmp_path)
    (deps.state_dir).mkdir()
    (deps.state_dir / "STOP").write_text("x")
    assert "STOP" in runner.run_once(deps, policy(), [])["reason"]
    (deps.state_dir / "STOP").unlink()
    for i in range(3):
        deps.ledger.append("attempt", NOW - dt.timedelta(hours=i), repo=f"o/r{i}", outcome="draft_pr_opened", finding={"key": f"k{i}"})
    assert "daily cap of 3" in runner.run_once(deps, policy(max_prs_per_day=3), [])["reason"]
    gh.routes[("search", "prs")] = (0, json.dumps([{"repository": {"nameWithOwner": f"o/r{i}"}, "number": i} for i in range(4)]), "")
    assert "still open" in runner.run_once(deps, policy(max_open_prs=4), [])["reason"]
    gh.routes[("search", "prs")] = (1, "", "no")
    with pytest.raises(RuntimeError, match="gh search prs failed"):
        runner.run_once(deps, policy(), [])
    gh.routes[("search", "prs")] = (0, "[]", "")
    gh.routes[("repo", "list")] = (1, "", "rate limited")
    assert "gh repo list failed" in runner.run_once(deps, policy(), None)["reason"]
    gh.routes[("repo", "list")] = (0, json.dumps(repos_json("xaviercallens/ghost")), "")
    assert runner.run_once(deps, policy(), None)["attempts"][0]["outcome"] == "error"  # the list is read from gh when none is given


def test_deadline_stops_the_draws(tmp_path: Path) -> None:
    make_remote(tmp_path, NWO, {"pkg/mod.py": MOD})
    deps, _, client = make_deps(tmp_path, answers=["nope"])
    runner.run_once(deps, policy(draws=3), repos_json(NWO), max_minutes=-1)
    assert client.calls == [] and deps.ledger.rows("attempt")[0]["outcome"] == "junior_failed"


def test_the_linter_must_see_fewer_findings_and_no_new_ones(tmp_path: Path) -> None:
    make_remote(tmp_path, NWO, {"pkg/mod.py": MOD})
    same_count = GOOD.replace('print("hello")', 'print(f"other")')  # the flagged text changes but the finding is still there
    deps, _, _ = make_deps(tmp_path, answers=[same_count])
    runner.run_once(deps, policy(draws=1), repos_json(NWO))
    assert "did not go down" in deps.ledger.rows("attempt")[0]["draws"][0]["reason"]
    # F541 is fixed but an E703 (not in the allowed rules, but in the repository's own) appears: the file is not better off
    add_new = GOOD.replace('print("hello")', 'print("hello");')
    deps2, _, _ = make_deps(tmp_path)
    deps2.client_factory = lambda pol, log: type("C", (), {"chat": lambda s, *a, **k: type("R", (), {"text": add_new, "seconds": 1.0})(), "unload": lambda s: None})()
    deps2.state_dir = tmp_path / "s2"
    runner.run_once(deps2, policy(draws=1, rules=["F541"]), repos_json(NWO))
    assert "own ruff findings" in deps2.ledger.rows("attempt")[0]["draws"][0]["reason"]


def test_the_index_is_checked_again_before_the_commit_and_a_refused_push_is_recorded(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    make_remote(tmp_path, NWO, {"pkg/mod.py": MOD})
    deps, gh, _ = make_deps(tmp_path)
    monkeypatch.setattr(runner, "_evaluate_replay", lambda deps, policy, wt, sha, f, answer: runner._reset(deps, wt, sha))
    runner.run_once(deps, policy(draws=1), repos_json(NWO))
    assert deps.ledger.rows("attempt")[0]["outcome"] == "integrity_error" and gh.called("pr", "create") == []
    monkeypatch.undo()
    real = runner._git
    from types import SimpleNamespace

    monkeypatch.setattr(runner, "_git", lambda d, args, cwd, **k: SimpleNamespace(returncode=1, stdout="", stderr="denied") if "push" in args else real(d, args, cwd, **k))
    deps2, _, _ = make_deps(tmp_path)
    deps2.state_dir = tmp_path / "s2"
    runner.run_once(deps2, policy(draws=1), repos_json(NWO))
    assert deps2.ledger.rows("attempt")[0]["outcome"] == "push_failed"


def test_a_non_local_model_endpoint_is_never_tolerated(tmp_path: Path) -> None:
    from agora_control import ow_autonomy as ow

    make_remote(tmp_path, NWO, {"pkg/mod.py": MOD})
    deps, _, _ = make_deps(tmp_path)

    class Bad:
        unloaded = False

        def chat(self, *a: object, **k: object) -> None:
            raise ow.NonLocalEndpointError("http://elsewhere")

        def unload(self) -> None:
            self.unloaded = True

    bad = Bad()
    deps.client_factory = lambda pol, log: bad
    with pytest.raises(ow.NonLocalEndpointError):
        runner.run_once(deps, policy(), repos_json(NWO))
    assert FakeLease.held == [] and bad.unloaded and deps.ledger.rows("attempt")[0]["outcome"] == "error"


def test_an_edit_that_leaves_the_reported_finding_in_place_is_refused(tmp_path: Path) -> None:
    make_remote(tmp_path, NWO, {"pkg/mod.py": MOD})
    elsewhere = 'TITLE: x\nRATIONALE: y\nFILE: pkg/mod.py\n<<<<<<< SEARCH\n    return 1\n=======\n    return 2\n>>>>>>> REPLACE\n'
    deps, _, _ = make_deps(tmp_path, answers=[elsewhere])
    runner.run_once(deps, policy(draws=1), repos_json(NWO))
    assert "still reports the finding" in deps.ledger.rows("attempt")[0]["draws"][0]["reason"]


def test_void_retracts_rows_without_erasing_them_and_dry_runs_use_no_tries(tmp_path: Path) -> None:
    led = Ledger(tmp_path / "s")
    a = led.append("coach", NOW, repo="o/r", number=1, head="h", verdict="changes")
    led.append("attempt", NOW, repo="o/r", outcome="junior_failed", finding={"key": "k", "file": "f.py"}, dry_run=True)
    assert led.tried() == {} and led.failed_files(NOW) == set() and led.last_attempt() == {}
    v = led.void([a["seq"]], "written by a dry run", NOW)
    assert led.rows("coach") == [] and [r["seq"] for r in led.rows("coach", include_void=True)] == [a["seq"]] and v["kind"] == "void"
    assert led.append("x", NOW)["seq"] == 4  # numbering counts every row, voided or not
    for seqs, reason in (([], "r"), ([99], "r"), ([a["seq"]], " ")):
        with pytest.raises(ValueError):
            led.void(seqs, reason, NOW)


def test_a_file_where_the_junior_failed_twice_is_left_alone_for_a_week(tmp_path: Path) -> None:
    led = Ledger(tmp_path / "s")
    for h in (30, 2):
        led.append("attempt", NOW - dt.timedelta(hours=h), repo="o/r", outcome="junior_failed", finding={"key": f"k{h}", "file": "a.py"})
    assert led.failed_files(NOW) == {("o/r", "a.py")} and led.failed_files(NOW, limit=3) == set() and led.failed_files(NOW, days=1) == set()
    from collections import Counter

    fs = [fnd.Finding("a.py", 1, 1, "F541", "m", "x"), fnd.Finding("b.py", 1, 1, "F541", "m", "y")]
    assert fnd.choose(fs, ["F541"], Counter(), blocked_files={"a.py"}).file == "b.py"
    make_remote(tmp_path, NWO, {"pkg/mod.py": MOD})
    deps, _, client = make_deps(tmp_path)
    for h in (3, 2):
        deps.ledger.append("attempt", NOW - dt.timedelta(hours=h), repo=NWO, outcome="junior_failed", finding={"key": f"x{h}", "file": "pkg/mod.py"})
    runner.run_once(deps, policy(), repos_json(NWO))
    assert deps.ledger.rows("attempt")[-1]["outcome"] == "no_finding" and client.calls == []


def test_a_dry_run_writes_no_memory(tmp_path: Path) -> None:
    make_remote(tmp_path, NWO, {"pkg/mod.py": MOD})
    deps, _, _ = make_deps(tmp_path, dry_run=True)
    runner.run_once(deps, policy(), repos_json(NWO))
    assert deps.ledger.rows("attempt")[0]["dry_run"] is True and deps.memory_rows == []

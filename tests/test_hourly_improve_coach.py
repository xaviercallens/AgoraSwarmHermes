"""The coach of pull requests from other projects, the short-term memory, and the dream window of the hourly loop."""

from __future__ import annotations

import datetime as dt
import json
from pathlib import Path
from typing import Any

import pytest
from hourly_world import NOW, git, make_deps, make_remote, policy

from agora_control.hourly_improve import coach, runner, stm
from agora_control.hourly_improve.policy import PolicyError

NWO = "xaviercallens/other"
OLD = (NOW - dt.timedelta(hours=3)).strftime("%Y-%m-%dT%H:%M:%SZ")
FAKE_KEY = "AKIA" + "ABCDEFGHIJKLMNOP"  # built at run time: not a real key, and the source holds no secret pattern
DIFF = "diff --git a/src/a.py b/src/a.py\n--- a/src/a.py\n+++ b/src/a.py\n@@ -1 +1 @@\n-x = 1\n+x = 2\n"


def view(**over: Any) -> dict[str, Any]:
    base = {"number": 7, "title": "Small fix", "state": "OPEN", "isDraft": False, "headRefOid": "a" * 40, "headRefName": "agora/agy/fix", "baseRefName": "main",
            "createdAt": OLD, "body": "Fix.\n\nagora_task:\n  id: T1\n  auto_merge_eligible: true", "labels": [], "statusCheckRollup": [{"name": "tests", "status": "COMPLETED", "conclusion": "SUCCESS"}],
            "mergeable": "MERGEABLE", "mergeStateStatus": "CLEAN", "author": {"login": "xaviercallens"}, "additions": 1, "deletions": 1,
            "files": [{"path": "src/a.py", "additions": 1, "deletions": 1}]}
    return {**base, **over}


def run(tmp: Path, v: dict[str, Any] | None = None, *, diff: str = DIFF, private: bool = False, pol: Any = None, dry_run: bool = False, items: list | None = None,
        routes: dict | None = None, **kw: Any) -> tuple[dict[str, Any], Any, Any]:
    deps, gh, _ = make_deps(tmp, **kw)
    v = v or view()
    found = json.dumps(items if items is not None else [{"repository": {"nameWithOwner": NWO}, "number": v["number"], "isDraft": v["isDraft"]}])
    gh.routes[("search", "prs")] = (0, found, "")
    gh.routes[("pr", "view")] = (0, json.dumps(v), "")
    gh.routes[("pr", "diff")] = (0, diff, "")
    gh.routes[("repo", "view", NWO, "--json", "isPrivate")] = (0, json.dumps({"isPrivate": private}), "")
    gh.routes[("repo", "view", NWO, "--json", "squashMergeAllowed,mergeCommitAllowed")] = (0, json.dumps({"squashMergeAllowed": True}), "")
    for k, val in (routes or {}).items():
        gh.routes[k] = val
    return coach.coach_once(deps, pol or policy()), deps, gh


def only(out: dict[str, Any]) -> dict[str, Any]:
    assert len(out["decisions"]) == 1
    return out["decisions"][0]


# ---------------------------------------------------------------------------------------------- what the coach refuses, and how it says it
@pytest.mark.parametrize("v, diff, why", [
    (view(files=[{"path": ".github/workflows/ci.yml"}]), DIFF, "structuring files"),
    (view(files=[{"path": "pyproject.toml"}, {"path": "src/a.py"}]), DIFF, "structuring files"),
    (view(files=[{"path": "AGENTS.md"}]), DIFF, "structuring files"),
    (view(files=[{"path": "docs/E_JEPAX_SADL_INTACT_DEC29_PREREGISTRATION.md"}]), DIFF, "structuring files"),
    (view(files=[{"path": "artifacts/experiments/PREREG_E_X.json"}]), DIFF, "structuring files"),
    (view(files=[{"path": "docs/E_X4_AMENDMENT_S2.md"}]), DIFF, "structuring files"),
    (view(files=[{"path": "src/a.py", "additions": 390, "deletions": 20}]), DIFF, "too large"),
    (view(files=[{"path": f"src/f{i}.py"} for i in range(16)]), DIFF, "too large"),
    (view(), DIFF + f"+key = '{FAKE_KEY}'\n", "secret patterns"),
    (view(), DIFF + "+path = '/mnt/disks/disk-1/x'\n", "machine path"),
    (view(statusCheckRollup=[{"name": "tests", "status": "COMPLETED", "conclusion": "FAILURE"}, {"name": "lint", "status": "COMPLETED", "conclusion": "SUCCESS"}]), DIFF, "CI failed: tests"),
    (view(mergeStateStatus="DIRTY"), DIFF, "conflicts"),
    (view(mergeable="CONFLICTING"), DIFF, "conflicts"),
])
def test_changes_are_requested_with_the_rules_and_nothing_is_merged(tmp_path: Path, v: dict, diff: str, why: str) -> None:
    out, deps, gh = run(tmp_path, v, diff=diff)
    d = only(out)
    assert d["verdict"] == "changes" and why in d["reasons"][0] and gh.called("pr", "merge") == []
    body = gh.called("pr", "comment")[0][-1]
    assert "Changes requested by the AgoraSwarmHermes coach" in body and "One concern per pull request" in body and why in body
    assert gh.called("pr", "edit", "7", "-R", NWO, "--add-label", coach.CHANGES_LABEL) and deps.ledger.rows("coach")[0]["verdict"] == "changes"
    assert deps.memory_rows and deps.memory_rows[0][0] == "agora_coach"


def test_one_comment_per_head_and_verdict(tmp_path: Path) -> None:
    v = view(files=[{"path": ".github/x.yml"}])
    _, deps, gh = run(tmp_path, v)
    gh.calls.clear()
    out = coach.coach_once(deps, policy())
    assert only(out)["verdict"] == "changes" and gh.called("pr", "comment") == [] and len(deps.ledger.rows("coach")) == 1


def test_a_private_repository_may_hold_machine_paths_in_its_code(tmp_path: Path) -> None:
    out, _, gh = run(tmp_path, diff=DIFF + "+path = '/mnt/disks/disk-1/x'\n", private=True)
    assert only(out)["verdict"] == "merge" and gh.called("pr", "merge")


def test_a_path_in_the_description_of_a_public_repository_is_removed(tmp_path: Path) -> None:
    v = view(body="Ran on /mnt/disks/disk-1/x and /home/someone/y, mail a@b.com.\nagora_task:\n  id: T")
    out, deps, gh = run(tmp_path, v)
    edit = [c for c in gh.called("pr", "edit") if "--body" in c][0]
    new = edit[edit.index("--body") + 1]
    assert "/mnt/" not in new and "/home/" not in new and "a@b.com" not in new and "<machine path>" in new and only(out)["fixed"]


def test_waits_and_branch_updates(tmp_path: Path) -> None:
    now = dt.datetime(2026, 12, 28, 12, 0, tzinfo=dt.timezone.utc)
    cases = [(view(statusCheckRollup=[{"status": "IN_PROGRESS"}]), "wait", "CI is still running"),
             (view(statusCheckRollup=[], createdAt="2026-12-28T11:55:00Z"), "wait", "no CI reported yet"),
             (view(createdAt="2026-12-28T11:50:00Z"), "wait", "cool-down"),
             (view(mergeStateStatus="BEHIND"), "update_branch", "behind its base")]
    for i, (v, verdict, why) in enumerate(cases):
        out, _, gh = run(tmp_path / str(i), v, now=now)
        d = only(out)
        assert d["verdict"] == verdict and why in d["reasons"][0] and gh.called("pr", "merge") == []
        assert bool(gh.called("pr", "update-branch")) is (verdict == "update_branch")


def test_a_small_green_pull_request_is_merged_at_its_pinned_head(tmp_path: Path) -> None:
    out, deps, gh = run(tmp_path)
    d = only(out)
    assert d["verdict"] == "merge" and d["merged"] is True
    merge = gh.called("pr", "merge")[0]
    assert "--squash" in merge and merge[merge.index("--match-head-commit") + 1] == "a" * 40 and "--admin" not in merge
    assert "Verified and merged" in gh.called("pr", "comment")[0][-1] and deps.ledger.rows("coach_merge")[0]["number"] == 7
    assert [r[2].get("merged") for r in deps.memory_rows if r[2].get("merged")] == [True]


def test_review_only_draft_only_and_the_daily_cap(tmp_path: Path) -> None:
    out, _, gh = run(tmp_path / "a", pol=policy(review_only_repos=[NWO]))
    assert only(out)["verdict"] == "review_only" and gh.called("pr", "merge") == [] and "the owner merges" in gh.called("pr", "comment")[0][-1]
    out, _, gh = run(tmp_path / "b", pol=policy(draft_only_repos=[NWO]))
    assert only(out)["verdict"] == "review_only"
    deps, gh, _ = make_deps(tmp_path / "c")
    deps.ledger.append("coach_merge", NOW, repo="o/r", number=1, head="h", method="--squash")
    gh.routes[("search", "prs")] = (0, json.dumps([{"repository": {"nameWithOwner": NWO}, "number": 7, "isDraft": False}]), "")
    gh.routes[("pr", "view")] = (0, json.dumps(view()), "")
    gh.routes[("pr", "diff")] = (0, DIFF, "")
    out = coach.coach_once(deps, policy(), max_merges_per_day=1)
    assert only(out)["verdict"] == "wait" and "daily cap" in only(out)["reasons"][0]


def test_merge_failures_are_reported(tmp_path: Path) -> None:
    out, deps, _ = run(tmp_path, routes={("pr", "merge"): (1, "", "head moved")})
    assert only(out)["merged"] is False and "head moved" in only(out)["why"] and deps.ledger.rows("coach_merge") == []
    out, _, gh = run(tmp_path / "x", routes={("repo", "view", NWO, "--json", "squashMergeAllowed,mergeCommitAllowed"): (0, "{}", "")})
    assert only(out)["merged"] is False and gh.called("pr", "merge") == []


def test_what_the_coach_leaves_alone(tmp_path: Path) -> None:
    out, _, _ = run(tmp_path / "a", view(isDraft=True))
    assert only(out)["reasons"] == ["draft: waiting for the author"]
    out, _, _ = run(tmp_path / "b", view(body="no contract", labels=[]))
    assert "not asking for review" in only(out)["reasons"][0]
    out, _, _ = run(tmp_path / "c", view(body="no contract", labels=[{"name": coach.REVIEW_LABEL}]))
    assert only(out)["verdict"] == "merge"  # the label alone opts in
    out, _, _ = run(tmp_path / "d", view(state="MERGED"))
    assert "not open" in only(out)["reasons"][0]
    out, _, _ = run(tmp_path / "e", routes={("pr", "view"): (1, "", "gone")})
    assert only(out)["verdict"] == "error"
    deps, gh, _ = make_deps(tmp_path / "f")
    deps.ledger.append("attempt", NOW, repo=NWO, pr_number=7, outcome="draft_pr_opened")
    gh.routes[("search", "prs")] = (0, json.dumps([{"repository": {"nameWithOwner": NWO}, "number": 7, "isDraft": False}]), "")
    assert "hourly loop" in only(coach.coach_once(deps, policy()))["reasons"][0]
    (deps.home / "ops").mkdir()
    (deps.home / "ops" / "PAUSE").write_text("")
    assert "PAUSE" in coach.coach_once(deps, policy())["skipped"]
    out, _, _ = run(tmp_path / "g", items=[])
    assert out["decisions"] == []


def test_dry_run_decides_and_changes_nothing(tmp_path: Path) -> None:
    deps, gh, _ = make_deps(tmp_path)
    gh.routes[("search", "prs")] = (0, json.dumps([{"repository": {"nameWithOwner": NWO}, "number": 7, "isDraft": False}]), "")
    gh.routes[("pr", "view")] = (0, json.dumps(view(body="see /mnt/disks/x\nagora_task:", mergeStateStatus="BEHIND")), "")
    gh.routes[("pr", "diff")] = (0, DIFF, "")
    out = coach.coach_once(deps, policy(), dry_run=True)
    assert only(out)["verdict"] == "update_branch"
    assert [c for c in gh.calls if c[:2] in (("pr", "edit"), ("pr", "comment"), ("pr", "merge"), ("pr", "update-branch"))] == []


# ---------------------------------------------------------------------------------------------- no CI: the coach's own checks
def test_without_ci_documentation_merges_other_code_does_not_and_python_runs_the_sandbox(tmp_path: Path) -> None:
    out, _, _ = run(tmp_path / "a", view(statusCheckRollup=[], files=[{"path": "README.md"}]))
    assert only(out)["verdict"] == "merge" and "documentation only" in only(out)["reasons"][-1]
    out, _, _ = run(tmp_path / "b", view(statusCheckRollup=[], files=[{"path": "src/lib.rs"}]))
    assert only(out)["verdict"] == "changes" and "cannot be verified without CI" in only(out)["reasons"][0]
    # a real branch on a real remote, checked on the coach's own copy
    root = tmp_path / "c"
    root.mkdir()
    bare = make_remote(root, NWO, {"src/a.py": "x = 1\n"})
    work = root / "w"
    git("clone", "-q", str(bare), str(work), cwd=root)
    git("checkout", "-q", "-b", "agora/agy/fix", cwd=work)
    (work / "src/a.py").write_text("x = 2\n", encoding="utf-8")
    git("commit", "-q", "-am", "fix", cwd=work)
    git("push", "-q", "origin", "agora/agy/fix", cwd=work)
    head = git("rev-parse", "HEAD", cwd=work)
    out, _, _ = run(root, view(statusCheckRollup=[], headRefOid=head))
    assert only(out)["verdict"] == "merge" and only(out)["merged"] is True
    out, _, _ = run(root, view(statusCheckRollup=[], headRefOid=head, number=8), checks=[{"name": "py_compile", "status": "failed", "detail": "x"}])
    assert only(out)["verdict"] == "changes" and "checks failed" in only(out)["reasons"][0]
    out, _, _ = run(root, view(statusCheckRollup=[], headRefOid=head, headRefName="no/such-branch", number=9))
    assert "cannot be fetched" in only(out)["reasons"][0]


# ---------------------------------------------------------------------------------------------- pieces
def test_opted_in_clean_body_and_comment(tmp_path: Path) -> None:
    assert coach.opted_in({"labels": [{"name": coach.REVIEW_LABEL}], "body": ""}) and coach.opted_in({"labels": [], "body": "x\nagora_task:\n"})
    assert not coach.opted_in({"labels": None, "body": None})
    home = tmp_path / "me"
    assert coach.clean_body(f"at {home}/x", home) == "at <home>/x"
    assert "<e-mail>" in coach.clean_body("mail a@b.co", home)
    for verdict in ("changes", "merged", "review_only", "owner_merges"):
        assert "The rules it applies" in coach.comment(verdict, ["r"])


def test_short_term_memory_is_scrubbed_and_best_effort() -> None:
    sent: list[Any] = []

    class Client:
        def xadd_turn(self, stream: str, turn: Any) -> str:
            sent.append((stream, turn))
            return "1-0"

    class Down:
        def xadd_turn(self, stream: str, turn: Any) -> str:
            raise RuntimeError("redis down")

    assert stm.record("agora_coach", "o/r#1", {"token": FAKE_KEY, "verdict": "merge"}, client_factory=Client)
    stream, turn = sent[0]
    assert stream == stm.STREAM and turn.harness == "agora_coach" and turn.role == "assistant" and FAKE_KEY not in turn.content and "merge" in turn.content
    assert stm.record("agora_coach", "o/r#1", {"x": 1}, client_factory=Down) is False


def test_the_dream_window_keeps_the_t4_for_the_night_retraining(tmp_path: Path) -> None:
    deps, gh, _ = make_deps(tmp_path, now=dt.datetime(2026, 12, 29, 2, 30, tzinfo=dt.timezone.utc))
    out = runner.run_once(deps, policy(), [])
    assert "dream window 00:00-05:00" in out["reason"] and gh.calls == []
    deps2, _, _ = make_deps(tmp_path / "b", now=dt.datetime(2026, 12, 29, 2, 30, tzinfo=dt.timezone.utc))
    assert "dream window" not in runner.run_once(deps2, policy(dream_hours_utc=[0, 0]), []).get("reason", "")
    for bad in ([5, 0], [0], [0, 25], ["0", 5], [True, 5]):
        with pytest.raises(PolicyError, match="dream_hours_utc"):
            policy(dream_hours_utc=bad)


def test_data_receipts_and_documentation_do_not_make_a_pull_request_large(tmp_path: Path) -> None:
    files = [{"path": "results/out.json", "additions": 5000, "deletions": 0}, {"path": "docs/RESULT.md", "additions": 900, "deletions": 10}, {"path": "src/a.py", "additions": 3, "deletions": 1}]
    out, _, _ = run(tmp_path, view(files=files))
    assert only(out)["verdict"] == "merge" and only(out)["size"] == {"code_lines": 4, "code_files": 1, "files": 3}


def test_the_comments_of_one_pass_are_capped(tmp_path: Path) -> None:
    deps, gh, _ = make_deps(tmp_path)
    items = [{"repository": {"nameWithOwner": NWO}, "number": n, "isDraft": False} for n in range(1, 8)]
    gh.routes[("search", "prs")] = (0, json.dumps(items), "")
    gh.routes[("pr", "view")] = (0, json.dumps(view(files=[{"path": ".github/x.yml", "additions": 1, "deletions": 0}])), "")
    gh.routes[("pr", "diff")] = (0, DIFF, "")
    out = coach.coach_once(deps, policy())
    assert len(gh.called("pr", "comment")) == coach.MAX_NEW_COMMENTS and sum("deferred" in d for d in out["decisions"]) == 7 - coach.MAX_NEW_COMMENTS
    gh.calls.clear()
    coach.coach_once(deps, policy())  # the deferred ones get their comment at the next pass
    assert len(gh.called("pr", "comment")) == 7 - coach.MAX_NEW_COMMENTS


def test_a_dry_run_of_the_coach_leaves_the_pull_request_new_for_the_live_pass(tmp_path: Path) -> None:
    deps, gh, _ = make_deps(tmp_path)
    gh.routes[("search", "prs")] = (0, json.dumps([{"repository": {"nameWithOwner": NWO}, "number": 7, "isDraft": False}]), "")
    gh.routes[("pr", "view")] = (0, json.dumps(view(files=[{"path": ".github/x.yml", "additions": 1, "deletions": 0}])), "")
    gh.routes[("pr", "diff")] = (0, DIFF, "")
    coach.coach_once(deps, policy(), dry_run=True)
    assert deps.ledger.rows("coach") == [] and deps.memory_rows == [] and gh.called("pr", "comment") == []
    coach.coach_once(deps, policy())
    assert len(gh.called("pr", "comment")) == 1


def test_code_named_protocol_is_not_a_pre_registration() -> None:
    assert not coach.STRUCTURAL.search("src/amcp/protocol.py") and coach.STRUCTURAL.search("docs/E_X_PROTOCOL.md")


def test_when_the_policy_ignores_ci_the_coach_decides_on_its_own_checks(tmp_path: Path) -> None:
    red = view(statusCheckRollup=[{"name": "t", "status": "COMPLETED", "conclusion": "FAILURE"}], files=[{"path": "README.md", "additions": 1, "deletions": 0}])
    out, _, _ = run(tmp_path / "a", red, pol=policy(ignore_ci=True))
    assert only(out)["verdict"] == "merge" and only(out)["ci"] == "none" and "not considered" in only(out)["reasons"][0]
    out, _, _ = run(tmp_path / "b", red)
    assert only(out)["verdict"] == "changes"
    with pytest.raises(PolicyError, match="ignore_ci"):
        policy(ignore_ci="yes")


def test_public_only_leaves_private_repositories_out_of_the_loop(tmp_path: Path) -> None:
    from hourly_world import repo_row

    led = runner.Ledger(tmp_path / "s")
    rows = [repo_row("xaviercallens/pub", isPrivate=False), repo_row("xaviercallens/priv", isPrivate=True)]
    assert [r["nameWithOwner"] for r in runner.candidate_repos(rows, policy(public_only=True), led, [], NOW)] == ["xaviercallens/pub"]
    assert len(runner.candidate_repos(rows, policy(), led, [], NOW)) == 2


# ---------------------------------------------------------------------------------------------- the marker of the contract (DualScale-OptDL #49 and #53, 30 Dec 2026)
@pytest.mark.parametrize("marker", ["  auto_merge_eligible: false", "  auto_merge_eligible: false  # the owner merges", "", "  auto_merge_eligible: maybe", "  auto_merge_eligible:",
                                    "  auto_merge_eligible: true\n  auto_merge_eligible: false", "  auto_merge_eligible: false\r"])
def test_a_contract_that_is_not_eligible_is_verified_and_left_to_the_owner(tmp_path: Path, marker: str) -> None:
    out, deps, gh = run(tmp_path, view(body=f"Fix.\n\nagora_task:\n  id: T1\n{marker}\n"))
    assert only(out)["verdict"] == "owner_merges" and gh.called("pr", "merge") == [] and deps.ledger.rows("coach_merge") == []
    assert "the owner merges" in gh.called("pr", "comment")[0][-1] and gh.called("pr", "edit") == []
    gh.calls.clear()
    coach.coach_once(deps, policy())
    assert gh.called("pr", "comment") == [] and gh.called("pr", "merge") == []  # said once per head


def test_the_marker_does_not_hide_what_is_wrong_and_true_still_merges(tmp_path: Path) -> None:
    body = "agora_task:\n  id: T1\n  auto_merge_eligible: false"
    out, _, _ = run(tmp_path / "a", view(body=body, files=[{"path": ".github/x.yml"}]))
    assert only(out)["verdict"] == "changes"
    out, _, _ = run(tmp_path / "b", view(body="agora_task:\r\n  auto_merge_eligible: True # asked\r\n"))
    assert only(out)["verdict"] == "merge"
    out, _, _ = run(tmp_path / "c", view(body=body, labels=[{"name": coach.REVIEW_LABEL}]))
    assert only(out)["verdict"] == "owner_merges"  # the label asks for a review, it does not lift the marker


@pytest.mark.parametrize("body", [
    "```yaml\nagora_task:\n  id: T1\n```\nNote: never set\nauto_merge_eligible: true",  # the marker is only in the prose
    "agora_task:\n  id: T1\n  notes: |\n    auto_merge_eligible: true",
    "agora_task:\n  id: T1\n  nested:\n    auto_merge_eligible: true",
    "```yaml\nagora_task:\n  auto_merge_eligible : false\n```\nauto_merge_eligible: true",
    "agora_task:\n  auto_merge_eligible: true#not_a_comment",
    "agora_task:\n  auto_merge_eligible: 'true'",
    "agora_task:\n  auto_merge_eligible: true\n  auto_merge_eligible: true",
    "agora_task:\n  auto_merge_eligible: true\n\nagora_task:\n  id: T2",  # two contracts
    "agora_task:\n  auto_merge_eligible: true\n\nThe owner says auto_merge_eligible: false",
    "agora_task: {auto_merge_eligible: true}",
    "agora_task:\n  - auto_merge_eligible: true",
    "agora_task:\n  auto_merge_eligible: true\n  id: [",  # not YAML
    "agora_task:",
    "agora_task : \n  id: T1",
    '"agora_task": {"auto_merge_eligible": false}',
    "No contract here.\n\nauto_merge_eligible: false",
])
def test_only_a_clear_true_inside_the_contract_lets_the_coach_merge(body: str) -> None:
    assert coach.owner_must_merge({"body": body})


@pytest.mark.parametrize("body", [
    "Fix.\n\n```yaml\nagora_task:\n  id: T1\n\n  auto_merge_eligible: true  # asked\n```\nSays auto_merge_eligible: true.",
    "agora_task:\n  notes: |\n    free text\n  auto_merge_eligible: true\nMore prose.",
    "No contract here.", None,
])
def test_a_clear_contract_or_none_leaves_the_coach_free(body: str | None) -> None:
    assert not coach.owner_must_merge({"body": body})


# ---------------------------------------------------------------------------------------------- Lean proofs kept in a .txt file
LEAN_TXT = "diff --git a/k.txt b/k.txt\n--- /dev/null\n+++ b/k.txt\n@@ -0,0 +1,2 @@\n+@[simp] theorem Foo.bar (n : Nat) : n = n := by\n+  rfl\n"


@pytest.mark.parametrize("diff", [LEAN_TXT, "diff --git a/K.lean b/k.txt\nsimilarity index 100%\nrename from K.lean\nrename to k.txt\n"])
def test_lean_in_a_text_file_counts_as_code_and_is_not_verified_by_python_tests(tmp_path: Path, diff: str) -> None:
    v = view(files=[{"path": "k.txt", "additions": 231, "deletions": 0}, {"path": "src/a.py", "additions": 341, "deletions": 0}])
    out, _, gh = run(tmp_path / "a", v, diff=diff)
    assert only(out)["verdict"] == "changes" and "572 changed lines of code in 2 code files" in only(out)["reasons"][0] and gh.called("pr", "merge") == []
    out, _, _ = run(tmp_path / "b", view(statusCheckRollup=[], files=[{"path": "k.txt", "additions": 2, "deletions": 0}]), diff=diff)
    assert only(out)["verdict"] == "changes" and "Lean proofs in text files" in only(out)["reasons"][0]


def test_ordinary_text_is_not_taken_for_lean(tmp_path: Path) -> None:
    text = "diff --git a/n.txt b/n.txt\n--- /dev/null\n+++ b/n.txt\n@@ -0,0 +1,2 @@\n+theorem 3 says that the bound holds\n+++ b/fake.txt\n"
    assert coach.lean_in_text(text) == set() and coach.lean_in_text(LEAN_TXT.replace("k.txt", "k.md")) == set()
    out, _, _ = run(tmp_path, view(statusCheckRollup=[], files=[{"path": "n.txt", "additions": 2, "deletions": 0}]), diff=text)
    assert only(out)["verdict"] == "merge"


def txt(*lines: str, name: str = "b/k.txt", heading: str = "") -> str:
    return f"diff --git a/k.txt b/k.txt\n--- /dev/null\n+++ {name}\n@@ -1,3 +1,9 @@ {heading}\n" + "\n".join(lines) + "\n"


@pytest.mark.parametrize("lines", [
    ["+theorem Foo.bar", "+  (n : Nat) : n = n := by"],
    ["+theorem", "+  foo : True := trivial"],
    ["+@[simp] @[inline] theorem foo : True := by"],
    ["+scoped theorem foo : True := by"],
    ["+open Nat in", "+protected noncomputable def foo : Nat := 1"],
    ["+open Nat in theorem foo : True := trivial"],
    ["+/-- doc -/ theorem foo : True := trivial"],
    ["+theorem foo ⦃n : Nat⦄ : n = n := rfl"],
    ["+example (n : Nat) : n = n := rfl"],
    ["+example : 1 = 1 := rfl"],
    ["+axiom cheat : False"],
    ["+axiom cheat", "+  : False"],
    ["+instance : Inhabited Foo where", "+  default := ⟨0⟩"],
    ["+structure Foo where", "+  n : Nat"],
    ["+inductive Foo where", "+  | a"],
    ["+theorem foo : ∀ n, P n", "+  | 0 => p0"],
    ["+import Mathlib.Data.Nat.Basic"],
    [" theorem foo : 1 = 2 := by", "-  simp", "+  sorry"],  # an edit inside an old proof
    ["+  sorry"],
])
def test_every_form_of_lean_declaration_in_a_text_file_is_seen(lines: list[str]) -> None:
    assert coach.lean_in_text(txt(*lines)) == {"k.txt"}


def test_the_heading_of_the_hunk_shows_the_proof_that_is_edited() -> None:
    assert coach.lean_in_text(txt("   have h := foo", "+  exact h", heading="theorem foo : 1 = 1 := by")) == {"k.txt"}
    assert coach.lean_in_text(txt("   more text", "+  and more", heading="theorem 3 is recalled here")) == set()


@pytest.mark.parametrize("lines", [
    ["+theorem 3: the bound holds"], ["+lemma 1 (see above) is cited"], ["+theorem Foo is proved in the paper (see above)."],
    ["+instance of the class that fails", "+", "+x := 3"], ["+example: run the script twice"], ["+axiom 2: every set"],
    ["-theorem foo : True := trivial"], ["+sorry for the delay"], ["+definition := x"],
])
def test_prose_in_a_text_file_is_not_lean(lines: list[str]) -> None:
    assert coach.lean_in_text(txt(*lines)) == set()


@pytest.mark.parametrize(("name", "path"), [("b/K.TXT", "K.TXT"), ('"b/my proof.txt"', "my proof.txt"), ("b/my proof.txt\t", "my proof.txt"), ('"b/\\303\\251.txt"', "é.txt"), ('"b/é\\".txt"', 'é".txt')])
def test_unusual_names_are_read_as_github_lists_them(name: str, path: str) -> None:
    assert coach.lean_in_text(txt("+axiom cheat : False", name=name)) == {path}


@pytest.mark.parametrize("target", ["k.md", "k.rst", "k.tex", "K.TXT", "k.lean.bak", "k"])
def test_a_lean_file_renamed_to_anything_else_stays_code(target: str) -> None:
    diff = "diff --git a/K b/k\nsimilarity index 100%\nrename from {}\nrename to {}\n"
    assert coach.lean_in_text(diff.format("K.lean", target)) == {target}
    assert coach.lean_in_text(diff.format("K.lean", "L.lean")) == set() == coach.lean_in_text(diff.format("k.md", target))


def test_a_line_of_the_file_cannot_pass_for_a_diff_header() -> None:
    assert coach.lean_in_text(txt("+a\x0cdiff --git a/x b/x", "+axiom cheat : False\r")) == {"k.txt"}
    two = txt("+axiom cheat : False") + "diff --git a/n.txt b/n.txt\n--- a/n.txt\n+++ b/n.txt\n@@ -1 +1 @@\n+plain\n@@ -9 +9 @@\n+text\n"
    assert coach.lean_in_text(two) == {"k.txt"}

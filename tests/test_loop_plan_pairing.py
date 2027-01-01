"""`task_type`, `review_dir` and the advisory verification block of `agora-ctl loop plan`."""

from __future__ import annotations

from dataclasses import asdict, fields, replace
import inspect
import json
from pathlib import Path

import pytest

from agora_control import cli
from agora_control.cli import main as cli_main
from agora_control.goals import load_goal_register
from agora_control.ladder.pairing import TASK_TYPES
from agora_control.loops.pr_swarm_loop import PRTaskContract, parse_pr_task_contract, plan_pr_dispatch
from agora_control.routing import VERIFICATION_LEVELS

BASE = "agora_task:\n  id: T1\n  goal_id: G6\n  repo: owner/repo\n"
REPO_ROOT = Path(__file__).resolve().parents[1]


def body(extra: str = "") -> str:
    return f"```yaml\n{BASE}{extra}```\n"


def event(kind: str, lot: str, utc: str, repo: str = "owner/repo") -> str:
    return json.dumps({"kind": kind, "utc": utc, "data": {"repo": repo, "lot_id": lot}})


def request(lot: str, second: int, repo: str = "owner/repo") -> str:
    return event("review_request", lot, f"2027-01-01T00:00:{second:02d}Z", repo)


def verdict(lot: str, second: int, repo: str = "owner/repo") -> str:
    return event("review_verdict", lot, f"2027-01-01T00:01:{second:02d}Z", repo)


@pytest.fixture
def plan(tmp_path: Path, capsys):
    """Run `loop plan` on a PR body; return (exit code, parsed JSON)."""
    (tmp_path / "repo").symlink_to(REPO_ROOT)

    def run(text: str, *extra: str, ledger: str | None = None) -> tuple[int, dict]:
        pr = tmp_path / "pr.md"
        pr.write_text(text, encoding="utf-8")
        args = ["--control-root", str(tmp_path), "loop", "plan", "--pr-body", str(pr), "--worktrees-root", str(tmp_path / "wt"), *extra]
        if ledger is not None:
            path = tmp_path / "ledger.jsonl"
            path.write_text(ledger, encoding="utf-8")
            args += ["--review-ledger", str(path)]
        code = cli_main(args)
        return code, json.loads(capsys.readouterr().out)

    run.tmp = tmp_path  # type: ignore[attr-defined]
    return run


CARD = "  verification_kind: review\n  task_type: literature\n  review_dir: reviews/t1\n"


# --- the contract -----------------------------------------------------------------------------------------


def test_defaults_are_pinned():
    defaults = {f.name: f.default for f in fields(PRTaskContract)}
    assert defaults["task_type"] is None and defaults["review_dir"] is None and defaults["verification_kind"] is None
    assert inspect.signature(cli._verification_block).parameters["ledger"].default is inspect.Parameter.empty


def test_absent_fields_are_none():
    contract = parse_pr_task_contract(body())
    assert (contract.task_type, contract.review_dir) == (None, None)
    contract = parse_pr_task_contract(body("  verification_kind: exact\n"))
    assert (contract.task_type, contract.review_dir) == (None, None)


@pytest.mark.parametrize("task_type", TASK_TYPES)
def test_every_task_type_is_accepted(task_type):
    contract = parse_pr_task_contract(body(f"  verification_kind: review\n  task_type: {task_type}\n"))
    assert contract.task_type == task_type and contract.review_dir is None


@pytest.mark.parametrize("value", ["vote", "Literature", "'literature '", "''", "null", "~", "1", "true", "[literature]", "{a: 1}", "[]"])
def test_unknown_or_malformed_task_type_is_refused(value):
    with pytest.raises(ValueError, match="task_type"):
        parse_pr_task_contract(body(f"  verification_kind: review\n  task_type: {value}\n"))


def test_empty_task_type_value_is_refused_not_ignored():
    with pytest.raises(ValueError, match="task_type"):
        parse_pr_task_contract(body("  verification_kind: review\n  task_type:\n"))


@pytest.mark.parametrize("value", ["reviews/t1", "reviews//t1/", "a", "./a/b", "docs/reviews.d", "'a b'"])
def test_review_dir_accepts_a_relative_directory_and_keeps_it_as_written(value):
    contract = parse_pr_task_contract(body(f"  verification_kind: review\n  review_dir: {value}\n"))
    assert contract.review_dir == value.strip("'")


@pytest.mark.parametrize(
    "value",
    ["/abs", "'/'", "..", "a/../b", "../a", ".git", "a/.GIT/b", "~root", "a/~x", "-x", "a/-x", "'a:b'", "'C:/x'", "'a/ b'", "'a /b'", "\"a\\nb\"", "''", "'   '", "null", "3", "[a]", "{a: b}", "true", "'.'"],
)
def test_bad_review_dir_is_refused(value):
    with pytest.raises(ValueError, match="review_dir"):
        parse_pr_task_contract(body(f"  verification_kind: review\n  review_dir: {value}\n"))


def test_review_dir_with_a_backslash_is_read_as_a_path_like_the_pairing_does():
    with pytest.raises(ValueError, match="review_dir"):
        parse_pr_task_contract(body("  verification_kind: review\n  review_dir: '..\\\\x'\n"))


@pytest.mark.parametrize("extra", ["  task_type: literature\n", "  review_dir: reviews/t1\n", "  task_type: literature\n  review_dir: reviews/t1\n"])
def test_task_type_or_review_dir_without_verification_kind_is_refused(extra):
    with pytest.raises(ValueError, match="need verification_kind"):
        parse_pr_task_contract(body(extra))


def test_a_bad_value_without_verification_kind_names_the_bad_value_first():
    with pytest.raises(ValueError, match="task_type"):
        parse_pr_task_contract(body("  task_type: nope\n"))


def test_the_three_fields_together_and_other_fields_still_parse():
    contract = parse_pr_task_contract(body(CARD + "  touched_paths: [docs/a.md]\n"))
    assert (contract.verification_kind, contract.task_type, contract.review_dir) == ("review", "literature", "reviews/t1")
    assert contract.touched_paths == ("docs/a.md",)


# --- the advisory block -----------------------------------------------------------------------------------


def test_no_verification_kind_means_no_block_and_unchanged_keys(plan):
    code, out = plan(body())
    assert code == 0
    assert set(out) == {"contract", "plan"}
    assert out["plan"]["accepted"] is True
    assert out["contract"]["task_type"] is None and out["contract"]["review_dir"] is None


@pytest.mark.parametrize(
    "ledger", ["not json at all\n", '{"kind": "review_request", "utc": "2027-01-01T00:00:00Z"}\n']
)
def test_a_bad_ledger_is_exit_2_without_verification_kind_too(plan, ledger):
    code, out = plan(body(), ledger=ledger)
    assert code == 2 and out["accepted"] is False and out["reason"].startswith("invalid review ledger: ")
    assert "contract" not in out


def test_a_missing_ledger_is_exit_2_without_verification_kind(plan):
    code, out = plan(body(), "--review-ledger", str(plan.tmp / "nowhere.jsonl"))
    assert code == 2 and "ledger not found" in out["reason"]


def test_control_a_good_ledger_without_verification_kind_adds_no_block(plan):
    code, out = plan(body(), ledger=request("a", 1) + "\n" + request("b", 2) + "\n")
    assert code == 0 and set(out) == {"contract", "plan"}


@pytest.mark.parametrize("kind", sorted(VERIFICATION_LEVELS))
def test_kind_alone_gives_levels_and_no_pairing(plan, kind):
    code, out = plan(body(f"  verification_kind: {kind}\n"))
    assert code == 0
    block = out["verification"]
    assert block == {
        "verification_kind": kind,
        "levels_required": list(VERIFICATION_LEVELS[kind]),
        "review_ledger": None,
        "ledger_orphan_verdicts": None,
        "pending_reviews": 0,
        "queued": False,
        "pairing": None,
    }


def test_task_type_without_review_dir_gives_no_pairing(plan):
    _, out = plan(body("  verification_kind: review\n  task_type: literature\n"))
    assert out["verification"]["pairing"] is None and "pairing_error" not in out["verification"]


def test_full_card_without_ledger(plan):
    code, out = plan(body(CARD))
    assert code == 0 and out["plan"]["accepted"] is True
    block = out["verification"]
    assert block["review_ledger"] is None and block["pending_reviews"] == 0 and block["queued"] is False
    pair = block["pairing"]
    assert pair["producers"] == ["agy"] and isinstance(pair["producers"], list)
    assert (pair["verifier"], pair["verifier_family"], pair["review_dir"]) == ("claude", "anthropic", "reviews/t1")
    assert (pair["blind_pack_required"], pair["canary_required"], pair["queued"], pair["human_review_after"]) == (True, True, False, False)
    assert block["levels_required"] == [3]


def test_pairing_is_exactly_plan_pair_with_lists(plan):
    from agora_control.ladder.pairing import TaskCard, plan_pair

    _, out = plan(body("  verification_kind: exact\n  task_type: lean_proof\n  review_dir: reviews//t1/\n"))
    expected = json.loads(json.dumps(asdict(plan_pair(TaskCard("lean_proof", "exact", "owner/repo", "reviews/t1"), 0))))
    assert out["verification"]["pairing"] == expected
    assert expected["producers"] == ["tactic_battery", "local_prover", "agy", "claude"]
    assert expected["review_dir"] == "reviews/t1"  # normalised by the pairing


def test_human_review_after(plan):
    _, out = plan(body("  verification_kind: human\n  task_type: hand_proof\n  review_dir: r\n"))
    assert out["verification"]["pairing"]["human_review_after"] is True
    assert out["verification"]["levels_required"] == [3, 4]


def test_ledger_with_a_full_queue_is_shown_queued_and_changes_nothing_else(plan):
    baseline_code, baseline = plan(body(CARD))
    ledger = request("a", 1) + "\n" + request("b", 2) + "\n"
    code, out = plan(body(CARD), ledger=ledger)
    assert code == baseline_code == 0
    assert out["plan"] == baseline["plan"] and out["contract"] == baseline["contract"]
    assert out["plan"]["accepted"] is True
    block = out["verification"]
    assert block["queued"] is True and block["pending_reviews"] == 2
    assert block["pairing"]["queued"] is True and block["pairing"]["producers"] == []
    assert block["review_ledger"] == str(plan.tmp / "ledger.jsonl")  # type: ignore[attr-defined]
    assert set(out) == {"contract", "plan", "verification"}


def test_one_waiting_lot_does_not_fill_the_queue(plan):
    _, out = plan(body(CARD), ledger=request("a", 1) + "\n" + request("b", 2) + "\n" + verdict("b", 3) + "\n")
    assert out["verification"]["pending_reviews"] == 1 and out["verification"]["queued"] is False
    assert out["verification"]["pairing"]["producers"] == ["agy"]


def test_lots_of_another_repository_do_not_count(plan):
    other = request("a", 1, "owner/other") + "\n" + request("b", 2, "owner/other") + "\n" + request("c", 3, "x/y") + "\n"
    _, out = plan(body(CARD), ledger=other)
    assert out["verification"]["pending_reviews"] == 0 and out["verification"]["queued"] is False


def test_an_empty_ledger_is_a_ledger_with_nothing_pending(plan):
    code, out = plan(body(CARD), ledger="")
    assert code == 0 and out["verification"]["pending_reviews"] == 0
    assert out["verification"]["review_ledger"] is not None


def test_queue_is_shown_even_without_a_pairing(plan):
    _, out = plan(body("  verification_kind: review\n"), ledger=request("a", 1) + "\n" + request("b", 2) + "\n")
    assert out["verification"]["queued"] is True and out["verification"]["pairing"] is None


def test_final_audit_needs_the_producer_family_so_it_has_no_pairing_only_the_queue_count(plan):
    ledger = request("a", 1) + "\n" + request("b", 2) + "\n"
    code, out = plan(body("  verification_kind: review\n  task_type: final_audit\n  review_dir: r\n"), ledger=ledger)
    assert code == 0
    block = out["verification"]
    assert block["pairing"] is None and "final_audit" in block["pairing_error"]
    assert block["queued"] is False and block["pending_reviews"] == 2  # a final audit is never queued
    _, other = plan(body("  verification_kind: review\n  task_type: literature\n  review_dir: r\n"), ledger=ledger)
    assert other["verification"]["queued"] is True


def test_final_audit_is_not_queued_even_when_the_lots_cannot_be_counted(plan):
    text = body("  verification_kind: review\n  task_type: final_audit\n").replace("owner/repo", "a b")
    _, out = plan(text, ledger=request("a", 1) + "\n")
    assert out["verification"]["queued"] is False and out["verification"]["pending_reviews"] is None


@pytest.mark.parametrize(
    "card",
    [
        "  verification_kind: exact\n  task_type: recompute\n  review_dir: r\n",
        "  verification_kind: recompute\n  task_type: specification\n  review_dir: r\n",
        "  verification_kind: review\n  task_type: lean_proof\n  review_dir: r\n",
    ],
)
def test_a_card_that_cannot_be_paired_is_reported_and_never_fails_the_plan(plan, card):
    baseline_code, baseline = plan(body())
    code, out = plan(body(card))
    assert code == baseline_code == 0
    assert out["plan"] == baseline["plan"]
    assert out["verification"]["pairing"] is None
    assert out["verification"]["pairing_error"]


def test_a_repository_name_the_pairing_refuses_is_reported_without_a_ledger(plan):
    text = body(CARD).replace("owner/repo", "a b")
    code, out = plan(text)
    assert code == 0 and out["verification"]["pairing"] is None and out["verification"]["pairing_error"]


@pytest.mark.parametrize("extra", [CARD, "  verification_kind: review\n"])
def test_a_repository_name_the_ledger_cannot_count_is_reported_and_keeps_the_exit_code(plan, extra):
    text = body(extra).replace("owner/repo", "a b")
    baseline_code, baseline = plan(text)
    code, out = plan(text, ledger=request("a", 1, "owner/repo") + "\n")  # a perfectly good ledger
    assert code == baseline_code == 0 and out["plan"] == baseline["plan"]
    block = out["verification"]
    assert block["pending_reviews"] is None and block["queued"] is None and block["pairing"] is None
    assert "repo" in block["pending_error"] and block["ledger_orphan_verdicts"] == 0
    assert "pending_error" not in baseline["verification"]


def test_a_rejected_plan_keeps_exit_1_and_still_carries_the_advisory_block(plan):
    text = body(CARD).replace("goal_id: G6", "goal_id: G99")
    code, out = plan(text, ledger=request("a", 1) + "\n" + request("b", 2) + "\n")
    assert code == 1 and out["plan"]["accepted"] is False
    assert out["verification"]["queued"] is True


@pytest.mark.parametrize("touch", ["", "  touched_paths: [lean4/HiveMindSpec.lean]\n", "  touched_paths: [.github/workflows/x.yml]\n"])
@pytest.mark.parametrize("ledger", [None, "", request("a", 1) + "\n" + request("b", 2) + "\n"])
def test_the_block_never_changes_plan_or_exit_code(plan, touch, ledger):
    baseline_code, baseline = plan(body(touch))
    code, out = plan(body(touch + CARD), ledger=ledger)
    assert code == baseline_code
    assert out["plan"] == baseline["plan"]
    new = ("verification_kind", "task_type", "review_dir")
    assert {k: v for k, v in out["contract"].items() if k not in new} == {k: v for k, v in baseline["contract"].items() if k not in new}


# --- ledger errors ---------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "ledger",
    [
        "not json\n",
        request("a", 1) + "\n{broken\n",
        "[1, 2]\n",
        '{"kind": "review_request", "kind": "review_verdict"}\n',
        '{"a": NaN}\n',
        '{"a": 1e999}\n',
        request("a", 1) + "\n\n",  # an empty line is a bad line
    ],
)
def test_malformed_ledger_is_exit_2_with_the_error_in_the_json(plan, ledger, capsys):
    code, out = plan(body(CARD), ledger=ledger)
    assert code == 2
    assert out["accepted"] is False and out["reason"].startswith("invalid review ledger: ")
    assert "ledger line" in out["reason"]
    assert "contract" not in out and "verification" not in out


def test_missing_ledger_is_exit_2(plan):
    code, out = plan(body(CARD), "--review-ledger", str(plan.tmp / "nowhere.jsonl"))  # type: ignore[attr-defined]
    assert code == 2 and "ledger not found" in out["reason"]


def test_a_directory_as_ledger_is_exit_2(plan):
    code, out = plan(body(CARD), "--review-ledger", str(plan.tmp))  # type: ignore[attr-defined]
    assert code == 2 and "cannot read ledger" in out["reason"]


def test_a_ledger_error_wins_over_a_rejected_plan(plan):
    code, out = plan(body(CARD).replace("goal_id: G6", "goal_id: G99"), ledger="not json\n")
    assert code == 2 and out["accepted"] is False


def test_control_a_good_ledger_is_not_an_error(plan):
    code, out = plan(body(CARD), ledger=request("a", 1) + "\n")
    assert code == 0 and "reason" not in out


@pytest.mark.parametrize(
    "line",
    [
        '{"kind": "review_request", "utc": "2027-13-01T00:00:00Z", "data": {"repo": "owner/repo", "lot_id": "a"}}',
        '{"kind": "review_request", "utc": "2027-01-01T00:00:00Z", "data": {"lot_id": "a"}}',
        '{"kind": "review_request", "utc": "2027-01-01T00:00:00Z"}',
        '{"kind": "Review_Request", "utc": "2027-01-01T00:00:00Z", "data": {"repo": "owner/repo", "lot_id": "a"}}',
        '{"kind": " review_request", "utc": "2027-01-01T00:00:00Z", "data": {"repo": "owner/repo", "lot_id": "a"}}',
        '{"utc": "2027-01-01T00:00:00Z", "data": {"repo": "owner/repo", "lot_id": "a"}}',
    ],
)
def test_a_valid_json_line_that_is_a_broken_request_is_exit_2_not_an_emptier_queue(plan, line):
    code, out = plan(body(CARD), ledger=request("a", 1) + "\n" + line + "\n")
    assert code == 2 and out["accepted"] is False
    assert out["reason"].startswith("invalid review ledger: ") and "malformed review request" in out["reason"]


def test_orphan_verdicts_are_counted_in_the_block_like_ladder_capacity_does(plan):
    code, out = plan(body(CARD), ledger=verdict("ghost", 1) + "\n" + request("a", 2) + "\n")
    assert code == 0
    assert out["verification"]["ledger_orphan_verdicts"] == 1 and out["verification"]["pending_reviews"] == 1


def test_control_other_kinds_are_ignored_not_malformed(plan):
    note = '{"kind": "note", "utc": "not a date", "data": 1}'
    code, out = plan(body(CARD), ledger=note + "\n" + request("a", 1) + "\n")
    assert code == 0 and out["verification"]["pending_reviews"] == 1 and out["verification"]["ledger_orphan_verdicts"] == 0


def test_without_a_ledger_the_orphan_count_is_null(plan):
    _, out = plan(body(CARD))
    assert out["verification"]["ledger_orphan_verdicts"] is None


# --- the contract through the command ---------------------------------------------------------------------


def test_the_command_refuses_a_task_type_without_verification_kind(plan):
    code, out = plan(body("  task_type: literature\n"))
    assert code == 2 and "need verification_kind" in out["reason"]


def test_the_command_refuses_a_bad_review_dir(plan):
    code, out = plan(body("  verification_kind: review\n  review_dir: /etc\n"))
    assert code == 2 and "review_dir" in out["reason"]


def test_the_contract_block_reports_the_two_new_fields(plan):
    _, out = plan(body(CARD))
    assert out["contract"]["task_type"] == "literature" and out["contract"]["review_dir"] == "reviews/t1"


# --- YAML errors, duplicate keys and misspelt fields -------------------------------------------------------


@pytest.mark.parametrize("extra", ["  touched_paths: [a\n", "  domain: 'open\n", "\tdomain: x\n", "  ? [a]\n  : b\n", "---\na: 1\n"])
def test_invalid_yaml_is_a_value_error_and_exit_2(plan, extra):
    with pytest.raises(ValueError, match="invalid YAML"):
        parse_pr_task_contract(body(extra))
    code, out = plan(body(extra))
    assert code == 2 and out["accepted"] is False and "invalid YAML" in out["reason"]


@pytest.mark.parametrize(
    "text",
    [
        body("  id: T2\n"),
        body("  touched_paths: [agora-wiki/raw/x]\n  touched_paths: []\n"),
        body().replace("```yaml\n", "```yaml\nagora_task: {id: T0, repo: a/b}\n"),
        body("  t4_job: {n: 1, n: 2}\n"),
        body("  <<: {domain: a}\n  <<: {domain: b}\n"),
    ],
)
def test_duplicate_keys_are_refused(plan, text):
    with pytest.raises(ValueError, match="duplicate key"):
        parse_pr_task_contract(text)
    code, out = plan(text)
    assert code == 2 and "duplicate key" in out["reason"]


def test_control_a_merge_key_may_be_overridden_and_an_alias_reused():
    text = (
        "shared: &s {domain: general_code, t4_job: x}\n"
        "mid: &m {<<: *s, domain: lean}\n"
        f"{BASE}  <<: *m\n  domain: docs\nagain: *m\n"
    )
    assert parse_pr_task_contract(text).domain == "docs"


def test_the_loader_stays_a_safe_loader():
    with pytest.raises(ValueError, match="invalid YAML"):
        parse_pr_task_contract(body("  domain: !!python/name:os.system\n"))


@pytest.mark.parametrize(
    ("wrong", "right"),
    [
        ("task-type", "task_type"),
        ("tasktype", "task_type"),
        ("review-dir", "review_dir"),
        ("reviewdir", "review_dir"),
        ("verification-kind", "verification_kind"),
        ("verificationkind", "verification_kind"),
    ],
)
def test_a_misspelt_optional_field_is_refused_and_the_right_name_given(plan, wrong, right):
    # With task_type present too: the misspelling is named, not the missing verification_kind.
    extra = f"  {wrong}: x\n" + ("  task_type: literature\n" if right == "verification_kind" else "")
    with pytest.raises(ValueError, match=f"'{wrong}'.*'{right}'"):
        parse_pr_task_contract(body(extra))
    code, out = plan(body(extra))
    assert code == 2 and right in out["reason"]


def test_control_other_unknown_keys_are_still_accepted(plan):
    code, out = plan(body("  t4_job: nightly\n  Task-Type: x\n  task_types: y\n"))
    assert code == 0 and out["plan"]["accepted"] is True


# --- the path firewall also covers review_dir (Rule R-82) --------------------------------------------------


@pytest.mark.parametrize(
    "value",
    ["agora-wiki/raw", "agora-wiki/raw/x", ".claude/settings.json", "corpus/manifest.json", "agora-wiki//raw", "'agora-wiki\\\\\\\\raw'", "'agora-wiki\\raw'"],
)
def test_a_protected_review_dir_rejects_the_plan(plan, value):
    code, out = plan(body(f"  verification_kind: review\n  review_dir: {value}\n"))
    assert code == 1 and out["plan"]["accepted"] is False
    assert "Rule R-82" in out["plan"]["reason"] and out["plan"]["command_preview"] == ""
    assert out["plan"]["worktree_dir"] is None and out["plan"]["requires_human_merge"] is True


def test_control_an_ordinary_review_dir_is_accepted(plan):
    code, out = plan(body("  verification_kind: review\n  review_dir: reviews/t1\n  touched_paths: [docs/a.md]\n"))
    assert code == 0 and out["plan"]["accepted"] is True


@pytest.mark.parametrize("value", [3, b"reviews", "", "/abs"])
def test_a_bad_review_dir_of_a_hand_built_contract_is_a_value_error(value, tmp_path):
    contract = replace(parse_pr_task_contract(body()), review_dir=value)
    reg, errs = load_goal_register(REPO_ROOT / "goals" / "goals.yaml")
    assert not errs
    with pytest.raises(ValueError, match="review_dir"):
        plan_pr_dispatch(contract, goal_register=reg, worktrees_root=tmp_path)


@pytest.mark.parametrize(
    "value", ["!!timestamp foo", "!!bool foo", "!!int ''", "!!float ''", "[" * 5000], ids=["timestamp", "bool", "int", "float", "deep"]
)
def test_a_scalar_or_nesting_the_loader_crashes_on_is_a_value_error_too(plan, value):
    with pytest.raises(ValueError, match="invalid YAML"):
        parse_pr_task_contract(body(f"  domain: {value}\n"))
    code, out = plan(body(f"  domain: {value}\n"))
    assert code == 2 and "invalid YAML" in out["reason"]


def test_control_a_well_formed_tagged_scalar_still_parses():
    assert parse_pr_task_contract(body("  domain: !!str 12\n  auto_merge_eligible: !!bool true\n")).domain == "12"

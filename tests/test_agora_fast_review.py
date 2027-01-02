"""The review queue of the skill agora-fast-review. No network: `gh` is a fake."""

from __future__ import annotations

import filecmp
import importlib.util
import json
import subprocess
from datetime import datetime, timezone
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
SKILL = ROOT / ".claude" / "skills" / "agora-fast-review"
_spec = importlib.util.spec_from_file_location("agora_review", SKILL / "agora_review.py")
R = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(R)

REPO = "DualScale-OptDL"
NOW = datetime(2027, 1, 2, 12, 0, tzinfo=timezone.utc)
SHA = "abcdef1" + "0" * 33
CODE = "D7-abcdef1"
OLD = "D7-1234567"


def comment(body: str, at: str = "2027-01-02T11:00:00Z", who: str = "OWNER", cid: int = 1) -> dict:
    return {"id": cid, "created_at": at, "body": body, "author_association": who}


class FakeGh:
    def __init__(self, comments: list[dict] | None = None, **pr) -> None:
        self.comments = comments or []
        self.pr = {"number": 7, "title": "t", "state": "open", "body": "", "created_at": "2027-01-02T02:00:00Z", "draft": False,
                   "html_url": "u", "head": {"sha": SHA, "ref": "claude/x"}, "base": {"ref": "main"}, "mergeable": True, **pr}
        self.posted: list[str] = []
        self.compare = "ahead"
        self.fail = ""
        self.rival: dict | None = None

    def __call__(self, cmd, **kw):
        path = cmd[2]
        if self.fail and self.fail in path:
            return subprocess.CompletedProcess(cmd, 1, "", "HTTP 403")
        if kw.get("input"):
            if self.rival:
                self.comments.append(self.rival)
            body = json.loads(kw["input"])["body"]
            self.posted.append(body)
            self.comments.append(comment(body, "2027-01-02T12:00:05Z", cid=99))
            out = {"html_url": "posted"}
        elif "/compare/" in path:
            out = {"status": self.compare}
        elif "/comments" in path:
            out = self.comments
        elif "/pulls?" in path:
            out = [self.pr]
        else:
            out = self.pr
        return subprocess.CompletedProcess(cmd, 0, json.dumps(out), "")


@pytest.fixture
def fake(monkeypatch):
    def install(*a, **kw) -> FakeGh:
        gh = FakeGh(*a, **kw)
        monkeypatch.setattr(R, "run", gh)
        return gh
    return install


def state(gh: FakeGh) -> dict:
    return R.state_of(REPO, gh.pr, gh.comments, NOW)


def cli(*args: str) -> int:
    return R.main([args[0], "--repo", REPO, *args[1:]], now=NOW)


@pytest.mark.parametrize("body, expected", [
    ("AGY D7-abcdef1 PASS\n\nok", "PASS"),
    ("AGY D7-abcdef1 RESERVES", "RÉSERVES"),
    ("AGY D7-abcdef1 REJECT\r\nx", "REJECT"),
    ("AGY D7-1234567 PASS", "NO_REQUEST"),                       # another commit
    ("> AGY D7-abcdef1 PASS", "NO_REQUEST"),                     # a quotation
    ("text\nAGY D7-abcdef1 PASS", "NO_REQUEST"),                 # not the first line
    ("AGY D7-abcdef1 PASS with notes", "NO_REQUEST"),
    ("CLAUDE D7-abcdef1 PASS", "NO_REQUEST"),                    # the producer's own family
    ("AGY D7-abcdef1 PASS\n" + R.FOOTER, "NO_REQUEST"),          # signed by Claude Code
    ("DEMANDE-REVUE D7-abcdef1\n", "WAITING"),
    ("AGY-PREND D7-abcdef1 agy-a", "CLAIMED"),
])
def test_state_from_one_comment(body, expected) -> None:
    assert state(FakeGh([comment(body)]))["state"] == expected


def test_a_stranger_cannot_give_a_verdict() -> None:
    assert state(FakeGh([comment(f"AGY {CODE} PASS", who="NONE")]))["state"] == "NO_REQUEST"


def test_two_verdicts_disagree_and_old_claim_expires() -> None:
    both = [comment(f"AGY {CODE} PASS"), comment(f"AGY {CODE} REJECT", "2027-01-02T11:30:00Z")]
    assert state(FakeGh(both))["state"] == "DISAGREE"
    assert state(FakeGh([comment(f"AGY-PREND {CODE} a", "2027-01-02T10:00:00Z")]))["state"] == "NO_REQUEST"


def test_code_in_the_body_counts_as_a_request_and_agy_work_goes_to_claude() -> None:
    assert state(FakeGh(body=f"Code : `{CODE}`"))["state"] == "WAITING"
    gh = FakeGh([comment(f"CLAUDE {CODE} PASS\n" + R.FOOTER)], head={"sha": SHA, "ref": "agora/agy/x"})
    assert (state(gh)["state"], state(gh)["verifier"]) == ("PASS", "CLAUDE")
    gh = FakeGh([comment(f"DEMANDE-REVUE {CODE}\n\n- Producteur : agy\n")])
    assert state(gh)["verifier"] == "CLAUDE"


def test_queue_roles_conflict_and_output(fake, capsys) -> None:
    fake([comment(f"AGY {OLD} REJECT", "2027-01-02T09:00:00Z"), comment(f"DEMANDE-REVUE {CODE}\n\nBloque : #8, #9\n")])
    assert cli("queue", "--role", "verifier") == 0
    out = capsys.readouterr().out
    assert "1 open PR(s) read" in out and "blocks #8, #9" in out and f"{OLD} REJECT: review the delta" in out
    fake(body=CODE, mergeable=False)
    assert cli("queue", "--role", "verifier", "--json") == 0
    assert json.loads(capsys.readouterr().out)["rows"] == []
    assert cli("queue", "--role", "producer") == 0
    assert "CONFLICT" in capsys.readouterr().out


@pytest.mark.parametrize("part", ["/pulls?", "/comments", "/pulls/7"])
def test_a_failed_read_is_not_run_never_an_empty_queue(fake, capsys, part) -> None:
    fake(body=CODE).fail = part
    assert cli("queue") == 2
    cap = capsys.readouterr()
    assert cap.out == "" and "not run" in cap.err


def test_pages_reads_past_the_first_page(monkeypatch) -> None:
    def gh(cmd, **kw):
        page = int(cmd[2].rsplit("=", 1)[1])
        return subprocess.CompletedProcess(cmd, 0, json.dumps([{}] * (100 if page < 3 else 5)), "")
    monkeypatch.setattr(R, "run", gh)
    assert len(R.pages("x")) == 205


def test_request_prints_then_posts_once(fake, capsys, tmp_path) -> None:
    gh = fake([comment(f"AGY {OLD} REJECT")])
    tests = tmp_path / "t.txt"
    tests.write_text("3 passed", encoding="utf-8")
    args = ("request", "--pr", "7", "--question", "q1", "--authority", "a.md", "--authority", "amd1.md", "--tests", str(tests))
    assert cli(*args) == 0 and gh.posted == []
    out = capsys.readouterr().out
    assert out.startswith(f"DEMANDE-REVUE {CODE}\n") and "git diff 1234567..abcdef1" in out and "3 passed" in out
    assert out.index("a.md") < out.index("amd1.md") and SHA in out
    assert cli(*args, "--post") == 0 and len(gh.posted) == 1
    assert cli(*args, "--post") == 1 and len(gh.posted) == 1
    assert state(gh)["state"] == "WAITING"


def test_rewritten_history_means_read_everything(fake, capsys) -> None:
    fake([comment(f"AGY {OLD} PASS")]).compare = "diverged"
    assert cli("request", "--pr", "7", "--question", "q") == 0
    assert "tout relire" in capsys.readouterr().out


@pytest.mark.parametrize("pr", [{"state": "closed"}, {"mergeable": False}])
def test_request_refused_when_the_review_would_be_lost(fake, pr) -> None:
    gh = fake(**pr)
    assert cli("request", "--pr", "7", "--question", "q", "--post") == 1 and gh.posted == []


def test_claims_exclude_each_other(fake) -> None:
    gh = fake(body=CODE)
    assert cli("claim", "--pr", "7", "--by", "agy-a") == 0 and gh.posted == []
    assert cli("claim", "--pr", "7", "--by", "agy-a", "--post") == 0 and len(gh.posted) == 1
    assert cli("claim", "--pr", "7", "--by", "agy-b", "--post") == 1 and len(gh.posted) == 1
    gh = fake(body=CODE)
    gh.rival = comment(f"AGY-PREND {CODE} agy-b", "2027-01-02T12:00:04Z", cid=98)
    assert cli("claim", "--pr", "7", "--by", "agy-a", "--post") == 1  # posted at once: the older claim wins
    fake([comment(f"AGY {CODE} PASS")])
    assert cli("claim", "--pr", "7", "--by", "agy-b") == 1
    fake()
    assert cli("claim", "--pr", "7", "--by", "two words") == 1


def test_the_producer_family_cannot_hold_the_review(fake) -> None:
    own = comment(f"CLAUDE-PREND {CODE} claude-self")
    assert state(FakeGh([own], body=CODE))["state"] == "WAITING"
    gh = fake([own], body=CODE)
    assert cli("claim", "--pr", "7", "--by", "agy-a", "--post") == 0 and len(gh.posted) == 1
    gh = fake(body=CODE)
    gh.rival = comment(f"CLAUDE-PREND {CODE} claude-self", "2027-01-02T12:00:04Z", cid=98)
    assert cli("claim", "--pr", "7", "--by", "agy-a", "--post") == 0  # an older claim of the producer does not win


def test_claim_refused_on_a_conflicting_pr(fake) -> None:
    gh = fake(body=CODE, mergeable=False)
    assert cli("claim", "--pr", "7", "--by", "agy-a", "--post") == 1 and gh.posted == []


GOOD = f"AGY {CODE} RÉSERVES\n\n### Vérifié\n- a\n\n### Non vérifié\n- b\n"


@pytest.mark.parametrize("text, code, word", [
    (GOOD, 0, ""),
    (GOOD.replace("abcdef1", "1234567"), 1, "review the delta"),
    (GOOD.replace("### Non vérifié", "### Suite"), 1, "not checked"),
    (GOOD.replace("### Vérifié", "### Suite"), 1, "what was checked"),
    ("\n" + GOOD, 1, "first line"),
    (GOOD.replace("AGY", "CLAUDE"), 1, "producer's family"),
    (GOOD + R.FOOTER, 1, "signed by Claude"),
])
def test_check_verdict(fake, capsys, tmp_path, text, code, word) -> None:
    fake()
    path = tmp_path / "v.md"
    path.write_text(text, encoding="utf-8")
    assert cli("check", "--pr", "7", "--file", str(path)) == code
    assert word in capsys.readouterr().out


def test_both_skill_folders_are_identical_and_the_front_matter_is_valid() -> None:
    other = ROOT / ".agents" / "skills" / "agora-fast-review"
    names = ["SKILL.md", "agora_review.py"]
    assert filecmp.cmpfiles(SKILL, other, names, shallow=False) == (names, [], [])
    meta = yaml.safe_load((SKILL / "SKILL.md").read_text(encoding="utf-8").split("---", 2)[1])
    assert meta["name"] == SKILL.name and len(meta["description"]) >= 20

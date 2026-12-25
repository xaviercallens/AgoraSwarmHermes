"""Review queue of the guided junior PR loop for other AI coding agents.

Checked here: a review packet never holds a hidden acceptance or agreement file, a frontier reference
patch, a machine path or a private name; a remote verdict is data and goes through the rules of a
local review; a merge review is never taken from AMCP; remote verdicts are advisory unless the
owner's optional policy is on.  Fakes only: no event is published, nothing leaves the temp directory.
"""

from __future__ import annotations

import datetime as dt
import json

import pytest

from agora_control import junior_loop as jl
from agora_control import junior_loop_review_queue as rq
from agora_control import junior_loop_supervisor as sup
from junior_loop_fakes import T0, Rig, add_reviews, defect, ok, task, write

HIDDEN = ("import calc\n"
          "HIDDEN_ACCEPTANCE_LINE = 'only the runner and the frontier see this'\n"
          "\n"
          "def test_hidden_acceptance_of_the_typo():\n"
          "    assert 'Hello the world' in open('README.md').read()\n"
          "    assert calc.add(2, 2) == 4\n")
AGREE = "HIDDEN_AGREEMENT_LINE = 'a differential check only the runner sees'\n"


def hidden_task(tid, **over):
    return task(tid, acceptance={"cmd": ["{python}", "-m", "pytest", "-q", "acc/test_hidden.py"],
                                 "files": {"acc/test_hidden.py": HIDDEN}}, **over)


def rig_with_draws(tmp_path, rows=None, **cfg):
    """A run whose first attempt is done: the reviews are pending."""
    rig = Rig(tmp_path, rows or [hidden_task("t1"), hidden_task("t2", agreement={"cmd": ["true"], "files": {"agree.py": AGREE}}),
                                 task("t3")])
    rig.configure(**cfg)
    rig.tick(), rig.tick()
    return rig


def verdict(rig, tid, *, attempt=1, sender="agy-oncology", event_id=None, **over):
    """A ``review_verdict`` event as ``agora_share.events`` gives it, for the selected candidate."""
    view = sup.RunView(rig.run)
    sel = view.selection(tid, 1) or {"selected": 0}
    row = {"task_id": tid, "attempt": attempt, "candidate": sel["selected"], "verdict": "ok", "description_true": True,
           "feedback": "", "reviewer": "", "reviewed_at": jl.iso_utc(rig.clock()), "harness": "agy", "sender": sender,
           "run": view.name}
    row.update(over)
    row = {k: v for k, v in row.items() if v != "<absent>"}
    n = verdict.counter = getattr(verdict, "counter", 0) + 1
    return {"event_id": event_id or f"amcp-{n:016x}", "sender": sender, "issued_at": rig.clock().timestamp(),
            "payload": {"kind": "review_verdict", "summary": f"{tid}: {row.get('verdict')}", "files": [], "data": row}}


# ------------------------------------------------------------------ the packet

def test_packet_holds_what_a_reviewer_needs_and_nothing_hidden(tmp_path):
    rig = rig_with_draws(tmp_path)
    rig.frontier_reference("t1")
    view = sup.RunView(rig.run)
    assert [(t.id, n) for t, n, _ in rq.pending_reviews(view)] == [("t1", 1), ("t2", 1), ("t3", 1)]
    t1, _, sel = rq.pending_reviews(view)[0]
    packet = rq.build_packet(view, t1, 1, sel, forbidden=["Secret-Repo-X"])
    assert packet["ok"] is True
    text = packet["text"]
    # the runner's review file, whole: guide, draws, agreement groups, the junior's description, the selected diff
    assert text.startswith(jl.review_markdown(t1, 1, view.draws("t1", 1), sel).rstrip())
    for part in ("## Guide given to the junior", "Fix the typo 'teh' in README.md", "| candidate | passed |",
                 "## Agreement control", "| 1 | 0, 1, 2 | 3 | AGREED (selected: 0) |", "The README says 'teh'; this edit writes 'the'.",
                 "+Hello the world", "## For a remote reviewer", "`ok` means all four", "never a merge review",
                 "agora-share-remote publish --from <sender> --kind review_verdict"):
        assert part in text, part
    # none of the lines of the hidden acceptance file, whatever their length
    for line in HIDDEN.splitlines():
        if line.strip():
            assert line.strip() not in text, line
    assert "acc/test_hidden.py" not in text and "pytest" not in text          # nor its path, nor its command
    assert "FRONTIER_REFERENCE_PATCH_TEXT_NEVER_SHARED" not in text           # nor the frontier reference patch
    assert str(tmp_path) not in text and "/home/" not in text and "/mnt/" not in text
    # the row to fill in, bound to this run, task, candidate and packet
    template = json.loads(text.split("```json\n")[1].split("\n```")[0])
    assert template == {"task_id": "t1", "attempt": 1, "candidate": 0, "verdict": "", "feedback": "",
                        "description_true": None, "reviewer": "", "reviewed_at": "", "harness": "", "sender": "",
                        "run": "junior_loop_L1", "packet_sha256": packet["packet_sha256"]}
    data = packet["data"]
    assert data["schema"] == rq.REVIEW_SCHEMA and data["template"] == template and data["agreement"] == "AGREED"
    assert (data["run"], data["loop"], data["attempt"], data["task_id"], data["candidate"]) == ("junior_loop_L1", 1, 1, "t1", 0)
    assert len(json.dumps(data)) < 2000
    # the task with a behavioural agreement check: its file stays hidden too
    t2, _, sel2 = rq.pending_reviews(view)[1]
    assert "HIDDEN_AGREEMENT_LINE" not in rq.build_packet(view, t2, 1, sel2)["text"]


def test_packet_that_would_leak_is_refused_not_published(tmp_path):
    rig = rig_with_draws(tmp_path)
    path = rig.run / "draws" / "t1" / "a1-c0.json"
    draw = json.loads(path.read_text())

    def packet(**change):
        write(path, {**draw, **change})
        view = sup.RunView(rig.run)
        t1, _, sel = rq.pending_reviews(view)[0]
        return rq.build_packet(view, t1, 1, sel, forbidden=["Secret-Repo-X", " "])

    # the junior's own text repeats a line of the hidden acceptance file (it cannot have seen it; if it is there, stop)
    leak = packet(rationale="I added HIDDEN_ACCEPTANCE_LINE = 'only the runner and the frontier see this' to the file.")
    assert leak["ok"] is False and "hidden acceptance file acc/test_hidden.py" in leak["reason"] and "text" not in leak
    in_diff = packet(diff=draw["diff"] + "+    assert 'Hello the world' in open('README.md').read()\n")
    assert in_diff["ok"] is False and "hidden acceptance file" in in_diff["reason"]
    # a machine path, an e-mail address or a private name in the prose; an address in the added lines of the diff
    assert "vm_or_home_path" in packet(rationale="See /home/someone/notes.txt for the reason.")["reason"]
    assert "forbidden_name#0" in packet(title="Fix as in Secret-Repo-X")["reason"]
    assert "email_address" in packet(diff=draw["diff"] + "+Contact: someone@example.org\n")["reason"]
    assert packet()["ok"] is True
    # a task whose behavioural check would be quoted
    view = sup.RunView(rig.run)
    t2 = view.by_id["t2"]
    p2 = rig.run / "draws" / "t2" / "a1-c0.json"
    write(p2, {**json.loads(p2.read_text()), "title": "HIDDEN_AGREEMENT_LINE = 'a differential check only the runner sees'"})
    refused = rq.build_packet(sup.RunView(rig.run), t2, 1, view.selection("t2", 1))
    assert refused["ok"] is False and "hidden agreement file agree.py" in refused["reason"]


def test_review_requests_are_published_once_and_a_failed_transport_is_tried_again(tmp_path):
    rig = rig_with_draws(tmp_path, rows=[hidden_task(f"t{i}") for i in range(4)])
    sent = []

    def publish(kind, summary, files, data):
        sent.append({"kind": kind, "summary": summary, "text": files[0].read_text(), "name": files[0].name, "data": dict(data)})
        return f"amcp-{len(sent):016x}"

    view = sup.RunView(rig.run)
    listed = rq.publish_requests(view, None, now=rig.clock())                   # a dry run: nothing is written
    assert len(listed["published"]) == 4 and not (rig.run / rq.REQUEST_DIR).exists() and sent == []
    out = rq.publish_requests(view, publish, now=rig.clock(), limit=3)
    assert [p["key"] for p in out["published"]] == ["a1/t0", "a1/t1", "a1/t2"] and out["left"] == 1 and out["error"] is None
    assert all(s["kind"] == "review_request" for s in sent) and sent[0]["name"] == "t0.md"
    assert sent[0]["summary"] == "review request: junior_loop_L1 attempt 1 task t0 (maintenance, python), candidate 0"
    assert sent[0]["data"]["packet_sha256"] in sent[0]["text"]
    assert (rig.run / rq.REQUEST_DIR / "attempt1" / "t0.md").read_text() == sent[0]["text"]
    out = rq.publish_requests(sup.RunView(rig.run), publish, now=rig.clock())
    assert [p["key"] for p in out["published"]] == ["a1/t3"] and out["already"] == 3 and len(sent) == 4
    out = rq.publish_requests(sup.RunView(rig.run), publish, now=rig.clock())
    assert out["published"] == [] and out["already"] == 4 and len(sent) == 4     # never twice
    # once the control center has reviewed a task, there is nothing left to ask for it
    add_reviews(rig.run, 1, [ok("t0"), defect("t1"), defect("t2"), defect("t3")])
    assert rq.pending_reviews(sup.RunView(rig.run)) == []

    # the transport fails: nothing is recorded as published, the next call tries again
    other = rig_with_draws(tmp_path / "b", rows=[hidden_task("t0"), hidden_task("t1")])

    def broken(kind, summary, files, data):
        raise RuntimeError("gcloud storage cp: 403 at /home/someone/.config")

    out = rq.publish_requests(sup.RunView(other.run), broken, now=other.clock())
    assert out["published"] == [] and out["left"] == 2 and "403" in out["error"] and "/home/" not in out["error"]
    assert not (other.run / rq.REQUEST_DIR / "published.json").exists()
    assert len(rq.publish_requests(sup.RunView(other.run), publish, now=other.clock())["published"]) == 2
    # a refused packet is recorded once, and said every time
    path = other.run / "draws" / "t1" / "a1-c0.json"
    write(path, {**json.loads(path.read_text()), "rationale": "See /home/someone/notes.txt"})
    (other.run / rq.REQUEST_DIR / "published.json").unlink()
    out = rq.publish_requests(sup.RunView(other.run), publish, now=other.clock())
    assert [r["key"] for r in out["refused"]] == ["a1/t1"] and [p["key"] for p in out["published"]] == ["a1/t0"]
    record = json.loads((other.run / rq.REQUEST_DIR / "published.json").read_text())
    assert list(record["refused"]) == ["a1/t1"] and list(record["published"]) == ["a1/t0"]
    assert rq.publish_requests(sup.RunView(other.run), publish, now=other.clock())["already"] == 2


def test_no_request_for_a_second_attempt_without_a_candidate(tmp_path):
    rig = rig_with_draws(tmp_path, rows=[hidden_task("t1")])
    add_reviews(rig.run, 1, [defect("t1")])
    rig.runner.passing = {("t1", 2): [False, False, False]}
    assert rig.tick()["ran"]["step"] == "attempt-2-main"
    assert rq.pending_reviews(sup.RunView(rig.run)) == []      # no candidate at the second try: no review is owed
    assert rq.review_due_since(sup.RunView(rig.run), "t1", 1) == T0 + dt.timedelta(minutes=10)
    assert rq.review_due_since(sup.RunView(rig.run), "nope", 1) is None


# ------------------------------------------------------------------ verdicts are data

def test_a_valid_remote_verdict_is_stored_as_advisory_and_changes_nothing_in_the_loop(tmp_path):
    rig = rig_with_draws(tmp_path)
    events = [verdict(rig, "t1"), verdict(rig, "t2", sender="claude-code-laptop", harness="claude-code", verdict="defect",
                                           feedback="The description says more than the edit does."),
              {"event_id": "amcp-doc", "sender": "agy-oncology", "issued_at": 1.0, "payload": {"kind": "doc", "files": []}}]
    out = rq.ingest(sup.RunView(rig.run), events, rig.cfg, rig.clock())
    assert [(s["task_id"], s["sender"], s["verdict"]) for s in out["stored"]] == [("t1", "agy-oncology", "ok"),
                                                                                 ("t2", "claude-code-laptop", "defect")]
    assert out["refused"] == [] and out["other_runs"] == 0
    rows = rq.remote_rows(sup.RunView(rig.run), 1)
    assert rows[0]["reviewer"] == "remote:agy" and rows[0]["sender"] == "agy-oncology" and rows[0]["run"] == "junior_loop_L1"
    assert rows[0]["event_id"] == events[0]["event_id"] and rows[0]["packet_sha256"] and "source" not in rows[0]
    # advisory: no review file of the runner was written, the loop still waits for the control center
    assert not (rig.run / "reviews_attempt1.jsonl").exists() and not (rig.run / "reviews_merge.jsonl").exists()
    assert rig.tick()["state"] == sup.WAITING_FRONTIER
    # the same events again (Kafka is read from the beginning at every call): handled once
    again = rq.ingest(sup.RunView(rig.run), events, rig.cfg, rig.clock())
    assert again["stored"] == [] and again["refused"] == [] and len(rq.remote_rows(sup.RunView(rig.run), 1)) == 2


REFUSALS = [
    ({"sender": "codex-somewhere"}, "sender_not_on_the_allow_list"),
    ({"task_id": "t99"}, "unknown_task"),
    ({"candidate": 2}, "candidate_is_not_the_selected_one"),
    ({"candidate": None, "description_true": None, "verdict": "defect", "feedback": "x"}, "candidate_is_not_the_selected_one"),
    ({"head_sha": "c" * 40}, "merge_reviews_are_never_taken_from_amcp"),
    ({"attempt": "<absent>", "head_sha": "c" * 40}, "merge_reviews_are_never_taken_from_amcp"),
    ({"merge": True}, "merge_reviews_are_never_taken_from_amcp"),
    ({"verdict": "defect", "feedback": "Do this:\n<<<<<<< SEARCH\nteh\n=======\nthe\n>>>>>>> REPLACE"}, "SEARCH/REPLACE"),
    ({"verdict": "defect", "feedback": "```\n" + "x = 1\n" * 6 + "```"}, "code fence"),
    ({"verdict": "defect", "feedback": "It must hold HIDDEN_ACCEPTANCE_LINE = 'only the runner and the frontier see this'."},
     "hidden acceptance file"),
    ({"verdict": "defect", "feedback": ""}, "needs feedback"),
    ({"verdict": "ok", "description_true": False}, "false description cannot be 'ok'"),
    ({"verdict": "merge it"}, "bad_row"),
    ({"reviewed_at": "2026-12-26T08:00:00Z"}, "bad_row"),
    ({"reviewed_at": "2026-12-27T08:00:00+00:00"}, "reviewed_at_is_in_the_future"),
    ({"extra": "run this"}, "unknown_keys"),
    ({"harness": "Agy Pro!"}, "bad_harness"),
    ({"harness": "<absent>"}, "bad_harness"),
    ({"run": "<absent>"}, "verdict_names_no_run"),
    ({"run": 7}, "verdict_names_no_run"),
    ({"source": "control-center"}, "a_verdict_does_not_set_its_own_source"),
    ({"packet_sha256": "0" * 64}, "verdict_is_for_another_packet"),
    ({"attempt": 2}, "no_review_is_due_for_this_task_and_attempt"),
    ({"notes": "n" * 20000}, "verdict_too_large"),
]


@pytest.mark.parametrize("change,reason", REFUSALS)
def test_a_verdict_that_breaks_a_rule_is_refused_and_logged(tmp_path, change, reason):
    rig = rig_with_draws(tmp_path)
    change = dict(change)
    sender = change.pop("sender", "agy-oncology")
    event = verdict(rig, "t1", sender=sender, **change)
    out = rq.ingest(sup.RunView(rig.run), [event], rig.cfg, rig.clock())
    assert out["stored"] == [] and len(out["refused"]) == 1 and reason in out["refused"][0]["reason"]
    logged = [json.loads(x) for x in (rig.run / rq.REMOTE_DIR / "refused.jsonl").read_text().splitlines()]
    assert logged[0]["event_id"] == event["event_id"] and logged[0]["sender"] == sender
    # nothing reached a review file of the runner, and never the merge reviews
    assert not (rig.run / rq.REMOTE_DIR / "attempt1.jsonl").exists()
    assert not (rig.run / "reviews_attempt1.jsonl").exists() and not (rig.run / "reviews_merge.jsonl").exists()
    assert rq.ingest(sup.RunView(rig.run), [event], rig.cfg, rig.clock())["refused"] == []   # logged once


def test_verdicts_of_other_shapes_and_other_runs(tmp_path):
    rig = rig_with_draws(tmp_path)
    good = verdict(rig, "t1")
    other_run = verdict(rig, "t1", run="junior_loop_L2")
    mismatch = verdict(rig, "t1")
    mismatch["payload"]["data"]["sender"] = "agy-somebody-else"          # the signed sender is not the one in the row
    not_object = {"event_id": "amcp-x1", "sender": "agy-oncology", "issued_at": 1.0,
                  "payload": {"kind": "review_verdict", "data": ["ok"]}}
    no_payload = {"event_id": "amcp-x2", "sender": "agy-oncology", "issued_at": 1.0, "payload": None}
    out = rq.ingest(sup.RunView(rig.run), [other_run, mismatch, not_object, no_payload, good], rig.cfg, rig.clock())
    assert out["other_runs"] == 1 and [s["event_id"] for s in out["stored"]] == [good["event_id"]]
    assert sorted(r["reason"] for r in out["refused"]) == ["sender_field_differs_from_the_signed_sender", "verdict_is_not_an_object"]
    assert out["refused"][1]["task_id"] is None
    # a verdict for another run is left for that run: it is neither stored nor logged here
    assert other_run["event_id"] not in json.loads((rig.run / rq.REMOTE_DIR / "seen.json").read_text())
    assert rq.sender_allowed("agy-x", ("agy-*",)) and not rq.sender_allowed("xagy-x", ("agy-*", "claude-code-*"))


def test_reviewer_agreement_table_compares_with_the_control_center_only(tmp_path):
    rig = rig_with_draws(tmp_path)
    rq.ingest(sup.RunView(rig.run), [verdict(rig, "t1"), verdict(rig, "t2"), verdict(rig, "t3"),
                                     verdict(rig, "t1", sender="claude-code-laptop", harness="claude-code", verdict="defect",
                                             feedback="The edit also changes the title line.")], rig.cfg, rig.clock())
    table = rq.reviewer_agreement(sup.RunView(rig.run))
    assert table["reviewers"]["agy-oncology"] == {"harness": "agy", "verdicts": 3, "agree": 0, "disagree": 0, "pending": 3,
                                                  "agreement": jl.rate(0, 0)}
    add_reviews(rig.run, 1, [ok("t1"), defect("t2")])
    table = rq.write_reviewer_agreement(sup.RunView(rig.run))
    agy, claude = table["reviewers"]["agy-oncology"], table["reviewers"]["claude-code-laptop"]
    assert (agy["agree"], agy["disagree"], agy["pending"]) == (1, 1, 1) and agy["agreement"]["k"] == 1
    assert (claude["agree"], claude["disagree"], claude["pending"]) == (0, 1, 0)
    assert {(d["task_id"], d["sender"]): d["state"] for d in table["details"]}[("t2", "agy-oncology")] == "disagree"
    md = (rig.run / rq.REMOTE_DIR / "REVIEWER_AGREEMENT.md").read_text()
    assert "| agy-oncology | agy | 3 | 1 | 1 | 1 | 1/2 (Wilson 95 %:" in md and "| claude-code-laptop | claude-code | 1 | 0 | 1 | 0 | 0/1" in md
    # a later verdict of the same sender for the same task replaces its earlier one in the table
    rq.ingest(sup.RunView(rig.run), [verdict(rig, "t2", verdict="defect", feedback="It changes two lines, not one.")],
              rig.cfg, rig.clock())
    assert rq.reviewer_agreement(sup.RunView(rig.run))["reviewers"]["agy-oncology"]["agree"] == 2
    empty = rq.render_reviewer_agreement(rq.reviewer_agreement(sup.RunView(rig_with_draws(tmp_path / "b").run)))
    assert "(no remote verdict yet)" in empty and "n/a" in empty


# ------------------------------------------------------------------ the owner's optional policy

def test_remote_verdict_becomes_the_review_only_under_the_policy_and_only_after_the_delay(tmp_path):
    rig = rig_with_draws(tmp_path)
    rq.ingest(sup.RunView(rig.run), [verdict(rig, "t1"), verdict(rig, "t2", verdict="defect", feedback="Two lines changed.")],
              rig.cfg, rig.clock())
    # 4 hours are not over: nothing is accepted
    assert rq.accept_remote(sup.RunView(rig.run), rig.cfg, rig.clock(), hours=4) == []
    assert not (rig.run / "reviews_attempt1.jsonl").exists()
    rig.clock.forward(hours=4)
    accepted = rq.accept_remote(sup.RunView(rig.run), rig.cfg, rig.clock(), hours=4)
    assert [(a["task_id"], a["verdict"], a["harness"]) for a in accepted] == [("t1", "ok", "agy"), ("t2", "defect", "agy")]
    rows = [json.loads(x) for x in (rig.run / "reviews_attempt1.jsonl").read_text().splitlines()]
    assert [(r["task_id"], r["source"], r["reviewer"]) for r in rows] == [("t1", "remote", "remote:agy"),
                                                                           ("t2", "remote", "remote:agy")]
    assert "AMCP event amcp-" in rows[0]["notes"] and "after 4 h without a control-center review" in rows[0]["notes"]
    assert set(rows[0]) <= jl.REVIEW_KEYS                       # a row the runner reads as any other review row
    view = sup.RunView(rig.run)
    assert view.facts()["t1"].review1.source == "remote" and view.facts()["t1"].outcome == "direct"
    assert not view.row_problems and not (rig.run / "reviews_merge.jsonl").exists()
    assert len((rig.run / rq.REMOTE_DIR / "accepted.jsonl").read_text().splitlines()) == 2
    # accepted once: the review is no longer pending
    assert rq.accept_remote(sup.RunView(rig.run), rig.cfg, rig.clock(), hours=4) == []
    # the loop goes on once the set is reviewed (t3 by the control center): the defect gets its second attempt
    assert rig.tick()["waiting_for"][0]["task_ids"] == ["t3"]
    add_reviews(rig.run, 1, [ok("t3")], clock=rig.clock)
    r = rig.tick()
    assert r["ran"]["step"] == "attempt-2-main" and rig.runner.draws_written[-1] == "t2/a2-c2"
    # in the reviewer table a row taken from a remote verdict is not a control-center verdict
    assert rq.reviewer_agreement(sup.RunView(rig.run))["reviewers"]["agy-oncology"]["pending"] == 2
    # a verdict whose draws carry no gate time cannot be dated: it is never taken by the policy
    undated = rig_with_draws(tmp_path / "b", rows=[hidden_task("t1")])
    rq.ingest(sup.RunView(undated.run), [verdict(undated, "t1")], undated.cfg, undated.clock())
    for path in (undated.run / "draws" / "t1").glob("*.json"):
        write(path, {k: v for k, v in json.loads(path.read_text()).items() if k != "gated_at"})
    undated.clock.forward(hours=99)
    assert rq.accept_remote(sup.RunView(undated.run), undated.cfg, undated.clock(), hours=1) == []


def test_policy_leaves_the_review_to_the_control_center_when_in_doubt(tmp_path):
    rig = rig_with_draws(tmp_path, frontier_senders=["agy-*"])
    events = [verdict(rig, "t1"), verdict(rig, "t1", sender="agy-quantum", verdict="defect", feedback="The title is wrong."),
              verdict(rig, "t2", sender="claude-code-laptop", harness="claude-code")]
    rq.ingest(sup.RunView(rig.run), events, rig.cfg, rig.clock())
    add_reviews(rig.run, 1, [ok("t3")])                           # the control center already reviewed t3
    rq.ingest(sup.RunView(rig.run), [verdict(rig, "t3", event_id="amcp-late", verdict="defect", feedback="No.")],
              rig.cfg, rig.clock())
    rig.clock.forward(hours=10)
    # t1: two frontier reviewers disagree; t2: its only verdict is not from a frontier sender; t3: already reviewed
    assert rq.accept_remote(sup.RunView(rig.run), rig.cfg, rig.clock(), hours=1) == []
    assert [json.loads(x)["task_id"] for x in (rig.run / "reviews_attempt1.jsonl").read_text().splitlines()] == ["t3"]
    # the disagreement ends: the later verdict of the same sender replaces its first one
    rq.ingest(sup.RunView(rig.run), [verdict(rig, "t1", sender="agy-quantum")], rig.cfg, rig.clock())
    accepted = rq.accept_remote(sup.RunView(rig.run), rig.cfg, rig.clock(), hours=1)
    assert [(a["task_id"], a["sender"]) for a in accepted] == [("t1", "agy-oncology")]       # the earliest of those who agree
    text = (rig.run / "reviews_attempt1.jsonl").read_text()
    assert text.endswith("\n") and len(jl.parse_reviews_text(text, 1)) == 2


def test_policy_drops_a_verdict_that_no_longer_fits_the_selection(tmp_path):
    rig = rig_with_draws(tmp_path)
    rq.ingest(sup.RunView(rig.run), [verdict(rig, "t1")], rig.cfg, rig.clock())
    sel = rig.run / "selection" / "a1" / "t1.json"
    write(sel, {**json.loads(sel.read_text()), "selected": 1})    # the selection changed since (a re-run with judge scores)
    rig.clock.forward(hours=5)
    assert rq.accept_remote(sup.RunView(rig.run), rig.cfg, rig.clock(), hours=1) == []
    assert not (rig.run / "reviews_attempt1.jsonl").exists()

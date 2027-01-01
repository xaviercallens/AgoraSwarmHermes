import hashlib
import inspect
import json

import pytest

from agora_control.ladder import canary

SALT = bytes(range(32))
TEXT = "off-by-one in the bound of lemma 3"
UTC = "2026-12-31T10:00:00Z"


@pytest.fixture
def ledger(tmp_path):
    return tmp_path / "canary.jsonl"


def lot_salt(lot):
    return hashlib.sha256(lot.encode()).digest()


def plant(ledger, lot="L1", verifier="agy", text=TEXT, salt=SALT, repo="repo"):
    canary.record_plant(ledger, lot, repo, verifier, canary.seal(text, salt), UTC)


def close(ledger, lot, found, text=TEXT, salt=SALT):
    canary.record_outcome(ledger, lot, found, salt, text, UTC)


def run(ledger, results, verifier="agy", prefix="L"):
    for i, found in enumerate(results):
        lot = f"{prefix}{i}"
        plant(ledger, lot, verifier, salt=lot_salt(lot))
        close(ledger, lot, found, salt=lot_salt(lot))


def refused_unchanged(ledger, call, match=None):
    before = ledger.read_bytes() if ledger.exists() else None
    with pytest.raises(ValueError, match=match):
        call()
    assert (ledger.read_bytes() if ledger.exists() else None) == before


def test_seal_is_sha256_of_salt_newline_description():
    assert canary.seal(TEXT, SALT) == hashlib.sha256(SALT + b"\n" + TEXT.encode()).hexdigest()


@pytest.mark.parametrize("salt", [b"", SALT[:31], SALT + b"x", SALT.hex(), bytearray(SALT)])
def test_seal_refuses_bad_salt(salt):
    with pytest.raises(ValueError, match="salt"):
        canary.seal(TEXT, salt)


@pytest.mark.parametrize("text", ["", "  \n", None])
def test_seal_refuses_empty_description(text):
    with pytest.raises(ValueError, match="description"):
        canary.seal(text, SALT)


def test_shifted_split_cannot_open_a_commitment():
    salt = b"s" * 32
    commitment = hashlib.sha256(salt + b"\n" + b"a\nb").hexdigest()  # a description with a newline can no longer be sealed
    assert not canary.verify_reveal(commitment, salt + b"\na", "b")
    assert not canary.verify_reveal(commitment, salt, "a\nb")


def test_new_salt_is_32_random_bytes():
    first, second = canary.new_salt(), canary.new_salt()
    assert isinstance(first, bytes) and len(first) == 32
    assert first != second


def test_verify_reveal():
    commitment = canary.seal(TEXT, SALT)
    assert canary.verify_reveal(commitment, SALT, TEXT)
    assert not canary.verify_reveal(commitment, SALT, TEXT + ".")
    assert not canary.verify_reveal(commitment, bytes(32), TEXT)
    assert not canary.verify_reveal(commitment, b"short", TEXT)
    assert not canary.verify_reveal(commitment, SALT, "")
    assert not canary.verify_reveal(commitment.upper(), SALT, TEXT)
    assert not canary.verify_reveal("é" * 64, SALT, TEXT)
    assert not canary.verify_reveal(None, SALT, TEXT)


def test_ledger_holds_the_commitment_only_until_the_outcome(ledger):
    plant(ledger)
    raw = ledger.read_text()
    assert TEXT not in raw and SALT.hex() not in raw
    assert canary.seal(TEXT, SALT) in raw
    close(ledger, "L1", True)
    raw_after = ledger.read_text()
    assert TEXT in raw_after and SALT.hex() in raw_after
    assert raw_after.startswith(raw)


@pytest.mark.parametrize(
    "field, value",
    [
        ("lot_id", ""),
        ("repo", " "),
        ("verifier", None),
        ("commitment", TEXT),
        ("commitment", "a" * 63),
        ("commitment", None),
        ("utc", ""),
        ("utc", "yesterday"),
        ("utc", "2026-12-31T10:00:00"),
        ("utc", "2026-12-31T10:00:00+01:00"),
    ],
)
def test_record_plant_refuses_bad_fields(ledger, field, value):
    args = {"lot_id": "L2", "repo": "r", "verifier": "agy", "commitment": "a" * 64, "utc": UTC}
    args[field] = value
    plant(ledger)
    refused_unchanged(ledger, lambda: canary.record_plant(ledger, **args))


def test_record_plant_accepts_fractional_seconds(ledger):
    canary.record_plant(ledger, "L1", "r", "agy", "a" * 64, "2026-12-31T10:00:00.5Z")
    assert ledger.exists()


def test_second_plant_refused_even_in_another_repo(ledger):
    plant(ledger)
    refused_unchanged(ledger, lambda: plant(ledger), "already planted")
    refused_unchanged(ledger, lambda: plant(ledger, repo="other"), "already planted")


@pytest.mark.parametrize("closed", [False, True])
def test_reused_commitment_refused(ledger, closed):
    plant(ledger)
    if closed:
        close(ledger, "L1", True)
    refused_unchanged(ledger, lambda: plant(ledger, "L2"), "already used")


def test_outcome_for_unknown_lot_refused(ledger):
    refused_unchanged(ledger, lambda: close(ledger, "L1", True), "no canary")
    assert not ledger.exists()


def test_second_outcome_refused(ledger):
    plant(ledger)
    close(ledger, "L1", False)
    refused_unchanged(ledger, lambda: close(ledger, "L1", True), "already has an outcome")


@pytest.mark.parametrize("found", [True, False])
@pytest.mark.parametrize("text, salt", [("another defect", SALT), (TEXT, bytes(32))])
def test_wrong_reveal_refused_without_echo(ledger, found, text, salt):
    plant(ledger)
    refused_unchanged(ledger, lambda: close(ledger, "L1", found, text, salt), "does not match")
    with pytest.raises(ValueError) as error:
        close(ledger, "L1", found, text, salt)
    assert text not in str(error.value) and salt.hex() not in str(error.value)


@pytest.mark.parametrize("found", [1, 0, "yes", None])
def test_found_must_be_a_bool(ledger, found):
    plant(ledger)
    refused_unchanged(ledger, lambda: close(ledger, "L1", found), "found")


def test_outcome_refuses_bad_salt_type_length_and_utc(ledger):
    plant(ledger)
    refused_unchanged(ledger, lambda: close(ledger, "L1", True, salt=SALT.hex()), "bytes")
    refused_unchanged(ledger, lambda: close(ledger, "L1", True, salt=b"ab"), "salt")
    refused_unchanged(
        ledger, lambda: canary.record_outcome(ledger, "L1", True, SALT, TEXT, "now"), "utc"
    )


def plant_line(**changes):
    entry = {
        "kind": "plant",
        "lot_id": "L1",
        "repo": "r",
        "verifier": "agy",
        "commitment": canary.seal(TEXT, SALT),
        "utc": UTC,
    }
    entry.update(changes)
    return json.dumps(entry) + "\n"


def outcome_line(**changes):
    entry = {
        "kind": "outcome",
        "lot_id": "L1",
        "found": True,
        "salt": SALT.hex(),
        "description": TEXT,
        "utc": UTC,
    }
    entry.update(changes)
    return json.dumps(entry) + "\n"


def without(line, key):
    entry = json.loads(line)
    del entry[key]
    return json.dumps(entry) + "\n"


def test_hand_written_valid_ledger_is_accepted(ledger):
    ledger.write_text(plant_line() + outcome_line())
    assert canary.report_counts(ledger, "L1")


PLANT_1_OTHER = canary.seal("another defect", SALT)


@pytest.mark.parametrize(
    "content, message",
    [
        ("not json\n", "not JSON"),
        ("[1]\n", "not an object"),
        ("\n", "not JSON"),
        ("[" * 100_000 + "\n", "nested too deeply"),
        (plant_line(kind="other"), "wrong fields"),
        (plant_line(extra=1), "wrong fields"),
        (plant_line() + outcome_line(extra=1), "wrong fields"),
        (plant_line() + without(outcome_line(), "utc"), "wrong fields"),
        (without(plant_line(), "repo"), "wrong fields"),
        (plant_line(commitment="x"), "commitment must be"),
        (plant_line(lot_id=3), "lot_id"),
        (plant_line(lot_id="L1 "), "lot_id"),
        (plant_line(verifier="AGY"), "verifier"),
        (plant_line() + plant_line(commitment=PLANT_1_OTHER), "second plant"),
        (plant_line() + plant_line(lot_id="l1", commitment=PLANT_1_OTHER), "second plant"),
        (plant_line() + plant_line(lot_id="L2"), "commitment reused"),
        (outcome_line(), "unknown lot"),
        (plant_line() + outcome_line(lot_id="l1"), "unknown lot"),
        (plant_line() + outcome_line() + outcome_line(), "second outcome"),
        (
            plant_line() + outcome_line()
            + plant_line(lot_id="L2", commitment=canary.seal("another defect", SALT))
            + outcome_line(lot_id="L2", description="another defect"),
            "already revealed",
        ),
        (plant_line() + outcome_line(lot_id=["L1"]), "lot_id"),
        (plant_line() + outcome_line(description="edited by hand"), "does not match"),
        (plant_line() + outcome_line(description=None), "does not match"),
        (plant_line() + outcome_line(salt="zz"), "salt must be"),
        (plant_line() + outcome_line(found="true"), "found must be"),
        (plant_line() + outcome_line(utc="2020-01-01T00:00:00Z"), "before its plant"),
        (plant_line() + '{"found": false, ' + outcome_line()[1:], "duplicate key"),
        (plant_line().rstrip("\n"), "truncated"),
    ],
)
def test_corrupt_ledger_refused_by_every_function(ledger, content, message):
    ledger.write_text(content)
    for call in (
        lambda: canary.detection_rates(ledger),
        lambda: canary.report_counts(ledger, "L1"),
        lambda: canary.may_review_alone(ledger, "agy"),
        lambda: plant(ledger, "L9", salt=lot_salt("L9")),
        lambda: close(ledger, "L1", True),
    ):
        refused_unchanged(ledger, call, message)


def test_missing_and_empty_ledger(ledger):
    assert canary.detection_rates(ledger) == {}
    ledger.write_bytes(b"")
    assert canary.detection_rates(ledger) == {}


def test_detection_rates_count_closed_lots_only(ledger):
    run(ledger, [True, False, True], "agy", "a")
    run(ledger, [False], "claude", "c")
    plant(ledger, "open", "agy", salt=lot_salt("open"))
    assert canary.detection_rates(ledger) == {
        "agy": {"found": 2, "closed": 3},
        "claude": {"found": 0, "closed": 1},
    }


def test_report_counts(ledger):
    run(ledger, [True, False])
    plant(ledger, "open", salt=lot_salt("open"))
    assert canary.report_counts(ledger, "L0") is True
    assert canary.report_counts(ledger, "L1") is False
    assert canary.report_counts(ledger, "open") is False
    assert canary.report_counts(ledger, "unknown") is False


def test_fewer_than_window_lots_is_allowed(ledger):
    run(ledger, [False] * 4)
    verdict = canary.may_review_alone(ledger, "agy")
    assert verdict and verdict.reason == "not enough lots"
    assert canary.may_review_alone(ledger, "new").reason == "not enough lots"


@pytest.mark.parametrize(
    "results, allowed",
    [
        ([True, True, False, False, False], True),
        ([True, False, False, False, False], False),
        ([False] * 5, False),
        ([True, True, True, False, False, False, False], False),
        ([False, False, False, True, True], True),
    ],
)
def test_window_boundary(ledger, results, allowed):
    run(ledger, results)
    verdict = canary.may_review_alone(ledger, "agy")
    assert bool(verdict) is allowed and verdict.allowed is allowed
    assert "of the last 5" in verdict.reason


def test_window_follows_outcome_order_and_ignores_other_verifiers(ledger):
    for i in range(6):
        plant(ledger, f"a{i}", salt=lot_salt(f"a{i}"))
    # Planted first, closed last: a0 stays in the window and a1 leaves it.
    for i in (1, 2, 3, 4, 5, 0):
        close(ledger, f"a{i}", i in (0, 1), salt=lot_salt(f"a{i}"))
        run(ledger, [True], "claude", f"c{i}-")
    assert not canary.may_review_alone(ledger, "agy")
    assert canary.may_review_alone(ledger, "agy", min_found=1)
    assert canary.may_review_alone(ledger, "claude")


@pytest.mark.parametrize(
    "kwargs", [{"window": 0}, {"min_found": 0}, {"min_found": 6}, {"min_found": 2, "window": 1}]
)
def test_may_review_alone_refuses_bad_bounds(ledger, kwargs):
    with pytest.raises(ValueError, match="window"):
        canary.may_review_alone(ledger, "agy", **kwargs)


def test_may_review_alone_refuses_empty_verifier(ledger):
    with pytest.raises(ValueError, match="verifier"):
        canary.may_review_alone(ledger, "")

VERIFIER_VARIANTS = [
    "AGY",
    "Agy",
    "agy ",
    " agy",
    "agy\n",
    "agy\u200b",
    "\u200bagy",
    "\u0430gy",  # Cyrillic a
    "agy.",
    "a gy",
]


@pytest.mark.parametrize("name", VERIFIER_VARIANTS)
def test_verifier_name_variants_refused(ledger, name):
    run(ledger, [False] * 5)
    assert not canary.may_review_alone(ledger, "agy")
    with pytest.raises(ValueError, match="verifier"):
        canary.may_review_alone(ledger, name)
    refused_unchanged(ledger, lambda: plant(ledger, "new", name), "verifier")


@pytest.mark.parametrize("name", ["agy", "claude", "qwen2.5-coder:7b", "google/gemini-3_pro"])
def test_canonical_verifier_names_accepted(ledger, name):
    plant(ledger, "repo-a/pr_12:v2.1", name)
    assert canary.may_review_alone(ledger, name)


@pytest.mark.parametrize("lot", ["L0 ", " L0", "L0\n", "L0\u200b", "\u0410", "L0.", [], None])
def test_lot_id_variants_refused(ledger, lot):
    run(ledger, [True])
    refused_unchanged(ledger, lambda: plant(ledger, lot, salt=bytes(32)), "lot_id")
    refused_unchanged(ledger, lambda: close(ledger, lot, True), "lot_id")
    with pytest.raises(ValueError, match="lot_id"):
        canary.report_counts(ledger, lot)


def test_lot_id_differing_by_case_is_not_a_new_lot(ledger):
    plant(ledger)
    refused_unchanged(ledger, lambda: plant(ledger, "l1", salt=bytes(32)), "already planted")
    refused_unchanged(ledger, lambda: close(ledger, "l1", True), "no canary")


def test_ledger_lines_store_exactly_what_was_recorded(ledger):
    commitment = canary.seal(TEXT, SALT)
    planted, closed = "2026-12-30T08:00:00Z", "2026-12-31T09:30:00.25Z"
    canary.record_plant(ledger, "L7", "owner/some-repo", "claude", commitment, planted)
    canary.record_outcome(ledger, "L7", False, SALT, TEXT, closed)
    assert [json.loads(line) for line in ledger.read_text().splitlines()] == [
        {
            "kind": "plant",
            "lot_id": "L7",
            "repo": "owner/some-repo",
            "verifier": "claude",
            "commitment": commitment,
            "utc": planted,
        },
        {
            "kind": "outcome",
            "lot_id": "L7",
            "found": False,
            "salt": SALT.hex(),
            "description": TEXT,
            "utc": closed,
        },
    ]


@pytest.mark.parametrize(
    "planted, closed, accepted",
    [
        ("2026-12-31T10:00:00Z", "2026-12-31T10:00:00.000001Z", True),
        ("2026-12-31T10:00:00Z", "2026-12-31T10:00:00.5Z", True),
        ("2026-12-31T10:00:00.5Z", "2026-12-31T10:00:00Z", False),
        ("2026-12-31T10:00:00Z", "2020-01-01T00:00:00Z", False),
    ],
)
def test_outcome_cannot_predate_its_plant(ledger, planted, closed, accepted):
    canary.record_plant(ledger, "L1", "r", "agy", canary.seal(TEXT, SALT), planted)

    def record():
        canary.record_outcome(ledger, "L1", True, SALT, TEXT, closed)

    if accepted:
        record()
        assert canary.report_counts(ledger, "L1")
    else:
        refused_unchanged(ledger, record, "before its plant")


@pytest.mark.parametrize(
    "kwargs",
    [
        {"window": 5.5},
        {"window": float("inf")},
        {"window": 5.0},
        {"window": "5"},
        {"window": None},
        {"window": True, "min_found": 1},
        {"min_found": 2.0},
        {"min_found": True},
        {"min_found": None},
    ],
)
def test_may_review_alone_refuses_non_integer_bounds(ledger, kwargs):
    run(ledger, [False] * 5)
    with pytest.raises(ValueError, match="window"):
        canary.may_review_alone(ledger, "agy", **kwargs)


def test_verify_reveal_uses_a_constant_time_compare(monkeypatch):
    calls = []
    real = canary.hmac.compare_digest

    def spy(a, b):
        calls.append((a, b))
        return real(a, b)

    monkeypatch.setattr(canary.hmac, "compare_digest", spy)
    commitment = canary.seal(TEXT, SALT)
    assert canary.verify_reveal(commitment, SALT, TEXT)
    assert calls == [(commitment, commitment)]


def test_salt_already_revealed_for_another_lot_is_refused(ledger):
    """D9 (reduced): a revealed salt belongs to one lot; reusing it for a second lot is refused."""
    plant(ledger, "L1", text="first defect", salt=SALT)
    plant(ledger, "L2", text="second defect", salt=SALT)  # sealed with the same salt: the plant cannot be seen
    close(ledger, "L1", True, text="first defect", salt=SALT)
    refused_unchanged(ledger, lambda: close(ledger, "L2", True, text="second defect", salt=SALT), "already revealed")
    assert not canary.report_counts(ledger, "L2")
    assert canary.detection_rates(ledger) == {"agy": {"found": 1, "closed": 1}}


def test_fresh_salts_close_lots_of_the_same_verifier(ledger):
    """Control of D9: the same text with another salt is no reuse, and both lots close."""
    plant(ledger, "L1", salt=lot_salt("L1"))
    plant(ledger, "L2", salt=lot_salt("L2"))
    close(ledger, "L1", True, salt=lot_salt("L1"))
    close(ledger, "L2", False, salt=lot_salt("L2"))
    assert canary.detection_rates(ledger) == {"agy": {"found": 1, "closed": 2}}


def test_salt_reuse_message_does_not_echo_the_salt(ledger):
    plant(ledger, "L1", text="first defect")
    plant(ledger, "L2", text="second defect")
    close(ledger, "L1", True, text="first defect")
    with pytest.raises(ValueError) as error:
        close(ledger, "L2", True, text="second defect")
    assert SALT.hex() not in str(error.value)


def test_replay_in_another_ledger_is_a_known_limit(tmp_path):
    """The tuple is not bound to a lot, repo or verifier: a copy in a separate ledger is accepted."""
    first, second = tmp_path / "a.jsonl", tmp_path / "b.jsonl"
    for ledger in (first, second):
        plant(ledger, "L1")
        close(ledger, "L1", True)
    assert canary.report_counts(first, "L1") and canary.report_counts(second, "L1")
    assert "not detected" in canary.__doc__


HIDDEN = ["v\x00", "v\x00w", "v\n", "v\tw", "v\x7f", "v\u200b", "\u200bv", "a\ufeffb", "a\u00adb", "v\u2028", "v\u2029",
 "v\u202e", "\u2060"]
BLANKS = [" v", "v ", "\u00a0v", "v\u3000", "\u2003v"]


@pytest.mark.parametrize("text", HIDDEN)
def test_seal_refuses_control_and_invisible_characters(text):
    """D11: the described defect is shown to a reviewer later; it must hold no hidden character."""
    with pytest.raises(ValueError, match="description"):
        canary.seal("off by one" + text, SALT)
    with pytest.raises(ValueError, match="description"):
        canary.seal(text, SALT)
    assert not canary.verify_reveal("a" * 64, SALT, "x" + text)


@pytest.mark.parametrize("text", ["off by one", "  padded  ", "caf\u00e9\u00a0au lait", "ligne un, ligne deux", "\u2013 dash"])
def test_seal_keeps_accepting_visible_descriptions(text):
    """Control of D11: spaces (also non-breaking), accents and punctuation are visible."""
    assert canary.seal(text, SALT) == hashlib.sha256(SALT + b"\n" + text.encode()).hexdigest()


@pytest.mark.parametrize("repo", HIDDEN + BLANKS)
def test_record_plant_refuses_hidden_or_padded_repo(ledger, repo):
    refused_unchanged(ledger, lambda: plant(ledger, repo=repo), "repo")
    assert not ledger.exists()


@pytest.mark.parametrize("verifier", HIDDEN + BLANKS)
def test_record_plant_refuses_hidden_or_padded_verifier(ledger, verifier):
    refused_unchanged(ledger, lambda: plant(ledger, verifier=verifier), "verifier")
    assert not ledger.exists()


def test_record_plant_accepts_visible_repo_names(ledger):
    plant(ledger, "L1", repo="owner/some-repo")
    plant(ledger, "L2", repo="my-repo.v2", salt=lot_salt("L2"))
    assert canary.detection_rates(ledger) == {}


@pytest.mark.parametrize(
    "repo", ["..", ".", "../x", "a/..", "/abs/path", "/", "-rf", "owner/-x", "my repo", "a/b/c", "a//b", "x\ud800y", "caf\u00e9"]
)
def test_record_plant_refuses_what_is_not_a_repository_name(ledger, repo):
    """R2: the repository rule is the one of review_capacity, not only 'no hidden character'."""
    refused_unchanged(ledger, lambda: plant(ledger, repo=repo), "repo")
    assert not ledger.exists()


@pytest.mark.parametrize("repo", ["..", "my repo", "-rf", "/abs"])
def test_a_ledger_plant_with_a_bad_repo_is_refused_on_read(ledger, repo):
    ledger.write_text(plant_line(repo=repo))
    with pytest.raises(ValueError, match="repo"):
        canary.report_counts(ledger, "L1")


def test_outcome_with_a_hidden_character_in_the_description_is_refused(ledger):
    plant(ledger)
    refused_unchanged(ledger, lambda: close(ledger, "L1", True, text=TEXT + "\u200b"), "does not match")
    ledger.write_text(plant_line() + outcome_line(description=TEXT + "\x00"))
    with pytest.raises(ValueError, match="does not match"):
        canary.report_counts(ledger, "L1")


GOOD_UTC = ["2026-12-31T10:00:00Z", "2026-12-31T10:00:00.5Z", "2026-12-31T10:00:00.123456Z", "2026-02-28T23:59:59.9Z"]
BAD_UTC = [
    "20261231T100000Z", "20261231T100000.5Z", "2026-12-31T10:00:00+00:00", "2026-12-31T10:00:00.5+00:00",
    "2026-12-31T10:00:00", "2026-12-31", "2026-12-31 10:00:00Z", "2026-12-31T10:00:00z", "2026-12-31t10:00:00Z",
    "2026-12-31T10:00:00.Z", "2026-12-31T10:00:00.1234567Z", "2026-12-31T10:00Z", "2026-12-31T10:00:00Z\n",
    " 2026-12-31T10:00:00Z", "2026-12-31T10:00:00Z ", "2026-12-31T10:00:00+01:00", "2026-12-31T10:00:00-00:00",
    "2026-13-31T10:00:00Z", "2026-02-30T10:00:00Z", "2026-12-31T24:00:00Z", "2026-12-31T10:00:60Z",
    "\uff12\uff10\uff12\uff16-12-31T10:00:00Z", "\u0662026-12-31T10:00:00Z", "2026-12-31T10:00:00\u200bZ", "", None, 5,
]


@pytest.mark.parametrize("utc", GOOD_UTC)
def test_plant_accepts_only_canonical_timestamps(ledger, utc):
    canary.record_plant(ledger, "L1", "r", "agy", canary.seal(TEXT, SALT), utc)
    assert canary.detection_rates(ledger) == {}


@pytest.mark.parametrize("utc", BAD_UTC)
def test_plant_and_outcome_refuse_other_timestamps(ledger, utc):
    refused_unchanged(ledger, lambda: canary.record_plant(ledger, "L1", "r", "agy", canary.seal(TEXT, SALT), utc), "utc")
    plant(ledger)
    refused_unchanged(ledger, lambda: canary.record_outcome(ledger, "L1", True, SALT, TEXT, utc), "utc")
    ledger.write_text(plant_line(utc=utc))
    with pytest.raises(ValueError, match="utc"):
        canary.detection_rates(ledger)


@pytest.mark.parametrize("bad", [None, 5, b"ledger.jsonl", ["ledger.jsonl"], object()])
def test_ledger_of_the_wrong_type_is_a_value_error(bad):
    """D12: no TypeError for a ledger that is not a path."""
    with pytest.raises(ValueError, match="ledger"):
        canary.detection_rates(bad)
    with pytest.raises(ValueError, match="ledger"):
        canary.report_counts(bad, "L1")
    with pytest.raises(ValueError, match="ledger"):
        canary.may_review_alone(bad, "agy")
    with pytest.raises(ValueError, match="ledger"):
        plant(bad)
    with pytest.raises(ValueError, match="ledger"):
        close(bad, "L1", True)


def test_ledger_that_is_a_directory_is_a_value_error(tmp_path):
    """D12: no IsADirectoryError when the ledger path is a directory."""
    for call in (
        lambda: canary.detection_rates(tmp_path),
        lambda: canary.report_counts(str(tmp_path), "L1"),
        lambda: canary.may_review_alone(tmp_path, "agy"),
        lambda: plant(tmp_path),
        lambda: close(tmp_path, "L1", True),
    ):
        with pytest.raises(ValueError, match="cannot read the ledger"):
            call()
    assert list(tmp_path.iterdir()) == []


def test_ledger_in_a_missing_directory_cannot_be_appended(tmp_path):
    with pytest.raises(ValueError, match="cannot append"):
        plant(tmp_path / "missing" / "canary.jsonl")


def test_ledger_given_as_string_or_path_works_the_same(ledger):
    """Control of D12."""
    plant(str(ledger))
    assert canary.detection_rates(ledger) == canary.detection_rates(str(ledger)) == {}


def test_path_like_object_that_gives_bytes_is_a_value_error():
    class BytesPath:
        def __fspath__(self):
            return b"ledger.jsonl"

    with pytest.raises(ValueError, match="text path"):
        canary.detection_rates(BytesPath())


def test_may_review_alone_defaults_are_pinned():
    """D1: the rule of the plan is 2 canaries found among the last 5; a weaker default must not pass the tests."""
    parameters = inspect.signature(canary.may_review_alone).parameters
    assert parameters["min_found"].default == 2
    assert parameters["window"].default == 5
    assert list(parameters) == ["ledger", "verifier", "min_found", "window"]


def test_may_review_alone_default_threshold_is_two_of_five(ledger):
    """The defaults decide: 1 of 5 is refused, 2 of 5 is accepted, with no argument given."""
    run(ledger, [True, False, False, False, False], prefix="A")
    assert not canary.may_review_alone(ledger, "agy")
    run(ledger, [False, False, False, True, True], verifier="gemini", prefix="B")
    assert canary.may_review_alone(ledger, "gemini")

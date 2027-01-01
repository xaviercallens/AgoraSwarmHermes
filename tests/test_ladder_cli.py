"""Tests of `agora-ctl ladder` (WP8): one thin facade per module, exit codes 0 accepted, 1 refused, 2 invalid."""

from __future__ import annotations

import io
import json
import os
import subprocess
import tarfile
from pathlib import Path

import pytest

from agora_control.cli import main as cli_main
from agora_control.ladder import canary

UTC_PLANT = "2026-12-30T10:00:00Z"
UTC_OUTCOME = "2026-12-31T10:00:00Z"
EXCLUDE = ["results/**"]


def ladder(capsys, *argv: object) -> tuple[int, str, str]:
    code = cli_main(["ladder", *map(str, argv)])
    out, err = capsys.readouterr()
    return code, out, err


def ladder_json(capsys, *argv: object) -> tuple[int, dict, str]:
    code, out, err = ladder(capsys, *argv)
    return code, json.loads(out) if out else {}, err


def invalid(capsys, *argv: object) -> None:
    code, out, err = ladder(capsys, *argv)
    assert code == 2, (out, err)
    assert out == ""
    assert err.startswith("invalid: ") and err.count("\n") == 1 and "Traceback" not in err


# ---------------------------------------------------------------- git helpers

def git(repo: Path, *args: str) -> str:
    env = {key: value for key, value in os.environ.items() if not key.startswith("GIT_")}
    env.update(GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1")
    done = subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True, text=True, env=env)
    return done.stdout.strip()


def commit(repo: Path, files: dict[str, str]) -> str:
    for name, content in files.items():
        target = repo / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "c")
    return git(repo, "rev-parse", "HEAD")


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    path = tmp_path / "repo"
    path.mkdir()
    git(path, "init", "-q", "-b", "main")
    git(path, "config", "user.name", "Test")
    git(path, "config", "user.email", "test@example.invalid")
    git(path, "config", "commit.gpgsign", "false")
    commit(path, {"src/code.py": "x = 1\n", "reviews/README.md": "r\n", "results/out.txt": "SECRET 42\n"})
    return path


# ---------------------------------------------------------------- stamp

def test_stamp_format(capsys):
    code, payload, _ = ladder_json(capsys, "stamp", "--tier", "B", "--level", 1, "--level", 3)
    assert (code, payload) == (0, {"stamp": "B proposed, levels 1 and 3"})
    assert ladder_json(capsys, "stamp", "--tier", "X")[1] == {"stamp": "X proposed, no level passed"}


def test_stamp_parse(capsys):
    code, payload, _ = ladder_json(capsys, "stamp", "--parse", "B proposed, levels 1 and 3")
    assert (code, payload) == (0, {"tier": "B", "levels": [1, 3]})
    assert ladder_json(capsys, "stamp", "--parse", "A proposé, niveau 2")[1] == {"tier": "A", "levels": [2]}


@pytest.mark.parametrize(
    "argv",
    [
        ("--tier", "Z"),  # unknown tier
        ("--tier", "B", "--level", "9"),  # unknown level
        ("--parse", "B approved, level 1"),  # a tier is only ever proposed
        ("--parse", "B proposed, level 1", "--tier", "B"),
        ("--parse", "B proposed, level 1", "--level", "1"),
        (),  # nothing to do
        ("--level", "1"),  # level without a tier
    ],
)
def test_stamp_invalid(capsys, argv):
    invalid(capsys, "stamp", *argv)


# ---------------------------------------------------------------- scope

def scope_request(tmp_path: Path, allowed: str = "[reviews]") -> Path:
    request = tmp_path / "request.md"
    request.write_text(f"# Request\n\n```yaml\nreview_scope:\n  allowed_paths: {allowed}\n```\n", encoding="utf-8")
    return request


def scope_args(repo: Path, request: Path, base: str, head: str = "HEAD") -> tuple[object, ...]:
    return ("scope", "--base", base, "--head", head, "--request", request, "--repo", repo)


def test_scope_in_scope_is_exit_0(repo, tmp_path, capsys):
    base = git(repo, "rev-parse", "HEAD")
    commit(repo, {"reviews/verdict.md": "ok\n"})
    code, payload, _ = ladder_json(capsys, *scope_args(repo, scope_request(tmp_path), base))
    assert (code, payload) == (0, {"in_scope": True, "out_of_scope": []})


def test_scope_out_of_scope_is_exit_1_and_lists_paths(repo, tmp_path, capsys):
    base = git(repo, "rev-parse", "HEAD")
    commit(repo, {"reviews/verdict.md": "ok\n", "src/code.py": "x = 2\n"})
    code, payload, _ = ladder_json(capsys, *scope_args(repo, scope_request(tmp_path), base))
    assert (code, payload) == (1, {"in_scope": False, "out_of_scope": ["src/code.py"]})


def test_scope_invalid_inputs_are_exit_2(repo, tmp_path, capsys):
    base = git(repo, "rev-parse", "HEAD")
    commit(repo, {"reviews/verdict.md": "ok\n"})
    invalid(capsys, *scope_args(repo, tmp_path / "missing.md", base))  # unreadable request
    invalid(capsys, *scope_args(repo, scope_request(tmp_path), "no-such-ref"))  # git refuses the ref
    invalid(capsys, *scope_args(repo, scope_request(tmp_path, allowed="[]"), base))  # empty scope refused
    invalid(capsys, *scope_args(repo, scope_request(tmp_path), base, head=base))  # nothing changed


# ---------------------------------------------------------------- pack and verify-pack

def pack_args(repo: Path, out: Path, *extra: object, exclude: tuple[str, ...] = tuple(EXCLUDE)) -> tuple[object, ...]:
    args: list[object] = ["pack", "--repo", repo, "--commit", "HEAD", "--out", out]
    for pattern in exclude:
        args += ["--exclude", pattern]
    return (*args, *extra)


def test_pack_builds_archive_and_manifest(repo, tmp_path, capsys):
    out = tmp_path / "blind.tar"
    code, manifest, _ = ladder_json(capsys, *pack_args(repo, out))
    assert code == 0
    assert manifest["commit"] == git(repo, "rev-parse", "HEAD")
    assert sorted(manifest["files"]) == ["reviews/README.md", "src/code.py"]
    assert manifest["excluded_count"] == 1 and manifest["overlay_applied"] is False
    assert json.loads(Path(f"{out}.manifest.json").read_text(encoding="utf-8")) == manifest
    with tarfile.open(out) as tar:
        assert "results/out.txt" not in tar.getnames()


def test_pack_overlay_enters_the_archive_only(repo, tmp_path, capsys):
    planted = tmp_path / "planted.py"
    planted.write_text("x = 2\n", encoding="utf-8")
    out = tmp_path / "blind.tar"
    code, manifest, _ = ladder_json(capsys, *pack_args(repo, out, "--overlay", f"src/code.py={planted}"))
    assert code == 0 and manifest["overlay_applied"] is True
    with tarfile.open(out) as tar:
        assert tar.extractfile("src/code.py").read() == b"x = 2\n"
    assert (repo / "src" / "code.py").read_text(encoding="utf-8") == "x = 1\n"  # the branch is untouched


@pytest.mark.parametrize("overlay", ["src/code.py", "=file", "src/code.py=", "no/such/path.py=OVERLAY", "src/code.py=MISSING"])
def test_pack_invalid_overlay(repo, tmp_path, capsys, overlay):
    planted = tmp_path / "planted.py"
    planted.write_text("x = 2\n", encoding="utf-8")
    overlay = overlay.replace("OVERLAY", str(planted)).replace("MISSING", str(tmp_path / "missing"))
    out = tmp_path / "blind.tar"
    invalid(capsys, *pack_args(repo, out, "--overlay", overlay))
    assert not out.exists()


def test_pack_overlay_named_twice_is_invalid(repo, tmp_path, capsys):
    planted = tmp_path / "planted.py"
    planted.write_text("x = 2\n", encoding="utf-8")
    invalid(capsys, *pack_args(repo, tmp_path / "b.tar", "--overlay", f"src/code.py={planted}", "--overlay", f"src/code.py={planted}"))


def test_pack_refusals_are_exit_2(repo, tmp_path, capsys):
    invalid(capsys, *pack_args(repo, tmp_path / "a.tar", exclude=("typo/**",)))  # pattern matching nothing
    invalid(capsys, *pack_args(repo, tmp_path / "b.tar", "--forbid", "SECRET", exclude=("src/**",)))  # leak through a kept file
    invalid(capsys, *pack_args(repo, tmp_path / "c.tar", exclude=("**",)))  # nothing left
    out = tmp_path / "d.tar"
    ladder(capsys, *pack_args(repo, out))
    invalid(capsys, *pack_args(repo, out))  # never overwrites


def test_pack_without_exclusion_is_refused_by_argparse(repo, tmp_path, capsys):
    with pytest.raises(SystemExit) as stop:
        cli_main(["ladder", "pack", "--repo", str(repo), "--commit", "HEAD", "--out", str(tmp_path / "x.tar")])
    assert stop.value.code == 2
    assert "--exclude" in capsys.readouterr().err
    assert not (tmp_path / "x.tar").exists()


def test_verify_pack_accepts_a_built_archive(repo, tmp_path, capsys):
    out = tmp_path / "blind.tar"
    ladder(capsys, *pack_args(repo, out))
    code, payload, _ = ladder_json(capsys, "verify-pack", "--archive", out, "--exclude", "results/**", "--forbid", "SECRET")
    assert (code, payload) == (0, {"accepted": True, "members": ["reviews/README.md", "src/code.py"]})


def test_verify_pack_refuses_a_leaking_archive_with_exit_1(repo, tmp_path, capsys):
    leaky = tmp_path / "leaky.tar"
    ladder(capsys, *pack_args(repo, leaky, exclude=("src/**",)))  # keeps results/out.txt
    code, payload, err = ladder_json(capsys, "verify-pack", "--archive", leaky, "--exclude", "results/**")
    assert code == 1 and payload["accepted"] is False and "results/out.txt" in payload["reason"] and err == ""
    code, payload, _ = ladder_json(capsys, "verify-pack", "--archive", leaky, "--exclude", "src/**", "--forbid", "SECRET 42")
    assert code == 1 and payload["accepted"] is False


def test_verify_pack_refuses_a_non_canonical_archive(tmp_path, capsys):
    forged = tmp_path / "forged.tar"
    with tarfile.open(forged, "w") as tar:
        info = tarfile.TarInfo("src/code.py")
        info.size = 5
        info.mtime = 1234567890  # the builder zeroes dates
        tar.addfile(info, io.BytesIO(b"x = 1"))
    code, payload, _ = ladder_json(capsys, "verify-pack", "--archive", forged, "--exclude", "results/**")
    assert code == 1 and payload["accepted"] is False


@pytest.mark.parametrize("content", [b"not a tar archive" * 100, b"", b"\x00" * 5])
def test_verify_pack_unreadable_archive_is_exit_2(tmp_path, capsys, content):
    # WP8: a corrupt, empty or non-tar file is a bad input (exit 2), not a verdict (exit 1).
    garbage = tmp_path / "garbage.tar"
    garbage.write_bytes(content)
    invalid(capsys, "verify-pack", "--archive", garbage, "--exclude", "results/**")


def test_verify_pack_truncated_archive_is_exit_2(repo, tmp_path, capsys):
    good = tmp_path / "good.tar"
    ladder(capsys, *pack_args(repo, good))
    data = good.read_bytes()
    assert len(data) > 600
    truncated = tmp_path / "truncated.tar"
    truncated.write_bytes(data[:600])  # inside the data of the first member
    invalid(capsys, "verify-pack", "--archive", truncated, "--exclude", "results/**")
    # control: the complete archive is still read
    assert ladder_json(capsys, "verify-pack", "--archive", good, "--exclude", "results/**")[0] == 0


def test_verify_pack_missing_archive_is_exit_2(tmp_path, capsys):
    invalid(capsys, "verify-pack", "--archive", tmp_path / "missing.tar", "--exclude", "results/**")
    invalid(capsys, "verify-pack", "--archive", tmp_path, "--exclude", "results/**")  # a directory


# ---------------------------------------------------------------- canary

def seal(capsys, *extra: object, description: str = "off-by-one in the loop bound") -> tuple[int, dict, str]:
    return ladder_json(capsys, "canary-seal", "--description", description, *extra)


def plant_args(ledger: Path, lot_id: str = "lot-1") -> tuple[object, ...]:
    return ("--ledger", ledger, "--lot-id", lot_id, "--repo", "owner/repo", "--verifier", "agy", "--utc", UTC_PLANT)


def reveal(capsys, ledger: Path, salt: str, *extra: object, lot_id: str = "lot-1",
           description: str = "off-by-one in the loop bound") -> tuple[int, dict, str]:
    return ladder_json(
        capsys, "canary-reveal", "--ledger", ledger, "--lot-id", lot_id, "--salt", salt,
        "--description", description, "--utc", UTC_OUTCOME, *extra,
    )


def test_seal_prints_commitment_and_a_fresh_salt(capsys):
    code, first, _ = seal(capsys)
    assert code == 0 and first["planted"] is False
    assert canary.verify_reveal(first["commitment"], bytes.fromhex(first["salt"]), "off-by-one in the loop bound")
    assert seal(capsys)[1]["salt"] != first["salt"]
    assert not canary.verify_reveal(first["commitment"], bytes.fromhex(first["salt"]), "another description")


def test_seal_can_record_the_plant(tmp_path, capsys):
    ledger = tmp_path / "canary.jsonl"
    code, sealed, _ = seal(capsys, *plant_args(ledger))
    assert code == 0 and sealed["planted"] is True
    entry = json.loads(ledger.read_text(encoding="utf-8"))
    assert entry["kind"] == "plant" and entry["commitment"] == sealed["commitment"] and "salt" not in entry
    assert sealed["salt"] not in ledger.read_text(encoding="utf-8")


def test_seal_records_the_plant_at_the_current_time_by_default(tmp_path, capsys):
    ledger = tmp_path / "canary.jsonl"
    code, _, _ = seal(capsys, "--ledger", ledger, "--lot-id", "lot-1", "--repo", "owner/repo", "--verifier", "agy")
    assert code == 0
    assert json.loads(ledger.read_text(encoding="utf-8"))["utc"].endswith("Z")


@pytest.mark.parametrize("missing", ["--lot-id", "--repo", "--verifier"])
def test_seal_partial_plant_arguments_are_invalid(tmp_path, capsys, missing):
    ledger = tmp_path / "canary.jsonl"
    args = list(plant_args(ledger))
    at = args.index(missing)
    del args[at : at + 2]
    invalid(capsys, "canary-seal", "--description", "x", *args)
    assert not ledger.exists()
    invalid(capsys, "canary-seal", "--description", "x", "--lot-id", "lot-1")  # no ledger at all


def test_seal_refusals_are_exit_2(tmp_path, capsys):
    invalid(capsys, "canary-seal", "--description", "   ")  # empty description
    ledger = tmp_path / "canary.jsonl"
    seal(capsys, *plant_args(ledger))
    invalid(capsys, "canary-seal", "--description", "x", *plant_args(ledger))  # second plant for one lot
    invalid(capsys, "canary-seal", "--description", "x", *plant_args(ledger, lot_id="bad lot"))  # bad lot id
    invalid(capsys, "canary-seal", "--description", "x", *plant_args(tmp_path / "no" / "dir" / "l.jsonl"))  # unwritable ledger


def test_reveal_records_the_outcome(tmp_path, capsys):
    ledger = tmp_path / "canary.jsonl"
    sealed = seal(capsys, *plant_args(ledger))[1]
    code, payload, _ = reveal(capsys, ledger, sealed["salt"], "--found")
    assert (code, payload) == (0, {"recorded": True, "lot_id": "lot-1", "found": True})
    assert canary.report_counts(ledger, "lot-1") is True
    assert canary.detection_rates(ledger) == {"agy": {"found": 1, "closed": 1}}


def test_reveal_of_a_missed_canary_is_recorded_as_not_found(tmp_path, capsys):
    ledger = tmp_path / "canary.jsonl"
    sealed = seal(capsys, *plant_args(ledger))[1]
    code, payload, _ = reveal(capsys, ledger, sealed["salt"])
    assert (code, payload["found"]) == (0, False)
    assert canary.report_counts(ledger, "lot-1") is False


def test_reveal_at_the_current_time_by_default(tmp_path, capsys):
    ledger = tmp_path / "canary.jsonl"
    sealed = seal(capsys, "--ledger", ledger, "--lot-id", "lot-1", "--repo", "r/r", "--verifier", "agy", "--utc", "2026-01-01T00:00:00Z")[1]
    code, _, _ = ladder_json(
        capsys, "canary-reveal", "--ledger", ledger, "--lot-id", "lot-1", "--salt", sealed["salt"],
        "--description", "off-by-one in the loop bound",
    )
    assert code == 0 and json.loads(ledger.read_text(encoding="utf-8").splitlines()[1])["utc"].endswith("Z")


def refused_reveal(capsys, ledger: Path, salt: str, **kwargs: str) -> None:
    before = ledger.read_text(encoding="utf-8") if ledger.exists() else None
    code, payload, err = reveal(capsys, ledger, salt, **kwargs)
    assert code == 1 and payload["recorded"] is False and payload["reason"] and err == ""
    assert (ledger.read_text(encoding="utf-8") if ledger.exists() else None) == before  # nothing recorded


def test_reveal_that_does_not_open_the_commitment_is_refused(tmp_path, capsys):
    ledger = tmp_path / "canary.jsonl"
    sealed = seal(capsys, *plant_args(ledger))[1]
    refused_reveal(capsys, ledger, sealed["salt"], description="another description")  # wrong description
    refused_reveal(capsys, ledger, canary.new_salt().hex())  # wrong salt
    refused_reveal(capsys, ledger, sealed["salt"], lot_id="lot-2")  # lot never planted


def test_second_reveal_for_one_lot_is_refused(tmp_path, capsys):
    ledger = tmp_path / "canary.jsonl"
    sealed = seal(capsys, *plant_args(ledger))[1]
    assert reveal(capsys, ledger, sealed["salt"], "--found")[0] == 0
    refused_reveal(capsys, ledger, sealed["salt"])


def test_reveal_with_a_ledger_that_does_not_exist_is_exit_2_and_creates_nothing(tmp_path, capsys):
    missing = tmp_path / "missing.jsonl"
    invalid(capsys, "canary-reveal", "--ledger", missing, "--lot-id", "lot-1", "--salt", "00" * 32, "--description", "x")
    assert not missing.exists()


def test_reveal_with_a_salt_that_is_not_hexadecimal_is_exit_2(tmp_path, capsys):
    invalid(capsys, "canary-reveal", "--ledger", tmp_path / "l.jsonl", "--lot-id", "lot-1", "--salt", "zz", "--description", "x")


def test_reveal_with_an_unreadable_ledger_is_exit_2(tmp_path, capsys):
    invalid(capsys, "canary-reveal", "--ledger", tmp_path, "--lot-id", "lot-1", "--salt", "00" * 32, "--description", "x")  # a directory


def planted_ledger(tmp_path: Path, capsys, name: str = "canary.jsonl") -> tuple[Path, str]:
    ledger = tmp_path / name
    return ledger, seal(capsys, *plant_args(ledger))[1]["salt"]


def invalid_reveal(capsys, ledger: Path, **changes: object) -> None:
    """A reveal with one bad argument is exit 2 and leaves the ledger as it was."""
    args = {"lot-id": "lot-1", "salt": "00" * 32, "description": "off-by-one in the loop bound", "utc": UTC_OUTCOME}
    args.update({key.replace("_", "-"): value for key, value in changes.items()})
    before = ledger.read_bytes() if ledger.is_file() else None
    argv: list[object] = ["canary-reveal", "--ledger", ledger]
    for key, value in args.items():
        argv += [f"--{key}", value]
    invalid(capsys, *argv)
    assert (ledger.read_bytes() if ledger.is_file() else None) == before


@pytest.mark.parametrize(
    "salt",
    ["", "zz" * 32, "00" * 31, "00" * 33, " " + "00" * 32, "00 " * 31 + "00", "+" + "0" * 63, "0x" + "00" * 31],
)
def test_reveal_with_a_malformed_salt_is_exit_2(tmp_path, capsys, salt):
    ledger, _ = planted_ledger(tmp_path, capsys)
    invalid_reveal(capsys, ledger, salt=salt)


def test_reveal_accepts_an_upper_case_salt(tmp_path, capsys):  # control of the salt check
    ledger, salt = planted_ledger(tmp_path, capsys)
    assert reveal(capsys, ledger, salt.upper())[0] == 0


@pytest.mark.parametrize("lot_id", ["bad lot", "", "lot\n1", "abc/"])
def test_reveal_with_a_malformed_lot_id_is_exit_2(tmp_path, capsys, lot_id):
    ledger, salt = planted_ledger(tmp_path, capsys)
    invalid_reveal(capsys, ledger, lot_id=lot_id, salt=salt)


@pytest.mark.parametrize(
    "utc",
    ["", "yesterday", "2026-12-31T10:00:00+00:00", "2026-12-31", "2026-13-31T10:00:00Z", "2026-12-31T10:00:00 Z", "2026-12-31T10:00:00Z\n"],
)
def test_reveal_with_a_malformed_utc_is_exit_2(tmp_path, capsys, utc):
    ledger, salt = planted_ledger(tmp_path, capsys)
    invalid_reveal(capsys, ledger, salt=salt, utc=utc)


def test_reveal_dated_before_its_plant_is_exit_2(tmp_path, capsys):
    ledger, salt = planted_ledger(tmp_path, capsys)
    invalid_reveal(capsys, ledger, salt=salt, utc="2026-12-29T10:00:00Z")


@pytest.mark.parametrize("description", ["", "   ", "off-by-one\nin the loop", "tab\tsep", "zero\u200bwidth"])
def test_reveal_with_a_malformed_description_is_exit_2(tmp_path, capsys, description):
    ledger, salt = planted_ledger(tmp_path, capsys)
    invalid_reveal(capsys, ledger, salt=salt, description=description)


@pytest.mark.parametrize(
    "content",
    [
        b"not json\n",
        b"{}\n",
        b'{"kind": "plant"}\n',
        b"truncated line without newline",
        b"\xff\xfe\n",
    ],
)
def test_reveal_with_a_corrupt_ledger_is_exit_2(tmp_path, capsys, content):
    ledger = tmp_path / "canary.jsonl"
    ledger.write_bytes(content)
    invalid_reveal(capsys, ledger)


def test_reveal_with_a_ledger_that_is_already_inconsistent_is_exit_2(tmp_path, capsys):
    # Two lots closed with one salt: the second line is corruption of the ledger, not a refused reveal.
    ledger, salt = planted_ledger(tmp_path, capsys)
    assert reveal(capsys, ledger, salt, "--found")[0] == 0
    lines = ledger.read_text(encoding="utf-8").splitlines()
    plant = json.loads(lines[0])
    second_commitment = canary.seal("another defect", bytes.fromhex(salt))
    forged_plant = {**plant, "lot_id": "lot-2", "commitment": second_commitment}
    forged_outcome = {**json.loads(lines[1]), "lot_id": "lot-2", "description": "another defect"}
    with ledger.open("a", encoding="utf-8") as handle:
        for entry in (forged_plant, forged_outcome):
            handle.write(json.dumps(entry, sort_keys=True) + "\n")
    invalid_reveal(capsys, ledger, lot_id="lot-3", salt=salt)


def test_reveal_with_a_read_only_ledger_is_exit_2(tmp_path, capsys):
    ledger, salt = planted_ledger(tmp_path, capsys)
    ledger.chmod(0o444)
    if os.access(ledger, os.W_OK):
        pytest.skip("permissions are not enforced for this user")
    invalid_reveal(capsys, ledger, salt=salt)


def test_reveal_of_a_reused_salt_is_refused_with_exit_1(tmp_path, capsys):
    ledger, salt = planted_ledger(tmp_path, capsys)
    assert reveal(capsys, ledger, salt, "--found")[0] == 0
    # A second lot sealed with the salt that lot-1 has just made public.
    canary.record_plant(ledger, "lot-2", "owner/repo", "agy", canary.seal("second defect", bytes.fromhex(salt)), UTC_PLANT)
    before = ledger.read_bytes()
    code, payload, err = reveal(capsys, ledger, salt, lot_id="lot-2", description="second defect")
    assert (code, payload["recorded"], err) == (1, False, "")
    assert "already revealed" in payload["reason"]
    assert ledger.read_bytes() == before


def test_reveal_of_a_closed_lot_and_of_an_unknown_lot_name_their_reason(tmp_path, capsys):
    ledger, salt = planted_ledger(tmp_path, capsys)
    assert reveal(capsys, ledger, salt)[0] == 0
    assert "already has an outcome" in reveal(capsys, ledger, salt)[1]["reason"]
    assert "no canary was planted" in reveal(capsys, ledger, salt, lot_id="lot-9")[1]["reason"]


def test_seal_with_an_empty_utc_is_exit_2(tmp_path, capsys):
    ledger = tmp_path / "canary.jsonl"
    invalid(capsys, "canary-seal", "--description", "x", *plant_args(ledger)[:-2], "--utc", "")  # not "now" in disguise
    assert not ledger.exists()


# ---------------------------------------------------------------- verify-pack: malformed calls are exit 2

def built_archive(repo: Path, tmp_path: Path, capsys, name: str = "blind.tar") -> Path:
    out = tmp_path / name
    assert ladder(capsys, *pack_args(repo, out))[0] == 0
    return out


@pytest.mark.parametrize(
    "extra",
    [
        ("--exclude", ""),  # an empty glob
        ("--forbid", ""),  # an empty forbidden string
        ("--exclude", "**/" * 7 + "x"),  # a glob that is too expensive
    ],
)
def test_verify_pack_with_a_malformed_argument_is_exit_2(repo, tmp_path, capsys, extra):
    out = built_archive(repo, tmp_path, capsys)
    invalid(capsys, "verify-pack", "--archive", out, "--exclude", "results/**", *extra)


def test_verify_pack_with_an_unreadable_archive_is_exit_2(repo, tmp_path, capsys):
    out = built_archive(repo, tmp_path, capsys)
    out.chmod(0)
    if os.access(out, os.R_OK):
        pytest.skip("permissions are not enforced for this user")
    invalid(capsys, "verify-pack", "--archive", out, "--exclude", "results/**")


def test_verify_pack_still_refuses_with_exit_1_when_the_arguments_are_well_formed(repo, tmp_path, capsys):
    leaky = tmp_path / "leaky.tar"
    ladder(capsys, *pack_args(repo, leaky, exclude=("src/**",)))
    assert ladder_json(capsys, "verify-pack", "--archive", leaky, "--exclude", "results/**")[0] == 1
    assert ladder_json(capsys, "verify-pack", "--archive", leaky, "--exclude", "src/**", "--forbid", "SECRET")[0] == 1


# ---------------------------------------------------------------- pack --manifest-out

def test_pack_manifest_out_writes_the_manifest_elsewhere(repo, tmp_path, capsys):
    kept = tmp_path / "orchestrator"
    kept.mkdir()
    handed = tmp_path / "reviewer"
    handed.mkdir()
    out = handed / "blind.tar"
    manifest_path = kept / "blind.manifest.json"
    code, manifest, _ = ladder_json(capsys, *pack_args(repo, out, "--manifest-out", manifest_path))
    assert code == 0
    assert json.loads(manifest_path.read_text(encoding="utf-8")) == manifest
    assert sorted(path.name for path in handed.iterdir()) == ["blind.tar"]  # nothing beside the archive


def test_pack_manifest_out_refusals_are_exit_2_and_write_nothing(repo, tmp_path, capsys):
    taken = tmp_path / "taken.json"
    taken.write_text("keep", encoding="utf-8")
    invalid(capsys, *pack_args(repo, tmp_path / "a.tar", "--manifest-out", taken))  # never overwritten
    assert taken.read_text(encoding="utf-8") == "keep" and not (tmp_path / "a.tar").exists()
    same = tmp_path / "b.tar"
    invalid(capsys, *pack_args(repo, same, "--manifest-out", same))  # the archive is not its own manifest
    assert not same.exists()
    invalid(capsys, *pack_args(repo, tmp_path / "c.tar", "--manifest-out", tmp_path / "no" / "dir" / "m.json"))
    assert not (tmp_path / "c.tar").exists()


# ---------------------------------------------------------------- capacity

def write_events(path: Path, events: list[dict]) -> Path:
    path.write_text("".join(json.dumps(event) + "\n" for event in events), encoding="utf-8")
    return path


def event(kind: str, day: int, lot_id: str, repo: str = "owner/repo") -> dict:
    return {"kind": kind, "utc": f"2026-12-{day:02d}T00:00:00Z", "data": {"repo": repo, "lot_id": lot_id}}


def test_capacity_open(tmp_path, capsys):
    ledger = write_events(tmp_path / "events.jsonl", [event("review_request", 1, "a"), event("review_request", 2, "other", "x/y")])
    code, payload, _ = ladder_json(capsys, "capacity", "--ledger", ledger, "--repo", "owner/repo")
    assert code == 0
    assert payload == {
        "repo": "owner/repo", "pending": 1, "max_pending": 2, "may_open_production": True,
        "overdue": None, "max_days": None, "orphan_verdicts": 0, "malformed_requests": 0,
    }


def test_capacity_overdue(tmp_path, capsys):
    events = [
        {"kind": "review_request", "utc": "2026-12-01T00:00:00Z", "data": {"repo": "owner/repo", "lot_id": "l1"}},
        {"kind": "review_request", "utc": "2026-12-02T00:00:00Z", "data": {"repo": "owner/repo", "lot_id": "l2"}},
        {"kind": "review_request", "utc": "2026-12-03T00:00:00Z", "data": {"repo": "owner/repo", "lot_id": "l3"}},
    ]
    ledger = write_events(tmp_path / "events.jsonl", events)
    code, payload, _ = ladder_json(
        capsys, "capacity", "--ledger", ledger, "--repo", "owner/repo",
        "--now-utc", "2026-12-09T00:00:00Z", "--max-days", 7,
    )
    assert (code, payload["may_open_production"], payload["overdue"], payload["max_days"]) == (1, False, False, 7)
    code, payload, _ = ladder_json(
        capsys, "capacity", "--ledger", ledger, "--repo", "owner/repo",
        "--now-utc", "2026-12-11T00:00:00Z", "--max-days", 7,
    )
    assert (code, payload["may_open_production"], payload["overdue"]) == (1, False, True)
    # each flag alone asks for the check, with the default of the other
    code, payload, _ = ladder_json(
        capsys, "capacity", "--ledger", ledger, "--repo", "owner/repo", "--now-utc", "2026-12-11T00:00:00Z"
    )
    assert (code, payload["overdue"], payload["max_days"]) == (1, True, 7)
    code, payload, _ = ladder_json(capsys, "capacity", "--ledger", ledger, "--repo", "owner/repo", "--max-days", 1)
    assert (code, payload["overdue"], payload["max_days"]) == (1, True, 1)
    # the cap is the caller's: with three lots allowed, nothing is in excess
    code, payload, _ = ladder_json(
        capsys, "capacity", "--ledger", ledger, "--repo", "owner/repo", "--max-pending", 3,
        "--now-utc", "2026-12-11T00:00:00Z",
    )
    assert (code, payload["overdue"]) == (1, False)


@pytest.mark.parametrize("kinds", [("review_request",), ("review_request", "review_verdict")])
def test_capacity_still_answers_when_an_event_is_dated_in_the_future(tmp_path, capsys, kinds):
    times = ["2026-12-01T00:00:00Z", "2999-01-01T00:00:00Z"][-len(kinds):]
    ledger = write_events(
        tmp_path / "events.jsonl",
        [{"kind": k, "utc": t, "data": {"repo": "owner/repo", "lot_id": "l1"}} for k, t in zip(kinds, times)],
    )
    code, payload, _ = ladder_json(capsys, "capacity", "--ledger", ledger, "--repo", "owner/repo")
    assert (code, payload["may_open_production"], payload["overdue"]) == (0, True, None)
    invalid(capsys, "capacity", "--ledger", ledger, "--repo", "owner/repo", "--max-days", 7)


def test_capacity_full_queue_is_exit_1(tmp_path, capsys):
    ledger = write_events(
        tmp_path / "events.jsonl",
        [event("review_request", 1, "a"), event("review_request", 2, "b"), event("review_request", 3, "c"), event("review_verdict", 4, "c")],
    )
    code, payload, _ = ladder_json(capsys, "capacity", "--ledger", ledger, "--repo", "owner/repo")
    assert (code, payload["pending"], payload["may_open_production"]) == (1, 2, False)
    # The same ledger lets a lot open under a higher ceiling, and a verdict frees the queue.
    assert ladder_json(capsys, "capacity", "--ledger", ledger, "--repo", "owner/repo", "--max-pending", 3)[0] == 0
    with ledger.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(event("review_verdict", 5, "a")) + "\n")
    assert ladder_json(capsys, "capacity", "--ledger", ledger, "--repo", "owner/repo")[0] == 0


def test_capacity_counts_unusable_events_apart(tmp_path, capsys):
    ledger = write_events(tmp_path / "events.jsonl", [event("review_verdict", 1, "ghost"), {"kind": "review_request", "utc": "bad"}])
    _, payload, _ = ladder_json(capsys, "capacity", "--ledger", ledger, "--repo", "owner/repo")
    assert (payload["pending"], payload["orphan_verdicts"], payload["malformed_requests"]) == (0, 1, 1)


def test_capacity_invalid_inputs_are_exit_2(tmp_path, capsys):
    good = write_events(tmp_path / "events.jsonl", [event("review_request", 1, "a")])
    invalid(capsys, "capacity", "--ledger", tmp_path / "missing.jsonl", "--repo", "owner/repo")
    bad = tmp_path / "bad.jsonl"
    bad.write_text("{not json}\n", encoding="utf-8")
    invalid(capsys, "capacity", "--ledger", bad, "--repo", "owner/repo")
    invalid(capsys, "capacity", "--ledger", good, "--repo", "not a repo")
    invalid(capsys, "capacity", "--ledger", good, "--repo", "owner/repo", "--max-pending", -1)
    invalid(capsys, "capacity", "--ledger", good, "--repo", "owner/repo", "--max-days", -1)
    invalid(capsys, "capacity", "--ledger", good, "--repo", "owner/repo", "--now-utc", "not-a-date")


def test_canary_status_rates_and_may_review_alone(tmp_path, capsys):
    ledger = tmp_path / "canary.jsonl"
    # Plant and close 5 lots for agy: only 1 found -> below default min_found=2 -> exit 1
    for i in range(1, 6):
        _, sealed, _ = seal(capsys, *plant_args(ledger, lot_id=f"lot-{i}"), description=f"bug-{i}")
        args = ["canary-reveal", "--ledger", ledger, "--lot-id", f"lot-{i}", "--salt", sealed["salt"], "--description", f"bug-{i}"]
        if i == 1:
            args.append("--found")
        assert ladder_json(capsys, *args)[0] == 0

    code, payload, _ = ladder_json(capsys, "canary-status", "--ledger", ledger)
    assert code == 0
    assert payload == {"rates": {"agy": {"found": 1, "closed": 5}}}

    code, payload, _ = ladder_json(capsys, "canary-status", "--ledger", ledger, "--verifier", "agy")
    assert (code, payload["may_review_alone"], payload["min_found"], payload["window"]) == (1, False, 2, 5)
    assert "found 1 of the last 5" in payload["reason"]

    code, payload, _ = ladder_json(capsys, "canary-status", "--ledger", ledger, "--verifier", "agy", "--min-found", 1, "--window", 5)
    assert (code, payload["may_review_alone"]) == (0, True)

    # only lot-1 was found, so a window of the last 4 lots holds no canary found
    code, payload, _ = ladder_json(capsys, "canary-status", "--ledger", ledger, "--verifier", "agy", "--min-found", 1, "--window", 4)
    assert (code, payload["may_review_alone"], payload["window"], payload["closed"]) == (1, False, 4, 5)

    code, payload, _ = ladder_json(capsys, "canary-status", "--ledger", ledger, "--verifier", "claude")
    assert (code, payload["may_review_alone"], payload["reason"], payload["closed"]) == (0, True, "not enough lots", 0)


def test_canary_status_invalid_inputs_are_exit_2(tmp_path, capsys):
    invalid(capsys, "canary-status", "--ledger", tmp_path / "missing.jsonl")
    bad = tmp_path / "bad.jsonl"
    bad.write_text("{corrupt}\n", encoding="utf-8")
    invalid(capsys, "canary-status", "--ledger", bad)
    ledger = tmp_path / "canary.jsonl"
    seal(capsys, *plant_args(ledger))
    invalid(capsys, "canary-status", "--ledger", ledger, "--verifier", "agy", "--min-found", 6, "--window", 5)
    invalid(capsys, "canary-status", "--ledger", ledger, "--verifier", "agy", "--min-found", 0, "--window", 5)
    invalid(capsys, "canary-status", "--ledger", ledger, "--min-found", 2)
    invalid(capsys, "canary-status", "--ledger", ledger, "--window", 5)


# ---------------------------------------------------------------- scoreboard

def row(**changes: object) -> dict:
    base = {
        "model": "gwaya", "family": "local_open_weight", "task_type": "lean_proof", "verification_kind": "exact",
        "accepted": True, "canary_found": None, "cost_usd": 0.5, "utc": "2026-12-31T10:00:00Z",
    }
    base.update(changes)
    return base


def write_rows(path: Path, rows: list[dict]) -> Path:
    path.write_text("".join(json.dumps(item) + "\n" for item in rows), encoding="utf-8")
    return path


def test_scoreboard_summary_is_counted_not_estimated(tmp_path, capsys):
    rows = write_rows(tmp_path / "rows.jsonl", [row(), row(accepted=False, cost_usd=1.5), row(model="claude", family="anthropic")])
    code, payload, _ = ladder_json(capsys, "scoreboard", "--rows", rows)
    assert code == 0
    by_model = {item["model"]: item for item in payload["summary"]}
    assert by_model["gwaya"]["rows"] == 2 and by_model["gwaya"]["acceptance_rate"] == 0.5
    assert by_model["gwaya"]["cost_usd_total"] == 2.0 and by_model["gwaya"]["cost_usd_per_accepted"] == 2.0
    assert by_model["claude"]["task_type"] == "lean_proof"
    assert payload["accepted_local_ratio"] == 0.5
    assert payload["ready_for_learned_router"] == {"lean_proof": False}


def test_scoreboard_without_rows_or_judgement(tmp_path, capsys):
    empty = tmp_path / "empty.jsonl"
    empty.write_text("", encoding="utf-8")
    code, payload, _ = ladder_json(capsys, "scoreboard", "--rows", empty)
    assert (code, payload["summary"], payload["accepted_local_ratio"]) == (0, [], None)
    unjudged = write_rows(tmp_path / "unjudged.jsonl", [row(accepted=None)])
    _, payload, _ = ladder_json(capsys, "scoreboard", "--rows", unjudged)
    assert payload["summary"][0]["acceptance_rate"] is None and payload["accepted_local_ratio"] is None


def test_scoreboard_markdown(tmp_path, capsys):
    rows = write_rows(tmp_path / "rows.jsonl", [row()])
    code, out, _ = ladder(capsys, "scoreboard", "--rows", rows, "--markdown")
    assert code == 0
    lines = out.splitlines()
    assert lines[0].startswith("| model | task_type |") and lines[1].startswith("|") and lines[2].startswith("| gwaya | lean_proof |")
    with pytest.raises(json.JSONDecodeError):
        json.loads(out)


def test_scoreboard_invalid_inputs_are_exit_2(tmp_path, capsys):
    invalid(capsys, "scoreboard", "--rows", tmp_path / "missing.jsonl")
    invalid(capsys, "scoreboard", "--rows", tmp_path / "missing.jsonl", "--markdown")
    broken = write_rows(tmp_path / "broken.jsonl", [row(cost_usd=-1)])  # a negative cost is refused
    invalid(capsys, "scoreboard", "--rows", broken)
    unterminated = tmp_path / "unterminated.jsonl"
    unterminated.write_text(json.dumps(row()), encoding="utf-8")
    invalid(capsys, "scoreboard", "--rows", unterminated)


# ---------------------------------------------------------------- wiring

def test_ladder_needs_a_subcommand(capsys):
    with pytest.raises(SystemExit) as stop:
        cli_main(["ladder"])
    assert stop.value.code == 2
    capsys.readouterr()
    with pytest.raises(SystemExit) as stop:
        cli_main(["ladder", "vote"])
    assert stop.value.code == 2


def test_output_is_one_json_document(capsys):
    _, out, err = ladder(capsys, "stamp", "--tier", "L", "--level", 1)
    assert json.loads(out) == {"stamp": "L proposed, level 1"} and err == ""

import hashlib
import io
import json
import subprocess
import tarfile

import pytest

from agora_control.ladder import blind_pack
from agora_control.ladder.blind_pack import build_blind_pack, verify_blind_pack

EXCLUDE = ["results/*"]


def git(repo, *args, stdin=None):
    result = subprocess.run(
        ["git", "-C", str(repo), *args], input=stdin, capture_output=True, check=True
    )
    return result.stdout.decode("utf-8", "replace").strip()


def write(repo, path, text):
    target = repo / path
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(text, encoding="utf-8")


def commit_all(repo, message="c"):
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", message)
    return git(repo, "rev-parse", "HEAD")


@pytest.fixture
def repo(tmp_path):
    root = tmp_path / "repo"
    root.mkdir()
    git(root, "init", "-q")
    for key, value in (
        ("user.name", "tester"),
        ("user.email", "test@example.invalid"),
        ("commit.gpgsign", "false"),
        ("core.autocrlf", "false"),
    ):
        git(root, "config", key, value)
    write(root, "src/a.py", "print('a')\n")
    write(root, "run.sh", "#!/bin/sh\n")
    (root / "run.sh").chmod(0o755)
    write(root, "results/out.txt", "SECRET-VALUE 42\n")
    write(root, "results/é/deep.txt", "x\n")
    commit_all(root)
    return root


def build(repo, out, exclude=EXCLUDE, commit="HEAD", **kwargs):
    return build_blind_pack(repo, commit, out, exclude, **kwargs)


def members(path):
    with tarfile.open(path, "r:") as tar:
        return {m.name: tar.extractfile(m).read() for m in tar.getmembers()}


def refused(repo, tmp_path, match, **kwargs):
    out = tmp_path / "refused.tar"
    with pytest.raises(ValueError, match=match):
        build(repo, out, **kwargs)
    assert not out.exists()
    assert not (tmp_path / "refused.tar.manifest.json").exists()


def test_build_archive_and_manifest(repo, tmp_path):
    out = tmp_path / "pack.tar"
    manifest = build(repo, out)
    content = members(out)
    assert sorted(content) == ["run.sh", "src/a.py"]
    assert json.loads((tmp_path / "pack.tar.manifest.json").read_text()) == manifest
    assert manifest == {
        "commit": git(repo, "rev-parse", "HEAD"),
        "archive_sha256": hashlib.sha256(out.read_bytes()).hexdigest(),
        "files": {name: hashlib.sha256(data).hexdigest() for name, data in content.items()},
        "exclude_globs": EXCLUDE,
        "excluded_count": 2,
        "overlay_applied": False,
    }
    with tarfile.open(out) as tar:
        infos = tar.getmembers()
    assert [i.name for i in infos] == ["run.sh", "src/a.py"]
    assert [i.mode for i in infos] == [0o755, 0o644]
    assert all((i.mtime, i.uid, i.gid, i.uname, i.gname) == (0, 0, 0, "", "") for i in infos)
    assert verify_blind_pack(out, EXCLUDE, ["SECRET-VALUE"]) == ["run.sh", "src/a.py"]


def test_deterministic(repo, tmp_path):
    first = build(repo, tmp_path / "one.tar")
    second = build(repo, tmp_path / "two.tar")
    assert first == second
    assert (tmp_path / "one.tar").read_bytes() == (tmp_path / "two.tar").read_bytes()


def test_reads_the_commit_not_the_working_tree(repo, tmp_path):
    old = git(repo, "rev-parse", "HEAD")
    write(repo, "src/a.py", "print('new')\n")
    commit_all(repo)
    write(repo, "src/a.py", "dirty\n")
    write(repo, "untracked.txt", "u\n")
    build(repo, tmp_path / "old.tar", commit=old)
    assert members(tmp_path / "old.tar")["src/a.py"] == b"print('a')\n"
    build(repo, tmp_path / "head.tar")
    assert members(tmp_path / "head.tar")["src/a.py"] == b"print('new')\n"
    assert "untracked.txt" not in members(tmp_path / "head.tar")


def test_replace_refs_are_ignored(repo, tmp_path):
    original = git(repo, "rev-parse", "HEAD:src/a.py")
    other = git(repo, "hash-object", "-w", "--stdin", stdin=b"replaced\n")
    git(repo, "replace", original, other)
    build(repo, tmp_path / "p.tar")
    assert members(tmp_path / "p.tar")["src/a.py"] == b"print('a')\n"


def test_git_environment_cannot_redirect(repo, tmp_path, monkeypatch):
    monkeypatch.setenv("GIT_DIR", str(tmp_path / "nowhere"))
    assert build(repo, tmp_path / "p.tar")["excluded_count"] == 2


@pytest.mark.parametrize(
    "path, pattern, expected",
    [
        ("results/a/b.json", "results/*", True),
        ("x.json", "**/x.json", True),
        ("d/e/x.json", "**/x.json", True),
        ("a/b", "a/**/b", True),
        ("a/c/b", "a/**/b", True),
        ("ab", "a**/b", False),
        ("Results/a", "results/*", False),
        ("results/a", "results", False),
    ],
)
def test_pattern_semantics(path, pattern, expected):
    assert blind_pack._matches(path, pattern) is expected


@pytest.mark.parametrize(
    "exclude, match",
    [
        ([], "no exclusion given"),
        ("results/*", "not one string"),
        ([""], "non-empty strings"),
        ([3], "non-empty strings"),
        (["results/*", "resutls/*"], "matches no file: 'resutls"),
        (["*"], "every file is excluded"),
    ],
)
def test_exclusion_refusals(repo, tmp_path, exclude, match):
    refused(repo, tmp_path, match, exclude=exclude)


@pytest.mark.parametrize("forbidden", ["SECRET", [""], [b"x"]])
def test_forbidden_argument_refusals(repo, tmp_path, forbidden):
    refused(repo, tmp_path, "forbidden_strings", forbidden_strings=forbidden)


def test_forbidden_string_in_kept_content(repo, tmp_path):
    write(repo, "notes.md", "the answer is SECRET-VALUE\n")
    commit_all(repo)
    with pytest.raises(ValueError, match="forbidden string #0.*notes.md") as info:
        build(repo, tmp_path / "p.tar", forbidden_strings=["SECRET-VALUE"])
    assert "SECRET-VALUE" not in str(info.value)
    assert not (tmp_path / "p.tar").exists()


def test_forbidden_string_in_kept_path(repo, tmp_path):
    refused(repo, tmp_path, "forbidden string", forbidden_strings=["a.py"])


def test_overlay_changes_the_archive_only(repo, tmp_path):
    head = git(repo, "rev-parse", "HEAD")
    manifest = build(
        repo, tmp_path / "p.tar", overlay={"src/a.py": "print('b')\n", "run.sh": b"#!/bin/bash\n"}
    )
    assert members(tmp_path / "p.tar")["src/a.py"] == b"print('b')\n"
    assert manifest["overlay_applied"] is True
    assert set(manifest) == {
        "commit", "archive_sha256", "files", "exclude_globs", "excluded_count", "overlay_applied"
    }
    assert manifest["files"]["src/a.py"] == hashlib.sha256(b"print('b')\n").hexdigest()
    assert (repo / "src/a.py").read_text() == "print('a')\n"
    assert git(repo, "rev-parse", "HEAD") == head
    assert git(repo, "status", "--porcelain") == ""


def test_empty_overlay_is_not_applied(repo, tmp_path):
    assert build(repo, tmp_path / "p.tar", overlay={})["overlay_applied"] is False


@pytest.mark.parametrize(
    "overlay, match",
    [
        ({"nope.py": "x"}, "absent from the commit or excluded"),
        ({"results/out.txt": "x"}, "absent from the commit or excluded"),
        ({"src/a.py": 1}, "str or bytes"),
        ({"src/a.py": "print('a')\n"}, "does not change"),
    ],
)
def test_overlay_refusals(repo, tmp_path, overlay, match):
    refused(repo, tmp_path, match, overlay=overlay)


def test_overlay_cannot_bring_in_a_forbidden_string(repo, tmp_path):
    refused(
        repo, tmp_path, "forbidden string",
        overlay={"src/a.py": "SECRET-VALUE"}, forbidden_strings=["SECRET-VALUE"],
    )


@pytest.mark.parametrize("name", ["p.tar", "p.tar.manifest.json"])
def test_never_overwrites(repo, tmp_path, name):
    (tmp_path / name).write_text("keep")
    with pytest.raises(ValueError, match="already exists"):
        build(repo, tmp_path / "p.tar")
    assert (tmp_path / name).read_text() == "keep"
    assert [p.name for p in tmp_path.iterdir() if p.is_file()] == [name]


@pytest.mark.parametrize("commit", ["no-such-ref", "--all", "HEAD:src/a.py"])
def test_bad_commit(repo, tmp_path, commit):
    refused(repo, tmp_path, "git rev-parse failed", commit=commit)


def test_not_a_repository(tmp_path):
    with pytest.raises(ValueError, match="git rev-parse failed"):
        build(tmp_path, tmp_path / "p.tar")


def test_symlink_refused_unless_excluded(repo, tmp_path):
    (repo / "link").symlink_to("results/out.txt")
    commit_all(repo)
    refused(repo, tmp_path, "not a regular file.*link")
    manifest = build(repo, tmp_path / "p.tar", exclude=["results/*", "link"])
    assert "link" not in manifest["files"]


def test_submodule_refused(repo, tmp_path):
    head = git(repo, "rev-parse", "HEAD")
    git(repo, "update-index", "--add", "--cacheinfo", f"160000,{head},sub")
    git(repo, "commit", "-q", "-m", "gitlink")
    refused(repo, tmp_path, "not a regular file.*sub")


def commit_raw_path(repo, raw_name):
    """Commit a tree with one hand-written entry name next to an excluded file."""
    blob = git(repo, "rev-parse", "HEAD:src/a.py")
    listing = b"100644 blob %s\t%s\x00100644 blob %s\tdrop\x00" % (
        blob.encode(), raw_name, blob.encode()
    )
    tree = git(repo, "mktree", "-z", stdin=listing)
    return git(repo, "commit-tree", tree, "-m", "raw")


@pytest.mark.parametrize(
    "raw_name, match", [(b"bad\xff", "not valid UTF-8"), (b"a\\b", "non-canonical")]
)
def test_odd_path_names_refused(repo, tmp_path, raw_name, match):
    commit = commit_raw_path(repo, raw_name)
    refused(repo, tmp_path, match, commit=commit, exclude=["drop"])


def test_missing_object(repo, tmp_path):
    oid = git(repo, "rev-parse", "HEAD:src/a.py")
    (repo / ".git" / "objects" / oid[:2] / oid[2:]).unlink()
    refused(repo, tmp_path, "missing or is not a file")


# verify_blind_pack: hand-built archives


def info_for(name, data=b"x", **fields):
    info = tarfile.TarInfo(name)
    info.size = len(data)
    info.mode = 0o644
    for key, value in fields.items():
        setattr(info, key, value)
    return info, data


def make_tar(path, *entries, mode="w", **kwargs):
    kwargs.setdefault("format", tarfile.PAX_FORMAT)
    with tarfile.open(path, mode, **kwargs) as tar:
        for info, data in entries:
            tar.addfile(info, io.BytesIO(data) if info.isreg() else None)
    return path


def test_verify_accepts_a_canonical_handmade_archive(tmp_path):
    path = make_tar(tmp_path / "t.tar", info_for("ok"))
    assert verify_blind_pack(path, EXCLUDE) == ["ok"]


@pytest.mark.parametrize(
    "entries, match",
    [
        ([info_for("results/out.txt")], "excluded file"),
        ([info_for("/etc/x")], "non-canonical"),
        ([info_for("../x")], "non-canonical"),
        ([info_for("a/../results/out.txt")], "non-canonical"),
        ([info_for("./results/out.txt")], "non-canonical"),
        ([info_for("a//b")], "non-canonical"),
        ([info_for("a\\b")], "non-canonical"),
        ([info_for("l", b"", type=tarfile.SYMTYPE, linkname="/etc/x")], "not a regular file"),
        ([info_for("d", b"", type=tarfile.DIRTYPE)], "not a regular file"),
        ([info_for("a"), info_for("a")], "duplicate member"),
        ([info_for("a", b"has SECRET")], "forbidden string"),
        ([info_for("SECRET")], "forbidden string"),
        ([info_for("a", mode=0o4755)], "permission mode"),
        ([info_for("a", mtime=5)], "not canonical"),
        ([info_for("a", uname="someone")], "not canonical"),
        ([info_for("a", pax_headers={"comment": "SECRET"})], "not canonical"),
        ([info_for("b"), info_for("a")], "not canonical"),
        ([], "archive is empty"),
    ],
)
def test_verify_refusals(tmp_path, entries, match):
    path = make_tar(tmp_path / "t.tar", *entries)
    with pytest.raises(ValueError, match=match):
        verify_blind_pack(path, EXCLUDE, ["SECRET"])


def test_verify_refuses_trailing_bytes(tmp_path):
    path = make_tar(tmp_path / "t.tar", info_for("a"))
    path.write_bytes(path.read_bytes() + b"SECRET")
    with pytest.raises(ValueError, match="not canonical"):
        verify_blind_pack(path, EXCLUDE, ["SECRET"])


def test_verify_refuses_compressed_broken_and_absent(tmp_path):
    compressed = make_tar(tmp_path / "t.tgz", info_for("a"), mode="w:gz")
    (tmp_path / "junk").write_bytes(b"junk" * 300)
    for path in (compressed, tmp_path / "junk", tmp_path / "absent"):
        with pytest.raises(ValueError, match="cannot read the archive"):
            verify_blind_pack(path, EXCLUDE)


def test_verify_argument_refusals(tmp_path):
    path = make_tar(tmp_path / "t.tar", info_for("a"))
    with pytest.raises(ValueError, match="no exclusion given"):
        verify_blind_pack(path, [])
    with pytest.raises(ValueError, match="forbidden_strings"):
        verify_blind_pack(path, EXCLUDE, "a")

"""Tests of rule 6 (review scope), with for each check a control that it must reject."""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

from agora_control.ladder.scope import (
    ScopeVerdict,
    changed_paths_from_name_status,
    check_scope,
    main,
    parse_review_scope,
)

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "check_review_scope.py"


def request_text(body: str = "review_scope:\n  allowed_paths: [reviews]\n") -> str:
    return f"# Request\n\nPlease review.\n\n```yaml\n{body}```\n"


def test_in_scope():
    assert check_scope(["reviews/a.md", "reviews\\sub\\b.py"], ["reviews/"]) == ScopeVerdict(True, ())
    assert check_scope([], ["reviews"]).in_scope
    assert check_scope(["b/x/y"], ["a", "b\\x\\"]).in_scope


@pytest.mark.parametrize("path", ["reviews2/x", "reviews", "src/reviews/x", "Reviews/x", "a.md"])
def test_out_of_scope(path):
    assert check_scope(["reviews/ok", path], ["reviews"]) == ScopeVerdict(False, (path,))


@pytest.mark.parametrize("path", [
    "/etc/x", "C:\\x", "\\x", "reviews/../src/x", "reviews\\..\\x", "", " ", "./x", "a//b", "a/", "a\nb", None,
])
def test_refused_changed_path(path):
    with pytest.raises(ValueError):
        check_scope([path], ["reviews"])


@pytest.mark.parametrize("allowed", [
    [], "reviews", [""], ["/reviews"], [".."], ["."], ["a/../b"], ["rev*"], ["a//"], ["/"], [3],
])
def test_refused_allowed_dirs(allowed):
    with pytest.raises(ValueError):
        check_scope(["reviews/x"], allowed)


def test_refused_changed_paths_as_string():
    with pytest.raises(ValueError):
        check_scope("reviews/x", ["reviews"])


def test_parse_review_scope():
    assert parse_review_scope(request_text()) == ["reviews"]
    text = "````md\n```yaml\nreview_scope: {allowed_paths: [src]}\n```\n````\n~~~yml\nother: 1\n~~~\n"
    crlf = (text + request_text()).replace("\n", "\r\n")
    assert parse_review_scope(crlf) == ["reviews"]


@pytest.mark.parametrize("text", [
    "no block at all",
    "review_scope:\n  allowed_paths: [reviews]\n",
    "```\nreview_scope: {allowed_paths: [reviews]}\n```\n",
    "```yaml\nreview_scope: {allowed_paths: [reviews]}\n",
    request_text() + request_text("review_scope: {allowed_paths: [src]}\n"),
    request_text("review_scope: {allowed_paths: [reviews]}\nreview_scope: {allowed_paths: [src]}\n"),
    request_text() + request_text("a: [\n"),
    request_text("? [a]\n: 1\n"),
    request_text("review_scope: [reviews]\n"),
    request_text("review_scope: {}\n"),
    request_text("review_scope: {allowed_paths: [reviews], extra: 1}\n"),
    request_text("review_scope: {allowed_paths: reviews}\n"),
    request_text("review_scope: {allowed_paths: []}\n"),
    request_text("review_scope: {allowed_paths: [..]}\n"),
    request_text("review_scope: {allowed_paths: [!!python/name:os.system '']}\n"),
])
def test_refused_request(text):
    with pytest.raises(ValueError):
        parse_review_scope(text)


def test_name_status_counts_both_sides_of_rename_and_copy():
    output = "M\ta\nA\tb\nD\tc\r\nT\td\nR100\tsrc/e\treviews/e\nC75\tf\treviews/f\n\n"
    assert changed_paths_from_name_status(output) == [
        "a", "b", "c", "d", "src/e", "reviews/e", "f", "reviews/f"]
    assert changed_paths_from_name_status("") == []


@pytest.mark.parametrize("output", [
    "U\ta", "X\ta", "Z\ta", "M", "M\t", "M\ta\tb", "R100\ta", "R\ta\tb", 'M\t"a\\tb"', "M a",
])
def test_refused_name_status(output):
    with pytest.raises(ValueError):
        changed_paths_from_name_status(output)


def git(repo: Path, *args: str) -> str:
    env = {key: value for key, value in os.environ.items() if not key.startswith("GIT_")}
    env.update(GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1")
    return subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True, text=True, env=env).stdout


def commit(repo: Path, files: dict[str, str]) -> str:
    for name, content in files.items():
        (repo / name).parent.mkdir(parents=True, exist_ok=True)
        (repo / name).write_text(content, encoding="utf-8")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "--allow-empty", "-m", "c")
    return git(repo, "rev-parse", "HEAD").strip()


@pytest.fixture
def repo(tmp_path):
    path = tmp_path / "repo"
    path.mkdir()
    git(path, "init", "-q", "-b", "main")
    git(path, "config", "user.name", "Test")
    git(path, "config", "user.email", "test@example.invalid")
    commit(path, {"src/code.py": "x = 1\n" * 20, "reviews/README.md": "r\n"})
    request = tmp_path / "request.md"
    request.write_text(request_text(), encoding="utf-8")
    return path


def run(repo: Path, base: str, head: str, request: Path | None = None) -> int:
    request = request or repo.parent / "request.md"
    return main(["--base", base, "--head", head, "--request", str(request), "--repo", str(repo)])


def test_main_in_scope(repo, capsys):
    base = git(repo, "rev-parse", "HEAD").strip()
    head = commit(repo, {"reviews/report é.md": "ok\n"})
    assert run(repo, base, head) == 0
    assert "in scope" in capsys.readouterr().out


def test_main_out_of_scope_lists_paths(repo, capsys):
    base = git(repo, "rev-parse", "HEAD").strip()
    head = commit(repo, {"reviews/r.md": "ok\n", "reviews2/x": "no\n"})
    assert run(repo, base, head) == 1
    out = capsys.readouterr().out
    assert "reviews2/x" in out and "reviews/r.md" not in out


def test_main_rename_into_scope_is_refused(repo, capsys):
    base = git(repo, "rev-parse", "HEAD").strip()
    git(repo, "mv", "src/code.py", "reviews/code.py")
    head = commit(repo, {})
    assert run(repo, base, head) == 1
    assert "src/code.py" in capsys.readouterr().out


def test_main_ignores_what_only_the_base_changed_and_git_env(repo, monkeypatch):
    git(repo, "switch", "-q", "-c", "review")
    head = commit(repo, {"reviews/r.md": "ok\n"})
    git(repo, "switch", "-q", "main")
    commit(repo, {"src/other.py": "y\n"})
    monkeypatch.setenv("GIT_DIR", str(repo.parent / "nowhere"))
    assert run(repo, "main", head) == 0


def test_main_request_inside_repository(repo):
    base = commit(repo, {"reviews/request.md": request_text()})
    head = commit(repo, {"reviews/r.md": "ok\n"})
    assert run(repo, base, head, repo / "reviews/request.md") == 0
    wider = commit(repo, {"reviews/request.md": request_text("review_scope: {allowed_paths: [src, reviews]}\n"),
                          "src/code.py": "x = 2\n"})
    assert run(repo, base, wider, repo / "reviews/request.md") == 2


def test_main_invalid_inputs(repo, tmp_path):
    base = git(repo, "rev-parse", "HEAD").strip()
    head = commit(repo, {"reviews/r.md": "ok\n"})
    assert run(repo, base, "no-such-ref") == 2
    assert run(repo, "--all", head) == 2
    assert run(repo, head, head) == 2  # empty diff
    assert run(repo, base, head, tmp_path / "missing.md") == 2
    bad = tmp_path / "bad.md"
    bad.write_text("nothing", encoding="utf-8")
    assert run(repo, base, head, bad) == 2
    assert run(tmp_path, base, head) == 2  # not a repository
    assert main([]) == 2
    assert main(["--help"]) == 2  # help must not read as "in scope"


def test_empty_repo_path_never_means_the_current_directory(repo, tmp_path, monkeypatch, capsys):
    """D6: ``--repo ""`` used to run git in the current directory and give a verdict."""
    base = git(repo, "rev-parse", "HEAD").strip()
    head = commit(repo, {"reviews/r.md": "ok\n"})
    request = tmp_path / "request.md"
    monkeypatch.chdir(repo)
    # Control: the same call with an explicit directory gives a verdict.
    assert main(["--base", base, "--head", head, "--request", str(request), "--repo", "."]) == 0
    capsys.readouterr()
    assert main(["--base", base, "--head", head, "--request", str(request), "--repo", ""]) == 2
    assert "repository path" in capsys.readouterr().err


class _BytesPath:
    def __fspath__(self):
        return b"."


@pytest.mark.parametrize("bad", ["", " ", "a\x00b", None, 5, b".", _BytesPath()])
def test_git_helper_refuses_empty_or_non_path_repo(bad):
    from agora_control.ladder.scope import _git

    with pytest.raises(ValueError, match="repository path"):
        _git(bad, "status")


def test_run_accepts_a_path_like_repo(repo, tmp_path):
    from agora_control.ladder.scope import _run

    """R4: the empty-repo fix made a Path repository fail; a str and a Path give the same verdict."""
    base = head_of(repo)
    head = commit(repo, {"reviews/r.md": "ok\n"})
    (tmp_path / "request.md").write_text("```yaml\nreview_scope:\n  allowed_paths: [reviews]\n```\n")
    by_str = _run(base, head, str(tmp_path / "request.md"), str(repo))
    by_path = _run(base, head, str(tmp_path / "request.md"), repo)
    assert by_str == by_path and by_path.in_scope
    with pytest.raises(ValueError, match="repository path"):
        _run(base, head, str(tmp_path / "request.md"), _BytesPath())


def test_main_unrelated_histories(repo):
    base = git(repo, "rev-parse", "HEAD").strip()
    git(repo, "switch", "-q", "--orphan", "other")
    head = commit(repo, {"reviews/r.md": "ok\n"})
    assert run(repo, base, head) == 2


def test_script_is_a_thin_wrapper(repo):
    base = git(repo, "rev-parse", "HEAD").strip()
    head = commit(repo, {"src/new.py": "no\n"})
    done = subprocess.run(
        [sys.executable, str(SCRIPT), "--base", base, "--head", head,
         "--request", str(repo.parent / "request.md"), "--repo", str(repo)],
        capture_output=True, text=True, check=False,
    )
    assert done.returncode == 1 and "src/new.py" in done.stdout


def test_main_two_merge_bases_is_refused(repo, capsys):
    root = git(repo, "rev-parse", "HEAD").strip()
    left = commit(repo, {"reviews/left": "l\n"})
    git(repo, "switch", "-q", "-c", "right", root)
    right = commit(repo, {"reviews/right": "r\n"})
    git(repo, "merge", "-q", "--no-ff", "-m", "m", left)
    one = git(repo, "rev-parse", "HEAD").strip()
    git(repo, "switch", "-q", "main")
    git(repo, "merge", "-q", "--no-ff", "-m", "m", right)
    assert run(repo, "main", one) == 2
    assert "merge base" in capsys.readouterr().err


WIDE = "review_scope: {allowed_paths: [src, reviews]}\n"
SCOPE = "review_scope: {allowed_paths: [reviews]}\n"


def head_of(repo: Path) -> str:
    return git(repo, "rev-parse", "HEAD").strip()


@pytest.mark.parametrize("allowed", [["rev?"], ["rev[ab]"], b"reviews", {"reviews": 1}, {"reviews"}, None])
def test_refused_allowed_dirs_more(allowed):
    with pytest.raises(ValueError):
        check_scope(["reviews/x"], allowed)


@pytest.mark.parametrize("changed", ["abc", b"", {}, None, ["a\x00b"], ["a\x1bb"], ["a\x7fb"]])
def test_refused_changed_paths_more(changed):
    with pytest.raises(ValueError):
        check_scope(changed, ["reviews"])


@pytest.mark.parametrize("text", [
    None,
    b"```yaml\nreview_scope: {allowed_paths: [reviews]}\n```\n",
    request_text("x: !!python/object/apply:os.getcwd []\n" + SCOPE),
    request_text("!!map [a]\n"),
    request_text("a: " + "[" * 5000 + "]" * 5000 + "\n"),
    request_text("review_scope: {allowed_paths: {src: 1}}\n"),
    request_text() + "```yaml\nx: 1\n",
    "````\n```\n```yaml\nreview_scope: {allowed_paths: [src]}\n```\n```\n````\n",
    "```yaml\n" + SCOPE + "``` text\n",
    request_text() + "```yaml title=a\nreview_scope: {allowed_paths: [src]}\n```\n",
    request_text() + "> ```yaml\n> review_scope: {allowed_paths: [src]}\n> ```\n",
    request_text() + "- \"review_scope\": {allowed_paths: [src]}\n",
    "<!--\n" + request_text() + "-->\n",
    "text <!-- a --> <!-- b\n" + request_text() + "-->\n",
], ids=["none", "bytes", "apply-tag", "map-tag", "deep", "mapping-paths", "unclosed-after-valid",
        "short-closing-fence", "closing-with-info", "second-block-attribute", "blockquote", "list-item",
        "html-comment", "html-comment-reopened"])
def test_refused_request_more(text):
    with pytest.raises(ValueError):
        parse_review_scope(text)


@pytest.mark.parametrize("text", [
    "```YAML\n" + SCOPE + "```\n",
    "  ```yaml\n  " + SCOPE + "  ```\n",
    "``` yaml title=a\n" + SCOPE + "```\n",
    "<!-- note -->\n```\n<!--\n```\n" + request_text(),
])
def test_accepted_request_variants(text):
    assert parse_review_scope(text) == ["reviews"]


@pytest.mark.parametrize("output", ['R100\t"a"\tb', 'R100\ta\t"b"'])
def test_refused_rename_with_one_quoted_name(output):
    with pytest.raises(ValueError):
        changed_paths_from_name_status(output)


def test_main_abbreviated_option_is_refused(repo, capsys):
    base = head_of(repo)
    head = commit(repo, {"reviews/r.md": "ok\n"})
    assert main(["--base", base, "--head", head, "--requ", str(repo.parent / "request.md"),
                 "--repo", str(repo)]) == 2
    assert "--request" in capsys.readouterr().err


def test_main_git_failure_is_named(repo, capsys):
    assert run(repo, head_of(repo), "no-such-ref") == 2
    assert "git rev-parse failed" in capsys.readouterr().err


def test_main_request_in_another_worktree(repo, capsys):
    base = commit(repo, {"reviews/request.md": request_text()})
    head = commit(repo, {"reviews/request.md": request_text(WIDE), "src/code.py": "x = 2\n"})
    other = repo.parent / "other"
    git(repo, "worktree", "add", "-q", "--detach", str(other), head)
    assert run(repo, base, head, other / "reviews/request.md") == 2
    assert "modifies the request" in capsys.readouterr().err


def test_main_retargeted_symlink_request_is_refused(repo, capsys):
    (repo / "reviews/request.md").symlink_to("narrow.md")
    base = commit(repo, {"reviews/narrow.md": request_text(), "reviews/wide.md": request_text(WIDE)})
    (repo / "reviews/request.md").unlink()
    (repo / "reviews/request.md").symlink_to("wide.md")
    head = commit(repo, {"src/code.py": "x = 2\n"})
    assert run(repo, base, head, repo / "reviews/request.md") == 2
    assert "symbolic link" in capsys.readouterr().err


def test_main_symlinked_directories(repo, capsys):
    base = commit(repo, {"reviews/request.md": request_text()})
    head = commit(repo, {"reviews/r.md": "ok\n"})
    (repo / "alias").symlink_to("reviews")
    assert run(repo, base, head, repo / "alias/request.md") == 2
    assert "symbolic link" in capsys.readouterr().err
    outside = repo.parent / "outside"
    outside.symlink_to(repo, target_is_directory=True)
    assert run(repo, base, head, outside / "reviews/request.md") == 0


def test_main_request_is_read_from_the_merge_base(repo, capsys):
    base = commit(repo, {"reviews/request.md": request_text()})
    head = commit(repo, {"src/code.py": "x = 2\n"})
    (repo / "reviews/request.md").write_text(request_text(WIDE), encoding="utf-8")
    assert run(repo, base, head, repo / "reviews/request.md") == 1
    (repo / "reviews/untracked.md").write_text(request_text(WIDE), encoding="utf-8")
    assert run(repo, base, head, repo / "reviews/untracked.md") == 2
    assert "git cat-file failed" in capsys.readouterr().err


def test_main_request_path_with_parent_component(repo, capsys):
    base = commit(repo, {"reviews/request.md": request_text()})
    head = commit(repo, {"reviews/r.md": "ok\n"})
    spelled = repo / "src/../reviews/request.md"
    assert run(repo, base, head, spelled) == 0
    changed = commit(repo, {"reviews/request.md": request_text() + "more\n"})
    assert run(repo, base, changed, spelled) == 2
    assert "modifies the request" in capsys.readouterr().err


def test_main_sees_submodule_ignored_by_gitmodules(repo, capsys):
    first = head_of(repo)
    (repo / "sub").mkdir()
    (repo / ".gitmodules").write_text(
        '[submodule "sub"]\n\tpath = sub\n\turl = ./sub\n\tignore = all\n', encoding="utf-8")
    git(repo, "add", ".gitmodules")
    git(repo, "update-index", "--add", "--cacheinfo", f"160000,{first},sub")
    git(repo, "commit", "-q", "-m", "submodule")
    base = head_of(repo)
    (repo / "reviews/r.md").write_text("ok\n", encoding="utf-8")
    git(repo, "add", "reviews/r.md")
    git(repo, "update-index", "--cacheinfo", f"160000,{base},sub")
    git(repo, "commit", "-q", "-m", "move submodule")
    assert run(repo, base, head_of(repo)) == 1
    assert "  sub\n" in capsys.readouterr().out


def test_main_ignores_replace_refs(repo):
    base = head_of(repo)
    head = commit(repo, {"reviews/r.md": "ok\n", "src/code.py": "x = 2\n"})
    git(repo, "switch", "-q", "-c", "clean", base)
    clean = commit(repo, {"reviews/r.md": "ok\n"})
    git(repo, "replace", head, clean)
    assert run(repo, base, head) == 1


def test_main_ignores_relative_diff_setting(repo, capsys):
    base = head_of(repo)
    head = commit(repo, {"src/new.py": "no\n", "reviews2/x": "no\n"})
    git(repo, "config", "diff.relative", "true")
    assert main(["--base", base, "--head", head, "--request", str(repo.parent / "request.md"),
                 "--repo", str(repo / "reviews")]) == 1
    assert "src/new.py" in capsys.readouterr().out


def script_run(script: Path, repo: Path, base: str, head: str, *flags: str, **env: str):
    return subprocess.run(
        [sys.executable, *flags, str(script), "--base", base, "--head", head,
         "--request", str(repo.parent / "request.md"), "--repo", str(repo)],
        capture_output=True, text=True, check=False, env={**os.environ, **env},
    )


def test_script_finds_the_package_without_installation(repo):
    base = head_of(repo)
    head = commit(repo, {"reviews/r.md": "ok\n"})
    done = script_run(SCRIPT, repo, base, head, "-S", PYTHONPATH=str(Path(yaml.__file__).parents[1]))
    assert done.returncode == 0, done.stderr


def test_script_import_failure_is_not_a_verdict(repo, tmp_path):
    lonely = tmp_path / "lonely" / "scripts" / SCRIPT.name
    lonely.parent.mkdir(parents=True)
    shutil.copy(SCRIPT, lonely)
    done = script_run(lonely, repo, "a", "b", "-I", "-S")
    assert done.returncode == 2 and "invalid:" in done.stderr


def test_script_lists_names_the_console_cannot_encode(repo):
    base = head_of(repo)
    head = commit(repo, {"src/é.py": "no\n"})
    done = script_run(SCRIPT, repo, base, head, PYTHONIOENCODING="ascii")
    assert done.returncode == 1 and "src/\\xe9.py" in done.stdout and not done.stderr


def test_refused_allowed_paths_mapping_is_named():
    with pytest.raises(ValueError, match="allowed_paths must be a list"):
        parse_review_scope(request_text("review_scope: {allowed_paths: {src: 1}}\n"))


@pytest.mark.parametrize("output", [None, 5, b"M\ta\n", ["M\ta"], object()])
def test_name_status_of_the_wrong_type_is_a_value_error(output):
    """D12: no AttributeError or TypeError for a wrong-type argument."""
    with pytest.raises(ValueError, match="string"):
        changed_paths_from_name_status(output)
    assert changed_paths_from_name_status("") == []  # control


def test_run_refuses_a_directory_or_a_wrong_type_as_request(repo, tmp_path):
    """D12: IsADirectoryError, FileNotFoundError and TypeError become ValueError (``main`` hid them as exit 2)."""
    from agora_control.ladder.scope import _run

    base = git(repo, "rev-parse", "HEAD").strip()
    head = commit(repo, {"reviews/r.md": "ok\n"})
    directory = tmp_path / "a_directory"
    directory.mkdir()
    with pytest.raises(ValueError, match="cannot be read"):
        _run(base, head, str(directory), str(repo))
    with pytest.raises(ValueError, match="cannot be found"):
        _run(base, head, str(tmp_path / "missing.md"), str(repo))
    for bad in (None, 5, b"request.md"):
        with pytest.raises(ValueError, match="must be a path"):
            _run(base, head, bad, str(repo))
    # Control: a readable request in the same place gives a verdict.
    assert _run(base, head, str(tmp_path / "request.md"), str(repo)).in_scope


@pytest.mark.parametrize("status", ["R999", "C999", "R101", "C101", "R200", "R150", "R1000", "R-10", "R+10", "R\uff11\uff10\uff10", "R"])
def test_rename_or_copy_score_above_100_is_refused(status):
    """R999: a similarity score is 000 to 100."""
    with pytest.raises(ValueError, match="unknown status"):
        changed_paths_from_name_status(f"{status}\told\tnew\n")


@pytest.mark.parametrize("status", ["R000", "R001", "R075", "R099", "R100", "C000", "C100", "R5", "R95"])
def test_rename_or_copy_score_up_to_100_is_read(status):
    assert changed_paths_from_name_status(f"{status}\told\tnew\n") == ["old", "new"]

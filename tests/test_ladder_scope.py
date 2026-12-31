"""Tests of rule 6 (review scope), with for each check a control that it must reject."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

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

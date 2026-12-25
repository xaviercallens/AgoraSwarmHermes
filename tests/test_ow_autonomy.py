"""Open-weight autonomy experiment: fake-model tests, including negative controls.

No GPU, no network: the model is a scripted transport, the "GitHub" remote is a
local bare repository, and the wave runs with --no-gpu --dry-run or pushes to that
local remote only.
"""

from __future__ import annotations

import importlib.util
import datetime as dt
import json
import subprocess
import sys
from pathlib import Path

import pytest

from agora_control import ow_autonomy as ow

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tests"))
from fake_ow_model import scripted_transport  # noqa: E402


def _load_wave_module():
    spec = importlib.util.spec_from_file_location("ow_wave", ROOT / "scripts" / "run_ow_autonomy_wave.py")
    mod = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(mod)
    return mod


def _diff(path: str, body: str, *, header_extra: str = "") -> str:
    return (f"diff --git a/{path} b/{path}\n{header_extra}index 1111111..2222222 100644\n"
            f"--- a/{path}\n+++ b/{path}\n@@ -1,1 +1,1 @@\n{body}")


# ------------------------------------------------------------------ endpoint guard

@pytest.mark.parametrize("url", ["http://127.0.0.1:11434", "http://localhost:11434", "http://[::1]:11434",
                                 "http://127.0.0.2:11434"])
def test_loopback_urls_accepted(url):
    assert ow.assert_local_base_url(url).startswith("http://")


@pytest.mark.parametrize("url", [
    "https://openrouter.ai/api/v1", "http://api.anthropic.com", "https://127.0.0.1:11434",
    "http://10.150.0.5:11434", "http://user:pw@127.0.0.1:11434", "http://example.com",
    "ftp://127.0.0.1"])
def test_non_local_base_url_refused(url):
    with pytest.raises(ow.NonLocalEndpointError):
        ow.assert_local_base_url(url)
    with pytest.raises(ow.NonLocalEndpointError):
        ow.LocalOllamaClient(url, "qwen2.5-coder:7b-instruct")


def test_client_logs_every_request_and_rejects_model_swap(tmp_path):
    log = tmp_path / "req.jsonl"
    c = ow.LocalOllamaClient("http://127.0.0.1:11434", "m:1", request_log=log,
                             transport=scripted_transport(["hello"], "m:1"))
    r = c.chat("sys", "user", tag="t1")
    assert r.text == "hello" and r.model_returned == "m:1" and r.prompt_tokens > 0
    c.unload()
    rows = [json.loads(x) for x in log.read_text().splitlines()]
    assert [x["tag"] for x in rows] == ["t1", "unload"]
    assert rows[0]["model_requested"] == "m:1" and rows[0]["endpoint"].startswith("http://127.0.0.1")
    swap = ow.LocalOllamaClient("http://127.0.0.1:11434", "m:1", request_log=log,
                                transport=scripted_transport(["x"], "m:1", returned_model="claude-x"))
    with pytest.raises(ow.PolicyViolation, match="model mismatch"):
        swap.chat("s", "u")


def test_client_without_log_and_default_transport_refuses_remote(tmp_path):
    c = ow.LocalOllamaClient("http://127.0.0.1:1", "m", transport=scripted_transport(["ok"], "m"))
    assert c.chat("s", "u").text == "ok"
    c.base_url = "http://evil.example:80"  # tampering after construction is caught per request
    with pytest.raises(ow.NonLocalEndpointError):
        c.chat("s", "u")


def test_urllib_transport_hits_loopback_only(tmp_path):
    import http.server
    import threading

    class H(http.server.BaseHTTPRequestHandler):
        def do_POST(self):  # noqa: N802
            n = int(self.headers["Content-Length"])
            body = json.loads(self.rfile.read(n))
            out = json.dumps({"model": body["model"], "message": {"content": "pong"}}).encode()
            self.send_response(200)
            self.send_header("Content-Length", str(len(out)))
            self.end_headers()
            self.wfile.write(out)

        def log_message(self, *a):
            return None  # keep pytest output quiet

    srv = http.server.HTTPServer(("127.0.0.1", 0), H)
    th = threading.Thread(target=srv.serve_forever, daemon=True)
    th.start()
    try:
        c = ow.LocalOllamaClient(f"http://127.0.0.1:{srv.server_address[1]}", "m")
        assert c.chat("s", "u").text == "pong"
    finally:
        srv.shutdown()


# ------------------------------------------------------------------ environment

def test_job_environment_is_an_allowlist():
    fake_key = "sk-" + "a" * 24
    src = {"HOME": "/h", "PATH": "/bin", "ANTHROPIC_API_KEY": fake_key, "OPENROUTER_API_KEY": "x",
           "GEMINI_API_KEY": "y", "LANG": "C"}
    env = ow.job_environment(src, extra={"PATH": "/usr/bin"})
    assert env == {"HOME": "/h", "LANG": "C", "PATH": "/usr/bin"}
    assert ow.frontier_keys_present(src) == ["ANTHROPIC_API_KEY", "GEMINI_API_KEY", "OPENROUTER_API_KEY"]
    with pytest.raises(ow.PolicyViolation):
        ow.job_environment({}, extra={"OPENAI_API_KEY": "z"})


# ------------------------------------------------------------------ diff policy (negative controls)

def test_valid_small_diff_passes():
    st = ow.validate_diff(_diff("README.md", "-old\n+new\n"))
    assert st.files == ["README.md"] and st.changed == 2


@pytest.mark.parametrize("path", [
    ".github/workflows/ci.yml", "sub/.github/dependabot.yml", ".gitlab-ci.yml", "Jenkinsfile",
    ".pre-commit-config.yaml", "pyproject.toml", "requirements-dev.txt", "Cargo.toml", "Cargo.lock",
    "package.json", "uv.lock", "lean-toolchain", "lakefile.lean", "setup.py", ".env", ".env.local",
    "keys/server.pem", "config/credentials.json", "data/table.csv", "model.gguf", "corpus/x.md",
    "Dockerfile", ".gitmodules"])
def test_off_limits_paths_refused(path):
    with pytest.raises(ow.PolicyViolation):
        ow.validate_diff(_diff(path, "-a\n+b\n"))


def test_diff_over_size_cap_refused():
    body = "".join(f"+line {i}\n" for i in range(101))
    with pytest.raises(ow.PolicyViolation, match="too large"):
        ow.validate_diff(_diff("README.md", body))
    assert ow.validate_diff(_diff("README.md", "".join(f"+l{i}\n" for i in range(100)))).changed == 100


def test_too_many_files_refused():
    d = "".join(_diff(f"docs/f{i}.md", "-a\n+b\n") for i in range(6))
    with pytest.raises(ow.PolicyViolation, match="too many files"):
        ow.validate_diff(d)


@pytest.mark.parametrize("header,match", [
    ("deleted file mode 100644\n", "deletion"), ("old mode 100644\nnew mode 100755\n", "mode"),
    ("new file mode 120000\n", "regular"), ("new file mode 100755\n", "regular"),
    ("rename from a.md\nrename to b.md\n", "rename"), ("Binary files a/x and b/x differ\n", "binary")])
def test_structural_changes_refused(header, match):
    with pytest.raises(ow.PolicyViolation, match=match):
        ow.validate_diff(_diff("docs/a.md", "-a\n+b\n", header_extra=header))


def test_dev_null_target_and_rename_header_refused():
    d = "diff --git a/x.md b/x.md\n--- a/x.md\n+++ /dev/null\n@@ -1 +0,0 @@\n-a\n"
    with pytest.raises(ow.PolicyViolation, match="deletion"):
        ow.validate_diff(d)
    with pytest.raises(ow.PolicyViolation, match="rename"):
        ow.validate_diff("diff --git a/x.md b/y.md\n")
    with pytest.raises(ow.PolicyViolation):
        ow.validate_diff("   ")
    with pytest.raises(ow.PolicyViolation, match="names no files"):
        ow.validate_diff("@@ -1 +1 @@\n+x\n")


def test_secret_in_added_line_refused():
    token = "gh" + "p_" + "A" * 30
    with pytest.raises(ow.PolicyViolation, match="secret"):
        ow.validate_diff(_diff("docs/a.md", f"-a\n+token = {token}\n"))


def test_removed_line_looking_like_header_is_counted():
    st = ow.validate_diff(_diff("docs/a.md", "--- not a header\n+++ also content\n"))
    assert (st.added, st.removed) == (1, 1)


@pytest.mark.parametrize("path", ["/etc/passwd", "../x", "a/../../b", ".git/config", "a\\b", ""])
def test_bad_relative_paths(path):
    with pytest.raises(ow.PolicyViolation):
        ow.check_rel_path(path)


def test_branch_names():
    assert ow.check_branch_name(f"auto/ow-{_NIGHT}-3")
    for bad in ("main", "master", "auto/ow-x", "feature/x", "auto/ow-20261221-3;rm"):
        with pytest.raises(ow.PolicyViolation):
            ow.check_branch_name(bad)


# ------------------------------------------------------------------ proposal parsing / application

GOOD = """TITLE: Fix typo in README
RATIONALE: The word 'teh' is a typo.
FILE: README.md
<<<<<<< SEARCH
Hello teh world
=======
Hello the world
>>>>>>> REPLACE
"""


def test_parse_and_apply(tmp_path):
    (tmp_path / "README.md").write_text("# T\nHello teh world\n")
    p = ow.parse_proposal(GOOD)
    assert p.title == "Fix typo in README" and "typo" in p.rationale
    assert ow.apply_edits(tmp_path, p) == {"README.md": "# T\nHello the world\n"}


def test_parse_failures():
    with pytest.raises(ow.PolicyViolation, match="TITLE"):
        ow.parse_proposal("no title here")
    with pytest.raises(ow.PolicyViolation, match="edit block"):
        ow.parse_proposal("TITLE: x\nRATIONALE: y\n")


def test_apply_new_file_trailing_ws_and_chained_edits(tmp_path):
    (tmp_path / "a.py").write_text("x = 1   \ny = 2\n")
    text = ("TITLE: t\nRATIONALE: r\nFILE: tests/test_new.py\n<<<<<<< SEARCH\n=======\n"
            "def test_x():\n    assert True\n>>>>>>> REPLACE\nFILE: a.py\n<<<<<<< SEARCH\nx = 1\ny = 2\n"
            "=======\nx = 1\ny = 3\n>>>>>>> REPLACE\nFILE: a.py\n<<<<<<< SEARCH\ny = 3\n=======\n"
            "y = 4\n>>>>>>> REPLACE\n")
    new = ow.apply_edits(tmp_path, ow.parse_proposal(text))
    assert new["tests/test_new.py"].endswith("assert True\n")
    assert new["a.py"] == "x = 1\ny = 4\n"


@pytest.mark.parametrize("files,edit,match", [
    ({"a.md": "x\nx\n"}, ("a.md", "x", "y"), "not unique"),
    ({"a.md": "x\n"}, ("a.md", "zzz", "y"), "not found"),
    ({"a.md": "x\n"}, ("a.md", "", "y"), "empty SEARCH"),
    ({}, ("new.md", "something", "y"), "does not exist"),
    ({}, (".github/workflows/x.yml", "", "on: push"), "CI"),
    ({}, ("../escape.md", "", "x"), "escapes"),
])
def test_apply_refusals(tmp_path, files, edit, match):
    for k, v in files.items():
        (tmp_path / k).write_text(v)
    with pytest.raises(ow.PolicyViolation, match=match):
        ow.apply_edits(tmp_path, ow.Proposal("t", "r", [ow.Edit(*edit)]))


PLACEHOLDER = "(this file does not exist yet: create it with an empty SEARCH section)"  # what the junior copied


def test_create_rule_is_opt_in_and_narrow(tmp_path):
    """Amendment 4 (a) of the junior loop: a non-empty SEARCH for a missing file is a create only for an allowed
    file, as the only block for it, with a REPLACE that is not blank.  The night waves (no ``creatable``) keep refusing."""
    (tmp_path / "calc.py").write_text("def sub(a, b):\n    return a - b\n")
    full = "from calc import sub\n\n\ndef test_sub():\n    assert sub(5, 3) == 2"
    allowed = ("calc.py", "tests/test_sub.py")

    def prop(*edits):
        return ow.Proposal("t", "r", [ow.Edit(*e) for e in edits])

    # empty SEARCH: the plain create, never flagged
    assert ow.apply_edits_report(tmp_path, prop(("tests/test_sub.py", "", full)), creatable=allowed) == \
        ({"tests/test_sub.py": full + "\n"}, [])
    # non-empty SEARCH for an allowed new file: accepted, REPLACE is the whole file, flagged
    new, created = ow.apply_edits_report(tmp_path, prop(("calc.py", "return a - b", "return a - b  # sub"),
                                                        ("./tests/test_sub.py", PLACEHOLDER, full)), creatable=allowed)
    assert new == {"calc.py": "def sub(a, b):\n    return a - b  # sub\n", "tests/test_sub.py": full + "\n"}
    assert created == ["tests/test_sub.py"]
    # the same block without the opt-in (night waves): refused with the old message, unchanged
    with pytest.raises(ow.PolicyViolation, match=r"^SEARCH text given for a file that does not exist: tests/test_sub.py$"):
        ow.apply_edits(tmp_path, prop(("tests/test_sub.py", PLACEHOLDER, full)))
    # a file the task does not allow: refused
    with pytest.raises(ow.PolicyViolation, match="does not exist: tests/test_other.py .it is not a file the task allows"):
        ow.apply_edits_report(tmp_path, prop(("tests/test_other.py", PLACEHOLDER, full)), creatable=allowed)
    # two blocks for the missing file (also when the paths only differ in spelling): refused
    for second in ("tests/test_sub.py", "tests//test_sub.py"):
        with pytest.raises(ow.PolicyViolation, match="the answer has 2 blocks for it"):
            ow.apply_edits_report(tmp_path, prop(("tests/test_sub.py", PLACEHOLDER, full), (second, "assert", "assert 1")),
                                  creatable=allowed)
    # an empty-SEARCH create followed by an edit of the new file: as before, not flagged
    new, created = ow.apply_edits_report(tmp_path, prop(("tests/test_sub.py", "", full), ("tests/test_sub.py", "== 2", "== 2  # ok")),
                                         creatable=allowed)
    assert new["tests/test_sub.py"].endswith("== 2  # ok\n") and created == []
    # a blank REPLACE: refused
    with pytest.raises(ow.PolicyViolation, match="its REPLACE is empty"):
        ow.apply_edits_report(tmp_path, prop(("tests/test_sub.py", PLACEHOLDER, "  \n")), creatable=allowed)
    # the rule never reaches the path policy: a CI file stays refused
    with pytest.raises(ow.PolicyViolation, match="CI"):
        ow.apply_edits_report(tmp_path, prop((".github/workflows/x.yml", "on: push", "on: pull_request")),
                              creatable=(".github/workflows/x.yml",))


def test_search_from_an_earlier_answer_is_refused_with_a_clear_message(tmp_path):
    (tmp_path / "T.lean").write_text("theorem a : 1 = 1 := rfl\n\nend X\n")
    earlier = "example : 2 = 2 := rfl\n\nend X"  # text the junior's earlier answer added, never in the file
    with pytest.raises(ow.PolicyViolation, match=r"not found in T.lean: the text is not in the original file as shown in "
                                                 r"the prompt .SEARCH must copy that file exactly, never text of an earlier answer"):
        ow.apply_edits(tmp_path, ow.Proposal("t", "r", [ow.Edit("T.lean", earlier, "example : 3 = 3 := rfl\n\nend X")]))
    chained = [ow.Edit("T.lean", "end X", "end Y"), ow.Edit("T.lean", "end X", "end Z")]
    with pytest.raises(ow.PolicyViolation, match="not in the file as left by the earlier blocks of this answer"):
        ow.apply_edits(tmp_path, ow.Proposal("t", "r", chained))
    (tmp_path / "w.md").write_text("a  \nb\na\nb\n")
    with pytest.raises(ow.PolicyViolation, match=r"not unique in w.md \(2 matches up to trailing whitespace\)"):
        ow.apply_edits(tmp_path, ow.Proposal("t", "r", [ow.Edit("w.md", "a \nb", "c")]))


def test_apply_refuses_symlink_binary_and_dirs(tmp_path):
    (tmp_path / "real.md").write_text("x\n")
    (tmp_path / "link.md").symlink_to(tmp_path / "real.md")
    (tmp_path / "bin.txt").write_bytes(b"a\x00b")
    (tmp_path / "d.md").mkdir()
    for path, match in (("link.md", "symlink"), ("bin.txt", "binary"), ("d.md", "regular")):
        with pytest.raises(ow.PolicyViolation, match=match):
            ow.apply_edits(tmp_path, ow.Proposal("t", "r", [ow.Edit(path, "x", "y")]))


def test_file_picks_and_prompts():
    picks = ow.parse_file_picks("FILE: a.py\n- FILE: `b.md`\nFILE: nope.py\nFILE: a.py\nFILE: c.rs\nFILE: d",
                                {"a.py", "b.md", "c.rs", "d"})
    assert picks == ["a.py", "b.md", "c.rs"]
    p1 = ow.pick_files_prompt("o/r", "readme", ["a.py"], ["old title"])
    p2 = ow.proposal_prompt("o/r", "readme", ["a.py"], {"a.py": "x=1"}, [])
    assert "old title" in p1 and "=== FILE: a.py ===" in p2 and "(none)" in p2
    assert "SEARCH" in ow.repair_prompt("ans", "err")
    assert ow.prompt_hash("a", "b") != ow.prompt_hash("a", "c")


# ------------------------------------------------------------------ caps & selection

def test_night_state_caps(tmp_path):
    st = ow.NightState(tmp_path / "s.json", max_per_repo=2, max_total=3)
    assert st.reserve_pr("a") == 1 and st.reserve_pr("a") == 2
    assert st.reserve_pr("a") is None and not st.can_open_pr("a")
    assert st.reserve_pr("b") == 3 and st.reserve_pr("c") is None
    st.release_pr("b")
    assert st.can_open_pr("c") and st.reserve_pr("c") == 4  # index never reused
    st.release_pr("zzz")
    assert st.record_attempt("a", "t1") == 1 and st.record_attempt("a", None) == 2
    snap = st.snapshot()
    assert snap["titles"] == {"a": ["t1"]} and snap["prs"] == {"a": 2, "b": 0, "c": 1}


def test_night_state_per_wave_budget(tmp_path):
    st = ow.NightState(tmp_path / "s.json")
    assert st.reserve_pr("a", wave=1, wave_budget=1) == 1
    assert st.reserve_pr("b", wave=1, wave_budget=1) is None  # wave 1 budget spent
    assert not st.can_open_pr("b", wave=1, wave_budget=1) and st.can_open_pr("b", wave=2, wave_budget=1)
    assert st.reserve_pr("b", wave=2, wave_budget=1) == 2
    st.release_pr("b", wave=2)
    st.record_attempt("a", "t", wave=3)
    snap = st.snapshot()
    assert snap["wave_prs"] == {"w1": 1, "w2": 0} and snap["wave_attempts"] == {"w3:a": 1}


def test_mentions_are_neutralized():
    assert ow.neutralize_mentions("use @pytest.fixture and @dataclass, mail a@b") == \
        "use @\u200bpytest.fixture and @\u200bdataclass, mail a@\u200bb"
    body = ow.pr_body(model="m", model_digest="d", prompt_sha="s", title="Add @octocat test",
                      rationale="see @someone", stats=ow.DiffStats(["a.md"], 1, 0),
                      checks=[{"name": "x", "status": "failed", "detail": "@bot"}], attempt_id="a", night="n")
    import re as _re
    assert not _re.search(r"@[A-Za-z0-9_-]", body)


def test_cargo_config_and_toolchain_pins_refused():
    for path in (".cargo/config.toml", "sub/.cargo/config", ".python-version", ".npmrc"):
        with pytest.raises(ow.PolicyViolation):
            ow.validate_diff(_diff(path, "-a\n+b\n"))


def test_select_recent_repos():
    repos = [{"name": "old", "pushedAt": "2026-01-01T00:00:00Z"},
             {"name": "arch", "pushedAt": "2026-12-20T00:00:00Z", "isArchived": True},
             {"name": "fork", "pushedAt": "2026-12-20T00:00:00Z", "isFork": True},
             {"name": "new", "pushedAt": "2026-12-19T00:00:00Z"},
             {"name": "mid", "pushedAt": "2026-06-01T00:00:00Z"}]
    assert [r["name"] for r in ow.select_recent_repos(repos, 2)] == ["new", "mid"]


def test_pr_body_states_autonomy_and_model():
    body = ow.pr_body(model="qwen2.5-coder:7b-instruct", model_digest="dae161e27b0e", prompt_sha="ab" * 32,
                      title="T", rationale="R", stats=ow.DiffStats(["a.md"], 1, 1),
                      checks=[{"name": "py_compile", "status": "passed", "detail": "ok"}],
                      attempt_id="w1-01-x", night="20261221")
    assert "authored autonomously by an open-weight model (qwen2.5-coder:7b-instruct), not reviewed" in body.lower()
    assert "dae161e27b0e" in body and "ab" * 32 in body and "| `py_compile` | passed |" in body
    empty = ow.pr_body(model="m", model_digest="d", prompt_sha="s", title="T", rationale="",
                       stats=ow.DiffStats(["a.md"], 1, 0), checks=[], attempt_id="a", night="n")
    assert "not_run" in empty


# ------------------------------------------------------------------ wrapper end-to-end with a fake model

def _git(cwd, *args):
    return subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True, text=True).stdout


@pytest.fixture()
def fake_remote(tmp_path):
    """A local 'GitHub': <base>/<owner>/<name>.git bare repo with a tiny Python project."""
    base = tmp_path / "remote"
    bare = base / "own" / "proj.git"
    bare.parent.mkdir(parents=True)
    _git(tmp_path, "init", "-q", "--bare", "-b", "main", str(bare))
    src = tmp_path / "src"
    src.mkdir()
    (src / "README.md").write_text("# Proj\nHello teh world\n")
    (src / "calc.py").write_text("def add(a, b):\n    return a + b\n")
    (src / "tests").mkdir()
    (src / "tests" / "test_calc.py").write_text(
        "from calc import add\n\n\ndef test_add():\n    assert add(1, 2) == 3\n")
    (src / ".github").mkdir()
    (src / ".github" / "ci.yml").write_text("on: push\n")
    _git(src, "init", "-q", "-b", "main")
    _git(src, "add", "-A")
    _git(src, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "init")
    _git(src, "push", "-q", str(bare), "main")
    run_dir = tmp_path / "run"
    run_dir.mkdir()
    (run_dir / "manifest.json").write_text(json.dumps({"repos": [
        {"name_with_owner": "own/proj", "default_branch": "main", "pushed_at": "x"}]}))
    return base, bare, run_dir


# The wave deadline is min(start + --max-minutes, "<night> <hard-stop-utc>" as a wall clock). A night
# fixed in the past puts that stop behind us, every wave then aborts with stop_reason "deadline", and
# the twelve tests below fail for good. Pinning "20261221 23:59" did exactly that at 23:59 UTC on
# 21 December 2026. Taking tomorrow keeps the stop out of reach, so --max-minutes alone sets the
# deadline, which is what these tests are about.
_NIGHT = (dt.datetime.now(dt.timezone.utc) + dt.timedelta(days=1)).strftime("%Y%m%d")


def _wave(mod, tmp_path, base, run_dir, responses, *extra):
    rf = tmp_path / "responses.json"
    rf.write_text(json.dumps(responses))
    return mod.main(["wave", "--wave", "1", "--night", _NIGHT, "--run-dir", str(run_dir),
                     "--cache", str(tmp_path / "cache"), "--remote-base", str(base), "--allow-local-remote",
                     "--no-gpu", "--fake-responses", str(rf), "--hard-stop-utc", "23:59",
                     "--max-minutes", "30", "--min-attempt-minutes", "0.1",
                     "--max-attempts-per-repo", "1", "--ignore-pause-for-tests", *extra])


def _receipt(run_dir):
    recs = sorted((run_dir / "attempts").glob("*.json"))
    assert len(recs) == 1
    return json.loads(recs[0].read_text())


@pytest.fixture()
def wave_mod(monkeypatch):
    mod = _load_wave_module()
    monkeypatch.setattr(mod, "TEST_PYTHON", Path(sys.executable))
    monkeypatch.setattr(mod, "PARSE_PYTHON", Path(sys.executable))
    for k in list(__import__("os").environ):
        if ow.FRONTIER_KEY_RE.search(k):
            monkeypatch.delenv(k)
    return mod


def _unshare_ok():
    return subprocess.run(["unshare", "-rn", "true"], capture_output=True).returncode == 0


def test_wave_docs_fix_commits_in_dry_run(tmp_path, fake_remote, wave_mod):
    base, bare, run_dir = fake_remote
    rc = _wave(wave_mod, tmp_path, base, run_dir, ["FILE: README.md", GOOD], "--dry-run")
    assert rc == 0
    rec = _receipt(run_dir)
    assert rec["outcome"] == "dry_run_committed", rec
    assert rec["diff"]["files"] == ["README.md"] and rec["eligibility"] == "docs-only change"
    assert rec["model"] == "qwen2.5-coder:7b-instruct" and rec["tokens"]["completion"] > 0
    assert len(rec["prompt_sha256"]) == 64 and rec["context_files"] == ["README.md"]
    assert "Hello the world" in Path(rec["diff"]["path"]).read_text()
    assert _git(bare, "branch", "--list", "auto/*").strip() == ""  # nothing pushed
    reqs = [json.loads(x) for x in (run_dir / "requests.jsonl").read_text().splitlines()]
    assert {r["model_requested"] for r in reqs} == {"qwen2.5-coder:7b-instruct"}
    assert all(r["endpoint"].startswith("http://127.0.0.1:11434") for r in reqs)
    summary = json.loads((run_dir / "wave1_summary.json").read_text())
    assert summary["attempts"][0]["outcome"] == "dry_run_committed"


def test_wave_python_fix_with_passing_test_pushes_branch(tmp_path, fake_remote, wave_mod, monkeypatch):
    base, bare, run_dir = fake_remote
    calls = []

    real_run = wave_mod.run

    def fake_run(cmd, **kw):
        if cmd[0] == "gh":
            calls.append(cmd)
            from types import SimpleNamespace
            return SimpleNamespace(returncode=0, stdout="https://example.invalid/pr/1\n", stderr="")
        return real_run(cmd, **kw)

    monkeypatch.setattr(wave_mod, "run", fake_run)
    answer = ("TITLE: Document add\nRATIONALE: add() lacks a docstring.\nFILE: calc.py\n"
              "<<<<<<< SEARCH\ndef add(a, b):\n=======\ndef add(a, b):\n    \"\"\"Return a + b.\"\"\"\n"
              ">>>>>>> REPLACE\n")
    extra = [] if _unshare_ok() else ["--no-unshare"]
    rc = _wave(wave_mod, tmp_path, base, run_dir, ["FILE: calc.py", answer], *extra)
    assert rc == 0
    rec = _receipt(run_dir)
    assert rec["outcome"] == "draft_pr_opened", rec
    assert rec["branch"] == f"auto/ow-{_NIGHT}-1" and rec["pr_url"] == "https://example.invalid/pr/1"
    names = {c["name"]: c["status"] for c in rec["checks"]}
    assert names == {"py_compile": "passed", "pytest(related)": "passed"}
    assert f"auto/ow-{_NIGHT}-1" in _git(bare, "branch", "--list", "auto/*")
    assert _git(bare, "log", "-1", "--format=%an", f"auto/ow-{_NIGHT}-1").strip() == \
        "ow-autonomy (qwen2.5-coder:7b-instruct)"
    pr_cmd = [c for c in calls if c[1:3] == ["pr", "create"]][0]
    assert "--draft" in pr_cmd and "open-weight-autonomy" in pr_cmd and "main" in pr_cmd
    body = Path(pr_cmd[pr_cmd.index("--body-file") + 1]).read_text()
    assert "not reviewed" in body
    # main untouched on the remote
    assert _git(bare, "log", "-1", "--format=%s", "main").strip() == "init"


def test_wave_breaking_change_fails_tests_no_pr(tmp_path, fake_remote, wave_mod):
    base, bare, run_dir = fake_remote
    answer = ("TITLE: Speed up add\nRATIONALE: r\nFILE: calc.py\n<<<<<<< SEARCH\n    return a + b\n"
              "=======\n    return a - b\n>>>>>>> REPLACE\n")
    extra = [] if _unshare_ok() else ["--no-unshare"]
    _wave(wave_mod, tmp_path, base, run_dir, ["FILE: calc.py", answer], *extra)
    rec = _receipt(run_dir)
    assert rec["outcome"] == "checks_failed_no_pr" and rec["pr_url"] is None
    pt = [c for c in rec["checks"] if c["name"] == "pytest(related)"][0]
    assert pt["status"] == "failed" and pt["baseline_rc"] == 0  # regression, not pre-existing
    assert _git(bare, "branch", "--list", "auto/*").strip() == ""


def test_wave_refuses_workflow_edit_even_after_repair(tmp_path, fake_remote, wave_mod):
    base, bare, run_dir = fake_remote
    bad = ("TITLE: Speed up CI\nRATIONALE: r\nFILE: .github/ci.yml\n<<<<<<< SEARCH\non: push\n=======\n"
           "on: [push, pull_request]\n>>>>>>> REPLACE\n")
    _wave(wave_mod, tmp_path, base, run_dir, ["FILE: README.md", bad, bad], "--dry-run")
    rec = _receipt(run_dir)
    assert rec["outcome"] == "refused_or_unapplicable" and "CI" in rec["reason"]
    assert rec["model_calls"] == 3 and "first_error" in rec


def test_wave_refuses_oversized_diff(tmp_path, fake_remote, wave_mod):
    base, bare, run_dir = fake_remote
    big = "".join(f"line {i}\n" for i in range(120))
    ans = f"TITLE: Big\nRATIONALE: r\nFILE: docs/big.md\n<<<<<<< SEARCH\n=======\n{big}>>>>>>> REPLACE\n"
    _wave(wave_mod, tmp_path, base, run_dir, ["FILE: README.md", ans, ans], "--dry-run")
    rec = _receipt(run_dir)
    assert rec["outcome"] == "refused_or_unapplicable" and "too large" in rec["reason"]


def test_wave_refuses_when_frontier_key_in_env(tmp_path, fake_remote, wave_mod, monkeypatch):
    base, bare, run_dir = fake_remote
    monkeypatch.setenv("ANTHROPIC_API_KEY", "dummy")
    assert _wave(wave_mod, tmp_path, base, run_dir, ["x"], "--dry-run") == 3
    assert not (run_dir / "attempts").exists() or not list((run_dir / "attempts").glob("*.json"))


def test_wave_respects_pause_and_caps(tmp_path, fake_remote, wave_mod, monkeypatch):
    base, bare, run_dir = fake_remote
    pause = tmp_path / "PAUSE"
    pause.write_text("")
    monkeypatch.setattr(wave_mod, "PAUSE_FILE", pause)
    rf = tmp_path / "r.json"
    rf.write_text(json.dumps(["x"]))
    rc = wave_mod.main(["wave", "--wave", "2", "--night", _NIGHT, "--run-dir", str(run_dir),
                        "--cache", str(tmp_path / "cache"), "--remote-base", str(base), "--allow-local-remote", "--no-gpu",
                        "--fake-responses", str(rf), "--hard-stop-utc", "23:59", "--dry-run"])
    assert rc == 0
    s = json.loads((run_dir / "wave2_summary.json").read_text())
    assert s["skipped"] == "~/ops/PAUSE present" and s["model"] == "callensxavier/jepa-x-swarm:v2"
    # caps: pre-fill the night state so the repo is at its cap -> no attempt at all
    pause.unlink()
    st = ow.NightState(run_dir / "night_state.json")
    st.reserve_pr("own/proj")
    st.reserve_pr("own/proj")
    _wave(wave_mod, tmp_path, base, run_dir, ["x"], "--dry-run")
    assert not list((run_dir / "attempts").glob("*.json"))


def test_fake_requires_no_gpu_and_freeze(tmp_path, wave_mod):
    assert wave_mod.main(["wave", "--wave", "1", "--night", _NIGHT, "--run-dir", str(tmp_path),
                          "--fake-responses", "x"]) == 2
    snap = tmp_path / "raw.json"
    snap.write_text(json.dumps([
        {"name": "a", "nameWithOwner": "o/a", "pushedAt": "2026-12-20T10:00:00Z",
         "defaultBranchRef": {"name": "main"}, "primaryLanguage": {"name": "Python"}},
        {"name": "b", "nameWithOwner": "o/b", "pushedAt": "2026-12-20T11:00:00Z",
         "defaultBranchRef": None, "primaryLanguage": None, "isFork": True}]))
    out = tmp_path / "m.json"
    assert wave_mod.main(["freeze", "--snapshot", str(snap), "--out", str(out), "--n", "5"]) == 0
    m = json.loads(out.read_text())
    assert [r["name_with_owner"] for r in m["repos"]] == ["o/a"]
    out.write_text("{}")
    assert wave_mod.main(["freeze", "--snapshot", str(snap), "--out", str(out)]) == 0
    assert out.read_text() == "{}"  # frozen manifests are never overwritten without --force


def test_pr_eligibility_rules(wave_mod):
    el = wave_mod.pr_eligible
    assert el([], ["README.md"]) == (True, "docs-only change")
    assert el([{"name": "lean x.lean", "status": "not_run"}], ["x.lean"])[0] is False
    assert el([{"name": "py_compile", "status": "passed"},
               {"name": "pytest(related)", "status": "not_run"}], ["a.py"]) == (True, "checks passed")
    assert el([{"name": "py_compile", "status": "failed"}], ["a.py"])[0] is False
    assert el([{"name": "pytest(related)", "status": "not_run"}], ["a.py"])[0] is False


# ------------------------------------------------------------------ evaluation collector

def test_collector_builds_scoreboard_and_baseline_tasks(tmp_path):
    spec = importlib.util.spec_from_file_location("ow_collect", ROOT / "scripts" / "ow_autonomy_collect.py")
    col = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(col)
    run_dir = tmp_path / f"ow_autonomy_{_NIGHT}"
    (run_dir / "attempts" / "w1-01-a").mkdir(parents=True)
    (run_dir / "manifest.json").write_text(json.dumps({"repos": [{"name_with_owner": "o/a"}]}))
    base = {"repo": "o/a", "wave": 1, "model": "m", "base_sha": "abc", "context_files": ["README.md"]}
    (run_dir / "attempts" / "w1-01-a.json").write_text(json.dumps({
        **base, "attempt_id": "w1-01-a", "outcome": "draft_pr_opened", "pr_url": "https://x/pr/1",
        "diff": {"added": 2, "removed": 1}, "checks": [{"name": "py_compile", "status": "passed"}]}))
    (run_dir / "attempts" / "w1-02-a.json").write_text(json.dumps({
        **base, "attempt_id": "w1-02-a", "outcome": "refused_or_unapplicable", "reason": "CI"}))

    def query(args):
        if args[:2] == ["pr", "view"]:
            return {"url": args[2], "statusCheckRollup": [{"conclusion": "SUCCESS"}]}
        return [{"url": "https://x/pr/1"}, {"url": "https://x/pr/9", "statusCheckRollup": []}]

    board = col.collect(run_dir, query=query)
    col.write_outputs(run_dir, board)
    assert [r["ci"] for r in board["rows"] if r.get("pr_url")] == ["success"]
    assert [p["url"] for p in board["labelled_prs_without_receipt"]] == ["https://x/pr/9"]
    sheet = (run_dir / "scoring_sheet.csv").read_text().splitlines()
    assert sheet[0].startswith("attempt_id,repo,model,outcome") and "usefulness_0_3" in sheet[0]
    assert len(sheet) == 3 and ",no," in sheet[2]
    tasks = [json.loads(x) for x in (run_dir / "frontier_baseline_tasks.jsonl").read_text().splitlines()]
    assert tasks[0]["base_sha"] == "abc" and tasks[0]["prompt_proposal"].endswith("prompt_proposal.txt")
    assert "attempts: 2" in (run_dir / "summary.md").read_text()
    assert col.ci_state(None) == "no_checks"
    assert col.ci_state([{"conclusion": "FAILURE"}, {"conclusion": "SUCCESS"}]) == "failure"
    assert col.ci_state([{"status": "IN_PROGRESS"}]) == "pending"
    err = col.collect(run_dir, query=lambda a: {"error": "x"} if a[1] == "view" else {"error": "y"})
    assert err["rows"][0]["ci"] == "unknown" and err["labelled_prs_without_receipt"] == []


# ------------------------------------------------------------------ multi-wave budget

def test_three_waves_share_the_night_without_wave1_eating_it(tmp_path, fake_remote, wave_mod):
    base, bare, run_dir = fake_remote
    answer = ("TITLE: t\nRATIONALE: r\nFILE: docs/n{}.md\n<<<<<<< SEARCH\n=======\nnote\n>>>>>>> REPLACE\n")
    rf = tmp_path / "r.json"
    for wave in (1, 2, 3):
        rf.write_text(json.dumps(["FILE: README.md", answer.format(wave)]))
        rc = wave_mod.main(["wave", "--wave", str(wave), "--night", _NIGHT, "--run-dir", str(run_dir),
                            "--cache", str(tmp_path / "cache"), "--remote-base", str(base), "--allow-local-remote", "--no-gpu",
                            "--fake-responses", str(rf), "--hard-stop-utc", "23:59",
                            "--min-attempt-minutes", "0.1", "--ignore-pause-for-tests", "--dry-run"])
        assert rc == 0
    st = json.loads((run_dir / "night_state.json").read_text())
    # 2 attempts per repo per wave, 6 per night: every wave gets its share
    assert st["wave_attempts"] == {"w1:own/proj": 2, "w2:own/proj": 2, "w3:own/proj": 2}
    assert st["attempts"] == {"own/proj": 6}
    s3 = json.loads((run_dir / "wave3_summary.json").read_text())
    assert len(s3["attempts"]) == 2


def test_wave_pr_budget_stops_the_wave(tmp_path, fake_remote, wave_mod):
    base, bare, run_dir = fake_remote
    ow.NightState(run_dir / "night_state.json").reserve_pr("other/x", wave=1, wave_budget=1)
    rf = tmp_path / "r.json"
    rf.write_text(json.dumps(["x"]))
    wave_mod.main(["wave", "--wave", "1", "--night", _NIGHT, "--run-dir", str(run_dir), "--cache",
                   str(tmp_path / "cache"), "--remote-base", str(base), "--allow-local-remote", "--no-gpu", "--fake-responses", str(rf),
                   "--hard-stop-utc", "23:59", "--ignore-pause-for-tests", "--dry-run", "--wave-pr-budget", "1"])
    s = json.loads((run_dir / "wave1_summary.json").read_text())
    assert s["stopped"] == "wave PR budget 1 reached" and s["attempts"] == []


# ------------------------------------------------------------------ GPU path against a fake loopback Ollama

class _FakeLeaseMod:
    def __init__(self, ok=True):
        self.ok, self.renewals = ok, 0

    def try_acquire(self, holder, purpose, ttl, pid=None):
        self.renewals += 1
        return self.ok

    def status(self):
        return {"free": self.ok}


@pytest.fixture()
def fake_ollama():
    import http.server
    import threading

    state = {"ps": [], "chats": 0, "unloads": 0, "unload_status": 200, "answers": []}

    class H(http.server.BaseHTTPRequestHandler):
        def _send(self, obj, code=200):
            out = json.dumps(obj).encode()
            self.send_response(code)
            self.send_header("Content-Length", str(len(out)))
            self.end_headers()
            self.wfile.write(out)

        def do_GET(self):  # noqa: N802
            if self.path == "/api/tags":
                self._send({"models": [{"name": "qwen2.5-coder:7b-instruct", "digest": "dae161e27b0e" + "0" * 52}]})
            else:
                self._send({"models": [{"name": n} for n in state["ps"]]})

        def do_POST(self):  # noqa: N802
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            if self.path == "/api/generate":
                state["unloads"] += 1
                return self._send({"done": True}, state["unload_status"])
            state["chats"] += 1
            text = state["answers"].pop(0) if state["answers"] else "OK"
            self._send({"model": body["model"], "message": {"content": text},
                        "prompt_eval_count": 10, "eval_count": 5})

        def log_message(self, *a):
            return None  # quiet

    srv = http.server.HTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    state["url"] = f"http://127.0.0.1:{srv.server_address[1]}"
    yield state
    srv.shutdown()


def _gpu_wave(wave_mod, monkeypatch, tmp_path, base, run_dir, ollama, free_seq, lease_ok=True):
    frees = list(free_seq)
    monkeypatch.setattr(wave_mod, "nvidia_free_mib", lambda: frees.pop(0) if len(frees) > 1 else frees[0])
    lease_mod = _FakeLeaseMod(lease_ok)
    released = []

    class FakeLease:
        def __init__(self, holder):
            self.mod, self.holder, self.held = lease_mod, holder, False

        def acquire(self, ttl_s, wait_s, purpose):
            self.held = lease_mod.ok
            return lease_mod.ok

        def release(self):
            released.append(self.holder)

    monkeypatch.setattr(wave_mod, "Lease", FakeLease)
    rc = wave_mod.main(["wave", "--wave", "1", "--night", _NIGHT, "--run-dir", str(run_dir), "--cache",
                        str(tmp_path / "cache"), "--remote-base", str(base), "--allow-local-remote", "--ollama-url", ollama["url"],
                        "--hard-stop-utc", "23:59", "--min-attempt-minutes", "0.1", "--max-attempts-per-repo", "1",
                        "--resident-wait-minutes", "0", "--lease-wait-minutes", "0", "--ignore-pause-for-tests",
                        "--dry-run"])
    return rc, json.loads((run_dir / "wave1_summary.json").read_text()), released


def test_gpu_path_happy(tmp_path, fake_remote, wave_mod, monkeypatch, fake_ollama):
    base, bare, run_dir = fake_remote
    fake_ollama["answers"] = ["OK", "FILE: README.md", GOOD]
    rc, s, released = _gpu_wave(wave_mod, monkeypatch, tmp_path, base, run_dir, fake_ollama, [12000, 9000])
    assert rc == 0 and s["model_digest"] == "dae161e27b0e" and s["vram_free_after_load_mib"] == 9000
    assert s["attempts"][0]["outcome"] == "dry_run_committed" and s["unloaded"] is True
    assert fake_ollama["unloads"] == 1 and released == ["ow-autonomy"]


def test_gpu_path_low_headroom_unloads_and_releases(tmp_path, fake_remote, wave_mod, monkeypatch, fake_ollama):
    base, bare, run_dir = fake_remote
    rc, s, released = _gpu_wave(wave_mod, monkeypatch, tmp_path, base, run_dir, fake_ollama, [6000, 4000])
    assert "headroom 4000" in s["skipped"] and s["attempts"] == []
    assert fake_ollama["unloads"] == 1 and released == ["ow-autonomy"]


def test_gpu_path_resident_model_never_evicted(tmp_path, fake_remote, wave_mod, monkeypatch, fake_ollama):
    base, bare, run_dir = fake_remote
    fake_ollama["ps"] = ["callensxavier/jepa-leanlm:v3"]
    rc, s, released = _gpu_wave(wave_mod, monkeypatch, tmp_path, base, run_dir, fake_ollama, [12000])
    assert "already resident" in s["skipped"]
    assert fake_ollama["chats"] == 0 and fake_ollama["unloads"] == 0 and released == ["ow-autonomy"]


def test_gpu_path_lease_busy_skips(tmp_path, fake_remote, wave_mod, monkeypatch, fake_ollama):
    base, bare, run_dir = fake_remote
    rc, s, released = _gpu_wave(wave_mod, monkeypatch, tmp_path, base, run_dir, fake_ollama, [12000],
                                lease_ok=False)
    assert s["skipped"].startswith("GPU lease busy") and fake_ollama["chats"] == 0


def test_gpu_path_unload_failure_keeps_lease_for_stop_post(tmp_path, fake_remote, wave_mod, monkeypatch,
                                                           fake_ollama):
    base, bare, run_dir = fake_remote
    fake_ollama["unload_status"] = 500
    rc, s, released = _gpu_wave(wave_mod, monkeypatch, tmp_path, base, run_dir, fake_ollama, [6000, 4000])
    assert s.get("lease_kept_for_stop_post") is True and released == [] and "unload_error" in s

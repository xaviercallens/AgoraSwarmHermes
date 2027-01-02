"""Guards added to the guided junior PR loop after the incident of 24 Dec 2026.

That day a partial clone (``git clone --filter``) from a local *shallow* repository recursed into
about 1,050 git processes and 11 GB, twice, and took the VM down.  These tests use fakes only: a tiny
complete bare repository made in the pytest temp directory, hand-written marker files, a recording
``run``, fake ``systemd-run`` / ``prlimit`` programs.  No test makes or clones a shallow or a partial
repository, none uses ``--filter`` on a local path, none touches the network.
"""

from __future__ import annotations

import json
import os
import shutil
import signal
import subprocess
import sys
import time
from pathlib import Path

import pytest

from agora_control import junior_loop as jl
from test_junior_pr_loop_runner import (  # noqa: F401 - 'runner' and 'toy2' are fixtures
    PY, PYTEST, README_GOOD, ROOT, UNSHARE, _git, _pycheck, ans, runner, toy2)

LAUNCHER = ROOT / "scripts" / "run_junior_pr_loop.sh"


def spy_on_git(toy, monkeypatch, *, forbid=()):
    """Record every command of the repository plumbing.  ``forbid``: git sub-commands that must never
    start (the test fails at once instead of running them); pass a set to lift the ban later."""
    wave, calls = toy.runner.wave, []
    real = wave.run

    def spy(cmd, **kw):
        calls.append(list(cmd))
        if cmd[0] == "git" and cmd[1] in forbid:
            raise AssertionError(f"git {cmd[1]} must not start here: {cmd}")
        return real(cmd, **kw)

    monkeypatch.setattr(wave, "run", spy)
    return calls


def problems(toy, tid="readme"):
    return " | ".join(json.loads((toy.run_dir / "selfcheck.json").read_text())["results"][tid]["problems"])


# ------------------------------------------------------------------ 1. the remote guard

def test_which_remotes_count_as_local(runner):
    wave = runner.wave
    for remote in ("https://github.com", "HTTP://example.org/x", "ssh://git@example.org/x", "git://example.org/x",
                   "git@github.com:own/proj", "github.com:own/proj", "git@github.com:"):
        assert wave.is_local_remote(remote) is False, remote
    # fail closed: a path, file:// and anything that is not plainly a network address
    for remote in ("/srv/git", "file:///srv/git", "FILE:///srv/git", "./mirror", "mirror/dir", "~/mirror", "",
                   "ext::sh -c true", "C:/repos", "a:b"):
        assert wave.is_local_remote(remote) is True, remote
    assert wave.local_remote_path("file:///srv/my%20git") == Path("/srv/my git")
    assert wave.local_remote_path("file://localhost/srv/git") == Path("/srv/git")
    assert wave.local_remote_path("/srv/git") == Path("/srv/git")
    assert "24 Dec 2026" in wave.INCIDENT and "shallow" in wave.INCIDENT and "1,050 git processes" in wave.INCIDENT


def test_git_config_reader_finds_what_makes_a_partial_clone(runner):
    wave = runner.wave
    text = ('[core]\n\tbare = true\n# a comment\n[remote "origin"]\n\turl = /srv/a b/x.git ; note\n'
            '\tfetch = +refs/heads/*:refs/remotes/origin/*\n\tpromisor = true\n\tpartialclonefilter = blob:none\n'
            '[extensions]\n\tpartialClone = origin\n[remote "up"] promisor\n[remote "off"]\n\tpromisor = false\n'
            '[remote.old]\n\tpromisor = yes\n[user]\n\tname = "a # b"\n')
    rows = wave.read_git_config(text)
    assert ('remote "origin"', "url", "/srv/a b/x.git") in rows and ("user", "name", "a # b") in rows
    assert ('remote "up"', "promisor", "true") in rows                      # a key without '=' is true, as in git
    assert wave.partial_clone_marks(text) == ['remote "origin".promisor', 'remote "origin".partialclonefilter',
                                              "extensions.partialclone", 'remote "up".promisor', "remote.old.promisor"]
    assert wave.partial_clone_marks("[core]\n\tbare = true\n[remote \"origin\"]\n\turl = https://github.com/a/b.git\n") == []


def _fake_repo(path: Path, *, bare: bool) -> Path:
    """Only the files the guard reads: no git command, no object."""
    git_dir = path if bare else path / ".git"
    (git_dir / "objects").mkdir(parents=True)
    (git_dir / "HEAD").write_text("ref: refs/heads/main\n")
    (git_dir / "config").write_text("[core]\n\tbare = %s\n" % ("true" if bare else "false"))
    return git_dir


def test_a_local_source_must_be_a_complete_repository(runner, tmp_path):
    wave = runner.wave
    full_bare = _fake_repo(tmp_path / "full.git", bare=True)
    assert wave.local_source_problem(str(tmp_path / "full.git")) is None
    assert wave.local_source_problem(f"file://{tmp_path}/full.git") is None
    assert wave.local_source_problem(str(tmp_path / "full")) is None          # git also tries <path>.git
    assert wave.git_dir_of(tmp_path / "full") == full_bare
    # shallow: the 'shallow' file of a bare repository, .git/shallow of a work tree
    (full_bare / "shallow").write_text("0" * 40 + "\n")
    assert "is a shallow clone" in wave.local_source_problem(str(tmp_path / "full.git"))
    work = _fake_repo(tmp_path / "work", bare=False)
    assert wave.local_source_problem(str(tmp_path / "work")) is None
    (work / "shallow").write_text("")
    assert "is a shallow clone" in wave.local_source_problem(str(tmp_path / "work"))
    assert str(work / "shallow") in wave.local_source_problem(str(tmp_path / "work"))
    # a linked work tree (.git is a file): the main repository's 'shallow' and 'config' count
    main = _fake_repo(tmp_path / "main", bare=False)
    linked = main / "worktrees" / "wt"
    linked.mkdir(parents=True)
    (linked / "HEAD").write_text("0" * 40 + "\n")
    (linked / "commondir").write_text("../..\n")
    (tmp_path / "wt").mkdir()
    (tmp_path / "wt" / ".git").write_text("gitdir: ../main/.git/worktrees/wt\n")
    assert wave.git_common_dir(wave.git_dir_of(tmp_path / "wt")).resolve() == main.resolve()
    assert wave.local_source_problem(str(tmp_path / "wt")) is None
    (main / "shallow").write_text("0" * 40 + "\n")
    assert "is a shallow clone" in wave.local_source_problem(str(tmp_path / "wt"))
    (main / "shallow").unlink()
    (linked / "commondir").write_text(f"{main}\n")                            # an absolute commondir is read too
    assert wave.local_source_problem(str(tmp_path / "wt")) is None
    # partial clone: a promisor remote, a filter, or the repository extension
    for i, extra in enumerate(('[remote "origin"]\n\tpromisor = true\n', '[remote "origin"]\n\tpartialclonefilter = blob:none\n',
                               "[extensions]\n\tpartialclone = origin\n")):
        repo = _fake_repo(tmp_path / f"partial{i}.git", bare=True)
        with (repo / "config").open("a") as fh:
            fh.write(extra)
        assert "is a partial clone" in wave.local_source_problem(str(repo))
    # what cannot be inspected is refused: nothing there, a stray .git file, a config that is a directory
    assert "not a git repository that can be inspected" in wave.local_source_problem(str(tmp_path / "nothing"))
    (tmp_path / "stray").mkdir()
    (tmp_path / "stray" / ".git").write_text("not a gitdir line\n")
    assert "not a git repository" in wave.local_source_problem(str(tmp_path / "stray"))
    odd = _fake_repo(tmp_path / "odd.git", bare=True)
    (odd / "config").unlink()
    (odd / "config").mkdir()
    assert "cannot be read" in wave.local_source_problem(str(odd))


def test_local_remote_base_is_refused_without_the_flag(toy2, monkeypatch, capsys):
    toy = toy2
    assert toy.freeze() == 0
    calls = spy_on_git(toy, monkeypatch, forbid=("clone", "fetch"))
    for base in (str(toy.base), f"file://{toy.base}", "mirror/dir", "ext::sh -c true"):
        for cmd in (["selfcheck", *PY], ["prepare", *PY], ["prs"], ["report"]):
            rc = toy.runner.main([cmd[0], "--run-dir", str(toy.run_dir), "--cache", str(toy.cache),
                                  "--remote-base", base, *cmd[1:]])
            err = capsys.readouterr().err
            assert rc == 2 and "it needs --allow-local-remote" in err and "incident of 24 Dec 2026" in err, (base, cmd)
    assert calls == [] and not (toy.cache / "clones").exists() and not (toy.run_dir / "selfcheck.json").exists()
    # the cache class itself refuses too (the night waves use it directly)
    with pytest.raises(toy.runner.wave.LocalRemoteRefused, match="refused without --allow-local-remote"):
        toy.runner.wave.RepoCache(toy.cache, str(toy.base)).ensure("own/proj", "main")
    assert calls == []


def test_allowed_local_remote_is_cloned_whole_and_never_with_a_filter(toy2, monkeypatch, tmp_path):
    toy = toy2
    src = tmp_path / "src"                                       # a second commit: the base commit is not the tip
    (src / "NOTES.md").write_text("later\n")
    _git(src, "add", "-A")
    _git(src, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "second")
    _git(src, "push", "-q", str(toy.bare), "main")
    calls = spy_on_git(toy, monkeypatch)
    toy.setup()                                                  # freeze, then selfcheck with --allow-local-remote
    clones = [c for c in calls if c[:2] == ["git", "clone"]]
    assert len(clones) == 1 and clones[0][2:4] == ["--no-checkout", "--reject-shallow"]
    assert not any(a.startswith("--filter") or a == "--depth" for c in calls for a in c)
    clone = toy.cache / "clones" / "own__proj"
    assert toy.runner.wave.partial_clone_marks((clone / ".git" / "config").read_text()) == []
    assert not (clone / ".git" / "shallow").exists() and toy.runner.wave.origin_url(clone) == str(toy.bare)
    # the file:// form, in another cache: the same rule
    args = ["--run-dir", str(tmp_path / "run2"), "--cache", str(tmp_path / "cache2"), "--remote-base", f"file://{toy.base}",
            "--allow-local-remote"]
    assert toy.runner.main(["freeze", "--tasks", str(toy.tasks_file), "--shape", "free", *args]) == 0
    assert toy.runner.main(["selfcheck", *args, *PY]) == 0
    assert [c for c in calls if c[:2] == ["git", "clone"]][-1][3:5] == ["--reject-shallow", f"file://{toy.base}/own/proj.git"]
    assert not any(a.startswith("--filter") for c in calls for a in c)


@pytest.mark.parametrize("mark,word", [("shallow", "is a shallow clone"), ("promisor", "is a partial clone"),
                                       ("extension", "is a partial clone")])
def test_shallow_or_partial_local_source_is_refused_before_any_git_call(toy2, monkeypatch, capsys, mark, word):
    """Only the marker is written into the complete toy repository: nothing is ever cloned from it."""
    toy = toy2
    assert toy.freeze() == 0
    if mark == "shallow":
        (toy.bare / "shallow").write_text(toy.sha + "\n")
    else:
        with (toy.bare / "config").open("a") as fh:
            fh.write('[remote "origin"]\n\tpromisor = true\n' if mark == "promisor" else "[extensions]\n\tpartialclone = origin\n")
    calls = spy_on_git(toy, monkeypatch, forbid=("clone", "fetch", "worktree", "show", "cat-file"))
    for cmd in (["selfcheck", *PY], ["prepare", *PY], ["report"]):
        assert toy.cli(*cmd) == 2
        err = capsys.readouterr().err
        assert "local remote refused" in err and word in err and "incident of 24 Dec 2026" in err
        assert "must be a complete repository" in err
    assert calls == [] and not (toy.cache / "clones").exists()


def test_a_cached_clone_is_checked_against_the_origin_it_really_fetches_from(toy2, monkeypatch, capsys):
    toy = toy2
    toy.setup()                                                  # a complete clone of the local toy remote
    forbid = {"clone", "fetch"}
    calls = spy_on_git(toy, monkeypatch, forbid=forbid)
    base = ["--run-dir", str(toy.run_dir), "--cache", str(toy.cache)]
    # the default https remote, but the cached clone fetches from a local path: the flag is still needed
    assert toy.runner.main(["selfcheck", *base, *PY]) == 2
    assert "is a local path or a file:// URL: refused without --allow-local-remote" in capsys.readouterr().err
    # a cached clone of a local remote that is a partial clone (made by another tool): refused, to be removed by hand
    config = toy.cache / "clones" / "own__proj" / ".git" / "config"
    saved = config.read_text()
    config.write_text(saved + '[remote "origin"]\n\tpromisor = true\n\tpartialclonefilter = blob:none\n')
    assert toy.cli("selfcheck", *PY) == 2
    err = capsys.readouterr().err
    assert "the cached clone" in err and "is a partial clone" in err and "remove that directory" in err
    assert calls == []
    config.write_text(saved)
    forbid.clear()
    assert toy.cli("selfcheck", *PY) == 0


def test_https_remote_is_cloned_exactly_as_before(runner, tmp_path, monkeypatch):
    """A fake ``run``: nothing reaches the network.  The command for the default remote did not change."""
    wave, calls = runner.wave, []

    def fake_run(cmd, **kw):
        calls.append((list(cmd), kw))
        return subprocess.CompletedProcess(cmd, 0, "c0ffee\n", "")

    monkeypatch.setattr(wave, "run", fake_run)
    cache = wave.RepoCache(tmp_path / "cache", "https://github.com/")
    assert cache.check_remote("own/proj") is False and cache.allow_local_remote is False
    assert cache.ensure("own/proj", "main") == "c0ffee"
    clone_dir = str(tmp_path / "cache" / "clones" / "own__proj")
    cmd, kw = calls[0]
    assert cmd == ["git", "clone", "--no-checkout", "--filter=blob:none", "https://github.com/own/proj.git", clone_dir]
    assert kw["timeout"] == 1200 and kw["check"] is True and kw["env"]["GIT_TERMINAL_PROMPT"] == "0"
    assert [c[0][:2] for c in calls[1:]] == [["git", "fetch"], ["git", "worktree"], ["git", "rev-parse"]]
    assert all(kw.get("timeout", 300) > 0 for _, kw in calls)


def test_a_failed_clone_leaves_no_half_made_directory(runner, tmp_path, monkeypatch):
    wave = runner.wave
    cache = wave.RepoCache(tmp_path / "cache", "https://github.com")
    d = cache.clone_dir("own/proj")

    def dies(cmd, **kw):
        (d / ".git").mkdir(parents=True)                         # what a killed 'git clone' leaves
        raise subprocess.TimeoutExpired(cmd, kw.get("timeout"))

    monkeypatch.setattr(wave, "run", dies)
    with pytest.raises(subprocess.TimeoutExpired):
        cache.ensure("own/proj", "main")
    assert not d.exists()
    d.mkdir(parents=True)                                        # a directory that was there before is not ours to remove

    def refuses(cmd, **kw):
        raise RuntimeError("git clone... rc=128: destination path already exists")

    monkeypatch.setattr(wave, "run", refuses)
    with pytest.raises(RuntimeError):
        cache.ensure("own/proj", "main")
    assert d.is_dir()


def test_night_wave_refuses_a_local_remote_without_the_flag(runner, tmp_path, capsys):
    wave = runner.wave
    rc = wave.main(["wave", "--wave", "1", "--night", "20261225", "--run-dir", str(tmp_path / "run"),
                    "--cache", str(tmp_path / "cache"), "--remote-base", str(tmp_path / "remote"), "--no-gpu"])
    assert rc == 2 and "it needs --allow-local-remote" in capsys.readouterr().err
    assert not (tmp_path / "cache").exists() and not (tmp_path / "run").exists()


# ------------------------------------------------------------------ 2. timeouts kill the process GROUP

def _alive(pid: int) -> bool:
    try:
        return Path(f"/proc/{pid}/stat").read_text().rsplit(") ", 1)[1][0] != "Z"   # a zombie is dead
    except (OSError, IndexError):
        return False


def _all_dead(pids, seconds=10.0) -> bool:
    end = time.time() + seconds
    while time.time() < end and any(_alive(p) for p in pids):
        time.sleep(0.05)
    return not any(_alive(p) for p in pids)


def _survivors(pids) -> str:
    """For a failed ``_all_dead``: state, parent, group and command of each process still alive."""
    rows = []
    for pid in pids:
        if not _alive(pid):
            continue
        try:
            fields = Path(f"/proc/{pid}/stat").read_text().rsplit(") ", 1)[1].split()
            cmd = Path(f"/proc/{pid}/cmdline").read_bytes().replace(b"\0", b" ").decode(errors="replace").strip()
            rows.append(f"pid {pid} state {fields[0]} ppid {fields[1]} pgrp {fields[2]} cmd {cmd!r}")
        except (OSError, IndexError) as exc:  # it died while being read
            rows.append(f"pid {pid} unreadable ({type(exc).__name__})")
    return "; ".join(rows) or "none"


def _wait_for(path: Path, n: int, seconds=10.0) -> list[int]:
    end = time.time() + seconds
    while time.time() < end and (not path.exists() or len(path.read_text().split()) < n):
        time.sleep(0.02)
    return [int(x) for x in path.read_text().split()]


def _family(pidfile: Path) -> str:
    """A shell line that starts two children which outlive a kill of the shell alone."""
    return f"sleep 300 & echo $! > {pidfile}; sleep 300 & echo $! >> {pidfile}; wait"


def test_run_kills_the_whole_process_group_on_timeout(runner, tmp_path):
    wave = runner.wave
    t0 = time.time()
    with pytest.raises(subprocess.TimeoutExpired) as exc:
        wave.run(["bash", "-c", _family(tmp_path / "pids")], timeout=1.5)
    assert time.time() - t0 < 15 and exc.value.timeout == 1.5
    pids = _wait_for(tmp_path / "pids", 2)
    assert len(pids) == 2
    assert _all_dead(pids), f"alive 10 s after the group kill: {_survivors(pids)}"  # subprocess.run would have left both
    # a command that ends in time is unchanged: return code, both streams, check=True
    cp = wave.run(["bash", "-c", "echo out; echo err >&2; exit 3"])
    assert (cp.returncode, cp.stdout, cp.stderr) == (3, "out\n", "err\n")
    with pytest.raises(RuntimeError, match=r"rc=3: err"):
        wave.run(["bash", "-c", "echo err >&2; exit 3"], check=True)
    assert wave.run(["cat"], timeout=5).stdout == ""             # stdin is /dev/null: nothing can wait for a terminal


def test_an_interrupted_wait_kills_the_group_too(runner, tmp_path, monkeypatch):
    wave = runner.wave
    proc = subprocess.Popen(["bash", "-c", _family(tmp_path / "pids")], stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                            text=True, start_new_session=True)
    pids = _wait_for(tmp_path / "pids", 2)

    def interrupted(timeout=None):
        raise KeyboardInterrupt

    monkeypatch.setattr(proc, "communicate", interrupted)        # Ctrl-C, or SIGTERM turned into SystemExit
    with pytest.raises(KeyboardInterrupt):
        wave.communicate_or_kill(proc, 60)
    assert proc.poll() is not None
    assert _all_dead(pids), f"alive 10 s after the group kill (leader pid {proc.pid}): {_survivors(pids)}"
    wave.kill_group(proc)                                        # the group is gone: no error
    proc.stdout.close()
    proc.stderr.close()


def test_a_descendant_that_left_the_group_cannot_hang_the_runner(runner, tmp_path, monkeypatch):
    wave = runner.wave
    monkeypatch.setattr(wave, "KILL_GRACE_S", 0.5)
    pidfile = tmp_path / "pid"
    line = f"setsid sleep 60 & echo $! > {pidfile}; sleep 300"   # the setsid child keeps the pipes open
    t0 = time.time()
    try:
        with pytest.raises(subprocess.TimeoutExpired):
            wave.run(["bash", "-c", line], timeout=1.0)
        assert time.time() - t0 < 15
    finally:
        for pid in _wait_for(pidfile, 1):
            try:
                os.kill(pid, signal.SIGKILL)
            except ProcessLookupError:
                pass


def test_sandbox_commands_are_killed_as_a_group(runner, tmp_path):
    rc, seconds, out = runner.wave.sandboxed_raw(["bash", "-c", "echo started; " + _family(tmp_path / "pids")],
                                                 cwd=tmp_path, env={"PATH": os.environ["PATH"]}, timeout_s=1,
                                                 use_unshare=False)
    assert rc is None and 4.5 <= seconds < 30 and out.startswith("started")     # the floor of 5 s is kept
    pids = _wait_for(tmp_path / "pids", 2)
    assert _all_dead(pids), f"alive 10 s after the group kill: {_survivors(pids)}"
    done = runner.wave.sandboxed(["bash", "-c", "echo fine"], cwd=tmp_path, env={"PATH": os.environ["PATH"]},
                                 timeout_s=30, use_unshare=False)
    assert done["rc"] == 0 and done["tail"] == "fine\n" and set(done) == {"rc", "seconds", "tail"}


def test_a_git_timeout_stops_the_command_with_exit_4(toy2, monkeypatch, capsys):
    toy = toy2
    assert toy.freeze() == 0

    def hangs(loop, task):
        raise subprocess.TimeoutExpired(["git", "clone", "--no-checkout", "x", "y"], 1200)

    monkeypatch.setattr(toy.runner, "selfcheck_task", hangs)
    assert toy.cli("selfcheck", *PY) == jl.EXIT_TIMEOUT == 4
    err = capsys.readouterr().err
    assert "STOPPED: 'git clone --no-checkout x y ...' did not end within 1200 s; its process group was killed" in err
    assert "Do not run the command again before reading: pgrep -c git" in err and "journalctl -k" in err
    record = json.loads((toy.run_dir / "selfcheck.json").read_text())
    assert list(record["results"]) == ["readme"]                 # recorded, and the second task was not tried
    assert record["results"]["readme"]["ok"] is False and record["results"]["readme"]["problems"][0].startswith("timeout:")
    assert toy.attempt(1, [README_GOOD]) == 2                    # no draw on a selfcheck that did not finish


def test_sigterm_becomes_an_exception_so_children_are_killed(runner):
    before = {s: signal.getsignal(s) for s in (signal.SIGTERM, signal.SIGHUP)}
    try:
        runner.install_signal_handlers()
        assert signal.getsignal(signal.SIGTERM) is runner._stop_on_signal is signal.getsignal(signal.SIGHUP)
        with pytest.raises(SystemExit) as exc:
            runner._stop_on_signal(signal.SIGTERM, None)
        assert exc.value.code == 143
    finally:
        for s, h in before.items():
            signal.signal(s, h)


# ------------------------------------------------------------------ 2. the cap of the launcher, as the runner sees it

CAPPED = {"capped": True, "cgroup": "/user.slice/app.slice/run-r1.scope", "pids_max": 400, "memory_max_bytes": 8 << 30,
          "launcher": "systemd-scope", "rlimit_nproc": 120058}
UNCAPPED = {"capped": False, "cgroup": "/user.slice/session-5.scope", "pids_max": None, "memory_max_bytes": None,
            "launcher": None, "rlimit_nproc": 120058}


def test_every_record_says_whether_the_run_was_capped(toy2, monkeypatch, capsys):
    toy = toy2
    real_caps = toy.runner.caps
    monkeypatch.setattr(toy.runner, "caps", lambda: dict(CAPPED))
    assert toy.freeze() == 0
    assert json.loads((toy.run_dir / "tasks.lock.json").read_text())["resource_caps"] == CAPPED
    assert toy.cli("selfcheck", *PY) == 0
    assert "not inside a capped cgroup" not in capsys.readouterr().out
    check = json.loads((toy.run_dir / "selfcheck.json").read_text())
    assert check["resource_caps"] == CAPPED and check["results"]["readme"]["seconds"] >= 0
    # the same run continued outside the launcher: a warning, and every later record says so
    monkeypatch.setattr(toy.runner, "caps", lambda: dict(UNCAPPED))
    assert toy.attempt(1, [README_GOOD] * 6, "--k", "1") == 0
    out = capsys.readouterr().out
    assert "WARNING: this run is not inside a capped cgroup" in out and "scripts/run_junior_pr_loop.sh" in out
    assert toy.draw("readme", 1, 0)["gate_caps"] == {"capped": False, "pids_max": None, "memory_max_bytes": None}
    phase = json.loads(sorted((toy.run_dir / "phases").glob("*-generate-a1.json"))[-1].read_text())
    assert phase["resource_caps"] == UNCAPPED
    rows = [json.loads(x) for x in (toy.run_dir / "invocations.jsonl").read_text().splitlines()]
    assert [(r["command"], r["resource_caps"]["capped"]) for r in rows] == [("selfcheck", True), ("attempt", False)]
    assert all(r["pid"] == os.getpid() and len(r["harness"]) == 64 for r in rows)
    assert toy.cli("report") == 0
    report = json.loads((toy.run_dir / "report.json").read_text())
    block = report["resource_caps"]
    assert block["this_command"] == UNCAPPED and block["invocations"] == 2 and block["every_invocation_capped"] is False
    assert [u["command"] for u in block["uncapped_invocations"]] == ["attempt"]
    assert report["inputs"]["invocations.jsonl"] == jl.sha256_bytes((toy.run_dir / "invocations.jsonl").read_bytes())
    # the real reading: whatever this machine says, the fields are there (never an exception)
    real = real_caps()
    assert set(real) == set(CAPPED) and isinstance(real["capped"], bool)


def test_leftovers_in_the_scope_of_a_run_are_killed_at_its_end(runner, tmp_path, monkeypatch, capsys):
    stray = subprocess.Popen(["sleep", "120"], start_new_session=True)
    try:
        scope = tmp_path / "sys" / "user.slice" / "app.slice" / "run-r1.scope"
        scope.mkdir(parents=True)
        (scope / "cgroup.procs").write_text(f"{os.getpid()}\n{stray.pid}\n")
        monkeypatch.setattr(runner, "CGROUP_ROOT", tmp_path / "sys")
        # not under the launcher (or not in a scope of its own): nothing is touched
        monkeypatch.setattr(runner, "caps", lambda: dict(UNCAPPED))
        assert runner.kill_scope_leftovers() == [] and stray.poll() is None
        monkeypatch.setattr(runner, "caps", lambda: {**CAPPED, "launcher": None})
        assert runner.kill_scope_leftovers() == [] and stray.poll() is None
        monkeypatch.setattr(runner, "caps", lambda: {**CAPPED, "cgroup": "/user.slice/app.slice/other.service"})
        assert runner.kill_scope_leftovers() == []
        monkeypatch.setattr(runner, "caps", lambda: {**CAPPED, "cgroup": "/user.slice/app.slice/run-gone.scope"})
        assert runner.kill_scope_leftovers() == []               # cgroup.procs cannot be read
        # under the launcher: what is still in the scope when the command ends was left behind
        monkeypatch.setattr(runner, "caps", lambda: dict(CAPPED))
        assert runner.kill_scope_leftovers() == [stray.pid]
        assert stray.wait(timeout=10) == -signal.SIGKILL
        assert "were still in the scope of this run at its end and were killed" in capsys.readouterr().out
    finally:
        if stray.poll() is None:
            stray.kill()


def _fake_program(path: Path, body: str) -> None:
    path.write_text("#!/bin/bash\n" + body)
    path.chmod(0o755)


def _launcher(tmp_path: Path, *, systemd: str, prlimit: bool = True, **env_over: str):
    """Run the real launcher with fake ``systemd-run`` / ``prlimit`` and a fake runner interpreter."""
    fake, log = tmp_path / "fakebin", tmp_path / "calls.log"
    fake.mkdir()
    strip = 'while [ "$1" != "--" ]; do shift; done; shift; exec "$@"\n'
    if systemd == "ok":
        _fake_program(fake / "systemd-run", f'echo "systemd-run $*" >> {log}\n{strip}')
    elif systemd == "fails":
        _fake_program(fake / "systemd-run", f'echo "systemd-run $*" >> {log}\necho "Failed to connect to bus" >&2\nexit 1\n')
    if prlimit:
        _fake_program(fake / "prlimit", f'echo "prlimit $*" >> {log}\n{strip}')
    _fake_program(fake / "fakepython", f'echo "python $*" >> {log}\nenv | sort > {tmp_path}/env.txt\n')
    for tool in ("id", "mkdir", "dirname", "env", "ps", "wc", "true"):
        (fake / tool).symlink_to(shutil.which(tool))
    env = {"PATH": str(fake), "HOME": str(tmp_path / "home"), "JUNIOR_LOOP_AC": str(tmp_path / "ac"),
           "JUNIOR_LOOP_PYTHON": str(fake / "fakepython"), "JUNIOR_LOOP_CPUS": "0",
           "ANTHROPIC_API_KEY": "placeholder", "OPENROUTER_API_KEY": "placeholder", "JUNIOR_LOOP_CAP": "forged", **env_over}
    cp = subprocess.run(["/bin/bash", str(LAUNCHER), "validate", "--tasks", "a b.jsonl"], env=env, capture_output=True,
                        text=True, timeout=60)
    calls = log.read_text().splitlines() if log.exists() else []
    seen = dict(x.split("=", 1) for x in (tmp_path / "env.txt").read_text().splitlines()) if (tmp_path / "env.txt").exists() else {}
    return cp, calls, seen


def test_launcher_runs_the_runner_inside_a_capped_scope(tmp_path):
    cp, calls, env = _launcher(tmp_path, systemd="ok")
    assert cp.returncode == 0 and cp.stderr == ""
    assert calls[0] == "systemd-run --user --scope --quiet -p MemoryMax=64M -p TasksMax=16 -- true"   # the probe
    assert calls[1].startswith("systemd-run --user --scope --quiet -p MemoryMax=8G -p TasksMax=400 -- env -i HOME=")
    assert f"taskset -c 0 {tmp_path}/fakebin/fakepython -I {ROOT}/scripts/run_junior_pr_loop.py validate --tasks a b.jsonl" in calls[1]
    assert calls[2] == f"python -I {ROOT}/scripts/run_junior_pr_loop.py validate --tasks a b.jsonl" and len(calls) == 3
    # the environment is still an allowlist: no provider key, and the launcher's word about the cap is its own
    assert not [k for k in env if "ANTHROPIC" in k or "OPENROUTER" in k]
    assert env["JUNIOR_LOOP_CAP"] == "systemd-scope" and env["TMPDIR"] == f"{tmp_path}/ac/tmp" and (tmp_path / "ac" / "tmp").is_dir()
    assert (env["GIT_CONFIG_COUNT"], env["GIT_CONFIG_KEY_0"], env["GIT_CONFIG_VALUE_0"]) == ("1", "gc.autoDetach", "false")
    assert env["GIT_TERMINAL_PROMPT"] == "0" and env["HOME"] == str(tmp_path / "home")
    assert set(env) <= {"HOME", "USER", "LANG", "TZ", "PATH", "TMPDIR", "XDG_RUNTIME_DIR", "JUNIOR_LOOP_CAP", "GIT_TERMINAL_PROMPT",
                        "GIT_CONFIG_COUNT", "GIT_CONFIG_KEY_0", "GIT_CONFIG_VALUE_0", "PWD", "OLDPWD", "SHLVL", "_"}


def test_launcher_takes_the_caps_from_the_environment(tmp_path):
    cp, calls, _env = _launcher(tmp_path, systemd="ok", JUNIOR_LOOP_MEM="2G", JUNIOR_LOOP_TASKS="123")
    assert cp.returncode == 0 and " -p MemoryMax=2G -p TasksMax=123 -- env -i " in calls[1]


@pytest.mark.parametrize("over", [{"JUNIOR_LOOP_TASKS": "lots"}, {"JUNIOR_LOOP_TASKS": "0"}, {"JUNIOR_LOOP_MEM": "8G -p X=1"},
                                  {"JUNIOR_LOOP_MEM": "max"}])
def test_launcher_refuses_a_cap_that_is_not_a_number(tmp_path, over):
    cp, calls, env = _launcher(tmp_path, systemd="ok", **over)
    assert cp.returncode == 2 and "JUNIOR_LOOP_TASKS must be a number" in cp.stderr and calls == [] and env == {}


def test_launcher_falls_back_to_prlimit_with_a_warning(tmp_path):
    cp, calls, env = _launcher(tmp_path, systemd="fails")
    assert cp.returncode == 0
    assert "WARNING: systemd-run --user is not available: NO memory cap" in cp.stderr and "prlimit --nproc" in cp.stderr
    assert calls[0].startswith("systemd-run --user --scope") and calls[1].startswith("prlimit --nproc=")
    nproc = int(calls[1].split("--nproc=")[1].split()[0])
    assert nproc >= 400 + 1 and f"capped at {nproc} by prlimit" in cp.stderr      # the user's processes now, plus 400
    assert " -- env -i HOME=" in calls[1] and calls[2].startswith("python -I ")
    assert env["JUNIOR_LOOP_CAP"] == "prlimit-nproc" and not [k for k in env if "ANTHROPIC" in k]


def test_launcher_says_so_when_nothing_can_cap_the_run(tmp_path):
    cp, calls, env = _launcher(tmp_path, systemd="missing", prlimit=False)
    assert cp.returncode == 0 and "this run has NO cap" in cp.stderr
    assert calls == [f"python -I {ROOT}/scripts/run_junior_pr_loop.py validate --tasks a b.jsonl"]
    assert env["JUNIOR_LOOP_CAP"] == "none"


# ------------------------------------------------------------------ 3. selfcheck: a missing tool is not the designed failure

DESIGNED = _pycheck("import sys; ok = 'Hello the world' in open('README.md').read(); "
                    "print('ACCEPTED' if ok else 'DESIGNED FAILURE: the typo teh is still in README.md'); sys.exit(0 if ok else 1)")
TOOL_GONE = _pycheck("import a_linter_that_is_not_installed")


def refreeze(toy, **changes):
    toy.write_tasks(["readme"], readme=changes)
    assert toy.freeze("--refreeze") == 0


def test_selfcheck_tells_a_missing_tool_from_the_designed_failure(toy2, capsys):
    toy = toy2
    probe = ["{python}", "-c", "import json"]
    toy.write_tasks(["readme"], readme={"acceptance": {
        "cmd": DESIGNED, "expect_base": ["^DESIGNED FAILURE: the typo", r"README\.md$"], "tool_probe": probe}})
    assert toy.freeze() == 0 and toy.cli("selfcheck", *PY) == 0
    res = json.loads((toy.run_dir / "selfcheck.json").read_text())["results"]["readme"]
    assert res["expect_base"] == {"patterns": 2, "unmatched": []} and res["tools"] == {"python": sys.executable}
    assert [(c["kind"], c["rc"]) for c in res["commands"]] == [("tool_probe", 0), ("acceptance", 1)]
    assert "output" not in res["commands"][1] and "DESIGNED FAILURE" in res["commands"][1]["tail"]
    assert toy.attempt(1, [README_GOOD], "--k", "1") == 0 and toy.draw("readme", 1, 0)["passed"]   # the gates are unchanged
    (toy.run_dir / "draws").rename(toy.run_dir / "draws.old")

    # the check fails on the base tree, but because its tool is missing: the old rule accepted this task
    refreeze(toy, acceptance={"cmd": TOOL_GONE})
    assert toy.cli("selfcheck", *PY) == 0
    refreeze(toy, acceptance={"cmd": TOOL_GONE, "expect_base": "DESIGNED FAILURE"})
    assert toy.cli("selfcheck", *PY) == 2
    assert ("acceptance fails on the base tree for another reason than the designed one: its output does not match "
            "acceptance.expect_base ['DESIGNED FAILURE']") in problems(toy)
    assert "selfcheck failed for 1 task(s)" in capsys.readouterr().err
    # a tool probe that does not succeed on the base tree
    refreeze(toy, acceptance={"cmd": DESIGNED, "tool_probe": [probe, ["{python}", "-m", "a_linter_that_is_not_installed", "--version"]]})
    assert toy.cli("selfcheck", *PY) == 2
    assert "tool probe 2 does not succeed on the base tree (rc=1): a tool of the acceptance check is missing" in problems(toy)
    assert "tool probe 1" not in problems(toy)
    # the acceptance command cannot even start
    refreeze(toy, acceptance={"cmd": ["sh", "-c", "exit 127"]})
    assert toy.cli("selfcheck", *PY) == 2 and "could not start on the base tree (rc=127" in problems(toy)
    refreeze(toy, acceptance={"cmd": ["sh", "-c", "echo DESIGNED FAILURE; exit 127"], "expect_base": "^DESIGNED"})
    assert toy.cli("selfcheck", *PY) == 0                        # the task says what its failure looks like


def test_selfcheck_refuses_a_task_whose_tools_are_not_on_the_machine(toy2):
    toy = toy2
    # a declared tool path that does not exist: nothing is run
    toy.write_tasks(["readme"], readme={"tools": {"python": "/nonexistent/venv/bin/python"}})
    assert toy.freeze() == 0 and toy.cli("selfcheck", *PY) == 2
    res = json.loads((toy.run_dir / "selfcheck.json").read_text())["results"]["readme"]
    assert res["problems"] == ["tool {python} = /nonexistent/venv/bin/python is not an executable file on this machine"]
    assert res["commands"] == [] and res["tools"] == {"python": "/nonexistent/venv/bin/python"}
    # the runner's own --test-python, when a task uses {python} without naming one
    refreeze(toy)
    assert toy.cli("selfcheck", "--test-python", "/nonexistent/python", *UNSHARE) == 2
    assert "tool {python} = /nonexistent/python is not an executable file" in problems(toy)
    # the program of a check, of a probe, of the acceptance check: by name or by path
    refreeze(toy, checks=[{"name": "lint", "cmd": ["no-such-linter-xyz", "."]}])
    assert toy.cli("selfcheck", *PY) == 2
    assert "check 'lint': no-such-linter-xyz is not an executable on this machine" in problems(toy)
    refreeze(toy, acceptance={"cmd": ["/nonexistent/bin/accept"], "tool_probe": ["tools/probe.sh"]})
    assert toy.cli("selfcheck", *PY) == 2
    assert "tool probe 1: tools/probe.sh is not an executable" in problems(toy)
    assert "the acceptance check: /nonexistent/bin/accept is not an executable" in problems(toy)
    refreeze(toy)
    assert toy.cli("selfcheck", *PY) == 0


def test_strict_freeze_warns_about_tasks_without_a_designed_failure(toy2, capsys):
    toy = toy2
    assert toy.runner.main(["validate", "--tasks", str(toy.tasks_file), "--shape", "free"]) == 0
    out = capsys.readouterr()
    assert "strict_warnings" not in out.out and "WARNING" not in out.err          # old files, old behaviour
    assert toy.runner.main(["validate", "--tasks", str(toy.tasks_file), "--shape", "free", "--strict"]) == 0
    out = capsys.readouterr()
    assert len(json.loads(out.out)["strict_warnings"]) == 2
    assert out.err.count("WARNING: task ") == 2 and "neither acceptance.expect_base nor acceptance.tool_probe" in out.err
    assert toy.freeze("--strict") == 0                                             # a warning, not a refusal
    assert "WARNING: task subtest:" in capsys.readouterr().err
    assert len(json.loads((toy.run_dir / "tasks.lock.json").read_text())["strict_warnings"]) == 2
    toy.write_tasks(["readme", "subtest"], readme={"acceptance": {"cmd": DESIGNED, "expect_base": "DESIGNED FAILURE"}},
                    subtest={"acceptance": {"cmd": [*PYTEST, "tests/test_sub.py"], "tool_probe": ["{python}", "-m", "pytest", "--version"]}})
    assert toy.freeze("--refreeze", "--strict") == 0 and "WARNING" not in capsys.readouterr().err
    lock = json.loads((toy.run_dir / "tasks.lock.json").read_text())
    assert lock["strict_warnings"] == [] and "no_task_of_dryrun_receipt" not in lock


def test_freezing_the_same_file_again_after_a_harness_change_renews_the_lock(toy2, capsys):
    """A run frozen and checked by an earlier harness, no junior call yet: the lock must name the harness
    that will run, and its selfcheck is made again."""
    toy = toy2
    toy.setup()
    lock_path = toy.run_dir / "tasks.lock.json"
    current = json.loads(lock_path.read_text())
    lock_path.write_text(json.dumps({**current, "harness_code_sha256": "0" * 64, "frozen_at": "2026-12-25T00:25:00+00:00"}))
    assert toy.freeze("--dry-run") == 0 and json.loads(lock_path.read_text())["harness_code_sha256"] == "0" * 64
    capsys.readouterr()
    assert toy.freeze() == 0
    assert "the harness code changed since the freeze" in capsys.readouterr().out
    renewed = json.loads(lock_path.read_text())
    assert renewed["harness_code_sha256"] == current["harness_code_sha256"] and renewed["tasks_sha256"] == current["tasks_sha256"]
    assert not (toy.run_dir / "selfcheck.json").exists()           # made by the other harness: to run again
    assert toy.attempt(1, [README_GOOD]) == 2 and "run 'selfcheck' first" in capsys.readouterr().err
    assert toy.cli("selfcheck", *PY) == 0 and toy.freeze() == 0   # same harness now: a no-op again
    assert "already frozen with this task file" in capsys.readouterr().out
    # once the junior was called, the lock is history and stays as it is: every draw names its own harness
    assert toy.attempt(1, [README_GOOD] * 2, "--k", "1") == 0
    lock_path.write_text(json.dumps({**renewed, "harness_code_sha256": "0" * 64}))
    assert toy.freeze() == 0 and json.loads(lock_path.read_text())["harness_code_sha256"] == "0" * 64
    assert (toy.run_dir / "selfcheck.json").exists()


# ------------------------------------------------------------------ 4. schema gaps found while writing real tasks

def test_each_task_runs_with_its_own_interpreter(toy2, tmp_path):
    toy = toy2
    wrapper = tmp_path / "envA" / "bin" / "python"               # stands for the interpreter of another environment
    wrapper.parent.mkdir(parents=True)
    _fake_program(wrapper, f'JL_ENV_MARK=envA exec {sys.executable} "$@"\n')
    marked = "import os, sys; sys.exit(0 if os.environ.get('JL_ENV_MARK') == 'envA' else 1)"
    toy.write_tasks(["readme", "subtest"], readme={
        "tools": {"python": str(wrapper)},
        "checks": [{"name": "in envA", "cmd": ["{python}", "-c", marked]}],
        "prepare": [{"name": "mark", "cmd": ["{python}", "-c", "import os, pathlib; pathlib.Path('vendor').mkdir(exist_ok=True); "
                                             "pathlib.Path('vendor/mark.txt').write_text(os.environ.get('JL_ENV_MARK', 'none'))"]}],
        "prepared_dirs": ["vendor"],
        "acceptance": {"cmd": ["{python}", "-c", "import os, sys; ok = 'Hello the world' in open('README.md').read(); "
                                                "sys.exit(0 if ok and os.environ.get('JL_ENV_MARK') == 'envA' else 1)"],
                       "tool_probe": ["{python}", "-c", marked]}})
    assert toy.freeze() == 0 and toy.cli("prepare", *PY) == 0 and toy.cli("selfcheck", *PY) == 0
    prepared = toy.cache / "prepared" / "own__proj" / toy.sha[:12] / "vendor" / "mark.txt"
    assert prepared.read_text() == "envA"                        # 'prepare' used the task's interpreter too
    assert "capped" in json.loads((toy.run_dir / "prepare.json").read_text())["resource_caps"]
    res = json.loads((toy.run_dir / "selfcheck.json").read_text())["results"]
    assert res["readme"]["tools"] == {"python": str(wrapper)} and res["subtest"]["tools"] == {"python": sys.executable}
    assert toy.attempt(1, [README_GOOD, "no answer"], "--k", "1") == 0
    d = toy.draw("readme", 1, 0)
    assert d["passed"] and [c["status"] for c in d["commands"]] == ["passed", "passed"]   # check and acceptance in envA


def test_several_line_ranges_of_one_file_reach_the_prompt(toy2):
    toy = toy2
    toy.write_tasks(["readme", "subtest"], subtest={"context_files": [{"path": "calc.py", "lines": [[1, 2], [5, 6]]}]})
    toy.setup()
    assert toy.attempt(1, ["no answer"] * 2, "--k", "1") == 0
    prompt = (toy.run_dir / "prompts" / "subtest" / "a1.txt").read_text()
    assert "=== FILE: calc.py (lines 1-2 of 6) ===\ndef add(a, b):\n    return a + b\n=== END FILE ===" in prompt
    assert "=== FILE: calc.py (lines 5-6 of 6) ===\ndef sub(a, b):\n    return a - b\n=== END FILE ===" in prompt
    (toy.run_dir / "draws").rename(toy.run_dir / "draws.old")
    toy.write_tasks(["readme", "subtest"], subtest={"context_files": [{"path": "calc.py", "lines": [[1, 2], [40, 50]]}]})
    assert toy.freeze("--refreeze") == 0 and toy.cli("selfcheck", *PY) == 2
    assert "context file calc.py: lines 40-50 start after its last line (6)" in problems(toy, "subtest")


SUB_DEF = "def sub(a, b):\n    return a - b"
SELF_GOOD = ans("Add a self-check of sub", "Adds check_sub() to calc.py; it asserts that sub(5, 3) is 2.", "calc.py",
                SUB_DEF, SUB_DEF + "\n\n\ndef check_sub():\n    assert sub(5, 3) == 2")
SELF_VACUOUS = ans("Add a self-check of sub", "Adds check_sub() to calc.py.", "calc.py",
                   SUB_DEF, SUB_DEF + "\n\n\ndef check_sub():\n    assert True")
SELF_REWRITE = ans("Add a self-check of sub", "Adds check_sub() and tidies sub().", "calc.py",
                   SUB_DEF, "def sub(a, b):\n    return -(b - a)\n\n\ndef check_sub():\n    assert sub(5, 3) == 2")


def test_controls_in_the_file_of_the_code_under_test(toy2):
    """A tests task whose allowed file is the mutated file (a Lean module holds both)."""
    toy = toy2
    toy.rows["samefile"] = {
        "loop": 1, "repo": "own/proj", "base_sha": toy.sha, "specialisation": "python", "id": "samefile", "category": "tests",
        "allowed_files": ["calc.py"], "guide": "calc.sub has no check. Add a function check_sub() to calc.py that fails when sub() is wrong.",
        "checks": [{"name": "existing tests", "cmd": [*PYTEST, "tests/test_calc.py"], "timeout_s": 120}],
        "acceptance": {"cmd": _pycheck("import calc; calc.check_sub()"), "expect_base": "has no attribute 'check_sub'"},
        "mutation": {"path": "calc.py", "search": "    return a - b", "replace": "    return a + b"},
        "pr_title": "Add a self-check of sub", "pr_body": "Adds `check_sub` to `calc.py`."}
    toy.write_tasks(["samefile"])
    toy.setup()
    assert toy.attempt(1, [SELF_REWRITE, SELF_VACUOUS, SELF_GOOD]) == 0
    rewrite, vacuous, good = (toy.draw("samefile", 1, i) for i in range(3))
    # the candidate rewrote the code under test: its own check passes, but no mutant can be made -> not run = fail
    assert (rewrite["passed"], rewrite["failed_gate"]) == (False, "mutation")
    assert [(g["gate"], g["status"]) for g in rewrite["gates"]][-2:] == [("acceptance", "passed"), ("mutation", "not_run")]
    assert "must still be in the file exactly once after the edit" in rewrite["gates"][-1]["detail"]
    assert [c["kind"] for c in rewrite["commands"]] == ["check", "acceptance"]         # no mutation run
    # a control that asserts nothing still passes on the mutant: failed, as for any tests task
    assert (vacuous["failed_gate"], vacuous["gates"][-1]["status"]) == ("mutation", "failed")
    assert "still passes on the mutant" in vacuous["gates"][-1]["detail"]
    # the good one left the region alone and its control fails on the mutant
    assert good["passed"] and good["gates"][-1] == {**good["gates"][-1], "gate": "mutation", "status": "passed"}
    assert json.loads((toy.run_dir / "selection" / "a1" / "samefile.json").read_text())["selected"] == 2
    md = (toy.run_dir / "reviews" / "attempt1" / "samefile.md").read_text()
    assert "| 0 | no | mutation | the candidate changed the code under test" in md


def test_dryrun_task_ids_are_kept_out_of_the_loop_in_code(toy2, tmp_path, capsys):
    toy = toy2
    receipt = tmp_path / "receipt_loop1_dryrun.json"
    receipt.write_text(json.dumps(jl.seal({"kind": "junior_loop_dryrun_receipt", "loop": 1,
                                           "tasks": [{"task_id": "subtest"}, {"task_id": "ONC-M01"}]})))
    dry = ["--dryrun-receipt", str(receipt)]
    said = "task ids of the dry run are also in this loop: ['subtest']"
    assert toy.runner.main(["validate", "--tasks", str(toy.tasks_file), "--shape", "free", *dry]) == 2
    assert said in capsys.readouterr().err
    assert toy.freeze(*dry) == 2 and said in capsys.readouterr().err and not toy.run_dir.exists()
    inventory = tmp_path / "inventory.jsonl"
    inventory.write_text(toy.tasks_file.read_text())
    assert toy.runner.main(["draw-sets", "--inventory", str(inventory), "--out", str(tmp_path / "drawn.jsonl"),
                            "--shape", "free", *dry]) == 2
    assert said in capsys.readouterr().err and not (tmp_path / "drawn.jsonl").exists()
    # a loop frozen without the check is still caught when it is reported or sealed
    assert toy.freeze() == 0
    assert toy.cli("report", *dry) == 2 and said in capsys.readouterr().err
    assert toy.cli("seal", *dry) == 2 and said in capsys.readouterr().err
    # a loop without the dry run's tasks goes on, and the freeze says which receipt it was checked against
    toy.write_tasks(["readme"])
    assert toy.freeze("--refreeze", *dry) == 0
    lock = json.loads((toy.run_dir / "tasks.lock.json").read_text())
    assert lock["no_task_of_dryrun_receipt"] == json.loads(receipt.read_text())["receipt_sha256"]
    assert toy.cli("report", *dry) == 0 and "since_dryrun" in json.loads((toy.run_dir / "report.json").read_text())
    # the dry run's own file is not compared with its own receipt; another kind of receipt is refused
    assert toy.runner.main(["validate", "--tasks", str(toy.tasks_file), "--shape", "free", "--dryrun-receipt",
                            str(tmp_path / "missing.json")]) == 2
    assert "not a sealed receipt" in capsys.readouterr().err
    other = tmp_path / "receipt_loop1.json"
    other.write_text(json.dumps(jl.seal({"kind": "junior_loop_receipt", "loop": 1, "tasks": [{"task_id": "x"}]})))
    assert toy.runner.main(["validate", "--tasks", str(toy.tasks_file), "--shape", "free", "--dryrun-receipt", str(other)]) == 2
    assert "not the receipt of a dry run" in capsys.readouterr().err


# ------------------------------------------------------------------ 5. the documents say what happened

def test_docs_tell_the_incident_and_what_now_prevents_it():
    docs = ROOT / "docs" / "junior_pr_loops"
    readme, prereg = (docs / "README.md").read_text(), (docs / "PREREG_LOOP1.md").read_text()
    assert "## Incident of 24 Dec 2026 and guards" in readme
    section = readme.split("## Incident of 24 Dec 2026 and guards", 1)[1]
    for word in ("--filter=blob:none", "shallow", "1,050", "11 GB", "--allow-local-remote", "--reject-shallow", "MemoryMax",
                 "TasksMax", "JUNIOR_LOOP_MEM", "JUNIOR_LOOP_TASKS", "prlimit --nproc", "process group", "invocations.jsonl",
                 "exit code `4`", "pgrep -c git"):
        assert word in section, word
    for word in ("`expect_base`", "`tool_probe`", "`tools`", "--strict", "--dryrun-receipt", "several ranges"):
        assert word in readme, word
    assert "24 Dec 2026" in prereg and "before any junior call" in prereg and "README.md" in prereg
    launcher = LAUNCHER.read_text()
    assert 'MemoryMax=${MEM}' in launcher and 'TasksMax=${TASKS}' in launcher and "env -i" in launcher and " -I " in launcher
    assert '${JUNIOR_LOOP_MEM:-8G}' in launcher and '${JUNIOR_LOOP_TASKS:-400}' in launcher
    # the example file shows the new fields and is still a valid task file
    tasks, _sha = jl.load_tasks(docs / "example_tasks.jsonl")
    assert jl.strict_warnings(tasks) == [] and any(t.tools for t in tasks)
    assert any(len(c.ranges) > 1 for t in tasks for c in t.context_files)

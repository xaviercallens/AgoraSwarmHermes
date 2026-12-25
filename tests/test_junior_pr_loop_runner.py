"""Guided junior PR loop: the runner end to end, with a fake model, a fake ``gh`` and a local bare
repository as "GitHub".  No GPU, no network, nothing outside the pytest temp directory."""

from __future__ import annotations

import datetime as dt
import importlib.util
import json
import os
import subprocess
import sys
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from agora_control import junior_loop as jl
from agora_control import ow_autonomy as ow
from agora_control.loops.pr_swarm_loop import parse_pr_task_contract

ROOT = Path(__file__).resolve().parents[1]
UNSHARE = [] if subprocess.run(["unshare", "-rn", "true"], capture_output=True).returncode == 0 else ["--no-unshare"]
PY = ["--test-python", sys.executable, *UNSHARE]


def _future(hours: float = 24) -> str:
    return jl.iso_utc(dt.datetime.now(dt.timezone.utc) + dt.timedelta(hours=hours))


def _git(cwd, *args):
    return subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True, text=True).stdout


def ans(title, rationale, path, search, replace):
    return (f"TITLE: {title}\nRATIONALE: {rationale}\nFILE: {path}\n<<<<<<< SEARCH\n{search}"
            f"{chr(10) if search else ''}=======\n{replace}\n>>>>>>> REPLACE\n")


README_GOOD = ans("Fix a typo in the README", "The README says 'teh'; this edit writes 'the'.", "README.md",
                  "Hello teh world", "Hello the world")
README_MISS = ans("Fix typo", "Fixes it.", "README.md", "Hello tehh world", "Hello the world")
SUB_VACUOUS = ans("Add a test for sub", "Adds a test.", "tests/test_sub.py", "", "def test_sub():\n    assert True")
SUB_OUTSIDE = ans("Tidy sub", "Adds a comment.", "calc.py", "    return a - b", "    return a - b  # checked")
SUB_GOOD = ans("Add a test for sub", "Adds tests/test_sub.py, which checks that sub(5, 3) is 2.", "tests/test_sub.py", "",
               "from calc import sub\n\n\ndef test_sub():\n    assert sub(5, 3) == 2")
DOC_BAD = ans("Document add", "Adds a docstring.", "calc.py", "def add(a, b):", "def add(a, b)\n    '''Add.'''")
DOC_FRONTIER = ans("Document add", "Adds a docstring to add().", "calc.py", "def add(a, b):",
                   'def add(a, b):\n    """Return the sum of a and b."""')
SUBDOC_GOOD = ans("Document sub", "Adds a docstring to sub().", "calc.py", "def sub(a, b):",
                  'def sub(a, b):\n    """Return a minus b."""')
GUIDE_GOOD = ans("Fix a typo in the guide", "Writes 'the' for 'teh' in docs/guide.md.", "docs/guide.md",
                 "Use teh tool.", "Use the tool.")
NO_ANSWER = "I am not sure what to change."


def _pycheck(code):
    return ["{python}", "-c", code]


PYTEST = ["{python}", "-m", "pytest", "-q", "-p", "no:cacheprovider"]


def task_rows(sha, repo="own/proj"):
    common = {"loop": 1, "repo": repo, "base_sha": sha, "specialisation": "python"}
    return {
        "readme": {**common, "id": "readme", "category": "maintenance", "allowed_files": ["README.md"],
                   "guide": "Fix the typo 'teh' in README.md. Readers stumble on it.",
                   "acceptance": {"cmd": _pycheck("import sys; sys.exit(0 if 'Hello the world' in open('README.md').read() else 1)")},
                   "pr_title": "Fix a typo in the README", "pr_body": "Fixes the typo `teh` in the README."},
        "subtest": {**common, "id": "subtest", "category": "tests", "allowed_files": ["tests/test_sub.py"],
                    "context_files": [{"path": "calc.py", "lines": [5, 6]}],
                    "guide": "calc.sub has no test. Add tests/test_sub.py with one test that calls sub() and checks the result.",
                    "checks": [{"name": "existing tests", "cmd": [*PYTEST, "tests/test_calc.py"], "timeout_s": 120}],
                    "acceptance": {"cmd": [*PYTEST, "tests/test_sub.py"], "timeout_s": 120},
                    "mutation": {"path": "calc.py", "search": "    return a - b", "replace": "    return a + b"},
                    "pr_title": "Add a test for sub", "pr_body": "Adds a unit test for `calc.sub`."},
        "docstring": {**common, "id": "docstring", "category": "improvement", "allowed_files": ["calc.py"],
                      "guide": "add() has no docstring. Add a one-line docstring that says what it returns.",
                      "checks": [{"name": "existing tests", "cmd": [*PYTEST, "tests/test_calc.py"]}],
                      "acceptance": {"cmd": _pycheck("import sys, calc; sys.exit(0 if calc.add.__doc__ else 1)"),
                                     "files": {"acc_marker.txt": "HIDDEN_ACCEPTANCE_MARKER_ONLY_FOR_THE_REVIEWER\n"}},
                      "pr_title": "Document calc.add", "pr_body": "Adds a docstring to `calc.add`."},
        "subdoc": {**common, "id": "subdoc", "category": "improvement", "allowed_files": ["calc.py"],
                   "guide": "sub() has no docstring. Add a one-line docstring that says what it returns.",
                   "acceptance": {"cmd": _pycheck("import sys, calc; sys.exit(0 if calc.sub.__doc__ else 1)")},
                   "pr_title": "Document calc.sub", "pr_body": "Adds a docstring to `calc.sub`."},
        "guide": {**common, "id": "guide", "category": "maintenance", "set": "anchor", "allowed_files": ["docs/guide.md"],
                  "guide": "Fix the typo 'teh' in docs/guide.md.",
                  "acceptance": {"cmd": _pycheck("import sys; sys.exit(0 if 'Use the tool' in open('docs/guide.md').read() else 1)")},
                  "pr_title": "Fix a typo in the guide", "pr_body": "Fixes a typo in the guide."},
    }


class FakeGh:
    """Stands in for ``gh``: PRs live in a dict, head commits are read from the local bare repository."""

    def __init__(self, real_run, bare):
        self.real_run, self.bare = real_run, bare
        self.calls: list[list[str]] = []
        self.prs: dict[int, dict] = {}
        self.rollup = [{"__typename": "CheckRun", "name": "ci", "status": "COMPLETED", "conclusion": "SUCCESS"}]
        self.repo_info = {"allow_squash_merge": True, "allow_merge_commit": False, "allow_rebase_merge": False}
        self.workflows = 1
        self.base_checks = [{"name": "ci", "status": "completed", "conclusion": "success"}]
        self.merge_commit_checks = [{"name": "ci", "status": "completed", "conclusion": "success"}]
        self.fail_create = False
        self.fail_list = False
        self.fail_api = False
        self.annotations: dict[str, list] = {}   # check-run id -> annotations (the check-runs API)
        self.jobs: dict[str, dict] = {}          # job id -> job (the Actions jobs API)

    def _out(self, obj=None, rc=0, err=""):
        text = obj if isinstance(obj, str) else json.dumps(obj) if obj is not None else ""
        return SimpleNamespace(returncode=rc, stdout=text, stderr=err)

    def _view(self, number):
        pr = self.prs[number]
        head = _git(self.bare, "rev-parse", f"refs/heads/{pr['branch']}").strip()
        when = _git(self.bare, "log", "-1", "--format=%ct", head).strip()
        committed = dt.datetime.fromtimestamp(int(when), dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        return {"number": number, "state": pr["state"], "isDraft": pr["draft"], "mergeable": "MERGEABLE",
                "headRefName": pr["branch"], "headRefOid": head, "baseRefName": pr["base"],
                "labels": [{"name": lb} for lb in pr["labels"]], "isCrossRepository": False,
                "mergeCommit": {"oid": "d" * 40} if pr["state"] == "MERGED" else None,
                "statusCheckRollup": self.rollup, "commits": [{"committedDate": committed}],
                "url": f"https://github.com/own/proj/pull/{number}"}

    def _compare(self, base, head):
        """GitHub's compare answer, from the bare repository: status of head against base, files of base...head."""
        b, h = (_git(self.bare, "rev-parse", ref).strip() for ref in (base, head))
        mb = _git(self.bare, "merge-base", b, h).strip()
        status = "identical" if b == h else "ahead" if mb == b else "behind" if mb == h else "diverged"
        files = []
        names = {"A": "added", "M": "modified", "D": "removed"}
        for line in _git(self.bare, "diff", "--no-renames", "--name-status", mb, h).splitlines():
            code, name = line.split("\t", 1)
            text = _git(self.bare, "diff", "--no-color", mb, h, "--", name)
            files.append({"filename": name, "status": names[code[0]], "patch": text[text.index("@@"):].rstrip("\n")})
        return {"status": status, "files": files}

    def __call__(self, cmd, **kw):
        if cmd[0] != "gh":
            return self.real_run(cmd, **kw)
        self.calls.append(cmd)
        if cmd[1:3] == ["pr", "list"]:
            if self.fail_list:
                return self._out(rc=1, err="gh: could not list /home/someone/x")
            return self._out([{"number": n} for n, p in self.prs.items() if p["state"] == "OPEN"])
        if cmd[1:3] == ["label", "create"]:
            return self._out(rc=1, err="already exists")
        if cmd[1:3] == ["pr", "create"]:
            if self.fail_create:
                return self._out(rc=1, err="GraphQL: was submitted too quickly")
            arg = lambda flag: cmd[cmd.index(flag) + 1]  # noqa: E731
            number = len(self.prs) + 1
            labels = [cmd[i + 1] for i, c in enumerate(cmd) if c == "--label"]
            self.prs[number] = {"branch": arg("--head"), "base": arg("--base"), "title": arg("--title"),
                                "body": Path(arg("--body-file")).read_text(), "labels": labels,
                                "draft": "--draft" in cmd, "state": "OPEN"}
            return self._out(f"Creating pull request\nhttps://github.com/own/proj/pull/{number}\n")
        if cmd[1:3] == ["pr", "view"]:
            return self._out(self._view(int(cmd[3])))
        if cmd[1:3] == ["pr", "merge"]:
            number = int(cmd[3])
            if cmd[cmd.index("--match-head-commit") + 1] != self._view(number)["headRefOid"]:
                return self._out(rc=1, err="head commit does not match")
            self.prs[number]["state"] = "MERGED"
            return self._out("merged")
        if cmd[1] == "api":
            path = cmd[2]
            if self.fail_api:
                return self._out(rc=1, err="HTTP 502")
            if path.endswith("/actions/workflows?per_page=1"):
                return self._out({"total_count": self.workflows})
            if "/annotations" in path:
                check = path.split("/check-runs/")[1].split("/")[0]
                return self._out(self.annotations[check]) if check in self.annotations else self._out(rc=1, err="HTTP 404")
            if "/actions/jobs/" in path:
                job = path.rsplit("/", 1)[1]
                return self._out(self.jobs[job]) if job in self.jobs else self._out(rc=1, err="HTTP 404")
            if "/compare/" in path:
                base, head = path.split("/compare/")[1].split("...")
                return self._out(self._compare(base, head))
            if "/commits/" in path and "/check-runs" not in path:
                sha = path.split("/commits/")[1]
                parents = _git(self.bare, "rev-list", "--parents", "-n", "1", sha).split()[1:]
                return self._out({"sha": sha, "parents": [{"sha": x} for x in parents]})
            if "/check-runs" in path:
                ref = path.split("/commits/")[1].split("/")[0]
                return self._out({"check_runs": self.merge_commit_checks if ref == "d" * 40 else self.base_checks})
            return self._out(self.repo_info)
        raise AssertionError(f"unexpected gh call: {cmd}")


class Toy:
    def __init__(self, tmp_path, runner, names, monkeypatch, repo="own/proj"):
        self.tmp, self.runner = tmp_path, runner
        self.base = tmp_path / "remote"
        self.bare = self.base / f"{repo}.git"
        self.bare.parent.mkdir(parents=True)
        _git(tmp_path, "init", "-q", "--bare", "-b", "main", str(self.bare))
        src = tmp_path / "src"
        (src / "tests").mkdir(parents=True)
        (src / "docs").mkdir()
        (src / ".github").mkdir()
        (src / "README.md").write_text("# Proj\nHello teh world\n")
        (src / "calc.py").write_text("def add(a, b):\n    return a + b\n\n\ndef sub(a, b):\n    return a - b\n")
        (src / "tests" / "test_calc.py").write_text("from calc import add\n\n\ndef test_add():\n    assert add(1, 2) == 3\n")
        (src / "docs" / "guide.md").write_text("Use teh tool.\n")
        (src / ".github" / "ci.yml").write_text("on: push\n")
        _git(src, "init", "-q", "-b", "main")
        _git(src, "add", "-A")
        _git(src, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "init")
        _git(src, "push", "-q", str(self.bare), "main")
        self.sha = _git(src, "rev-parse", "HEAD").strip()
        self.rows = task_rows(self.sha, repo)
        self.tasks_file = tmp_path / "tasks.jsonl"
        self.write_tasks(names)
        self.run_dir, self.cache = tmp_path / "run", tmp_path / "cache"
        self.gh = FakeGh(runner.run, self.bare)
        monkeypatch.setattr(runner, "run", self.gh)
        self.names_file = tmp_path / "private_names.txt"
        self.names_file.write_text("Secret-Repo-X\n")

    def write_tasks(self, names, **changes):
        rows = [{**self.rows[n], **changes.get(n, {})} for n in names]
        self.tasks_file.write_text("".join(json.dumps(r) + "\n" for r in rows))

    def cli(self, cmd, *argv):
        return self.runner.main([cmd, "--run-dir", str(self.run_dir), "--cache", str(self.cache),
                                 "--remote-base", str(self.base), "--allow-local-remote", *argv])

    def freeze(self, *argv):
        return self.cli("freeze", "--tasks", str(self.tasks_file), "--shape", "free", *argv)

    def setup(self):
        assert self.freeze() == 0
        assert self.cli("selfcheck", *PY) == 0

    def attempt(self, n, responses, *extra, hard_stop=None):
        rf = self.tmp / f"responses_a{n}.json"
        rf.write_text(json.dumps(responses))
        return self.cli("attempt", "--attempt", str(n), "--hard-stop", hard_stop or _future(), "--no-gpu",
                        "--fake-responses", str(rf), *PY, *extra)

    def review(self, attempt, rows):
        full = [{"attempt": attempt, "reviewer": "claude-code", "reviewed_at": _future(0), "feedback": "", **r} for r in rows]
        (self.run_dir / f"reviews_attempt{attempt}.jsonl").write_text("".join(json.dumps(r) + "\n" for r in full))

    def draw(self, tid, attempt, i):
        return json.loads((self.run_dir / "draws" / tid / f"a{attempt}-c{i}.json").read_text())

    def requests(self):
        f = self.run_dir / "requests.jsonl"
        return [json.loads(x) for x in f.read_text().splitlines()] if f.exists() else []

    def branches(self):
        return [b.strip() for b in _git(self.bare, "branch", "--list", "agora/*").splitlines()]


@pytest.fixture()
def runner(monkeypatch, tmp_path):
    spec = importlib.util.spec_from_file_location("junior_runner", ROOT / "scripts" / "run_junior_pr_loop.py")
    mod = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(mod)
    monkeypatch.setattr(mod, "PAUSE_FILE", tmp_path / "ops" / "PAUSE")
    for k in list(os.environ):
        if ow.FRONTIER_KEY_RE.search(k):
            monkeypatch.delenv(k)
    return mod


@pytest.fixture()
def toy2(tmp_path, runner, monkeypatch):
    return Toy(tmp_path, runner, ["readme", "subtest"], monkeypatch)


@pytest.fixture()
def toy4(tmp_path, runner, monkeypatch):
    return Toy(tmp_path, runner, ["readme", "subtest", "docstring", "guide"], monkeypatch)


OK = {"verdict": "ok", "description_true": True}


def run_two_tasks(toy):
    """readme: second draw passes -> direct.  subtest: no draw passes, then the second try passes -> corrected."""
    toy.setup()
    assert toy.attempt(1, [README_MISS, README_GOOD, README_GOOD, SUB_VACUOUS, SUB_OUTSIDE, NO_ANSWER]) == 0
    toy.review(1, [{"task_id": "readme", "candidate": 1, **OK},
                   {"task_id": "subtest", "candidate": None, "verdict": "defect", "description_true": None,
                    "feedback": "Your test asserts nothing about sub(). Call sub() with two numbers and compare with the "
                                "expected value. Change only tests/test_sub.py."}])
    assert toy.attempt(2, [SUB_GOOD, NO_ANSWER, NO_ANSWER]) == 0
    toy.review(2, [{"task_id": "subtest", "candidate": 0, **OK}])


# ------------------------------------------------------------------ the dry run on two toy tasks

def test_two_toy_tasks_end_to_end_without_opening_prs(toy2, capsys):
    toy = toy2
    assert toy.runner.main(["validate", "--tasks", str(toy.tasks_file), "--shape", "free"]) == 0
    assert json.loads(capsys.readouterr().out)["n_tasks"] == 2
    assert toy.runner.main(["validate", "--tasks", str(toy.tasks_file)]) == 2  # not the shape of a real loop
    assert "100 main tasks" in capsys.readouterr().err
    assert toy.freeze("--dry-run") == 0 and not toy.run_dir.exists()
    assert toy.freeze() == 0 and toy.freeze() == 0  # freezing the same file again is a no-op
    assert toy.cli("selfcheck", "--dry-run", *PY) == 0 and not (toy.run_dir / "selfcheck.json").exists()
    assert toy.cli("attempt", "--attempt", "1", "--hard-stop", _future(), *PY) == 2  # no selfcheck yet
    assert toy.cli("selfcheck", *PY) == 0
    capsys.readouterr()

    # --dry-run lists what a real run would do and touches nothing
    assert toy.cli("attempt", "--attempt", "1", "--hard-stop", _future(), "--dry-run", *PY) == 0
    out = capsys.readouterr().out
    assert "6 model call(s) to make (3 per task, 2048 answer tokens, context 8192), model qwen3.5:9b" in out
    assert "GPU lease free or held by 'junior-pr-loop'" in out and "free VRAM >= 4300 MiB" in out
    assert "subtest [main] own/proj" in out and "acceptance (hidden), mutation" in out
    assert f"[({jl.SEED_BASE}, 0.2), ({jl.SEED_BASE + 1}, 0.7), ({jl.SEED_BASE + 2}, 0.7)]" in out
    assert not (toy.run_dir / "draws").exists() and toy.requests() == []

    assert toy.attempt(1, [README_MISS, README_GOOD, README_GOOD, SUB_VACUOUS, SUB_OUTSIDE, NO_ANSWER]) == 0
    assert "STOP: the frontier now writes one row per task" in capsys.readouterr().out
    # every draw is kept, with the gate that stopped it
    got = [(toy.draw("readme", 1, i)["passed"], toy.draw("readme", 1, i)["failed_gate"]) for i in range(3)]
    assert got == [(False, "apply"), (True, None), (True, None)]
    got = [toy.draw("subtest", 1, i)["failed_gate"] for i in range(3)]
    assert got == ["mutation", "scope", "parse"]
    vac = toy.draw("subtest", 1, 0)
    assert [g["status"] for g in vac["gates"]] == ["passed"] * 7 + ["failed"]  # the vacuous test passes all but the mutant
    assert "still passes on the mutant" in vac["gates"][-1]["detail"]
    assert [c["kind"] for c in vac["commands"]] == ["check", "acceptance", "mutation"]
    assert toy.draw("readme", 1, 1)["tokens"]["completion"] > 0 and toy.draw("readme", 1, 1)["seed"] == jl.SEED_BASE + 1
    assert json.loads((toy.run_dir / "selection" / "a1" / "readme.json").read_text())["selected"] == 1
    assert json.loads((toy.run_dir / "selection" / "a1" / "subtest.json").read_text())["rule"] == "none_passed"
    md = (toy.run_dir / "reviews" / "attempt1" / "subtest.md").read_text()
    assert "none (no draw passed the gates)" in md and "| 1 | no | scope |" in md
    template = [json.loads(x) for x in (toy.run_dir / "reviews_attempt1.template.jsonl").read_text().splitlines()]
    assert [(r["task_id"], r["candidate"], r["verdict"]) for r in template] == [("readme", 1, ""), ("subtest", None, "")]
    # the runner is stopped: without reviews there is no second attempt
    assert toy.attempt(2, [SUB_GOOD]) == 2
    assert "has no row for" in capsys.readouterr().err

    toy.review(1, [{"task_id": "readme", "candidate": 1, **OK},
                   {"task_id": "subtest", "candidate": None, "verdict": "defect", "description_true": None,
                    "feedback": "Your test asserts nothing about sub(). Call sub() and compare with the expected value."}])
    assert toy.attempt(2, [SUB_GOOD, NO_ANSWER, NO_ANSWER]) == 0
    assert not (toy.run_dir / "draws" / "readme" / "a2-c0.json").exists()  # a direct success gets no second try
    second = toy.draw("subtest", 2, 0)
    assert second["passed"] and second["seed"] == jl.SEED_BASE + 100
    assert [c["status"] for c in second["commands"]] == ["passed", "passed", "passed"]  # mutant killed = passed
    p2 = (toy.run_dir / "prompts" / "subtest" / "a2.txt").read_text()
    assert "Your test asserts nothing about sub()" in p2 and "second and last try" in p2
    toy.review(2, [{"task_id": "subtest", "candidate": 0, **OK}])

    # without --open-prs the PR step only lists; nothing reaches the remote
    assert toy.cli("prs") == 0
    out = capsys.readouterr().out
    assert "2 PR(s) would be opened" in out and "agora/junior/L1-readme -> main  [direct]" in out
    assert "agora/junior/L1-subtest -> main  [corrected]" in out
    assert toy.branches() == [] and toy.gh.calls == []

    assert toy.cli("report") == 0
    report = json.loads((toy.run_dir / "report.json").read_text())
    assert report["metrics"]["all"]["direct"] == 1 and report["metrics"]["all"]["corrected"] == 1
    assert report["verdict"]["direct"]["k"] == 1 and report["verdict"]["direct"]["n"] == 2
    assert report["kill"]["stop"] is False and report["descriptions"]["false_descriptions"] == 0
    assert report["counted"]["pilot_counts"] and report["counted"]["harness_consistent"]

    # only the local model endpoint was called, 9 times, with the requested model
    reqs = toy.requests()
    assert len(reqs) == 9 and {r["model_requested"] for r in reqs} == {"qwen3.5:9b"}
    assert all(r["endpoint"].startswith("http://127.0.0.1:11434") for r in reqs)
    assert _git(toy.bare, "log", "-1", "--format=%s", "main").strip() == "init"


def test_acceptance_check_stays_hidden_from_the_junior_and_the_export(toy4):
    toy = toy4
    toy.setup()
    assert toy.attempt(1, [NO_ANSWER], "--only", "main", "--k", "1") == 0
    marker = "HIDDEN_ACCEPTANCE_MARKER"
    for p in (toy.run_dir / "prompts").rglob("*.txt"):
        assert marker not in p.read_text() and "calc.add.__doc__" not in p.read_text()
    # feedback that quotes the hidden file is refused when the second attempt starts
    rows = [{"task_id": t, "candidate": None, "verdict": "defect", "description_true": None, "feedback": "Try again."}
            for t in ("readme", "subtest", "docstring")]
    rows[2]["feedback"] = "Look for HIDDEN_ACCEPTANCE_MARKER_ONLY_FOR_THE_REVIEWER in the tree."
    toy.review(1, rows)
    assert toy.attempt(2, [NO_ANSWER], "--only", "main") == 2
    rows[2]["feedback"] = "Fix it like this:\n<<<<<<< SEARCH\ndef add(a, b):\n=======\ndef add(a, b):\n>>>>>>> REPLACE"
    toy.review(1, rows)
    assert toy.attempt(2, [NO_ANSWER], "--only", "main") == 2
    rows[2]["feedback"] = "The edit must keep the colon at the end of the def line."
    toy.review(1, rows)
    assert toy.attempt(2, [NO_ANSWER], "--only", "main") == 0
    p2 = (toy.run_dir / "prompts" / "docstring" / "a2.txt").read_text()
    assert "keep the colon" in p2 and "Gate 'parse' failed" in p2 and marker not in p2


# ------------------------------------------------------------------ the dry run before the loop (5 tasks)

def test_dry_run_of_five_tasks_full_path_draft_prs_and_no_merge(tmp_path, runner, monkeypatch, capsys):
    toy = Toy(tmp_path, runner, ["readme", "subtest", "docstring", "guide", "subdoc"], monkeypatch)
    names = ["--private-names-file", str(toy.names_file)]
    assert toy.cli("freeze", "--tasks", str(toy.tasks_file), "--shape", "dryrun") == 2   # 'guide' is an anchor row
    assert "not an anchor" in capsys.readouterr().err
    toy.write_tasks(["readme", "subtest", "docstring", "guide"], guide={"set": "dryrun"})
    assert toy.cli("freeze", "--tasks", str(toy.tasks_file), "--shape", "dryrun") == 2   # 4 tasks
    toy.write_tasks(["readme", "subtest", "docstring", "guide", "subdoc"], guide={"set": "dryrun"})
    # without --run-dir the dry run gets its own directory, never the loop's
    monkeypatch.setattr(runner, "DEFAULT_RUNS", tmp_path / "runs")
    assert runner.main(["freeze", "--tasks", str(toy.tasks_file), "--shape", "dryrun", "--dry-run"]) == 0
    assert "junior_loop_L1_dryrun" in capsys.readouterr().out and not (tmp_path / "runs").exists()
    assert toy.cli("freeze", "--tasks", str(toy.tasks_file), "--shape", "dryrun") == 0
    lock = json.loads((toy.run_dir / "tasks.lock.json").read_text())
    assert lock["summary"]["shape"] == "dryrun" and lock["summary"]["dryrun"] == 5
    assert toy.cli("selfcheck", *PY) == 0

    # the same full path as a real run: K draws, every gate, the review stop, one correction round
    assert toy.attempt(1, [README_GOOD, SUB_GOOD, DOC_BAD, GUIDE_GOOD, SUBDOC_GOOD], "--k", "1", "--only", "dryrun") == 0
    assert toy.attempt(1, ["unused"], "--only", "main") == 0 and len(toy.requests()) == 5   # no task is 'main' here
    toy.review(1, [{"task_id": "readme", "candidate": 0, **OK}, {"task_id": "subtest", "candidate": 0, **OK},
                   {"task_id": "docstring", "candidate": None, "verdict": "defect", "description_true": None,
                    "feedback": "The def line lost its colon. Keep the line as it is and add the docstring under it."},
                   {"task_id": "guide", "candidate": 0, **OK},
                   {"task_id": "subdoc", "candidate": 0, "verdict": "defect", "description_true": True,
                    "feedback": "Say what the function returns in words a reader can check."}])
    assert toy.attempt(2, [DOC_FRONTIER, SUBDOC_GOOD]) == 0
    toy.review(2, [{"task_id": "docstring", "candidate": 0, **OK}, {"task_id": "subdoc", "candidate": 0, **OK}])

    # PRs: drafts only, with both labels
    assert toy.cli("prs") == 0
    assert "(dry run: draft only, labels agora:junior-loop, agora:junior-dryrun)" in capsys.readouterr().out
    assert toy.cli("prs", "--open-prs", *names) == 2 and "add --draft" in capsys.readouterr().err
    assert toy.branches() == []
    assert toy.cli("prs", "--open-prs", "--draft", *names) == 0
    assert len(toy.gh.prs) == 5 and all(p["draft"] for p in toy.gh.prs.values())
    assert all(p["labels"] == ["agora:junior-loop", "agora:junior-dryrun"] for p in toy.gh.prs.values())
    made = {c[3] for c in toy.gh.calls if c[1:3] == ["label", "create"]}
    assert made == {"agora:junior-loop", "agora:junior-dryrun"}
    assert "part of the **dry run**" in toy.gh.prs[1]["body"]
    rec = json.loads((toy.run_dir / "prs" / "readme.json").read_text())
    assert rec["dryrun"] is True and rec["draft"] is True and rec["labels"][-1] == "agora:junior-dryrun"

    # merge-reviewed refuses every dry-run PR, even reviewed and green, unless --include-dryrun is given
    merge_reviews(toy, ["readme", "subtest", "docstring", "guide", "subdoc"])
    assert toy.cli("merge-reviewed", "--loop", "1") == 0
    log = merge_log(toy)
    assert len(log) == 5 and all(r["decision"] == "refused" for r in log)
    assert all({"dry_run_pr_is_not_merged_without_include_dryrun", "pr_is_draft"} <= set(r["reasons"]) for r in log)
    assert toy.cli("merge-reviewed", "--loop", "1", "--include-dryrun") == 0          # still drafts: refused
    assert all(r["reasons"] == ["pr_is_draft"] for r in merge_log(toy)[5:])
    assert not any(c[1:3] == ["pr", "merge"] for c in toy.gh.calls)
    toy.gh.prs[1]["draft"] = False                                                    # marked ready by hand
    assert toy.cli("merge-reviewed", "--loop", "1", "--task-ids", "readme") == 0      # ready, but no switch
    assert merge_log(toy)[-1]["reasons"] == ["dry_run_pr_is_not_merged_without_include_dryrun"]
    assert toy.cli("merge-reviewed", "--loop", "1", "--task-ids", "readme", "--include-dryrun") == 0
    assert merge_log(toy)[-1]["decision"] == "merged"

    # receipt: reported apart, never a loop verdict
    assert toy.cli("seal", "--export-training") == 0
    receipt = json.loads((toy.run_dir / "receipt_loop1_dryrun.json").read_text())
    assert jl.seal_is_valid(receipt) and receipt["kind"] == "junior_loop_dryrun_receipt" and receipt["shape"] == "dryrun"
    assert receipt["verdict"] is None and receipt["counted"]["counted"] == [] and receipt["metrics"]["all"]["n"] == 0
    dry = receipt["dryrun"]
    assert dry["n"] == 5 and dry["counts_in_the_loop"] is False and dry["incomplete"] == {}
    assert (dry["reported"]["all"]["direct"], dry["reported"]["all"]["corrected"], dry["reported"]["all"]["prs_opened"]) == (3, 2, 5)
    assert dry["reported"]["all"]["prs_merged"] == 1 and receipt["descriptions"]["reviewed_candidates"] == 6
    assert sorted(receipt["harness_files"]) == ["junior_loop.py", "ow_autonomy.py", "run_junior_pr_loop.py",
                                                "run_ow_autonomy_wave.py", "scrubber.py"]
    assert len(receipt["draws"]) == 7 and receipt["prompt_tokens"]["num_ctx"] == 8192
    rows = [json.loads(x) for n in ("train.jsonl", "heldout.jsonl")
            for x in (toy.run_dir / "training_export" / n).read_text().splitlines()]
    assert len(rows) == 7 and {r["role"] for r in rows} == {"dryrun"}

    # a later report can say what changed in the harness since the dry run
    assert toy.cli("report", "--dryrun-receipt", str(toy.run_dir / "receipt_loop1_dryrun.json")) == 0
    since = json.loads((toy.run_dir / "report.json").read_text())["since_dryrun"]
    assert since == {"harness_changed": False, "files_changed": [], "settings_changed": [],
                     "compared_with_receipt": receipt["receipt_sha256"]}
    assert toy.cli("report", "--dryrun-receipt", str(toy.run_dir / "report.json")) == 2   # not a sealed receipt
    # option names are exact: '--dryrun' or '--open' never stand for another flag
    for argv in (["prs", "--dryrun"], ["prs", "--open"], ["seal", "--dryrun"], ["attempt", "--attempt", "1", "--dry"]):
        with pytest.raises(SystemExit):
            toy.cli(*argv)


# ------------------------------------------------------------------ PRs, with a fake gh

def real_diff(toy, path, old, new):
    """A diff computed by git on the base tree (so its index line is right), for tampering tests."""
    scratch = toy.tmp / f"scratch-{len(list(toy.tmp.glob('scratch-*')))}"
    _git(toy.tmp, "clone", "-q", str(toy.bare), str(scratch))
    f = scratch / path
    f.write_text(f.read_text().replace(old, new))
    _git(scratch, "add", "-A")
    return _git(scratch, "diff", "--cached", "--no-color")


def run_four_tasks(toy):
    """readme direct, subtest corrected, docstring frontier (junior fails twice), guide = anchor (direct)."""
    toy.setup()
    assert toy.attempt(1, [README_GOOD, SUB_VACUOUS, DOC_BAD], "--only", "main", "--k", "1") == 0
    fb = "It does not pass yet. Read the guide again and keep the edit small."
    toy.review(1, [{"task_id": "readme", "candidate": 0, **OK},
                   {"task_id": "subtest", "candidate": None, "verdict": "defect", "description_true": None, "feedback": fb},
                   {"task_id": "docstring", "candidate": None, "verdict": "defect", "description_true": None, "feedback": fb}])
    assert toy.attempt(2, [SUB_GOOD, DOC_BAD], "--only", "main") == 0
    toy.review(2, [{"task_id": "subtest", "candidate": 0, **OK}])
    patches = toy.tmp / "patches"
    patches.mkdir()
    (patches / "docstring.proposal").write_text(DOC_FRONTIER)
    (patches / "readme.proposal").write_text(README_GOOD)   # a direct success is never replaced by the frontier
    (patches / "guide.proposal").write_text(GUIDE_GOOD)     # frontier reference on the anchor set
    assert toy.cli("frontier", "--patches", str(patches), "--dry-run", *PY) == 0
    assert toy.cli("frontier", "--patches", str(patches), *PY) == 0
    assert toy.attempt(1, [GUIDE_GOOD], "--only", "anchor") == 0
    reviews = (toy.run_dir / "reviews_attempt1.jsonl").read_text()
    toy.review(1, [{"task_id": "guide", "candidate": 0, **OK}])
    with (toy.run_dir / "reviews_attempt1.jsonl").open("a") as fh:
        fh.write(reviews)
    return patches


def test_prs_are_opened_honestly_and_only_with_the_flag(toy4, capsys):
    toy = toy4
    run_four_tasks(toy)
    assert not (toy.run_dir / "draws" / "readme" / "frontier.json").exists()
    assert json.loads((toy.run_dir / "draws" / "docstring" / "frontier.json").read_text())["passed"]
    assert toy.cli("prs", "--open-prs") == 2  # the list of names that must never be published is required
    assert toy.cli("prs", "--open-prs", "--dry-run", "--private-names-file", str(toy.names_file)) == 0
    assert toy.branches() == []
    capsys.readouterr()
    assert toy.cli("prs", "--open-prs", "--private-names-file", str(toy.names_file)) == 0

    assert toy.branches() == ["agora/junior/L1-docstring", "agora/junior/L1-readme", "agora/junior/L1-subtest"]
    assert "agora/junior/L1-guide" not in toy.branches()  # the anchor set never gets a PR
    assert _git(toy.bare, "log", "-1", "--format=%s", "main").strip() == "init"  # main untouched
    # commits carry no e-mail address at all, and say who wrote the change
    for branch, who in (("readme", "agora-junior-loop (qwen3.5:9b)"), ("docstring", "agora-junior-loop (frontier patch)")):
        ident = _git(toy.bare, "log", "-1", "--format=%an|%ae|%cn|%ce", f"agora/junior/L1-{branch}").strip()
        assert ident == f"{who}||{who}|"
    msg = _git(toy.bare, "log", "-1", "--format=%B", "agora/junior/L1-docstring")
    assert "frontier model, after the open-weight model" in msg and "@" not in msg
    assert _git(toy.bare, "diff", "--stat", "main", "agora/junior/L1-readme").count("README.md") == 1

    creates = [c for c in toy.gh.calls if c[1:3] == ["pr", "create"]]
    assert len(creates) == 3 and all("--draft" not in c and jl.PR_LABEL in c for c in creates)
    assert not any(c[1:3] == ["pr", "merge"] for c in toy.gh.calls)  # opening never merges
    bodies = {p["branch"].split("-", 1)[1]: p["body"] for p in toy.gh.prs.values()}
    assert "**Junior, direct.**" in bodies["readme"] and "**Junior, after one correction.**" in bodies["subtest"]
    assert "**Frontier.**" in bodies["docstring"] and "not counted as a success" in bodies["docstring"]
    assert "The README says 'teh'; this edit writes 'the'." in bodies["readme"]
    assert "| `existing tests` | check | passed |" in bodies["subtest"] and "1 passed" in bodies["subtest"]
    assert "Mutation check" in bodies["subtest"] and "digest `fake`" in bodies["readme"]
    forbidden = [str(toy.tmp), str(Path.home()), "/tmp/", "/mnt/", "@", "Secret-Repo-X", "HIDDEN_ACCEPTANCE_MARKER"]
    for name, body in bodies.items():
        assert not [f for f in forbidden if f in body.replace("@\u200b", "")], name
        assert jl.public_text_violations(body, ["Secret-Repo-X"]) == []
        contract = parse_pr_task_contract(body)
        assert contract.task_id == f"JL-L1-{name}" and contract.auto_merge_eligible is False
    rec = json.loads((toy.run_dir / "prs" / "readme.json").read_text())
    assert rec["outcome"] == "pr_opened" and rec["pr_number"] == 1 and rec["created_by_loop"] and len(rec["head_sha"]) == 40
    assert rec["head_sha"] == _git(toy.bare, "rev-parse", "agora/junior/L1-readme").strip()

    # running the step again opens nothing more and pushes to no existing branch
    before = len(toy.gh.calls)
    assert toy.cli("prs", "--open-prs", "--private-names-file", str(toy.names_file)) == 0
    assert len(toy.gh.prs) == 3 and not [c for c in toy.gh.calls[before:] if c[1:3] == ["pr", "create"]]


def test_pr_caps_refusals_and_retry(toy4, capsys):
    toy = toy4
    run_four_tasks(toy)
    names = ["--private-names-file", str(toy.names_file)]
    assert toy.cli("prs", "--open-prs", "--max-loop-prs", "101", *names) == 2
    # an existing remote branch is never pushed to
    _git(toy.bare, "branch", "agora/junior/L1-readme", "main")
    toy.gh.fail_create = True
    assert toy.cli("prs", "--open-prs", "--max-per-repo", "2", *names) == 0
    out = {t: json.loads((toy.run_dir / "prs" / f"{t}.json").read_text()) for t in ("readme", "subtest", "docstring")}
    assert out["readme"]["outcome"] == "push_refused" and not out["readme"]["created_by_loop"]
    assert _git(toy.bare, "rev-parse", "agora/junior/L1-readme").strip() == toy.sha  # untouched
    assert out["subtest"]["outcome"] == "pr_create_failed" and out["subtest"]["created_by_loop"]
    assert out["docstring"]["outcome"] == "pr_create_failed"
    # the branch is pushed, the PR is not: the next run creates the PR and pushes nothing
    toy.gh.fail_create = False
    _git(toy.bare, "branch", "-D", "agora/junior/L1-readme")
    assert toy.cli("prs", *names) == 0
    assert "is pushed, its PR is still to create" in capsys.readouterr().out
    assert toy.cli("prs", "--open-prs", "--max-per-repo", "2", *names) == 0
    out = {t: json.loads((toy.run_dir / "prs" / f"{t}.json").read_text()) for t in ("readme", "subtest", "docstring")}
    assert out["subtest"]["outcome"] == "pr_opened" and out["docstring"]["outcome"] == "pr_opened"
    assert out["readme"]["outcome"] == "cap_reached"  # 2 per repository: the two pushed branches used the slots
    # --max-open: with two loop PRs open, no third one
    assert toy.cli("prs", "--open-prs", "--max-open", "2", *names) == 0
    assert json.loads((toy.run_dir / "prs" / "readme.json").read_text())["outcome"] == "max_open_reached"
    toy.gh.fail_list = True
    assert toy.cli("prs", "--open-prs", *names) == 0
    rec = json.loads((toy.run_dir / "prs" / "readme.json").read_text())
    assert rec["outcome"] == "gh_error" and "/home/" not in rec["reason"]
    # a retry whose remote branch is no longer the pushed commit creates nothing
    retry = toy.runner.retry_pr_create
    loop = toy.runner.Loop(toy.runner.build_parser().parse_args(
        ["prs", "--run-dir", str(toy.run_dir), "--cache", str(toy.cache), "--remote-base", str(toy.base), "--allow-local-remote"]))
    moved = retry(loop, loop.by_id["subtest"], {**out["subtest"], "head_sha": "0" * 40})
    assert moved["outcome"] == "pr_create_failed" and "not the commit this loop pushed" in moved["reason"]
    toy.gh.fail_create = True
    assert retry(loop, loop.by_id["subtest"], out["subtest"])["outcome"] == "pr_create_failed"


def test_pr_text_and_diff_are_rechecked_before_anything_is_pushed(toy4, monkeypatch):
    toy = toy4
    run_four_tasks(toy)
    names = ["--private-names-file", str(toy.names_file)]
    # 1. the junior's own description names a private repository: the PR is refused
    d = toy.run_dir / "draws" / "readme" / "a1-c0.json"
    draw = json.loads(d.read_text())
    d.write_text(json.dumps({**draw, "rationale": "Same typo as in Secret-Repo-X."}))
    # 2. the stored diff of another task was edited after its review: integrity error, flagged as a policy bypass
    d2 = toy.run_dir / "draws" / "subtest" / "a2-c0.json"
    draw2 = json.loads(d2.read_text())
    d2.write_text(json.dumps({**draw2, "diff": draw2["diff"].replace("sub(5, 3) == 2", "sub(5, 3) == 3")}))
    # 3. a diff that would add a machine path is refused by the re-check even if the stored record says "passed"
    d3 = toy.run_dir / "draws" / "docstring" / "frontier.json"
    draw3 = json.loads(d3.read_text())
    unsafe = real_diff(toy, "calc.py", "def add(a, b):", 'def add(a, b):\n    """See /home/someone/notes."""')
    d3.write_text(json.dumps({**draw3, "diff": unsafe}))
    assert toy.cli("prs", "--open-prs", *names) == 0
    out = {t: json.loads((toy.run_dir / "prs" / f"{t}.json").read_text()) for t in ("readme", "subtest", "docstring")}
    assert out["readme"]["outcome"] == "refused_unsafe_text" and "forbidden_name" in out["readme"]["reason"]
    assert "Secret-Repo-X" not in json.dumps(out["readme"])
    assert out["subtest"]["outcome"] == "integrity_error" and out["subtest"]["policy_bypass"] is True
    assert out["docstring"]["outcome"] == "policy_recheck_failed" and "vm_or_home_path" in out["docstring"]["reason"]
    assert toy.branches() == [] and not toy.gh.prs
    assert toy.cli("report") == 0
    kill = json.loads((toy.run_dir / "report.json").read_text())["kill"]
    assert kill["stop"] and kill["policy_bypass"] and kill["policy_bypasses"] == ["subtest", "docstring"]
    # PAUSE stops the PR step before anything
    toy.runner.PAUSE_FILE.parent.mkdir(parents=True)
    toy.runner.PAUSE_FILE.write_text("")
    assert toy.cli("prs", "--open-prs", *names) == 75


# ------------------------------------------------------------------ merge by the frontier session

def open_all(toy):
    run_four_tasks(toy)
    assert toy.cli("prs", "--open-prs", "--private-names-file", str(toy.names_file)) == 0


def merge_reviews(toy, tasks, **over):
    rows = []
    for t in tasks:
        rec = json.loads((toy.run_dir / "prs" / f"{t}.json").read_text())
        rows.append({"task_id": t, "verdict": "ok", "head_sha": rec["head_sha"], "reviewer": "claude-code",
                     "reviewed_at": _future(0.02), **over})
    (toy.run_dir / "reviews_merge.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows))


def merge_log(toy):
    f = toy.run_dir / "merges.jsonl"
    return [json.loads(x) for x in f.read_text().splitlines()] if f.exists() else []


def test_merge_reviewed_merges_only_what_meets_every_condition(toy4, capsys):
    toy = toy4
    open_all(toy)
    assert toy.cli("merge-reviewed") == 2                      # --loop is required
    assert toy.cli("merge-reviewed", "--loop", "2") == 2       # and must be the loop of the run directory
    # no merge review yet: every PR is refused, with the reason in the log
    assert toy.cli("merge-reviewed", "--loop", "1") == 0
    log = merge_log(toy)
    assert [r["decision"] for r in log] == ["refused"] * 3 and all("no_merge_review" in r["reasons"] for r in log)
    assert not any(c[1:3] == ["pr", "merge"] for c in toy.gh.calls)

    merge_reviews(toy, ["readme", "subtest", "docstring"])
    capsys.readouterr()
    assert toy.cli("merge-reviewed", "--loop", "1", "--dry-run") == 0
    assert "readme: would_merge" in capsys.readouterr().out and len(merge_log(toy)) == 3  # a dry run logs nothing
    assert toy.cli("merge-reviewed", "--loop", "1") == 0
    log = merge_log(toy)[3:]
    by_task = {r["task_id"]: r for r in log}
    assert by_task["readme"]["decision"] == "merged" and by_task["readme"]["method"] == "squash"
    # one merge per repository and per call: the next PR waits for the default branch's CI
    assert by_task["subtest"]["reasons"] == ["default_branch_ci_is_still_running"]
    # a patch written by the frontier is not approved by the frontier's own review
    assert "frontier_written_patch_needs_the_owner" in by_task["docstring"]["reasons"]
    merges = [c for c in toy.gh.calls if c[1:3] == ["pr", "merge"]]
    rec = json.loads((toy.run_dir / "prs" / "readme.json").read_text())
    assert merges == [["gh", "pr", "merge", str(rec["pr_number"]), "-R", "own/proj", "--squash",
                       "--match-head-commit", rec["head_sha"]]]
    assert not any(flag in c for c in merges for flag in ("--admin", "--auto", "--delete-branch", "--force"))
    assert rec["merged"] is True and rec["merge_method"] == "squash"
    assert jl.check_chain(merge_log(toy))

    # second call: merge commits only (as on a repository that forbids squash), own branch deleted on request
    toy.gh.repo_info = {"allow_merge_commit": True, "allow_squash_merge": False}
    assert toy.cli("merge-reviewed", "--loop", "1", "--delete-merged-branch", "--max-merges", "1") == 0
    last = [c for c in toy.gh.calls if c[1:3] == ["pr", "merge"]][-1]
    assert "--merge" in last and last[-1] == "--delete-branch" and "--match-head-commit" in last
    assert json.loads((toy.run_dir / "prs" / "subtest.json").read_text())["merged"] is True
    # the owner's switch lets the frontier patch through; the cap of one merge per call was already used
    toy.gh.prs[3]["state"] = "OPEN"
    assert toy.cli("merge-reviewed", "--loop", "1", "--include-frontier-patches", "--max-merges", "0") == 0
    assert "--max-merges 0 reached" in capsys.readouterr().out
    assert toy.cli("merge-reviewed", "--loop", "1", "--include-frontier-patches") == 0
    assert merge_log(toy)[-1]["decision"] == "merged" and merge_log(toy)[-1]["task_id"] == "docstring"

    # metrics: merged per task and per repository; the success counts do not depend on merging
    assert toy.cli("seal") == 0
    receipt = json.loads((toy.run_dir / "receipt_loop1.json").read_text())
    assert jl.seal_is_valid(receipt)
    assert receipt["metrics"]["by_repo"]["own/proj"]["prs_merged"] == 3 and receipt["metrics"]["all"]["prs_opened"] == 3
    assert {r["task_id"]: r["merged"] for r in receipt["tasks"]} == \
        {"readme": True, "subtest": True, "docstring": True, "guide": False}
    assert (receipt["metrics"]["all"]["direct"], receipt["metrics"]["all"]["corrected"],
            receipt["metrics"]["all"]["frontier"]) == (1, 1, 1)
    assert receipt["merges"] == {"log_rows": len(merge_log(toy)), "log_chain_valid": True, "merged": 3, "refused": 5}
    assert receipt["anchor"]["direct"]["k"] == 1 and receipt["anchor"]["frontier_reference"]["k"] == 1


def test_merge_refusals_on_ci_review_and_changed_head(toy4, capsys):
    toy = toy4
    open_all(toy)
    merge_reviews(toy, ["readme", "subtest"])

    def reasons(task="readme", *extra):
        assert toy.cli("merge-reviewed", "--loop", "1", "--task-ids", task, *extra) == 0
        return merge_log(toy)[-1]["reasons"]

    toy.gh.rollup = [{"__typename": "CheckRun", "name": "ci", "status": "IN_PROGRESS", "conclusion": ""}]
    assert reasons() == ["ci_pending", "ci_has_no_successful_check"]
    toy.gh.rollup = [{"__typename": "CheckRun", "name": "ci", "status": "COMPLETED", "conclusion": "FAILURE"}]
    assert "ci_failed" in reasons()
    toy.gh.rollup = []
    assert reasons() == ["ci_has_reported_no_check_yet"]
    toy.gh.rollup = FakeGh(None, None).rollup
    toy.gh.base_checks = [{"name": "ci", "status": "completed", "conclusion": "failure"}]
    assert reasons() == ["default_branch_ci_is_failing_or_unreadable"]
    toy.gh.base_checks = FakeGh(None, None).base_checks
    toy.gh.prs[1]["draft"] = toy.gh.prs[2]["draft"] = True
    assert reasons() == ["pr_is_draft"]
    toy.gh.prs[1]["draft"] = toy.gh.prs[2]["draft"] = False
    # the review was written for another commit, or before the last commit
    merge_reviews(toy, ["readme"], head_sha="c" * 40)
    assert reasons() == ["merge_review_is_for_another_commit"]
    merge_reviews(toy, ["readme"], reviewed_at="2026-01-01T00:00:00+00:00")
    assert reasons() == ["merge_review_older_than_last_commit"]
    merge_reviews(toy, ["readme"], verdict="defect")
    assert reasons() == ["merge_review_not_ok"]
    # someone pushed to the branch after the loop recorded it
    merge_reviews(toy, ["readme", "subtest"])
    _git(toy.bare, "update-ref", "refs/heads/agora/junior/L1-readme", toy.sha)
    assert "head_sha_differs_from_the_recorded_one" in reasons()
    # the loop's verdict changed after the PR was opened (review edited): no merge
    toy.review(2, [{"task_id": "subtest", "candidate": 0, "verdict": "defect", "description_true": True}])
    assert "loop_outcome_differs_from_the_pr_record" in reasons("subtest")
    assert not any(c[1:3] == ["pr", "merge"] for c in toy.gh.calls)
    # unreadable PR, malformed reviews file, edited log, PAUSE
    real_view = toy.gh._view
    toy.gh._view = lambda n: {"error": "not found"}
    assert reasons() == ["cannot_read_the_pr"]
    toy.gh._view = real_view
    (toy.run_dir / "reviews_merge.jsonl").write_text("{broken\n")
    assert toy.cli("merge-reviewed", "--loop", "1") == 2
    merge_reviews(toy, ["readme"])
    rows = merge_log(toy)
    (toy.run_dir / "merges.jsonl").write_text("".join(json.dumps({**r, "decision": "merged"}) + "\n" for r in rows))
    assert toy.cli("merge-reviewed", "--loop", "1") == 2 and "was edited" in capsys.readouterr().err
    toy.runner.PAUSE_FILE.parent.mkdir(parents=True)
    toy.runner.PAUSE_FILE.write_text("")
    assert toy.cli("merge-reviewed", "--loop", "1") == 75


def test_repository_without_ci_merges_on_the_sandbox_record_and_says_so(toy4, capsys):
    toy = toy4
    open_all(toy)
    merge_reviews(toy, ["readme"])
    toy.gh.rollup, toy.gh.workflows, toy.gh.base_checks = [], 0, []
    capsys.readouterr()
    assert toy.cli("merge-reviewed", "--loop", "1", "--task-ids", "readme") == 0
    assert "has no CI at all; the merge rests on the recorded sandbox checks and acceptance" in capsys.readouterr().out
    row = merge_log(toy)[-1]
    assert row["decision"] == "merged" and row["ci_basis"] == "sandbox_only"
    # gh merge itself fails: recorded, nothing marked as merged
    merge_reviews(toy, ["subtest"])
    toy.gh.prs[1]["state"] = toy.gh.prs[2]["state"] = toy.gh.prs[3]["state"] = "OPEN"
    real = toy.gh.__call__

    def failing(cmd, **kw):
        if cmd[:3] == ["gh", "pr", "merge"]:
            return SimpleNamespace(returncode=1, stdout="", stderr="merge blocked by a rule in /home/someone/cfg")
        return real(cmd, **kw)

    toy.runner.run = failing
    assert toy.cli("merge-reviewed", "--loop", "1", "--task-ids", "subtest") == 0
    row = merge_log(toy)[-1]
    assert row["decision"] == "merge_failed" and "/home/" not in row["reasons"][0]
    assert json.loads((toy.run_dir / "prs" / "subtest.json").read_text())["merged"] is False


def test_collect_reads_ci_and_stops_merging_when_a_merged_pr_breaks_the_default_branch(toy4, capsys):
    toy = toy4
    open_all(toy)
    assert toy.cli("collect", "--dry-run") == 0
    assert "ci" not in json.loads((toy.run_dir / "prs" / "readme.json").read_text())
    toy.gh.rollup = [{"__typename": "CheckRun", "name": "ci", "status": "COMPLETED", "conclusion": "FAILURE"}]
    assert toy.cli("collect") == 0
    assert json.loads((toy.run_dir / "prs" / "readme.json").read_text())["ci"]["failed"] == ["ci"]
    assert toy.cli("report") == 0
    kill = json.loads((toy.run_dir / "report.json").read_text())["kill"]
    assert kill["pr_breaks_target_checks"] and sorted(kill["prs_breaking_checks"]) == ["docstring", "readme", "subtest"]
    # a merged loop PR whose merge commit fails CI on the default branch: kill criterion
    toy.gh.rollup = FakeGh(None, None).rollup
    toy.gh.prs[1]["state"] = "MERGED"
    toy.gh.merge_commit_checks = [{"name": "ci", "status": "completed", "conclusion": "failure"}]
    real_view = toy.gh._view
    toy.gh._view = lambda n: {"error": "x"} if n == 3 else real_view(n)
    assert toy.cli("collect") == 2
    assert "KILL CRITERION" in capsys.readouterr().out
    assert "revert PR" in (toy.run_dir / "STOP_MERGING").read_text()
    assert "collect_error" in json.loads((toy.run_dir / "prs" / "docstring.json").read_text())
    merge_reviews(toy, ["subtest"])
    assert toy.cli("merge-reviewed", "--loop", "1") == 2  # no further merge until the owner removes the marker
    assert "STOP_MERGING" in capsys.readouterr().err
    assert toy.cli("report") == 0
    kill = json.loads((toy.run_dir / "report.json").read_text())["kill"]
    assert kill["merged_pr_breaks_default_branch"] and kill["merged_breaking_base"] == ["readme"]
    assert toy.runner.commit_checks("own/proj", "main")["success"] == ["ci"]
    # an unreadable check-runs answer is an error, never "no failure": merging is then refused
    toy.gh.fail_api = True
    assert "error" in toy.runner.commit_checks("own/proj", "main")
    (toy.run_dir / "STOP_MERGING").unlink()
    assert toy.cli("merge-reviewed", "--loop", "1", "--task-ids", "subtest") == 0
    assert "default_branch_ci_is_failing_or_unreadable" in merge_log(toy)[-1]["reasons"]
    assert not any(c[1:3] == ["pr", "merge"] for c in toy.gh.calls)


# ------------------------------------------------------------------ CI stopped by GitHub infrastructure (25 Dec 2026)

def _run(name, conclusion, *, run_id=900, job=7001, status="COMPLETED"):
    """A check of the rollup of ``gh pr view``, with the details link of a GitHub Actions job."""
    return {"__typename": "CheckRun", "name": name, "status": status, "conclusion": conclusion,
            "detailsUrl": f"https://github.com/own/proj/actions/runs/{run_id}/job/{job}"}


GREEN_TEN = [_run(f"job {i}", "SUCCESS", job=7100 + i) for i in range(10)]
NOT_ACQUIRED = {"message": "The job was not acquired by Runner of type hosted even after multiple attempts",
                "annotation_level": "failure"}
CAPACITY = {"message": "Due to capacity constraints, jobs targeting macOS arm64 runners may experience longer queue "
                       "times.", "annotation_level": "notice"}


def test_a_cancelled_check_is_infra_not_a_failed_check(toy4, capsys):
    """rusty-SUNDIALS #107: 'Build and Test (macos-latest)' cancelled after ~15 min, no runner acquired."""
    toy = toy4
    open_all(toy)
    macos = _run("Build and Test (macos-latest)", "CANCELLED", run_id=51767890786, job=160038063219)
    toy.gh.rollup = [*GREEN_TEN, macos]
    toy.gh.annotations["160038063219"] = [NOT_ACQUIRED, CAPACITY]
    assert toy.cli("collect") == 0
    rec = json.loads((toy.run_dir / "prs" / "readme.json").read_text())
    assert rec["ci"]["infra"] == ["Build and Test (macos-latest)"] and rec["ci"]["failed"] == []
    assert len(rec["ci"]["success"]) == 10 and rec["ci"]["total"] == 11
    assert rec["ci_infra_rerun"] == ["gh run rerun 51767890786 --failed -R own/proj"]   # suggested, never run
    assert rec["pr_head_sha"] == rec["head_sha"]
    assert not any(c[:3] == ["gh", "run", "rerun"] for c in toy.gh.calls)
    # a cancelled check needs no API call: its conclusion says it all
    assert not any("/annotations" in " ".join(c) for c in toy.gh.calls)
    # the kill criterion 'a loop PR breaks a target repository's checks' is not raised; the receipt reports it
    assert toy.cli("report") == 0
    kill = json.loads((toy.run_dir / "report.json").read_text())["kill"]
    assert kill["pr_breaks_target_checks"] is False and kill["prs_breaking_checks"] == []
    assert sorted(kill["prs_with_ci_infra"]) == ["docstring", "readme", "subtest"] and kill["stop"] is False
    row = {r["task_id"]: r for r in json.loads((toy.run_dir / "report.json").read_text())["tasks"]}["readme"]
    assert row["ci_infra"] == ["Build and Test (macos-latest)"] and row["ci_infra_rerun"] == rec["ci_infra_rerun"]
    # infra blocks a merge like pending: never merged on it, and the reason says why
    merge_reviews(toy, ["readme"])
    assert toy.cli("merge-reviewed", "--loop", "1", "--task-ids", "readme") == 0
    last = merge_log(toy)[-1]
    assert last["decision"] == "refused" and last["reasons"] == ["ci_infra"]
    assert last["ci_infra"] == ["Build and Test (macos-latest)"]
    # after the re-run (done by a human) the check passes and the PR merges
    toy.gh.rollup = [*GREEN_TEN, _run("Build and Test (macos-latest)", "SUCCESS", job=160056744989)]
    assert toy.cli("merge-reviewed", "--loop", "1", "--task-ids", "readme") == 0
    assert merge_log(toy)[-1]["decision"] == "merged"


@pytest.mark.parametrize("conclusion,evidence,bucket", [
    ("FAILURE", {"annotations": [NOT_ACQUIRED]}, "infra"),           # the job never ran: no runner took it
    ("FAILURE", {"annotations": [CAPACITY]}, "failed"),              # the notice alone stands on real failures too
    ("FAILURE", {}, "failed"),                                       # annotations unreadable: stays failed
    ("TIMED_OUT", {"job": {"steps": []}}, "infra"),                  # timed out before any step ran
    ("TIMED_OUT", {"job": {"steps": [{"name": "Set up job", "status": "completed"}]}}, "failed"),
    ("TIMED_OUT", {}, "failed"),                                     # job unreadable: stays failed
    ("STARTUP_FAILURE", {}, "infra"),
    ("STALE", {}, "infra"),
])
def test_infra_evidence_read_from_the_check_runs_and_jobs_apis(toy4, conclusion, evidence, bucket):
    toy = toy4
    open_all(toy)
    toy.gh.rollup = [_run("ci", "SUCCESS", job=1), _run("build", conclusion, job=4242)]
    if "annotations" in evidence:
        toy.gh.annotations["4242"] = evidence["annotations"]
    if "job" in evidence:
        toy.gh.jobs["4242"] = evidence["job"]
    assert toy.cli("collect") == 0
    ci = json.loads((toy.run_dir / "prs" / "readme.json").read_text())["ci"]
    assert ci[bucket] == ["build"] and ci["success"] == ["ci"]
    assert ci["failed" if bucket == "infra" else "infra"] == []


def test_infra_on_the_default_branch_waits_and_never_writes_stop_merging(toy4, capsys):
    toy = toy4
    open_all(toy)
    merge_reviews(toy, ["readme", "subtest"])
    # the default branch's own check was cancelled: wait (no merge), no failure
    toy.gh.base_checks = [{"name": "ci", "status": "completed", "conclusion": "success", "id": 1},
                          {"name": "macos", "status": "completed", "conclusion": "cancelled", "id": 2}]
    assert toy.cli("merge-reviewed", "--loop", "1", "--task-ids", "readme") == 0
    assert merge_log(toy)[-1]["reasons"] == ["default_branch_ci_stopped_by_github_infrastructure"]
    toy.gh.base_checks = FakeGh(None, None).base_checks
    assert toy.cli("merge-reviewed", "--loop", "1", "--task-ids", "readme") == 0
    assert merge_log(toy)[-1]["decision"] == "merged"
    # the merge commit's check never got a runner: not a broken default branch, so no STOP_MERGING
    toy.gh.merge_commit_checks = [{"name": "ci", "status": "completed", "conclusion": "success", "id": 3},
                                  {"name": "macos", "status": "completed", "conclusion": "failure", "id": 4,
                                   "details_url": "https://github.com/own/proj/actions/runs/77/job/4",
                                   "output": {"annotations_count": 1}}]
    toy.gh.annotations["4"] = [NOT_ACQUIRED]
    assert toy.cli("collect") == 0 and not (toy.run_dir / "STOP_MERGING").exists()
    rec = json.loads((toy.run_dir / "prs" / "readme.json").read_text())
    assert rec["base_ci_after_merge"]["infra"] == ["macos"] and rec["base_ci_after_merge"]["failed"] == []
    assert rec["base_ci_after_merge"]["infra_rerun"] == ["gh run rerun 77 --failed -R own/proj"]   # suggested only
    assert "infra_rerun" not in toy.runner.commit_checks("own/proj", "main")                       # nothing to re-run
    # a check-run answer that says it has no annotation is not asked for them
    toy.gh.merge_commit_checks[1]["output"] = {"annotations_count": 0}
    before = len(toy.gh.calls)
    assert toy.cli("collect") == 2 and (toy.run_dir / "STOP_MERGING").exists()   # a real failure: the kill criterion
    assert not any("/annotations" in " ".join(c) for c in toy.gh.calls[before:])


# ------------------------------------------------------------------ "Update branch" on a loop PR (25 Dec 2026)

def _scratch(toy):
    scratch = toy.tmp / f"upd-{len(list(toy.tmp.glob('upd-*')))}"
    _git(toy.tmp, "clone", "-q", str(toy.bare), str(scratch))
    return scratch


def _commit(cwd, *args):
    return _git(cwd, "-c", "user.name=t", "-c", "user.email=t@t", *args)


def advance_base(toy, path="NEWS.md", text="News of the day.\n", branch="main"):
    """A new commit on a branch of the bare repository (as another PR merged into main would make)."""
    scratch = _scratch(toy)
    _git(scratch, "checkout", "-q", "-B", branch, f"origin/{branch}" if branch == "main" else "origin/main")
    (scratch / path).write_text(text)
    _git(scratch, "add", "-A")
    _commit(scratch, "commit", "-qm", f"change {path}")
    _git(scratch, "push", "-q", "origin", f"HEAD:refs/heads/{branch}")
    return _git(scratch, "rev-parse", "HEAD").strip()


def move_pr_head(toy, task, how):
    """Build a new head on top of the loop's recorded commit, the way a person on GitHub would, and point the PR
    branch at it (the bare repository is GitHub here; nothing is force-pushed to a real repository)."""
    rec = json.loads((toy.run_dir / "prs" / f"{task}.json").read_text())
    scratch = _scratch(toy)
    _git(scratch, "checkout", "-q", "-b", "work", rec["head_sha"])
    if how == "plain":                                           # a commit that is not a merge
        (scratch / "README.md").write_text((scratch / "README.md").read_text() + "One more line.\n")
        _git(scratch, "add", "-A")
        _commit(scratch, "commit", "-qm", "edit on the PR branch")
    else:
        source = "origin/side" if how == "side" else "origin/main"
        _commit(scratch, "merge", "-q", "--no-ff", "-m", f"Merge branch '{source[7:]}' into {rec['branch']}", source)
        if how == "extra":                                       # the merge commit also changes a file
            (scratch / "calc.py").write_text((scratch / "calc.py").read_text() + "\n# touched in the merge\n")
            _git(scratch, "add", "-A")
            _commit(scratch, "commit", "-q", "--amend", "--no-edit")
    _git(scratch, "push", "-q", "origin", f"HEAD:refs/heads/tmp-{how}")
    head = _git(scratch, "rev-parse", "HEAD").strip()
    _git(toy.bare, "update-ref", f"refs/heads/{rec['branch']}", head)
    return rec["head_sha"], head


def test_an_update_branch_merge_is_accepted_only_when_it_leaves_the_diff_unchanged(toy4, capsys):
    """rusty-SUNDIALS #106: GitHub's "Update branch" merged main into the loop PR; merge-reviewed refused it."""
    toy = toy4
    open_all(toy)
    advance_base(toy)
    old, new = move_pr_head(toy, "readme", "base")
    # the merge review of the loop's own commit is not a review of the new head: refused
    merge_reviews(toy, ["readme"])
    assert toy.cli("merge-reviewed", "--loop", "1", "--task-ids", "readme") == 0
    row = merge_log(toy)[-1]
    assert row["decision"] == "refused" and row["reasons"] == ["merge_review_is_for_another_commit"]
    assert "head_sha_differs_from_the_recorded_one" not in row["reasons"]
    # the reviewer reads the new head and writes a row for it: merged, with the new head as --match-head-commit
    merge_reviews(toy, ["readme"], head_sha=new)
    assert toy.cli("merge-reviewed", "--loop", "1", "--task-ids", "readme") == 0
    row = merge_log(toy)[-1]
    assert row["decision"] == "merged" and row["reasons"] == []
    assert row["updated_from_base"] is True and row["update_commits"] == [new]
    assert row["head_sha"] == new and row["recorded_head_sha"] == old
    merge = [c for c in toy.gh.calls if c[1:3] == ["pr", "merge"]][-1]
    assert merge[merge.index("--match-head-commit") + 1] == new
    rec = json.loads((toy.run_dir / "prs" / "readme.json").read_text())
    assert rec["head_sha"] == old and rec["merged_head_sha"] == new and rec["updated_from_base"] is True
    assert jl.check_chain(merge_log(toy))
    # collect records the head GitHub shows now, next to the loop's own push
    assert toy.cli("collect") == 0
    assert json.loads((toy.run_dir / "prs" / "readme.json").read_text())["pr_head_sha"] == new


@pytest.mark.parametrize("how,reason", [
    ("extra", "diff_against_the_base_changed"),                         # the merge also changes a file
    ("plain", "commit_after_the_recorded_head_is_not_a_merge_of_the_base"),
    ("side", "merge_parent_is_not_on_the_base_branch"),                 # a merge of a branch that is not the base
])
def test_other_new_heads_stay_refused(toy4, capsys, how, reason):
    toy = toy4
    open_all(toy)
    advance_base(toy)
    if how == "side":
        advance_base(toy, "SIDE.md", "side\n", branch="side")
    _, new = move_pr_head(toy, "readme", how)
    merge_reviews(toy, ["readme"], head_sha=new)
    assert toy.cli("merge-reviewed", "--loop", "1", "--task-ids", "readme") == 0
    row = merge_log(toy)[-1]
    assert row["decision"] == "refused" and "head_sha_differs_from_the_recorded_one" in row["reasons"]
    assert reason in row["reasons"] and "updated_from_base" not in row
    assert not any(c[1:3] == ["pr", "merge"] for c in toy.gh.calls)


def test_a_new_head_whose_commits_cannot_be_read_stays_refused(toy4, capsys):
    toy = toy4
    open_all(toy)
    advance_base(toy)
    _, new = move_pr_head(toy, "readme", "base")
    merge_reviews(toy, ["readme"], head_sha=new)
    real = toy.gh.__call__

    def no_commits(cmd, **kw):
        if cmd[:2] == ["gh", "api"] and "/commits/" in cmd[2] and "/check-runs" not in cmd[2]:
            return SimpleNamespace(returncode=1, stdout="", stderr="HTTP 502")
        return real(cmd, **kw)

    toy.runner.run = no_commits
    assert toy.cli("merge-reviewed", "--loop", "1", "--task-ids", "readme") == 0
    assert "commits_after_the_recorded_head_unreadable" in merge_log(toy)[-1]["reasons"]
    assert merge_log(toy)[-1]["decision"] == "refused"


# ------------------------------------------------------------------ seal, export, gain

def test_seal_export_and_gain(toy4, capsys, tmp_path):
    toy = toy4
    run_four_tasks(toy)
    assert toy.cli("seal", "--dry-run") == 0 and not (toy.run_dir / "receipt_loop1.json").exists()
    assert toy.cli("seal", "--export-training") == 0
    receipt = json.loads((toy.run_dir / "receipt_loop1.json").read_text())
    assert jl.seal_is_valid(receipt) and receipt["sealed"] and receipt["sealed_at"].endswith("+00:00")
    assert receipt["counted"]["counted"] == ["readme", "subtest", "docstring"]
    assert receipt["inputs"]["reviews_attempt1.jsonl"] and receipt["inputs"]["merges.jsonl"] is None
    assert receipt["run_config"]["num_predict"] == 2048 and receipt["run_config"]["k"] == 1
    assert receipt["run_config"]["num_ctx"] == 8192
    # the receipt lists every draw with its context, its answer limit and the measured prompt tokens
    assert len(receipt["draws"]) == 6 and {(d["num_ctx"], d["num_predict"]) for d in receipt["draws"]} == {(8192, 2048)}
    assert all(d["prompt_tokens_measured"] > 0 and d["prompt_tokens_estimated"] > 0 for d in receipt["draws"])
    first = receipt["draws"][0]
    assert (first["task_id"], first["attempt"], first["candidate"], first["passed"]) == ("readme", 1, 0, True)
    block = receipt["prompt_tokens"]
    assert block["num_ctx"] == 8192 and block["budget_tokens"] == 5800 and block["draws_with_a_model_call"] == 6
    assert block["max_measured_prompt_tokens"] == max(d["prompt_tokens_measured"] for d in receipt["draws"])
    assert block["answers_with_less_room"] == 0 and block["prompt_gate_failures"] == 0
    assert receipt["metrics"]["by_category"]["tests"]["corrected"] == 1
    assert receipt["metrics"]["all"]["tokens_completion"] > 0
    assert toy.cli("seal") == 2  # a loop is sealed once
    assert "sealed once" in capsys.readouterr().err

    export = toy.run_dir / "training_export"
    manifest = json.loads((export / "manifest.json").read_text())
    rows = [json.loads(x) for name in ("train.jsonl", "heldout.jsonl") for x in (export / name).read_text().splitlines()]
    assert manifest["anchor_tasks_excluded"] == 1 and not [r for r in rows if r["task_id"] == "guide"]
    kinds = sorted((r["task_id"], r["source"], r["attempt"], r["label"], r["failed_gate"]) for r in rows)
    assert kinds == [("docstring", "frontier", 0, 1, None), ("docstring", "junior", 1, 0, "checks"),
                     ("docstring", "junior", 2, 0, "checks"), ("readme", "junior", 1, 1, None),
                     ("subtest", "junior", 1, 0, "mutation"), ("subtest", "junior", 2, 1, None)]
    assert all("HIDDEN_ACCEPTANCE_MARKER" not in json.dumps(r) for r in rows)
    assert sum(f["rows"] for f in manifest["files"].values()) == 6
    for r in rows:  # one cluster, one side
        assert r["split"] == jl.cluster_split(r["cluster"]) and r["prompt"].startswith("Repository: own/proj")
    assert toy.cli("export-training") == 2  # written once
    assert toy.cli("export-training", "--out", str(tmp_path / "again"), "--dry-run") == 0
    assert toy.cli("export-training", "--out", str(tmp_path / "again")) == 0

    # gain between two sealed receipts, on the same anchor tasks
    later = jl.seal({**receipt, "loop": 2, "anchor": {**receipt["anchor"], "direct_by_task": {
        k: False for k in receipt["anchor"]["direct_by_task"]}}})
    (tmp_path / "r2.json").write_text(json.dumps(later))
    out = tmp_path / "gain.json"
    assert toy.runner.main(["gain", "--previous", str(toy.run_dir / "receipt_loop1.json"),
                            "--current", str(tmp_path / "r2.json"), "--out", str(out)]) == 0
    gain = json.loads(out.read_text())
    assert gain["primary_anchor_set"]["gain_points"] == -100.0 and not gain["primary_anchor_set"]["gain_reaches_threshold"]
    assert gain["secondary_fresh_tasks"]["gain_points"] == 0.0 and (gain["from_loop"], gain["to_loop"]) == (1, 2)
    (tmp_path / "r3.json").write_text(json.dumps({**later, "loop": 3}))  # edited after sealing
    assert toy.runner.main(["gain", "--previous", str(tmp_path / "r2.json"), "--current", str(tmp_path / "r3.json")]) == 2
    other = jl.seal({**receipt, "anchor": {**receipt["anchor"], "direct_by_task": {"x": True}}})
    (tmp_path / "r4.json").write_text(json.dumps(other))
    assert toy.runner.main(["gain", "--previous", str(tmp_path / "r2.json"), "--current", str(tmp_path / "r4.json")]) == 2


def test_draw_sets_writes_the_task_file_once(toy4, capsys, tmp_path):
    toy = toy4
    rows = []
    for i in range(6):
        rows.append({**toy.rows["readme"], "id": f"t{i}", "cluster": f"c{i}"})
    inv = tmp_path / "inventory.jsonl"
    inv.write_text("".join(json.dumps(r) + "\n" for r in rows))
    out = tmp_path / "drawn.jsonl"
    argv = ["draw-sets", "--inventory", str(inv), "--out", str(out), "--seed", "7", "--shape", "free",
            "--anchor-per-repo", "2", "--reserve-per-repo", "1", "--pilot-per-repo", "1"]
    assert toy.runner.main(argv) == 0
    summary = json.loads(capsys.readouterr().out)
    assert (summary["main"], summary["pilot"], summary["anchor"], summary["reserve"], summary["seed"]) == (3, 1, 2, 1, 7)
    assert summary["tasks_sha256"] == jl.sha256_bytes(out.read_bytes())
    assert toy.runner.main(argv) == 2 and "written once" in capsys.readouterr().err
    assert toy.runner.main([*argv[:4], str(tmp_path / "x.jsonl"), "--seed", "7"]) == 2  # not the shape of a real loop


def test_seal_refuses_an_unfinished_loop(toy2, capsys):
    toy = toy2
    toy.setup()
    assert toy.cli("seal") == 2 and "owe a step" in capsys.readouterr().err
    assert toy.attempt(1, [README_GOOD, NO_ANSWER], "--k", "1") == 0
    assert toy.cli("report") == 0
    report = json.loads((toy.run_dir / "report.json").read_text())
    assert report["incomplete"] == {"readme": "review of attempt 1", "subtest": "review of attempt 1"}
    toy.review(1, [{"task_id": "readme", "candidate": 0, **OK}])
    assert toy.cli("seal") == 2
    assert "'subtest': 'review of attempt 1'" in capsys.readouterr().err
    # a review that contradicts the run stops every later step
    toy.review(1, [{"task_id": "readme", "candidate": 0, **OK}, {"task_id": "subtest", "candidate": 0, **OK}])
    assert toy.cli("report") == 2 and "no candidate passed the gates" in capsys.readouterr().err
    (toy.run_dir / "reviews_attempt1.jsonl").write_text("{broken\n")
    assert toy.cli("report") == 2 and "not JSON" in capsys.readouterr().err


# ------------------------------------------------------------------ freeze and selfcheck

def test_freeze_is_final_once_the_junior_was_called(toy2, capsys):
    toy = toy2
    assert toy.cli("report") == 2 and "not frozen" in capsys.readouterr().err
    toy.setup()
    frozen = (toy.run_dir / "tasks.frozen.jsonl").read_bytes()
    toy.write_tasks(["readme"])
    assert toy.freeze() == 2 and "--refreeze" in capsys.readouterr().err
    assert toy.freeze("--refreeze") == 0                      # allowed: no junior call yet
    assert not (toy.run_dir / "selfcheck.json").exists()      # and the selfcheck must be redone
    assert toy.cli("selfcheck", *PY) == 0
    assert toy.attempt(1, [README_GOOD], "--k", "1") == 0
    toy.write_tasks(["readme", "subtest"])
    assert toy.freeze("--refreeze") == 2 and "already called" in capsys.readouterr().err
    # a frozen file edited in place is detected by every command
    (toy.run_dir / "tasks.frozen.jsonl").write_bytes(frozen)
    assert toy.cli("report") == 2 and "changed after the freeze" in capsys.readouterr().err
    assert toy.runner.main(["report", "--cache", str(toy.cache)]) == 2  # neither --loop nor --run-dir
    toy.tasks_file.write_text("{}\n")
    assert toy.freeze() == 2
    assert toy.runner.main(["validate", "--tasks", str(toy.tasks_file)]) == 2


def test_selfcheck_catches_broken_tasks(toy2, capsys):
    toy = toy2
    toy.write_tasks(["readme", "subtest"], readme={
        "acceptance": {"cmd": _pycheck("import sys; sys.exit(0)")},        # accepts the base tree: vacuous
        "context_files": [{"path": "docs/missing.md"}]},
        subtest={"checks": [{"name": "broken check", "cmd": _pycheck("import sys; sys.exit(3)")}],
                 "mutation": {"path": "calc.py", "search": "return a * b", "replace": "return a"}})
    assert toy.freeze() == 0
    assert toy.cli("selfcheck", *PY) == 2
    res = json.loads((toy.run_dir / "selfcheck.json").read_text())["results"]
    assert "already passes on the base tree" in " ".join(res["readme"]["problems"])
    assert "context file docs/missing.md does not exist" in " ".join(res["readme"]["problems"])
    assert "'broken check' does not pass on the base tree" in " ".join(res["subtest"]["problems"])
    assert "not found exactly once in calc.py" in " ".join(res["subtest"]["problems"])
    assert toy.attempt(1, [README_GOOD]) == 2 and "selfcheck missing or failed" in capsys.readouterr().err
    # a prompt that cannot fit the context, an acceptance check that hangs, a base commit that does not exist
    toy.write_tasks(["readme", "subtest"], readme={"acceptance": {"cmd": _pycheck("import time; time.sleep(30)"), "timeout_s": 1}},
                    subtest={"base_sha": "0" * 40})
    assert toy.freeze("--refreeze") == 0
    assert toy.cli("selfcheck", "--num-ctx", "4096", "--task-ids", "readme", *PY) == 2
    res = json.loads((toy.run_dir / "selfcheck.json").read_text())["results"]
    # at 4096 the prompt itself would fit, but not with the room kept for the correction round
    assert f"minus {jl.CORRECTION_RESERVE_TOKENS} kept for the correction round (context 4096, answer 2048)" in res["readme"]["problems"][0]
    assert "timed out" in res["readme"]["problems"][1]
    assert toy.cli("selfcheck", "--task-ids", "subtest", *PY) == 2 and "is not in own/proj" in capsys.readouterr().err
    assert toy.cli("selfcheck", "--task-ids", "nope", *PY) == 2 and "unknown task ids" in capsys.readouterr().err


def test_selfcheck_records_an_environment_error_per_task(toy2, monkeypatch):
    toy = toy2
    assert toy.freeze() == 0

    def boom(loop, task):
        raise RuntimeError("rsync vanished")

    monkeypatch.setattr(toy.runner, "selfcheck_task", boom)
    assert toy.cli("selfcheck", *PY) == 2
    res = json.loads((toy.run_dir / "selfcheck.json").read_text())["results"]
    assert res["readme"]["problems"] == ["RuntimeError: rsync vanished"]


def test_prepare_runs_trusted_setup_and_links_its_directory_into_the_sandbox(toy2, capsys):
    toy = toy2
    make = _pycheck("import pathlib; pathlib.Path('vendor').mkdir(exist_ok=True); pathlib.Path('vendor/ready.txt').write_text('ok')")
    need = {"name": "vendor is there", "cmd": _pycheck("import sys, pathlib; sys.exit(0 if pathlib.Path('vendor/ready.txt').exists() else 1)")}
    toy.write_tasks(["readme"], readme={"prepare": [{"name": "make vendor", "cmd": make}], "prepared_dirs": ["vendor"],
                                        "checks": [need]})
    assert toy.freeze() == 0
    assert toy.cli("selfcheck", *PY) == 2                      # not prepared yet: the check fails on the base tree
    assert toy.cli("prepare", "--dry-run", *PY) == 0 and "would prepare own/proj" in capsys.readouterr().out
    assert toy.cli("prepare", *PY) == 0
    assert json.loads((toy.run_dir / "prepare.json").read_text())["results"][f"own/proj@{toy.sha[:12]}"] == \
        [{"name": "make vendor", "rc": 0}]
    assert toy.cli("selfcheck", *PY) == 0
    assert toy.attempt(1, [README_GOOD], "--k", "1") == 0
    d = toy.draw("readme", 1, 0)
    assert d["passed"] and d["commands"][0] == {**d["commands"][0], "name": "vendor is there", "status": "passed"}
    toy.write_tasks(["readme"], readme={"prepare": [{"name": "fails", "cmd": _pycheck("import sys; sys.exit(4)")}]})
    (toy.run_dir / "draws").rename(toy.run_dir / "draws.old")
    assert toy.freeze("--refreeze") == 0
    assert toy.cli("prepare", *PY) == 2 and "prepare failed" in capsys.readouterr().err


# ------------------------------------------------------------------ stops, resume, exit codes

def test_sandbox_copies_carry_fresh_times_for_the_files_a_candidate_may_change(toy2):
    """rsync keeps file times.  A build tool that goes by them (cargo with the shared target directory, make)
    could take the binary built from another tree for a copy whose files are older than that build.  Every
    sandbox copy therefore gives the time of the copy to the files a candidate may change and to the file the
    mutant changes."""
    toy = toy2
    fresh = _pycheck("import os, sys, time; sys.exit(0 if all(time.time() - os.path.getmtime(p) < 600 for p in sys.argv[1:]) else 1)")
    toy.write_tasks(["readme", "subtest"],
                    readme={"checks": [{"name": "README.md is as new as its copy", "cmd": [*fresh, "README.md"]}]},
                    subtest={"checks": [{"name": "calc.py is as new as its copy", "cmd": [*fresh, "calc.py"]}]})
    toy.setup()
    # the cached worktree is old, as if it had been checked out hours before the last build of another tree
    old = time.time() - 6 * 3600
    worktrees = list((toy.cache / "wt").iterdir())
    for wt in worktrees:
        for name in ("README.md", "calc.py"):
            os.utime(wt / name, (old, old))
        _git(wt, "update-index", "-q", "--refresh")  # git now takes these times for the checked-out ones: a reset keeps them
    assert toy.cli("selfcheck", *PY) == 0          # the base tree: the allowed file and the mutant's file are fresh
    # subtest: the candidate adds tests/test_sub.py and does not touch calc.py, the file its mutant changes
    assert toy.attempt(1, [README_GOOD, README_MISS, NO_ANSWER, SUB_GOOD, SUB_GOOD, SUB_GOOD]) == 0
    assert [toy.draw("subtest", 1, i)["failed_gate"] for i in range(3)] == [None, None, None]
    assert toy.draw("readme", 1, 0)["passed"]
    assert worktrees and all(os.path.getmtime(wt / "calc.py") == pytest.approx(old) for wt in worktrees)   # the cache is not touched


def test_exit_75_when_the_run_never_started(toy2, capsys):
    toy = toy2
    toy.setup()
    assert toy.attempt(1, [README_GOOD], hard_stop=_future(-1)) == 75
    assert toy.attempt(1, [README_GOOD], hard_stop=_future(0.05)) == 75   # closer than --min-draw-seconds
    toy.runner.PAUSE_FILE.parent.mkdir(parents=True)
    toy.runner.PAUSE_FILE.write_text("")
    assert toy.attempt(1, [README_GOOD]) == 75
    assert not (toy.run_dir / "draws").exists() and toy.requests() == []
    phases = [json.loads(p.read_text()) for p in sorted((toy.run_dir / "phases").glob("*.json"))]
    assert {p["never_started"] for p in phases} == {"hard stop reached", "PAUSE file present"}
    toy.runner.PAUSE_FILE.unlink()
    # refusals (exit 2): 'Z' time, provider key in the environment, test flags used alone, a remote endpoint
    assert toy.attempt(1, [README_GOOD], hard_stop="2027-01-01T00:00:00Z") == 2
    assert "never 'Z'" in capsys.readouterr().err
    assert toy.cli("attempt", "--attempt", "1", "--hard-stop", _future(), "--no-gpu", *PY) == 2
    assert toy.cli("attempt", "--attempt", "1", "--hard-stop", _future(), "--ollama-url", "https://api.example.com", *PY) == 2
    os.environ["ANTHROPIC_API_KEY"] = "dummy"
    try:
        assert toy.attempt(1, [README_GOOD]) == 2
        assert "provider credential variable" in capsys.readouterr().err
    finally:
        del os.environ["ANTHROPIC_API_KEY"]
    assert toy.requests() == []


def test_stop_in_the_middle_then_resume_from_the_checkpoint(toy2, monkeypatch, capsys):
    toy = toy2
    toy.setup()
    real_stop = toy.runner.stop_reason
    calls = {"n": 0}

    def stop_after_four(hard_stop, margin):
        calls["n"] += 1
        return "hard stop reached" if calls["n"] > 5 else real_stop(hard_stop, margin)  # 1 pre-flight + 4 draws

    monkeypatch.setattr(toy.runner, "stop_reason", stop_after_four)
    answers = [README_MISS, README_GOOD, README_GOOD, SUB_VACUOUS, SUB_OUTSIDE, NO_ANSWER]
    assert toy.attempt(1, answers) == 3
    assert "Run the same command again to resume" in capsys.readouterr().out
    assert len(toy.requests()) == 4 and len(list((toy.run_dir / "draws").rglob("a1-c*.json"))) == 4
    assert not toy.draw("readme", 1, 0).get("gated")  # the stop also held the CPU gates back
    # second stop: during the gates (generation is complete this time)
    calls["n"] = -3
    assert toy.attempt(1, answers[4:]) == 3
    assert len(toy.requests()) == 6
    monkeypatch.setattr(toy.runner, "stop_reason", real_stop)
    assert toy.attempt(1, ["never used"]) == 0
    assert len(toy.requests()) == 6  # no draw was made twice
    assert [toy.draw("readme", 1, i)["passed"] for i in range(3)] == [False, True, True]
    assert [toy.draw("subtest", 1, i)["failed_gate"] for i in range(3)] == ["mutation", "scope", "parse"]
    # a second runner on the same cache is refused while the first holds it
    args = toy.runner.build_parser().parse_args(["report", "--run-dir", str(toy.run_dir), "--cache", str(toy.cache),
                                                 "--remote-base", str(toy.base), "--allow-local-remote"])
    first = toy.runner.Loop(args)
    first.lock_cache()
    first.lock_cache()  # idempotent
    with pytest.raises(toy.runner.Refused, match="another junior-loop runner"):
        toy.runner.Loop(args).lock_cache()
    first._cache_lock.close()


def test_prompt_over_budget_is_recorded_and_the_model_is_not_called(toy2):
    toy = toy2
    toy.setup()
    assert toy.attempt(1, [README_GOOD], "--num-ctx", "2200", "--k", "1") == 0
    d = toy.draw("readme", 1, 0)
    assert d["failed_gate"] == "prompt" and d["gated"] and not d["passed"] and d["text"] == ""
    assert "the model was not called" in d["gates"][0]["detail"] and toy.requests() == []


def test_judge_scores_are_recorded_and_only_reorder_passing_draws(toy2):
    toy = toy2
    toy.setup()
    scores = toy.tmp / "judge.jsonl"
    rows = [{"task_id": "readme", "attempt": 1, "candidate": 0, "score": 9.0},   # failed draw, best score
            {"task_id": "readme", "attempt": 1, "candidate": 1, "score": -1.0},
            {"task_id": "readme", "attempt": 1, "candidate": 2, "score": 2.5}]
    scores.write_text("".join(json.dumps(r) + "\n" for r in rows))
    answers = [README_MISS, README_GOOD, README_GOOD, NO_ANSWER]
    assert toy.attempt(1, answers, "--judge-scores", str(scores)) == 0
    sel = json.loads((toy.run_dir / "selection" / "a1" / "readme.json").read_text())
    assert sel["selected"] == 2 and sel["rule"] == "judge_ranked" and sel["passing"] == [1, 2]
    assert [toy.draw("readme", 1, i)["judge_score"] for i in range(3)] == [9.0, -1.0, 2.5]
    assert json.loads((toy.run_dir / "selection" / "a1" / "subtest.json").read_text())["selected"] is None
    # once a task is reviewed, its selection is never changed, with or without scores
    toy.review(1, [{"task_id": "readme", "candidate": 2, **OK},
                   {"task_id": "subtest", "candidate": None, "verdict": "defect", "description_true": None, "feedback": "x"}])
    assert toy.attempt(1, answers) == 0
    assert json.loads((toy.run_dir / "selection" / "a1" / "readme.json").read_text())["selected"] == 2


def test_frontier_patch_as_unified_diff_goes_through_the_same_gates(toy4):
    toy = toy4
    patches = run_four_tasks(toy)
    good = ("diff --git a/docs/guide.md b/docs/guide.md\n--- a/docs/guide.md\n+++ b/docs/guide.md\n@@ -1 +1 @@\n"
            "-Use teh tool.\n+Use the tool.\n")
    (toy.run_dir / "draws" / "guide" / "frontier.json").unlink()
    (patches / "guide.proposal").unlink()
    (patches / "guide.patch").write_text(good)
    assert toy.cli("frontier", "--patches", str(patches), "--only", "anchor", *PY) == 0
    draw = json.loads((toy.run_dir / "draws" / "guide" / "frontier.json").read_text())
    assert draw["passed"] and draw["kind"] == "patch" and draw["source"] == "frontier"
    assert toy.cli("frontier", "--patches", str(patches), "--only", "anchor", *PY) == 0  # kept, not rerun
    # the same policy and scope apply to the frontier: an out-of-scope or CI patch does not pass
    (toy.run_dir / "draws" / "guide" / "frontier.json").unlink()
    outside = ("diff --git a/README.md b/README.md\n--- a/README.md\n+++ b/README.md\n@@ -1,2 +1,2 @@\n # Proj\n"
               "-Hello teh world\n+Hello the world\n")
    for text, gate in ((outside, "scope"),
                       ("diff --git a/.github/ci.yml b/.github/ci.yml\n--- a/.github/ci.yml\n+++ b/.github/ci.yml\n"
                        "@@ -1 +1 @@\n-on: push\n+on: [push]\n", "policy"),
                       ("this is not a patch\n", "apply")):
        (patches / "guide.patch").write_text(text)
        assert toy.cli("frontier", "--patches", str(patches), "--only", "anchor", *PY) == 0
        draw = json.loads((toy.run_dir / "draws" / "guide" / "frontier.json").read_text())
        assert not draw["passed"] and draw["failed_gate"] == gate, draw["gates"]


def test_gates_refuse_ci_edits_unsafe_lines_and_empty_edits(toy2):
    toy = toy2
    toy.setup()
    ci = ans("Speed up CI", "r", ".github/ci.yml", "on: push", "on: [push, pull_request]")
    leak = ans("Add a note", "r", "README.md", "Hello teh world", "Hello the world, see /home/someone/notes.txt")
    noop = ans("Nothing", "r", "README.md", "Hello teh world", "Hello teh world")
    assert toy.attempt(1, [ci, leak, noop, NO_ANSWER]) == 0
    got = [(toy.draw("readme", 1, i)["failed_gate"], toy.draw("readme", 1, i)["gates"][-1]["detail"]) for i in range(3)]
    assert got[0][0] == "policy" and "CI/workflow" in got[0][1]
    assert got[1][0] == "public" and "vm_or_home_path" in got[1][1]
    assert got[2] == ("apply", "the edit changes nothing")
    assert toy.draw("readme", 1, 0)["gates"][1] == {"gate": "apply", "status": "not_run", "detail": "path refused by the diff policy"}


# ------------------------------------------------------------------ Amendment 4: edit rules, create rule, public names

PLACEHOLDER = "(this file does not exist yet: create it with an empty SEARCH section)"  # copied as SEARCH on 25 Dec
SUB_FROM_PLACEHOLDER = ans("Add a test for sub", "Adds tests/test_sub.py, which checks that sub(5, 3) is 2.",
                           "tests/test_sub.py", PLACEHOLDER, "from calc import sub\n\n\ndef test_sub():\n    assert sub(5, 3) == 2")


def test_create_rule_and_search_from_an_earlier_answer_through_the_gates(toy2):
    toy = toy2
    toy.setup()
    earlier = ans("Fix the typo", "r", "README.md", "Hello the world", "Hello the world!")  # the text of an answer
    twice = SUB_FROM_PLACEHOLDER + "FILE: tests/test_sub.py\n<<<<<<< SEARCH\n== 2\n=======\n== 2  # ok\n>>>>>>> REPLACE\n"
    other = ans("Add a test", "r", "tests/test_other.py", PLACEHOLDER, "def test_x():\n    assert True")
    assert toy.attempt(1, [earlier, README_GOOD, README_GOOD, SUB_FROM_PLACEHOLDER, twice, other]) == 0

    def apply_gate(tid, i):
        return next(g for g in toy.draw(tid, 1, i)["gates"] if g["gate"] == "apply")

    # SEARCH taken from an earlier answer: still refused, and the detail says the text is not in the original file
    d = toy.draw("readme", 1, 0)
    assert d["failed_gate"] == "apply" and "not in the original file as shown in the prompt" in apply_gate("readme", 0)["detail"]
    assert toy.draw("readme", 1, 1)["passed"] and apply_gate("readme", 1)["created_from_nonempty_search"] is False
    # a non-empty SEARCH for the allowed new file: created, flagged, and every later gate still ran (mutation included)
    d = toy.draw("subtest", 1, 0)
    g = apply_gate("subtest", 0)
    assert d["passed"] and g["created_from_nonempty_search"] is True and g["created_files"] == ["tests/test_sub.py"]
    assert [x["gate"] for x in d["gates"]] == ["parse", "apply", "policy", "public", "scope", "checks", "acceptance", "mutation"]
    assert "new file mode 100644" in d["diff"] and "(this file does not exist" not in d["diff"]
    # two blocks for the missing file, or a missing file the task does not allow: refused
    assert toy.draw("subtest", 1, 1)["failed_gate"] == "apply" and "2 blocks for it" in apply_gate("subtest", 1)["detail"]
    assert toy.draw("subtest", 1, 2)["failed_gate"] == "apply"
    assert "not a file the task allows" in apply_gate("subtest", 2)["detail"]
    # the prompt shows no FILE block for the missing file, and states both rules
    prompt = (toy.run_dir / "prompts" / "subtest" / "a1.txt").read_text()
    assert "=== FILE: tests/test_sub.py" not in prompt and jl.RULE_SEARCH_ORIGINAL in prompt and jl.RULE_CREATE_FILE in prompt
    # the receipt counts the draws that went through the create rule
    assert toy.cli("report") == 0
    report = json.loads((toy.run_dir / "report.json").read_text())
    assert report["create_rule"] == {"draws": 1, "passed": 1, "by_draw": ["subtest/a1-c0"]}


def test_a_private_name_inside_the_target_repositorys_own_name_does_not_block_its_pr(tmp_path, runner, monkeypatch, capsys):
    toy = Toy(tmp_path, runner, ["readme"], monkeypatch, repo="own/Foo-Bar-Baz-Qux")  # synthetic names
    toy.names_file.write_text("Foo-Bar-Baz\n")       # a private name that is a substring of the public target name
    toy.setup()
    assert toy.attempt(1, [README_GOOD] * 3) == 0
    toy.review(1, [{"task_id": "readme", "candidate": 0, **OK}])
    names = ["--private-names-file", str(toy.names_file)]
    public_file = tmp_path / "public_names.txt"
    assert toy.cli("prs", "--open-prs", *names, "--public-names-file", str(public_file)) == 2  # a missing file: refused
    assert "--public-names-file" in capsys.readouterr().err and not toy.gh.prs
    d = toy.run_dir / "draws" / "readme" / "a1-c0.json"
    draw = json.loads(d.read_text())

    def outcome(rationale, *extra):
        d.write_text(json.dumps({**draw, "rationale": rationale}))
        assert toy.cli("prs", "--open-prs", *names, *extra) == 0
        return json.loads((toy.run_dir / "prs" / "readme.json").read_text())

    # the private name standing alone, or inside another public name that no file declares: refused
    for rationale in ("Same typo as in Foo-Bar-Baz.", "Same typo as in other/Foo-Bar-Baz-Docs."):
        rec = outcome(rationale)
        assert rec["outcome"] == "refused_unsafe_text" and "forbidden_name#" in rec["reason"] and not toy.gh.prs
        assert "Foo-Bar-Baz" not in rec["reason"]  # reported by position, never echoed
    # declared public: the PR opens, and its body names the target repository, whose name holds the private one
    public_file.write_text("# public repositories named in PR text\nother/Foo-Bar-Baz-Docs\n")
    rec = outcome("Same typo as in other/Foo-Bar-Baz-Docs.", "--public-names-file", str(public_file))
    assert rec["outcome"] == "pr_opened", rec
    body = next(iter(toy.gh.prs.values()))["body"]
    assert '"own/Foo-Bar-Baz-Qux"' in body and jl.public_text_violations(body, ["Foo-Bar-Baz"]) == ["forbidden_name#0"]


# ------------------------------------------------------------------ GPU path against a fake loopback Ollama

class _LeaseMod:
    def __init__(self, status, grant=True):
        self._status, self.grant, self.calls = status, grant, 0

    def status(self):
        return self._status

    def try_acquire(self, holder, purpose, ttl, pid=None):
        self.calls += 1
        return self.grant if not isinstance(self.grant, list) else self.grant.pop(0)


@pytest.fixture()
def fake_ollama():
    import http.server
    import threading

    state = {"ps": [], "chats": [], "unloads": 0, "answers": [], "returned_model": None, "unload_status": 200}

    class H(http.server.BaseHTTPRequestHandler):
        def _send(self, obj, code=200):
            out = json.dumps(obj).encode()
            self.send_response(code)
            self.send_header("Content-Length", str(len(out)))
            self.end_headers()
            self.wfile.write(out)

        def do_GET(self):  # noqa: N802
            if self.path == "/api/tags":
                self._send({"models": [{"name": "qwen3.5:9b", "digest": "abc123def456" + "0" * 52}]})
            else:
                self._send({"models": [{"name": n} for n in state["ps"]]})

        def do_POST(self):  # noqa: N802
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            if self.path == "/api/generate":
                state["unloads"] += 1
                return self._send({"done": True}, state["unload_status"])
            state["chats"].append(body)
            text = state["answers"].pop(0) if state["answers"] else "OK"
            self._send({"model": state["returned_model"] or body["model"], "message": {"content": text},
                        "prompt_eval_count": 700, "eval_count": 2048 if "CUT" in text else 60,
                        "done_reason": "length" if "CUT" in text else "stop"})

        def log_message(self, *a):
            return None  # quiet

    srv = http.server.HTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    state["url"] = f"http://127.0.0.1:{srv.server_address[1]}"
    yield state
    srv.shutdown()


def gpu_attempt(toy, monkeypatch, ollama, *, frees, status=None, grant=True, extra=(), task="readme"):
    wave = toy.runner.wave
    seq = list(frees)
    monkeypatch.setattr(wave, "nvidia_free_mib", lambda: seq.pop(0) if len(seq) > 1 else seq[0])
    mod = _LeaseMod(status or {"free": True}, grant)
    released = []

    class FakeLease:
        def __init__(self, holder):
            self.mod, self.holder, self.held = mod, holder, False

        def acquire(self, ttl_s, wait_s, purpose):
            self.held = bool(mod.try_acquire(self.holder, purpose, ttl_s))
            return self.held

        def release(self):
            released.append(self.holder)
            self.held = False

    monkeypatch.setattr(wave, "Lease", FakeLease)
    rc = toy.cli("attempt", "--attempt", "1", "--hard-stop", _future(), "--ollama-url", ollama["url"], "--k", "1",
                 "--task-ids", task, *PY, *extra)
    phases = sorted((toy.run_dir / "phases").glob("*-generate-a1.json"))
    return rc, json.loads(phases[-1].read_text()) if phases else {}, released, mod


def test_gpu_path_takes_the_lease_for_the_model_calls_and_gives_it_back(toy2, monkeypatch, fake_ollama):
    toy = toy2
    toy.setup()
    fake_ollama["answers"] = ["OK", "<think>the typo is teh</think>\n" + README_GOOD]
    rc, s, released, mod = gpu_attempt(toy, monkeypatch, fake_ollama, frees=[14000, 8000], extra=["--num-gpu", "32"])
    assert rc == 0 and s["draws_made"] == 1 and s["unloaded"] is True and released == ["junior-pr-loop"]
    assert s["model_digest"] == "abc123def456" and s["vram_free_after_load_mib"] == 8000 and "lease_seconds" in s
    assert fake_ollama["unloads"] == 1 and mod.calls == 2  # acquired once, renewed before the draw
    warm, call = fake_ollama["chats"]
    assert warm["options"]["num_predict"] == 8 and warm["think"] is False
    assert call["think"] is False and call["options"] == {"num_ctx": 8192, "num_predict": 2048, "temperature": 0.2,
                                                           "seed": jl.SEED_BASE, "num_gpu": 32}
    assert call["messages"][0]["content"] == jl.JUNIOR_SYSTEM_PROMPT and call["keep_alive"] == "10m"
    d = toy.draw("readme", 1, 0)
    assert d["passed"] and d["thinking_chars"] == 15 and d["model_digest"] == "abc123def456" and not d["truncated"]
    assert d["done_reason"] == "stop" and d["tokens"] == {"prompt": 700, "completion": 60}
    assert (d["num_ctx"], d["num_predict"]) == (8192, 2048) and d["estimated_prompt_tokens"] > 0
    cfg = json.loads((toy.run_dir / "run_config.json").read_text())
    assert cfg["model"] == "qwen3.5:9b" and cfg["think"] == "off" and cfg["num_gpu"] == 32
    # a later run with other settings is recorded as a harness change (the pilot rule reads it)
    fake_ollama["answers"] = ["OK", README_GOOD + "CUT"]
    rc, last, _, _ = gpu_attempt(toy, monkeypatch, fake_ollama, frees=[14000], extra=["--think", "omit"], task="subtest")
    assert rc == 0
    assert last["run_config_changed"] is True and "think" not in fake_ollama["chats"][-1]
    assert toy.draw("subtest", 1, 0)["truncated"] and toy.draw("subtest", 1, 0)["done_reason"] == "length"
    assert toy.draw("subtest", 1, 0)["harness"] != toy.draw("readme", 1, 0)["harness"]


@pytest.mark.parametrize("kw,reason", [
    (dict(frees=[14000], status={"free": False, "holder": "phase0_biolm_b2_t4"}), "GPU lease held by 'phase0_biolm_b2_t4'"),
    (dict(frees=[4000]), "free VRAM 4000 MiB is under the 4300 MiB floor"),
    (dict(frees=[14000], grant=False), "GPU lease busy"),
    (dict(frees=[14000, 4100]), "free VRAM 4100 MiB under the 4300 MiB floor after load"),
])
def test_gpu_path_never_starts_when_a_guard_says_no(toy2, monkeypatch, fake_ollama, kw, reason):
    toy = toy2
    toy.setup()
    rc, s, released, _ = gpu_attempt(toy, monkeypatch, fake_ollama, **kw)
    assert rc == 75 and reason in s["never_started"] and not (toy.run_dir / "draws").exists()
    after_load = "after load" in reason
    assert fake_ollama["unloads"] == (1 if after_load else 0)   # our own model is unloaded, nothing else is touched
    assert released == (["junior-pr-loop"] if after_load else [])
    assert len(fake_ollama["chats"]) == (1 if after_load else 0)


def test_gpu_path_never_evicts_a_resident_model_and_stops_on_a_lost_lease(toy2, monkeypatch, fake_ollama):
    toy = toy2
    toy.setup()
    fake_ollama["ps"] = ["callensxavier/jepa-leanlm:v3"]
    rc, s, released, _ = gpu_attempt(toy, monkeypatch, fake_ollama, frees=[14000])
    assert rc == 75 and "never evicted" in s["never_started"] and fake_ollama["chats"] == [] and fake_ollama["unloads"] == 0
    fake_ollama["ps"] = ["qwen3.5:9b"]  # our own model still resident from the last run: fine
    rc, s, released, _ = gpu_attempt(toy, monkeypatch, fake_ollama, frees=[14000], grant=[True, False])
    assert rc == 3 and s["stopped"] == "lost the GPU lease" and s["draws_made"] == 0 and released == ["junior-pr-loop"]
    # VRAM drops under the floor between two draws: stop, unload, release
    rc, s, released, _ = gpu_attempt(toy, monkeypatch, fake_ollama, frees=[14000, 9000, 4200])
    assert rc == 3 and "under the floor" in s["stopped"]
    # another model appears while we run: stop (never evict)
    real_loaded = toy.runner.wave.loaded_models
    seen = {"n": 0}

    def loaded(url):
        seen["n"] += 1
        return ["qwen3.5:9b"] if seen["n"] == 1 else ["qwen3.5:9b", "gwen:latest"]

    monkeypatch.setattr(toy.runner.wave, "loaded_models", loaded)
    rc, s, _, _ = gpu_attempt(toy, monkeypatch, fake_ollama, frees=[14000, 9000])
    assert rc == 3 and "became resident" in s["stopped"] and "gwen:latest" in s["stopped"]
    monkeypatch.setattr(toy.runner.wave, "loaded_models", real_loaded)
    # Ollama answers with another model than the one asked for: hard refusal, model unloaded, lease released
    fake_ollama["returned_model"] = "claude-something"
    rc, s, released, _ = gpu_attempt(toy, monkeypatch, fake_ollama, frees=[14000, 9000])
    assert rc == 2 and "model mismatch" in s["error"] and released == ["junior-pr-loop"] and s["unloaded"] is True
    fake_ollama["returned_model"] = None
    # the unload fails: reported, the lease is still released (it also ends with the process)
    fake_ollama["unload_status"] = 500
    fake_ollama["answers"] = ["OK", README_GOOD]
    rc, s, released, _ = gpu_attempt(toy, monkeypatch, fake_ollama, frees=[14000, 9000])
    assert rc == 0 and "unload_error" in s and released == ["junior-pr-loop"]


def test_gpu_path_ollama_out_of_reach_is_never_started_or_partial(toy2, monkeypatch, fake_ollama):
    toy = toy2
    toy.setup()
    def missing(url, model):
        raise RuntimeError("model not present")

    with monkeypatch.context() as m:
        m.setattr(toy.runner.wave, "model_digest", missing)
        rc, s, released, _ = gpu_attempt(toy, m, fake_ollama, frees=[14000])
    assert rc == 75 and "model not present" in s["never_started"] and released == []
    calls = {"n": 0}
    real_chat = ow.LocalOllamaClient.chat

    def flaky(self, *a, **kw):
        calls["n"] += 1
        if calls["n"] == 3:
            raise TimeoutError("timed out")
        return real_chat(self, *a, **kw)

    monkeypatch.setattr(ow.LocalOllamaClient, "chat", flaky)
    fake_ollama["answers"] = ["OK", README_GOOD]
    wave = toy.runner.wave
    monkeypatch.setattr(wave, "nvidia_free_mib", lambda: 14000)
    mod = _LeaseMod({"free": True})

    class FakeLease:
        def __init__(self, holder):
            self.mod, self.holder, self.held = mod, holder, False

        def acquire(self, ttl_s, wait_s, purpose):
            self.held = True
            return True

        def release(self):
            self.held = False

    monkeypatch.setattr(wave, "Lease", FakeLease)
    rc = toy.cli("attempt", "--attempt", "1", "--hard-stop", _future(), "--ollama-url", fake_ollama["url"], "--k", "2",
                 "--task-ids", "readme", *PY)
    s = json.loads(sorted((toy.run_dir / "phases").glob("*-generate-a1.json"))[-1].read_text())
    assert rc == 3 and s["draws_made"] == 1 and "TimeoutError" in s["stopped"] and s["unloaded"] is True

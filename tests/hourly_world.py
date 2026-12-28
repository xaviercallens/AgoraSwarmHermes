"""A small world for the hourly-improve tests: real git repositories on disk, and fakes for ruff, Ollama, gh, the GPU lease and the sandbox."""

from __future__ import annotations

import datetime as dt
import json
import re
import subprocess
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from agora_control.hourly_improve import runner
from agora_control.hourly_improve.policy import SCHEMA, Policy, parse_policy

NOW = dt.datetime(2026, 12, 28, 12, 0, tzinfo=dt.timezone.utc)
OWNER = "xaviercallens"
MOD = 'def greet():\n    print(f"hello")\n    return 1\n'
GOOD = 'TITLE: x\nRATIONALE: y\nFILE: pkg/mod.py\n<<<<<<< SEARCH\n    print(f"hello")\n=======\n    print("hello")\n>>>>>>> REPLACE\n'
NOOP = 'TITLE: x\nRATIONALE: y\nFILE: pkg/mod.py\n<<<<<<< SEARCH\n    print(f"hello")\n=======\n    print(f"hello")\n>>>>>>> REPLACE\n'
OTHER_FILE = 'TITLE: x\nRATIONALE: y\nFILE: pkg/other.py\n<<<<<<< SEARCH\nx\n=======\ny\n>>>>>>> REPLACE\n'


def git(*args: str, cwd: Path) -> str:
    return subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", *args], cwd=cwd, capture_output=True, text=True, check=True).stdout.strip()


def make_remote(root: Path, nwo: str, files: dict[str, str]) -> Path:
    bare = root / "remote" / f"{nwo}.git"
    bare.parent.mkdir(parents=True, exist_ok=True)
    git("init", "--bare", "-b", "main", str(bare), cwd=root)
    work = root / "work" / nwo.replace("/", "__")
    work.mkdir(parents=True)
    git("init", "-b", "main", cwd=work)
    for rel, text in files.items():
        (work / rel).parent.mkdir(parents=True, exist_ok=True)
        (work / rel).write_text(text, encoding="utf-8")
    git("add", "-A", cwd=work)
    git("commit", "-q", "-m", "init", cwd=work)
    git("push", "-q", str(bare), "main", cwd=work)
    return bare


def fake_ruff(args: list[str], cwd: Path) -> tuple[int, str]:
    """F541 = an f-string with no placeholder; E703 = a trailing semicolon. `--select` limits the rules; paths are files or '.'."""
    rules = set(args[args.index("--select") + 1].split(",")) if "--select" in args else {"F541", "E703"}
    paths = [a for a in args[1:] if not a.startswith("--") and a not in ("json",) and a != (args[args.index("--select") + 1] if "--select" in args else None)]
    out = []
    files = sorted(cwd.rglob("*.py")) if "." in paths else [cwd / p for p in paths]
    for f in files:
        if ".git" in f.parts or not f.is_file():
            continue
        for i, line in enumerate(f.read_text(encoding="utf-8").splitlines(), 1):
            for code, rx in (("F541", r'\bf"[^"{]*"'), ("E703", r";\s*$")):
                if code in rules and re.search(rx, line):
                    out.append({"code": code, "message": "f-string without any placeholders" if code == "F541" else "statement ends with an unnecessary semicolon",
                                "filename": str(f), "location": {"row": i, "column": 1}, "end_location": {"row": i, "column": 5}, "fix": {"applicability": "safe"}})
    return (1 if out else 0), json.dumps(out)


class FakeLease:
    free = True
    held: list[str] = []

    def __init__(self, holder: str) -> None:
        self.holder, self.mine = holder, False

    def acquire(self, ttl_s: int, wait_s: float, purpose: str) -> bool:
        if FakeLease.free:
            FakeLease.held.append(self.holder)
            self.mine = True
        return FakeLease.free

    def release(self) -> None:  # like the real one: releasing a lease that was never taken does nothing
        if self.mine:
            FakeLease.held.remove(self.holder)
            self.mine = False


class FakeClient:
    def __init__(self, answers: list[str], unload_fails: bool = False) -> None:
        self.answers, self.calls, self.unloaded, self.unload_fails = list(answers), [], False, unload_fails

    def chat(self, system: str, user: str, **kw: Any) -> Any:
        self.calls.append((user, kw))
        return SimpleNamespace(text=self.answers[min(len(self.calls) - 1, len(self.answers) - 1)], seconds=1.5)

    def unload(self) -> None:
        if self.unload_fails:
            raise RuntimeError("unload failed")
        self.unloaded = True


class FakeGh:
    """Scripted `gh`: records every call; answers come from `self.routes` (prefix of the args -> (rc, stdout, stderr) or a callable)."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, ...]] = []
        self.routes: dict[tuple[str, ...], Any] = {}
        self.pr_counter = 40

    def __call__(self, *args: str) -> tuple[int, str, str]:
        self.calls.append(args)
        for prefix, answer in sorted(self.routes.items(), key=lambda kv: -len(kv[0])):
            if args[: len(prefix)] == prefix:
                return answer(*args) if callable(answer) else answer
        if args[:2] == ("pr", "create"):
            self.pr_counter += 1
            repo = args[args.index("-R") + 1]
            return 0, f"https://github.com/{repo}/pull/{self.pr_counter}\n", ""
        return 0, "[]" if args[0] in ("search", "repo", "run") else "", ""

    def called(self, *prefix: str) -> list[tuple[str, ...]]:
        return [c for c in self.calls if c[: len(prefix)] == prefix]


def policy(**over: Any) -> Policy:
    doc = {"schema": SCHEMA, "approved_by": "owner, test", "approved_at": "2026-12-28T10:00:00+00:00", "authorised_until": "2027-01-28T00:00:00+00:00",
           "excluded_repos": [], "draft_only_repos": [], "cooldown_minutes": 30, "no_ci_grace_minutes": 15, "draws": 2}
    doc.update(over)
    return parse_policy(doc, NOW)


def repo_row(nwo: str, pushed: str = "2026-12-28T11:00:00Z", branch: str = "main", **extra: Any) -> dict[str, Any]:
    return {"name": nwo.split("/")[1], "nameWithOwner": nwo, "isArchived": False, "isFork": False, "pushedAt": pushed, "defaultBranchRef": {"name": branch}, **extra}


def make_deps(root: Path, *, answers: list[str] | None = None, checks: list[dict[str, Any]] | None = None, vram: int = 9000, resident: list[str] | None = None,
              lease_free: bool = True, dry_run: bool = False, now: dt.datetime = NOW, unload_fails: bool = False) -> tuple[runner.Deps, FakeGh, FakeClient]:
    real = runner.load_wave()
    FakeLease.free, FakeLease.held = lease_free, []
    wave = SimpleNamespace(
        RepoCache=real.RepoCache, run=real.run, pr_eligible=real.pr_eligible, Lease=FakeLease, loaded_models=lambda url: list(resident or []),
        model_digest=lambda url, model: "abc123def456", nvidia_free_mib=lambda: vram,
        run_checks=lambda *a, **k: list(checks if checks is not None else [{"name": "py_compile", "status": "passed", "detail": ""}]),
    )
    gh = FakeGh()
    client = FakeClient(answers if answers is not None else [GOOD, GOOD], unload_fails=unload_fails)
    home = root / "home"
    home.mkdir(parents=True, exist_ok=True)
    memory_rows: list = []
    deps = runner.Deps(wave=wave, gh=gh, ruff=fake_ruff, client_factory=lambda pol, log: client, now=lambda: now, state_dir=root / "state", cache_dir=root / "cache",
                       home=home, remote_base=str(root / "remote"), allow_local_remote=True, use_unshare=False, dry_run=dry_run, ruff_version="9.9.9", env={},
                       memory=lambda harness, session, event: memory_rows.append((harness, session, event)) or True)
    deps.memory_rows = memory_rows  # type: ignore[attr-defined]
    return deps, gh, client

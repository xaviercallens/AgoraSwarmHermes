"""The GPU lease of the guided junior PR loop: one acquisition is always tried.

Found by the first real launch of the dry run (25 Dec 2026, exit 75, no draw): ``Lease.acquire``
tested ``time.time() - t0 <= wait_s`` before its first try.  The runner passes ``wait_s = 0``, the
clock had moved between the two readings, nothing was tried, and the receipt said
``GPU lease busy: {'free': True}``.  The earlier tests replaced the whole ``Lease`` class, so they
never ran that loop.  These tests run the real class against a stand-in lease module whose state is
a file in the pytest temp directory, with the real clock.  No GPU, no shared lease, no network.
"""

from __future__ import annotations

import importlib.util
import json
import os
import sys
import threading
import time
import types

import pytest

from test_junior_pr_loop_runner import PY, README_GOOD, _future, fake_ollama, runner, toy2  # noqa: F401 - fixtures

LEASE_MODULE = '''"""Stand-in for the shared gpu_lease.py: the same three functions, the state in a file next to it."""
import json
import os
import pathlib

STATE = pathlib.Path(__file__).with_name("lease_state.json")
CALLS = pathlib.Path(__file__).with_name("lease_calls.jsonl")


def _note(**row):
    with CALLS.open("a") as fh:
        fh.write(json.dumps(row) + "\\n")


def status():
    return json.loads(STATE.read_text()) if STATE.exists() else {"free": True}


def try_acquire(holder, purpose, ttl_s=1800, pid=None):
    _note(call="try_acquire", holder=holder, pid=pid)
    state = status()
    if not state.get("free") and state["holder"] != holder:
        return False
    STATE.write_text(json.dumps({"holder": holder, "purpose": purpose, "ttl": ttl_s,
                                 "pid": pid if pid is not None else os.getpid()}))
    return True


def release(holder):
    _note(call="release", holder=holder)
    if status().get("holder") != holder:
        return False
    STATE.unlink()
    return True
'''


class TempLease:
    def __init__(self, directory):
        self.dir = directory

    def calls(self, name=None):
        f = self.dir / "lease_calls.jsonl"
        rows = [json.loads(x) for x in f.read_text().splitlines()] if f.exists() else []
        return [r for r in rows if name is None or r["call"] == name]

    def state(self):
        f = self.dir / "lease_state.json"
        return json.loads(f.read_text()) if f.exists() else None

    def hold(self, holder):
        (self.dir / "lease_state.json").write_text(json.dumps({"holder": holder, "purpose": "another job", "pid": 1}))

    def free(self):
        (self.dir / "lease_state.json").unlink(missing_ok=True)


@pytest.fixture()
def temp_lease(tmp_path, monkeypatch, runner):  # noqa: F811
    """The real ``wave.Lease`` class on a lease module and a state file of this test only."""
    directory = tmp_path / "gpu_lease"
    directory.mkdir()
    (directory / "gpu_lease.py").write_text(LEASE_MODULE)
    spec = importlib.util.spec_from_file_location("gpu_lease", directory / "gpu_lease.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    monkeypatch.setitem(sys.modules, "gpu_lease", mod)          # what 'import gpu_lease' finds; undone after the test
    monkeypatch.setattr(sys, "path", list(sys.path))            # Lease() prepends its directory: undone too
    monkeypatch.setattr(runner.wave, "LEASE_DIR", directory)    # never the shared lease of the machine
    return TempLease(directory)


def test_one_acquisition_is_always_tried_with_the_real_clock(runner, temp_lease):  # noqa: F811
    wave = runner.wave
    lease = wave.Lease("junior-pr-loop")
    assert lease.mod.__file__ == str(temp_lease.dir / "gpu_lease.py") and wave.Lease.RETRY_S == 30.0
    # wait 0, the real clock, nothing patched: the old loop skipped its only try whenever the clock
    # had moved between two readings (about one call in three on this kind of machine)
    for _ in range(300):
        assert lease.acquire(600, 0, "regression of 25 Dec 2026") is True and lease.held is True
        lease.release()
        assert lease.held is False and temp_lease.state() is None
    assert len(temp_lease.calls("try_acquire")) == 300 and len(temp_lease.calls("release")) == 300
    # a wait below zero never ran the old loop at all: still one try
    assert lease.acquire(600, -5, "negative wait") is True
    state = temp_lease.state()
    assert state["holder"] == "junior-pr-loop" and state["ttl"] == 600
    assert state["pid"] == os.getpid()                           # the runner's own pid, alive as long as the run
    lease.release()
    # a lease held by someone else: one try, no wait, an answer at once, nothing taken
    temp_lease.hold("ow-autonomy")
    before = len(temp_lease.calls("try_acquire"))
    busy = wave.Lease("junior-pr-loop")
    t0 = time.time()
    assert busy.acquire(600, 0, "busy") is False and busy.held is False
    assert time.time() - t0 < 5 and len(temp_lease.calls("try_acquire")) == before + 1
    assert temp_lease.state()["holder"] == "ow-autonomy"
    busy.release()                                               # not held: the other holder's lease is not touched
    assert temp_lease.state()["holder"] == "ow-autonomy" and len(temp_lease.calls("release")) == 301


def test_a_positive_wait_still_retries_until_the_lease_is_free(runner, temp_lease, monkeypatch):  # noqa: F811
    wave = runner.wave
    monkeypatch.setattr(wave.Lease, "RETRY_S", 0.05)             # the night waves keep 30 s; here the real clock, shorter
    temp_lease.hold("ow-autonomy")
    lease = wave.Lease("junior-pr-loop")
    threading.Timer(0.12, temp_lease.free).start()               # the other job ends while we wait
    t0 = time.time()
    assert lease.acquire(600, 5, "waits") is True and lease.held
    assert 0.1 <= time.time() - t0 < 4 and len(temp_lease.calls("try_acquire")) >= 3
    lease.release()
    # never free: tries spread over the wait, then False; no try after the wait is over
    temp_lease.hold("ow-autonomy")
    n = len(temp_lease.calls("try_acquire"))
    t0 = time.time()
    assert lease.acquire(600, 0.22, "gives up") is False and lease.held is False
    tries, elapsed = len(temp_lease.calls("try_acquire")) - n, time.time() - t0
    assert 2 <= tries <= 5 and elapsed < 2.0
    assert temp_lease.state()["holder"] == "ow-autonomy"


def test_runner_start_path_takes_the_lease_makes_its_draws_and_gives_it_back(toy2, monkeypatch, fake_ollama, temp_lease):  # noqa: F811
    """The start path of ``attempt`` with the real ``Lease`` class.  The clock is the real one, read
    slowly (2 ms per reading, as on a busy machine), so two readings are never the same instant: on
    the code of commit 01f53d3 this test ends with exit 75 and ``GPU lease busy: {'free': True}``."""
    toy = toy2
    toy.setup()
    wave = toy.runner.wave
    real_time, real_sleep = time.time, time.sleep

    def slow_reading():
        real_sleep(0.002)
        return real_time()

    monkeypatch.setattr(wave, "time", types.SimpleNamespace(time=slow_reading, sleep=real_sleep))
    monkeypatch.setattr(wave, "nvidia_free_mib", lambda: 9000)
    fake_ollama["answers"] = ["OK", README_GOOD]
    rc = toy.cli("attempt", "--attempt", "1", "--hard-stop", _future(), "--ollama-url", fake_ollama["url"], "--k", "1",
                 "--task-ids", "readme", *PY)
    phase = json.loads(sorted((toy.run_dir / "phases").glob("*-generate-a1.json"))[-1].read_text())
    assert "never_started" not in phase, phase
    assert rc == 0 and phase["draws_made"] == 1 and phase["unloaded"] is True and phase["lease_seconds"] >= 0
    assert toy.draw("readme", 1, 0)["passed"] and fake_ollama["unloads"] == 1
    calls = temp_lease.calls()
    assert calls[0] == {"call": "try_acquire", "holder": "junior-pr-loop", "pid": os.getpid()}
    assert [c["call"] for c in calls] == ["try_acquire", "try_acquire", "release"]   # start, before the draw, end
    assert {c.get("pid") for c in calls[:2]} == {os.getpid()} and temp_lease.state() is None
    # held by another job: never started (exit 75), the model is not called, the lease is not taken
    (toy.run_dir / "draws").rename(toy.run_dir / "draws.kept")
    temp_lease.hold("ow-autonomy")
    chats = len(fake_ollama["chats"])
    rc = toy.cli("attempt", "--attempt", "1", "--hard-stop", _future(), "--ollama-url", fake_ollama["url"], "--k", "1",
                 "--task-ids", "readme", *PY)
    phase = json.loads(sorted((toy.run_dir / "phases").glob("*-generate-a1.json"))[-1].read_text())
    assert rc == 75 and "ow-autonomy" in phase["never_started"] and len(fake_ollama["chats"]) == chats
    assert temp_lease.state()["holder"] == "ow-autonomy"

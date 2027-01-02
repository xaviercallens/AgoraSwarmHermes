from __future__ import annotations

from pathlib import Path

import pytest

from agora_control import _flock


def test_flock_exclusive_nonblocking_and_unlock(tmp_path: Path) -> None:
    lock_file = tmp_path / "test.lock"
    lock_file.write_bytes(b"0")
    with lock_file.open("r+b") as fh:
        _flock.flock(fh, _flock.LOCK_EX)
        _flock.flock(fh, _flock.LOCK_UN)
        _flock.flock(fh, _flock.LOCK_EX | _flock.LOCK_NB)
        _flock.flock(fh, _flock.LOCK_UN)


def test_flock_nonblocking_contention_raises(tmp_path: Path) -> None:
    lock_file = tmp_path / "contended.lock"
    lock_file.write_bytes(b"0")
    with lock_file.open("r+b") as fh1, lock_file.open("r+b") as fh2:
        _flock.flock(fh1, _flock.LOCK_EX | _flock.LOCK_NB)
        try:
            with pytest.raises(OSError):
                _flock.flock(fh2, _flock.LOCK_EX | _flock.LOCK_NB)
        finally:
            _flock.flock(fh1, _flock.LOCK_UN)


def test_flock_delegates_to_fcntl_when_available(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[tuple[object, int]] = []

    class _FakeFcntl:
        @staticmethod
        def flock(fh: object, op: int) -> None:
            calls.append((fh, op))

    monkeypatch.setattr(_flock, "_fcntl", _FakeFcntl)
    lock_file = tmp_path / "posix.lock"
    lock_file.write_bytes(b"0")
    with lock_file.open("r+b") as fh:
        _flock.flock(fh, _flock.LOCK_EX)
        assert calls == [(fh, _flock.LOCK_EX)]


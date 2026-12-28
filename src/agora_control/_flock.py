"""Cross-platform advisory file locking (`fcntl.flock` on POSIX, `msvcrt.locking` on Windows)."""

from __future__ import annotations

import time
from typing import IO, Any

try:
    import fcntl as _fcntl
except ImportError:  # pragma: no cover - Windows
    _fcntl = None  # type: ignore[assignment]
    import msvcrt as _msvcrt

LOCK_EX = _fcntl.LOCK_EX if _fcntl is not None else 2
LOCK_NB = _fcntl.LOCK_NB if _fcntl is not None else 4
LOCK_UN = _fcntl.LOCK_UN if _fcntl is not None else 8


def _windows_flock(fh: IO[Any], operation: int) -> None:  # pragma: no cover - Windows
    """Byte-range advisory lock on byte 0 via `msvcrt.locking`."""
    fd = fh.fileno()
    if operation & LOCK_UN:
        try:
            fh.seek(0)
            _msvcrt.locking(fd, _msvcrt.LK_UNLCK, 1)
        except OSError:
            return
        return
    if operation & LOCK_NB:
        fh.seek(0)
        _msvcrt.locking(fd, _msvcrt.LK_NBLCK, 1)
        return
    deadline = time.monotonic() + 30.0
    while True:
        try:
            fh.seek(0)
            _msvcrt.locking(fd, _msvcrt.LK_NBLCK, 1)
            return
        except OSError:
            if time.monotonic() >= deadline:
                raise
            time.sleep(0.05)


def flock(fh: IO[Any], operation: int) -> None:
    """Acquire or release an advisory lock on an open file object."""
    if _fcntl is not None:  # pragma: no branch
        _fcntl.flock(fh, operation)
        return
    _windows_flock(fh, operation)

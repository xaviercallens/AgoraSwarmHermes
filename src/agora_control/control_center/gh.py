"""The ``gh`` command, behind one small class so that every tool can be tested with a fake."""

from __future__ import annotations

import json
import subprocess
from collections.abc import Callable
from typing import Any


class GhError(RuntimeError):
    """``gh`` failed or printed something that is not JSON."""


class Gh:
    def __init__(self, runner: Callable[..., Any] = subprocess.run, timeout: float = 120.0) -> None:
        self.runner, self.timeout = runner, timeout

    def call(self, *args: str) -> tuple[int, str, str]:
        p = self.runner(["gh", *args], capture_output=True, text=True, timeout=self.timeout)
        return int(p.returncode), str(p.stdout or ""), str(p.stderr or "")

    def json(self, *args: str) -> Any:
        rc, out, err = self.call(*args)
        if rc != 0:
            raise GhError(f"gh {' '.join(args[:3])}: {err.strip()[:200]}")
        try:
            return json.loads(out or "null")
        except ValueError as exc:
            raise GhError(f"gh {' '.join(args[:3])}: not JSON") from exc

"""Review rows of a junior-loop run: a validated append under a lock, and the review claim.

* :func:`append_rows` appends attempt or merge review rows to a run directory only when every row passes the
  rules of the run's **frozen** harness and the whole file still parses; one bad row refuses the whole batch and
  nothing is written.  The frozen harness is the ``src`` of the checkout the run is launched from
  (``supervisor_config.json`` ``launcher``, or a key of ``tasks.lock.json``); the rows are then checked in a
  separate interpreter that imports that harness (:mod:`.reviews_validate`).  Without one, this package's
  harness checks them, and the result says so.
* :func:`claim_take`, :func:`claim_release`, :func:`claim_status`: a claim on the frontier review work, so that two
  sessions (the control center and the night reviewer) never review at once.  A claim ends at its expiry time.
"""

from __future__ import annotations

import datetime as dt
from agora_control import _flock as fcntl
import json
import subprocess
import sys
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any

from agora_control import junior_loop as jl
from agora_control.control_center import reviews_validate

LOCK_NAME = ".reviews_append.lock"  # the lock name of the live tool: both may run during a change-over
LEDGER_NAME = ".reviews_append_ledger.jsonl"  # every append made by this tool: what a later check compares with
VALIDATOR = Path(reviews_validate.__file__).resolve()
THIS_SRC = Path(jl.__file__).resolve().parents[1]


class RefusedRows(ValueError):
    """The rows were refused; nothing was written."""


def target_file(run_dir: Path, kind: str) -> Path:
    if kind == "merge":
        return run_dir / "reviews_merge.jsonl"
    if kind in ("attempt1", "attempt2"):
        return run_dir / f"reviews_attempt{kind[-1]}.jsonl"
    raise ValueError(f"unknown review kind {kind!r} (attempt1, attempt2, merge)")


def frozen_harness_src(run_dir: Path) -> Path | None:
    """The ``src`` of the checkout a run is launched from: ``supervisor_config.json`` ``launcher``
    (``<checkout>/scripts/<launcher>``), else ``launcher_dir`` / ``harness_dir`` / ``checkout`` of the lock."""
    candidates: list[Path] = []
    for name, keys in (("supervisor_config.json", ("launcher",)), ("tasks.lock.json", ("launcher_dir", "harness_dir",
                                                                                        "checkout"))):
        try:
            obj = json.loads((run_dir / name).read_text())
        except (OSError, ValueError):
            continue
        for key in keys:
            value = obj.get(key) if isinstance(obj, dict) else None
            if isinstance(value, str) and value:
                p = Path(value)
                candidates.append(p.parent.parent / "src" if key == "launcher" else p / "src")
    for src in candidates:
        if (src / "agora_control" / "junior_loop.py").is_file():
            return src
    return None


def run_validator(src: Path, run_dir: Path, kind: str, old: str, new_lines: list[str], *,
                  python: str = sys.executable, runner: Callable[..., Any] = subprocess.run) -> list[str]:
    """Check rows with the harness of ``src`` in a separate interpreter (the frozen harness of the run)."""
    req = json.dumps({"run_dir": str(run_dir), "kind": kind, "old": old, "new_lines": new_lines})
    p = runner([python, str(VALIDATOR), "--harness-src", str(src)], input=req, capture_output=True, text=True,
               timeout=300)
    try:
        out = json.loads(p.stdout)
        return [str(e) for e in out["errors"]]
    except (ValueError, KeyError, TypeError):
        return [f"the frozen harness at {src} could not check the rows (exit {p.returncode}): "
                f"{(p.stderr or p.stdout).strip()[-300:]}"]


def append_rows(run_dir: str | Path, kind: str, new_lines: Sequence[str], *, check_only: bool = False,
                harness_src: str | Path | None = "auto",
                validate: Callable[[Path, Path, str, str, list[str]], list[str]] | None = None) -> dict[str, Any]:
    """Append ``new_lines`` (one JSON object each) to the review file ``kind`` of ``run_dir``.

    ``harness_src``: ``"auto"`` (the run's frozen harness when it can be found, else this package's), a ``src``
    directory, or ``None`` (this package's harness).  Raises :class:`RefusedRows` with every reason when a row is
    refused; returns ``{"written", "target", "harness"}``."""
    rd = Path(run_dir)
    lines = [ln for ln in new_lines if ln.strip()]
    if not lines:
        raise RefusedRows("no rows")
    target = target_file(rd, kind)
    src = frozen_harness_src(rd) if harness_src == "auto" else (Path(harness_src) if harness_src else None)
    with open(rd / LOCK_NAME, "a+") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        old = target.read_text() if target.exists() else ""
        if src is not None and src.resolve() != THIS_SRC:
            errors = (validate or run_validator)(src, rd, kind, old, lines)
            harness = str(src)
        else:
            errors = reviews_validate.check_rows(jl, rd, kind, old, lines)
            harness = f"{THIS_SRC} (this package: no frozen harness found)" if harness_src == "auto" else str(THIS_SRC)
        if errors:
            raise RefusedRows("\n".join(errors[:40]))
        if not check_only:
            text = ("\n" if old and not old.endswith("\n") else "") + "\n".join(lines) + "\n"
            with target.open("a") as fh:
                fh.write(text)
            with (rd / LEDGER_NAME).open("a") as fh:  # so that the night reviewer's wrapper can tell its appends apart
                fh.write(json.dumps({"file": target.name, "text": text}) + "\n")
    return {"written": 0 if check_only else len(lines), "target": str(target), "harness": harness}


# --- the review claim --------------------------------------------------------------------------

def _now() -> dt.datetime:
    return dt.datetime.now(dt.timezone.utc).replace(microsecond=0)


def _read_claim(path: Path, now: dt.datetime) -> dict[str, Any] | None:
    try:
        c = json.loads(path.read_text())
        if jl.parse_utc(str(c["until"])) <= now:
            return None
    except (OSError, ValueError, KeyError, TypeError):
        return None
    return c


def _locked(path: Path) -> Any:
    path.parent.mkdir(parents=True, exist_ok=True)
    fh = open(path.parent / ".claim.lock", "a+")
    fcntl.flock(fh, fcntl.LOCK_EX)
    return fh


def claim_status(path: str | Path, *, now: dt.datetime | None = None) -> dict[str, Any] | None:
    """The live claim, or None when it is free (no claim, an expired one or an unreadable file)."""
    with _locked(Path(path)):
        return _read_claim(Path(path), now or _now())


def claim_take(path: str | Path, holder: str, minutes: int, note: str = "", *,
               now: dt.datetime | None = None) -> tuple[bool, dict[str, Any] | None]:
    """(taken, the claim now).  A holder may renew its own claim; another holder's live claim refuses."""
    if not holder.strip() or minutes <= 0:
        raise ValueError("a claim needs a holder and a positive number of minutes")
    t = now or _now()
    p = Path(path)
    with _locked(p):
        c = _read_claim(p, t)
        if c and c.get("holder") != holder:
            return False, c
        c = {"holder": holder, "since": jl.iso_utc(t), "until": jl.iso_utc(t + dt.timedelta(minutes=minutes)),
             "note": note}
        p.write_text(json.dumps(c) + "\n")
        return True, c


def claim_release(path: str | Path, holder: str, *, now: dt.datetime | None = None) -> bool:
    """Release the claim when ``holder`` holds it; True when something was released."""
    p = Path(path)
    with _locked(p):
        c = _read_claim(p, now or _now())
        if c and c.get("holder") == holder:
            p.unlink(missing_ok=True)
            return True
        return False

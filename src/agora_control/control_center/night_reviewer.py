"""Night reviewer of the guided junior PR loop: a separate headless frontier session for pending reviews.

Owner's request of 26 December 2026: when frontier review work (attempt reviews, merge reviews) has waited for a
while and no other session holds the review claim, one separate headless Claude Code session does the reviews
under the loop's rules, with deny rules, a time limit and a budget cap.  This module holds every rule of it; the
effects (the supervisor's ``list`` and ``tick --dry-run``, the session itself, the clock) are injected.

* :func:`pending_decision` - is a launch due?  Work of the kinds :data:`KINDS` pending for ``wait_minutes`` or
  more without a break, at most ``max_per_key`` launches for the same pending set and ``max_per_day`` in 24 h,
  nothing for a run in ``NEEDS_HUMAN`` (a human decision comes first).
* :func:`render` - the prompt and the settings file from their templates (no machine path in the templates).
* :func:`review_snapshot` / :func:`tampered` / :func:`unledgered` - the session must only *append* rows, through the
  append tool: the size and hash of every review file before, and the checks after that the old bytes are
  unchanged and that every byte appended is one the append tool recorded in its ledger (lesson of arXiv
  2611.31480: an agent that runs as the evaluator's user can change what the evaluator set up).  A failed check
  writes ``STOP_MERGING``.  The deny rules of the settings block the usual ways to write or merge; they cannot
  block every shell write, which is why these checks exist.
* :func:`false_description_ids` / :func:`kill3_status` - the session writes one ``FALSE DESCRIPTION: <task id>``
  line per PR whose text it finds false at the merge review; the wrapper keeps these findings per run and adds them
  to the false descriptions of the run's attempt reviews.  Kill criterion 3 is crossed only when the rate is above
  ``FALSE_DESCRIPTION_KILL_RATE`` with at least ``FALSE_DESCRIPTION_MIN_REVIEWED`` reviewed candidates, read the
  way the supervisor reads it.
* :func:`run_once` - one timer call: off switches, end of the authorisation, a run lock, the claim, the launch,
  the checks after it.  A crossed kill criterion 3 **stops merging by default** (``STOP_MERGING`` in the run
  directory); ``kill3_mode="record"`` only records it, which is what the owner chose for loop 1 on 26 December 2026
  ("Oui fusionne les PRs").
"""

from __future__ import annotations

import datetime as dt
from agora_control import _flock as fcntl
import hashlib
import json
import re
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from agora_control import junior_loop as jl
from agora_control import junior_loop_supervisor as sup
from agora_control.control_center import reviews

KINDS = ("review", "merge_review", "fix_review_file", "fix_review_row")
TEMPLATES = Path(__file__).resolve().parent / "templates"
PROMPT_TEMPLATE = TEMPLATES / "night_reviewer_prompt.md"
SETTINGS_TEMPLATE = TEMPLATES / "night_reviewer_settings.json"
_PLACEHOLDER_RE = re.compile(r"\{[A-Z][A-Z0-9_]*\}")
KILL3_PREFIX = "KILL CRITERION 3"
FINDING_PREFIXES = ("FALSE DESCRIPTION:", "KILL CRITERION 3:")  # the second: the form of the loop-1 prompt
FINDINGS_FILE = "false_descriptions.json"
HOLDER = "night-reviewer"


@dataclass(frozen=True)
class Config:
    control_dir: Path                     # the control root (AGORA_CONTROL_DIR)
    supervisor: Path                      # scripts/junior_loop_supervisor.sh of the supervisor's checkout
    claude: str                           # the Claude Code executable
    workdir: Path                         # where the session starts (the loops' folder)
    authorised_until: dt.datetime         # end of the owner's authorisation: nothing is launched after it
    authorised_by: str                    # who authorised it (written into the journal)
    loops_dir: Path | None = None         # briefs of each loop (``<loops_dir>/loop<N>/REVIEW_BRIEF.md``)
    state_dir: Path | None = None         # default: <control_dir>/maintenance/night_reviewer
    ops_dir: Path | None = None           # PAUSE / NO_NIGHT_REVIEWER switches; default: ~/ops
    python: str = "python3"               # the interpreter given to the session for the append tool
    append_tool: str = ""                 # the command the session uses to append rows
    model: str = "opus"
    budget_usd: float = 30.0
    time_limit_minutes: int = 140
    claim_minutes: int = 150
    wait_minutes: int = 30
    max_per_key: int = 2
    max_per_day: int = 8
    kill3_mode: str = "stop"              # stop (STOP_MERGING) | record (the owner's choice for loop 1)
    kill3_status: str = ""                # one line on the loop's false descriptions so far, for the prompt
    prompt_template: Path = PROMPT_TEMPLATE
    settings_template: Path = SETTINGS_TEMPLATE
    extra_env_unset: Sequence[str] = field(default=("ANTHROPIC_API_KEY", "CLAUDECODE", "CLAUDE_CODE_ENTRYPOINT",
                                                    "CLAUDE_CODE_SESSION_ID", "CLAUDE_CODE_CHILD_SESSION"))

    @property
    def nr_dir(self) -> Path:
        return self.state_dir or self.control_dir / "maintenance" / "night_reviewer"

    @property
    def claim_file(self) -> Path:
        return self.nr_dir / "review_claim.json"


def check_config(cfg: Config) -> None:
    if cfg.kill3_mode not in ("stop", "record"):
        raise ValueError("kill3_mode must be stop or record")
    if not cfg.authorised_by.strip():
        raise ValueError("authorised_by is needed: the owner's word this session runs on")
    for name in ("budget_usd", "time_limit_minutes", "claim_minutes", "wait_minutes", "max_per_key", "max_per_day"):
        if getattr(cfg, name) <= 0:
            raise ValueError(f"{name} must be positive")
    if cfg.claim_minutes <= cfg.time_limit_minutes:
        raise ValueError("claim_minutes must exceed time_limit_minutes (the claim outlives the session)")


# --- is a launch due? ------------------------------------------------------------------------------

def pending_set_key(items: Sequence[Mapping[str, Any]]) -> str:
    return hashlib.sha256(json.dumps(sorted((w.get("kind"), w.get("n"), tuple(w.get("task_ids") or ()))
                                            for w in items), default=str).encode()).hexdigest()[:16]


def pending_decision(state: dict[str, Any], runs: Sequence[str], tick: Callable[[str], Mapping[str, Any] | None],
                     now: dt.datetime, cfg: Config) -> dict[str, Any]:
    """Update ``state`` (``runs``: since when work is pending per run; ``launches``: the last 24 h) and say
    whether a launch is due: ``{"due", "run_dir", "items", "key", "why", "state"}``."""
    state.setdefault("runs", {})
    state["launches"] = [x for x in state.get("launches", [])
                         if jl.parse_utc(x["at"]) > now - dt.timedelta(hours=24)]
    best: dict[str, Any] | None = None
    for rd in runs:
        d = tick(rd)
        if not isinstance(d, Mapping):
            continue
        rs = state["runs"].setdefault(rd, {})
        if d.get("state") == "NEEDS_HUMAN":
            rs.clear()
            rs["note"] = f"NEEDS_HUMAN at {jl.iso_utc(now)}: nothing launched"
            continue
        items = [w for w in d.get("waiting_for", []) if w.get("kind") in KINDS]
        if not items:
            rs.clear()
            continue
        rs.pop("note", None)
        rs.setdefault("since", jl.iso_utc(now))
        key = pending_set_key(items)
        tries = sum(1 for x in state["launches"] if x.get("key") == key)
        waited = (now - jl.parse_utc(rs["since"])).total_seconds() / 60
        blocked = []
        if waited < cfg.wait_minutes:
            blocked.append(f"pending {waited:.0f} of {cfg.wait_minutes} min")
        if tries >= cfg.max_per_key:
            blocked.append(f"{tries} launch(es) already for this pending set (max {cfg.max_per_key})")
        if len(state["launches"]) >= cfg.max_per_day:
            blocked.append(f"{len(state['launches'])} launches in 24 h (max {cfg.max_per_day})")
        why = "; ".join(blocked) or f"pending {waited:.0f} min, {tries} launch(es) for this set"
        due = not blocked
        if best is None or (due and not best["due"]):
            best = {"due": due, "run_dir": rd, "items": items, "key": key, "why": why, "state": d.get("state")}
    return best or {"due": False, "why": "no frontier review work pending"}


def record_launch(state: dict[str, Any], key: str, run_dir: str, now: dt.datetime) -> None:
    state.setdefault("launches", []).append({"at": jl.iso_utc(now), "key": key, "run_dir": run_dir})


# --- prompt and settings ---------------------------------------------------------------------------

def render(template: str, values: Mapping[str, str]) -> str:
    """Replace each ``{NAME}`` of ``values``; refuse a placeholder left over (a missing value)."""
    out = template
    for k, v in values.items():
        out = out.replace("{" + k + "}", str(v))
    left = sorted(set(_PLACEHOLDER_RE.findall(out)))
    if left:
        raise ValueError(f"placeholders without a value: {left}")
    return out


def kill3_rule(cfg: Config) -> str:
    if cfg.kill3_mode == "record":
        return ("the wrapper records the crossing for the owner, who chose to keep merging the PRs whose merge review "
                "is ok (no STOP_MERGING).")
    return "the wrapper writes STOP_MERGING in the run directory: nothing more is merged until the owner decides."


def prompt_values(cfg: Config, run_dir: str, work: Path, items: Sequence[Mapping[str, Any]], home: str) -> dict[str, str]:
    sup_checkout = cfg.supervisor.resolve().parent.parent
    return {"RUN_DIR": run_dir, "WORK": str(work), "ITEMS": json.dumps(list(items), indent=1),
            "CONTROL_DIR": str(cfg.control_dir), "LOOPS_DIR": str(cfg.loops_dir or cfg.workdir),
            "SUPERVISOR_CHECKOUT": str(sup_checkout), "PYTHON": cfg.python,
            "APPEND_TOOL": cfg.append_tool or f"{cfg.python} <checkout>/scripts/control_center.py append-reviews",
            "JOURNAL": str(cfg.nr_dir / "JOURNAL.md"), "KILL3_STATUS": cfg.kill3_status or
            "See the loop's report notes for the count so far.", "KILL3_RULE": kill3_rule(cfg), "HOME": home}


# --- after the session -----------------------------------------------------------------------------

def review_snapshot(run_dir: Path) -> dict[str, list[Any]]:
    return {f.name: [len(b), hashlib.sha256(b).hexdigest()]
            for f in sorted(Path(run_dir).glob("reviews_*.jsonl")) for b in [f.read_bytes()]}


def tampered(run_dir: Path, before: Mapping[str, Sequence[Any]]) -> list[str]:
    """Review files whose bytes written before the session changed (shortened or rewritten)."""
    bad = []
    for name, (size, sha) in before.items():
        f = Path(run_dir) / name
        b = f.read_bytes() if f.exists() else b""
        if len(b) < size or hashlib.sha256(b[:size]).hexdigest() != sha:
            bad.append(name)
    return bad


def ledger_size(run_dir: Path) -> int:
    f = Path(run_dir) / reviews.LEDGER_NAME
    return f.stat().st_size if f.exists() else 0


def unledgered(run_dir: Path, before: Mapping[str, Sequence[Any]], ledger_before: int) -> list[str]:
    """Review files that grew by bytes the append tool did not write: what was appended to each file during the
    session must be exactly the texts the tool recorded in its ledger for that file, in order."""
    rd = Path(run_dir)
    ledger = rd / reviews.LEDGER_NAME
    raw = ledger.read_bytes()[ledger_before:].decode("utf-8", "replace") if ledger.exists() else ""
    written: dict[str, str] = {}
    for line in raw.splitlines():
        try:
            row = json.loads(line)
            written[str(row["file"])] = written.get(str(row["file"]), "") + str(row["text"])
        except (ValueError, KeyError, TypeError):
            return ["(append ledger unreadable)"]
    bad = []
    for f in sorted(rd.glob("reviews_*.jsonl")):
        size = int(before.get(f.name, [0])[0])
        if f.read_bytes()[size:] != written.get(f.name, "").encode():
            bad.append(f.name)
    return bad


def false_description_ids(journal_tail: str) -> list[str]:
    """The task ids of every ``FALSE DESCRIPTION: <task id>`` line (or the loop-1 form ``KILL CRITERION 3: <id>``)."""
    out: list[str] = []
    for line in journal_tail.splitlines():
        for prefix in FINDING_PREFIXES:
            if line.startswith(prefix):
                words = line[len(prefix):].split()
                if words and words[0] not in out:
                    out.append(words[0].strip(".,;"))
    return out


def kill3_status(run_dir: Path, merge_findings: Sequence[str]) -> dict[str, Any]:
    """False descriptions of a run: those of its attempt reviews (the scored tasks, as the supervisor reads them)
    plus the merge-review findings on tasks whose reviews judged the description true.  ``crossed``: above
    ``FALSE_DESCRIPTION_KILL_RATE`` with at least ``FALSE_DESCRIPTION_MIN_REVIEWED`` reviewed candidates."""
    view = sup.RunView(Path(run_dir))
    facts, counted = view.facts(), view.counted()
    scored = [*counted["counted"], *counted["dryrun"]]
    reviews_ = [r for tid in scored for r in (facts[tid].review1, facts[tid].review2) if r is not None]
    block = jl.description_block(reviews_)
    already = {r.task_id for r in reviews_ if r.description_true is False}
    extra = sorted({t for t in merge_findings if t in set(scored) and t not in already})
    n, k = block["reviewed_candidates"], block["false_descriptions"] + len(extra)
    rate = k / n if n else None
    crossed = rate is not None and n >= jl.FALSE_DESCRIPTION_MIN_REVIEWED and rate > jl.FALSE_DESCRIPTION_KILL_RATE
    return {"reviewed": n, "false": k, "from_merge_review": extra, "rate": rate, "crossed": crossed}


def session_summary(output: str) -> str:
    try:
        d = json.loads(output.strip().splitlines()[-1])
        return (f"is_error={d.get('is_error')} turns={d.get('num_turns')} cost_usd={float(d.get('total_cost_usd') or 0):.2f} "
                f"reason={d.get('terminal_reason')} session={d.get('session_id')}")
    except (ValueError, IndexError, AttributeError, TypeError) as exc:
        return f"no JSON result ({type(exc).__name__})"


# --- one timer call --------------------------------------------------------------------------------

@dataclass
class Effects:
    now: Callable[[], dt.datetime]
    runs: Callable[[], list[str]]                                   # active run directories (supervisor 'list')
    tick: Callable[[str], Mapping[str, Any] | None]                 # supervisor 'tick --run-dir RD --dry-run'
    launch: Callable[[list[str], Path, Path, Path, int], int]       # argv, cwd, stdout file, stderr file, timeout s
    home: Callable[[], Path] = Path.home


def session_argv(cfg: Config, prompt: str, settings_file: Path) -> list[str]:
    return [cfg.claude, "-p", prompt, "--model", cfg.model, "--permission-mode", "bypassPermissions",
            "--settings", str(settings_file), "--add-dir", str(cfg.control_dir),
            "--max-budget-usd", f"{cfg.budget_usd:g}", "--output-format", "json"]


def run_once(cfg: Config, fx: Effects, *, test_run: tuple[str, list[dict[str, Any]]] | None = None) -> dict[str, Any]:
    """One call of the timer.  Returns what happened (also written to ``night_reviewer.log``).

    ``test_run``: (a scratch copy of a run directory, its items): by hand only; nothing is recorded in the state
    and the launch limits are not read."""
    check_config(cfg)
    nr = cfg.nr_dir
    (nr / "logs").mkdir(parents=True, exist_ok=True)
    (nr / "work").mkdir(parents=True, exist_ok=True)
    now = fx.now()

    def log(msg: str) -> None:
        with (nr / "night_reviewer.log").open("a") as fh:
            fh.write(f"{jl.iso_utc(fx.now())} {msg}\n")

    ops = cfg.ops_dir or fx.home() / "ops"
    for switch in ("PAUSE", "NO_NIGHT_REVIEWER"):
        if (ops / switch).exists():
            log(f"{switch} present: nothing")
            return {"launched": False, "why": f"{switch} present"}
    if now >= cfg.authorised_until:
        log(f"after {jl.iso_utc(cfg.authorised_until)} (end of the authorisation): nothing")
        return {"launched": False, "why": "authorisation ended"}
    with open(nr / ".run.lock", "a+") as run_lock:
        try:
            fcntl.flock(run_lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            log("a night reviewer is already running")
            return {"launched": False, "why": "already running"}
        state_f = nr / "state.json"
        if test_run is not None:
            dec = {"due": True, "run_dir": test_run[0], "key": "test", "items": test_run[1]}
        else:
            try:
                state = json.loads(state_f.read_text())
            except (OSError, ValueError):
                state = {}
            dec = pending_decision(state, fx.runs(), fx.tick, now, cfg)
            state_f.write_text(json.dumps(state, indent=1) + "\n")
        if not dec.get("due"):
            log(f"not due: {json.dumps(dec)[:300]}")
            return {"launched": False, "why": dec.get("why", "not due")}
        run_dir = Path(dec["run_dir"])
        taken, held = reviews.claim_take(cfg.claim_file, HOLDER, cfg.claim_minutes, f"night reviewer on {run_dir}", now=now)
        if not taken:
            log(f"claim held by {(held or {}).get('holder')}: nothing")
            return {"launched": False, "why": "claim held"}
        try:
            return _launch(cfg, fx, dec, run_dir, state_f, log, test=test_run is not None)
        finally:
            reviews.claim_release(cfg.claim_file, HOLDER)


def _kill3(cfg: Config, fx: Effects, run_dir: Path, found: list[str], ts: str, journal: Path,
           log: Callable[[str], None], result: dict[str, Any], *, test: bool) -> None:
    """Record the merge-review findings of a session and read kill criterion 3 with them."""
    store = cfg.nr_dir / FINDINGS_FILE
    try:
        known = json.loads(store.read_text())
    except (OSError, ValueError):
        known = {}
    ids = sorted(set(known.get(str(run_dir), [])) | set(found))
    if not test:
        known[str(run_dir)] = ids
        store.write_text(json.dumps(known, indent=1, sort_keys=True) + "\n")
    try:
        status = kill3_status(run_dir, ids)
    except (OSError, ValueError, KeyError, TypeError) as exc:  # an unreadable run: say so, never a silent pass
        status = {"crossed": None, "error": f"{type(exc).__name__}: {exc}"}
    result["false_descriptions"], result["kill3_status"] = found, status
    log(f"false descriptions found at the merge review in {ts}: {found}; kill criterion 3: {status}")
    if not status.get("crossed"):
        return
    line = (f"{KILL3_PREFIX}: {status['false']} false descriptions of {status['reviewed']} reviewed candidates "
            f"({100 * status['rate']:.1f} %, line above {100 * jl.FALSE_DESCRIPTION_KILL_RATE:.0f} %), with the merge-review "
            f"findings {status['from_merge_review']}")
    with (cfg.nr_dir / "kill_criterion_3.log").open("a") as fh:
        fh.write(f"{jl.iso_utc(fx.now())} {ts} {line}\n")
    if cfg.kill3_mode == "stop" and not test:
        stop = run_dir / "STOP_MERGING"
        if not stop.exists():
            stop.write_text(f"{jl.iso_utc(fx.now())}: {line}; read by the night-reviewer wrapper after session {ts}.\n"
                            "Stop merging, report to the owner. Remove this file only on the owner's word.\n")
        note = "STOP_MERGING written in the run directory"
    else:
        note = f"recorded for the report (kill3_mode {cfg.kill3_mode}; authorised by {cfg.authorised_by})"
    with journal.open("a") as fh:
        fh.write(f"\n## {jl.iso_utc(fx.now())} {KILL3_PREFIX} crossed (wrapper)\n{line}. {note}.\n")
    log(f"{line}: {note}")
    result["kill3"] = line


def _launch(cfg: Config, fx: Effects, dec: Mapping[str, Any], run_dir: Path, state_f: Path,
            log: Callable[[str], None], *, test: bool) -> dict[str, Any]:
    nr = cfg.nr_dir
    now = fx.now()
    ts = now.strftime("%Y%m%dT%H%M%SZ")
    work = nr / "work" / ts
    work.mkdir(parents=True, exist_ok=True)
    if not test:
        state = json.loads(state_f.read_text())
        record_launch(state, dec["key"], str(run_dir), now)
        state_f.write_text(json.dumps(state, indent=1) + "\n")
    home = str(fx.home())
    values = prompt_values(cfg, str(run_dir), work, dec["items"], home)
    prompt = render(cfg.prompt_template.read_text(), values)
    settings = render(cfg.settings_template.read_text(), values)
    json.loads(settings)  # the settings must stay valid JSON after rendering
    (work / "prompt.md").write_text(prompt)
    settings_file = work / "settings.json"
    settings_file.write_text(settings)
    log(f"launch {ts} on {run_dir} (key {dec['key']})")
    before = review_snapshot(run_dir)
    ledger_before = ledger_size(run_dir)
    journal = nr / "JOURNAL.md"
    jsize = journal.stat().st_size if journal.exists() else 0
    out_f, err_f = nr / "logs" / f"{ts}.json", nr / "logs" / f"{ts}.err"
    rc = fx.launch(session_argv(cfg, prompt, settings_file), cfg.workdir, out_f, err_f, 60 * cfg.time_limit_minutes)
    summary = session_summary(out_f.read_text() if out_f.exists() else "")
    log(f"end {ts} rc={rc} {summary}")
    result: dict[str, Any] = {"launched": True, "rc": rc, "summary": summary, "work": str(work)}
    tail = journal.read_bytes()[jsize:].decode("utf-8", "replace") if journal.exists() else ""
    found = false_description_ids(tail)
    if found:
        _kill3(cfg, fx, run_dir, found, ts, journal, log, result, test=test)
    bad = tampered(run_dir, before)
    extra = [f for f in unledgered(run_dir, before, ledger_before) if f not in bad]
    if bad or extra:
        why = "; ".join(x for x in (
            f"rows written before the session were changed in {' '.join(bad)}" if bad else "",
            f"rows were appended without the append tool to {' '.join(extra)}" if extra else "") if x)
        stop = run_dir / "STOP_MERGING"
        if not stop.exists():
            stop.write_text(f"{jl.iso_utc(fx.now())}: tamper check of the night reviewer after session {ts}: {why}.\n"
                            "Stop merging, check the review files, report to the owner. Remove this file only on the "
                            "owner's word.\n")
        log(f"ALERT: {why}: STOP_MERGING written")
        with journal.open("a") as fh:
            fh.write(f"\n## {jl.iso_utc(fx.now())} ALERT (wrapper)\nSession {ts}: {why}. STOP_MERGING written in the run "
                     "directory; check the review files before any merge.\n")
        result["tampered"] = bad + extra
    else:
        log("tamper check: earlier rows unchanged, every new row appended by the append tool")
    return result

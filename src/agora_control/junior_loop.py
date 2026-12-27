"""Guided junior PR loop: deterministic core (no subprocess, no GPU, no network).

A loop is 100 small tasks on public repositories.  The frontier (Claude Code) writes each
task: a guide, the files the junior may change, the repository's checks and a task-specific
acceptance check.  The junior (a local open-weight model behind ``LocalOllamaClient``) only
writes text: SEARCH/REPLACE blocks, as in the open-weight autonomy waves.  Everything else
is done by ``scripts/run_junior_pr_loop.py`` with the parts of ``ow_autonomy`` (the diff
policy ``validate_diff``, the loopback-only client, the PR caps), which this module reuses
and never weakens.

This module holds what needs no subprocess, so it is unit tested with a fake model:

* the frozen task file (:func:`parse_task`, :func:`load_tasks`, :func:`check_task_set`);
* the junior prompt, with the acceptance check hidden unless the task marks it visible;
* the rule for reviewer feedback (:func:`check_no_solution`: no SEARCH/REPLACE block, no
  unified diff, no code fence longer than ``MAX_FEEDBACK_FENCE_LINES`` lines);
* the gate order and the verdict of one draw (a gate that did not run never passes);
* candidate selection (a judge score only orders candidates that already passed);
* reviews, task outcomes, the metrics with Wilson 95 % intervals, the kill criteria;
* the text of a PR, with a fail-closed check that it holds no VM path, home path, e-mail
  address, secret or private name (a private name that stands only inside a public repository name,
  such as the target repository's own, is not a leak: :func:`private_name_hits`);
* the edit rules the junior is told (:data:`EDIT_RULES`) and the record of the create rule
  (:func:`apply_passed_gate`), both from Amendment 4 of the loop-1 pre-registration;
* the conditions under which the frontier session may merge a loop PR;
* the training export (split by task cluster, anchor tasks never exported) and the seal;
* the agreement control (owner decision of 25 Dec 2026, the agreement step of GWAYA): the draws that
  passed every gate are grouped by their normalised result (:func:`result_class`,
  :func:`agreement_groups`), the selected candidate is the earliest draw of the largest group and
  carries the status ``AGREED`` or ``SINGLE``.  It is a control: it accepts and rejects nothing;
* what the incident of 24 Dec 2026 added: the reading of the resource caps of the run
  (:func:`resource_caps`), the designed-failure rule of ``selfcheck`` (:func:`expect_base_missing`),
  per-task tool paths (:func:`resolve_argv`) and the mutation of a file the junior may edit
  (:func:`apply_mutation`).

Plan and pre-registration: ``docs/junior_pr_loops/``.
"""

from __future__ import annotations

import ast
import datetime as dt
import hashlib
import json
import math
import re
import warnings
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

from agora_control import ow_autonomy as ow
from agora_control.scrubber import PII_AND_PATH_PATTERNS, scan_secrets, scrub_text

SCHEMA = "agora.junior_loop/1.0"
CATEGORIES = ("maintenance", "tests", "improvement")
SPECIALISATIONS = ("lean", "rust", "bio", "quantum", "python")
ROLES = ("main", "anchor", "reserve", "dryrun")
PRODUCERS = ("direct", "corrected", "frontier")
OUTCOMES = ("direct", "corrected", "frontier", "failed")
PR_LABEL = "agora:junior-loop"
DRYRUN_LABEL = "agora:junior-dryrun"
BRANCH_RE = re.compile(r"^agora/junior/L(?:[1-9]|10)-[A-Za-z0-9][A-Za-z0-9._-]{0,47}$")

DEFAULT_K = 3
NUM_PREDICT = 2048
# Context of the loop.  Measured on the T4 on 24 Dec 2026 (qwen3.5:9b, num_ctx 8192): 6,465 MiB at peak,
# 8,447 MiB left free (floor 4,300).  See docs/junior_pr_loops/PREREG_LOOP1.md.
NUM_CTX = 8192
PROMPT_MARGIN_TOKENS = 344  # prompt budget = 8192 - 2048 - 344 = 5800 estimated tokens
# Room a first-attempt prompt must leave for the correction round: the cut copy of the first answer
# (1200 characters), the feedback (2000), the gates' summary (about 1250) and the fixed text.  1650 until
# Amendment 4 (the correction round repeats the edit rules: its largest addition grew from 1576 to 1703 tokens).
CORRECTION_RESERVE_TOKENS = 1800
PREVIOUS_ANSWER_CHARS = 1200
DEFAULT_TEMPERATURES = (0.2, 0.7, 0.7)
SEED_BASE = 20261224

LOOP_SIZE = 100
MIN_LOOP_SIZE = 20  # a smaller loop with shape "loop" (freeze --loop-size N): loop 2 has 50 main tasks
DRYRUN_SIZE = 5  # the dry run before the loop: 5 tasks, one repository, one specialisation, never counted
PILOT_SIZE = 10
ANCHOR_SIZE = 20
RESERVE_SIZE = 10
N_REPOS = 5
MAX_LOOP_PRS = 100
MAX_REPO_PRS = 20

# Reviewer feedback and guides may quote a short snippet, never a solution.
MAX_FEEDBACK_FENCE_LINES = 5
MAX_FEEDBACK_CHARS = 2000
MAX_GUIDE_CHARS = 4000
HIDDEN_LINE_MIN_CHARS = 25

TARGET_DIRECT = 0.10
TARGET_AFTER_CORRECTION = 0.20
GAIN_THRESHOLD_POINTS = 5.0
FALSE_DESCRIPTION_KILL_RATE = 0.20
FALSE_DESCRIPTION_MIN_REVIEWED = 10  # the rate is read as a stop condition from 10 reviewed candidates on, and at the end
VRAM_FLOOR_MIB = 4300

EXIT_OK = 0
EXIT_REFUSED = 2
EXIT_PARTIAL = 3
EXIT_TIMEOUT = 4  # a trusted command (git, gh, rsync, prepare) timed out and its process group was killed
EXIT_NEVER_STARTED = 75

# Order in which one draw goes through the gates.  "prompt" is recorded only when the
# prompt does not fit the context (the model is then not called).
GATES = ("prompt", "parse", "apply", "policy", "public", "scope", "checks", "acceptance", "mutation")

ZWSP = "\u200b"

# Agreement control.  A new run records this rule in run_config.json; a run whose run_config.json has no
# 'selection_rule' was started before the control existed and keeps 'first_passing'.
AGREEMENT_RULE = "agreement_then_first"
FIRST_PASSING_RULE = "first_passing"
AGREED, SINGLE = "AGREED", "SINGLE"
# Layout of a behavioural agreement run: the working directory is the tree of the first candidate; the tree
# of the second one is a throw-away copy at this relative path.
AGREEMENT_OTHER_DIR = ".agreement_other"
PYTHON_SUFFIXES = (".py", ".pyi")


class TaskError(ValueError):
    """A task row or a task set breaks the frozen schema."""


class FeedbackRefused(ow.PolicyViolation):
    """Reviewer feedback (or a guide) looks like a solution and is refused."""


class ReviewError(ValueError):
    """A review row is malformed or contradicts the recorded run."""


# --- task file ---------------------------------------------------------------------------

@dataclass(frozen=True)
class Command:
    name: str
    cmd: tuple[str, ...]
    timeout_s: float = 600.0


@dataclass(frozen=True)
class ContextFile:
    """A file shown to the junior: whole (``ranges`` empty) or as 1-based line ranges, in file order."""

    path: str
    ranges: tuple[tuple[int, int], ...] = ()


@dataclass(frozen=True)
class Acceptance:
    cmd: tuple[str, ...]
    files: tuple[tuple[str, str], ...]
    visible: bool = False
    timeout_s: float = 600.0
    expect_base: tuple[str, ...] = ()  # regexes the output must match when the check fails on the base tree
    tool_probe: tuple[tuple[str, ...], ...] = ()  # commands that must succeed on the base tree


@dataclass(frozen=True)
class Mutation:
    path: str
    search: str
    replace: str


@dataclass(frozen=True)
class Agreement:
    """Optional behavioural agreement check of a task (the GWAYA form): a differential command written by
    the frontier and hidden from the junior, like the acceptance check.  It runs in the sandbox once per
    pair of passing draws whose results differ as text, in the tree of the first one, with the tree of the
    second one at ``AGREEMENT_OTHER_DIR``.  Exit 0: the two candidates behave the same on its inputs."""

    cmd: tuple[str, ...]
    files: tuple[tuple[str, str], ...] = ()
    timeout_s: float = 600.0


@dataclass(frozen=True)
class Task:
    id: str
    loop: int
    repo: str
    base_branch: str
    base_sha: str
    category: str
    specialisation: str
    role: str
    pilot: bool
    allowed_files: tuple[str, ...]
    context_files: tuple[ContextFile, ...]
    guide: str
    checks: tuple[Command, ...]
    acceptance: Acceptance
    mutation: Mutation | None
    pr_title: str
    pr_body: str
    cluster: str
    prepare: tuple[Command, ...]
    prepared_dirs: tuple[str, ...]
    env: tuple[tuple[str, str], ...]
    content_sha256: str
    tools: tuple[tuple[str, str], ...] = ()  # placeholder name -> absolute path of the executable
    agreement: Agreement | None = None  # optional behavioural agreement check (hidden from the junior)


MAX_CONTEXT_RANGES = 8
MAX_EXPECT_BASE = 8
MAX_TOOL_PROBES = 5
PROBE_TIMEOUT_S = 120.0
EXPECT_BASE_CHARS = 20000  # the end of the acceptance output that ``expect_base`` is matched against

_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,47}$")
_REPO_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]*/[A-Za-z0-9][A-Za-z0-9_.-]*$")
_SHA_RE = re.compile(r"^[0-9a-f]{40}$")
_BRANCH_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._/-]{0,99}$")
_ENV_NAME_RE = re.compile(r"^[A-Z][A-Z0-9_]{0,39}$")
_TOOL_NAME_RE = re.compile(r"^[a-z][a-z0-9_]{0,23}$")
_PLACEHOLDER_RE = re.compile(r"^\{([a-z][a-z0-9_]{0,23})\}$")
TASK_KEYS = frozenset({
    "id", "loop", "repo", "base_branch", "base_sha", "category", "specialisation", "set", "pilot",
    "allowed_files", "context_files", "guide", "checks", "acceptance", "mutation", "pr_title",
    "pr_body", "cluster", "prepare", "prepared_dirs", "env", "tools", "agreement"})
AGREEMENT_KEYS = frozenset({"cmd", "files", "timeout_s"})
ACCEPTANCE_KEYS = frozenset({"cmd", "files", "visible", "timeout_s", "expect_base", "tool_probe"})
REQUIRED_TASK_KEYS = ("id", "loop", "repo", "base_sha", "category", "specialisation",
                      "allowed_files", "guide", "acceptance", "pr_title", "pr_body")


def _need(cond: bool, msg: str) -> None:
    if not cond:
        raise TaskError(msg)


def _rel(path: Any, what: str) -> str:
    _need(isinstance(path, str), f"{what}: path must be a string")
    try:
        return ow.check_rel_path(path)
    except ow.PolicyViolation as exc:
        raise TaskError(f"{what}: {exc}") from exc


def _command(obj: Any, what: str) -> Command:
    _need(isinstance(obj, dict) and not set(obj) - {"name", "cmd", "timeout_s"},
          f"{what}: expected an object with name, cmd, timeout_s")
    cmd = obj.get("cmd")
    _need(isinstance(cmd, list) and bool(cmd) and all(isinstance(c, str) and c for c in cmd),
          f"{what}: cmd must be a non-empty list of strings (argv, not a shell line)")
    timeout = obj.get("timeout_s", 600.0)
    _need(isinstance(timeout, (int, float)) and not isinstance(timeout, bool) and 1 <= timeout <= 3600,
          f"{what}: timeout_s must be between 1 and 3600")
    return Command(str(obj.get("name") or cmd[0])[:60], tuple(cmd), float(timeout))


def _commands(obj: Any, what: str) -> tuple[Command, ...]:
    _need(isinstance(obj, list), f"{what}: expected a list")
    return tuple(_command(c, f"{what}[{i}]") for i, c in enumerate(obj))


def _line_ranges(raw: Any, what: str) -> tuple[tuple[int, int], ...]:
    """``[start, end]`` or a list of such pairs: 1-based, increasing, not overlapping."""
    def is_int(n: Any) -> bool:
        return isinstance(n, int) and not isinstance(n, bool)

    pairs = [raw] if isinstance(raw, list) and len(raw) == 2 and all(is_int(n) for n in raw) else raw
    _need(isinstance(pairs, list) and 1 <= len(pairs) <= MAX_CONTEXT_RANGES
          and all(isinstance(r, list) and len(r) == 2 and all(is_int(n) for n in r) and 1 <= r[0] <= r[1] for r in pairs),
          f"{what}.lines must be [start, end], 1-based, or a list of 1 to {MAX_CONTEXT_RANGES} such ranges")
    _need(all(a[1] < b[0] for a, b in zip(pairs, pairs[1:])),
          f"{what}.lines: the ranges must be in file order and must not overlap")
    return tuple((r[0], r[1]) for r in pairs)


def _expect_base(raw: Any, what: str) -> tuple[str, ...]:
    """One regex or a list of regexes; each must compile and must not match an empty output."""
    patterns = [raw] if isinstance(raw, str) else raw
    _need(isinstance(patterns, list) and 1 <= len(patterns) <= MAX_EXPECT_BASE
          and all(isinstance(x, str) and x.strip() and len(x) <= 300 for x in patterns),
          f"{what}: acceptance.expect_base must be a regex or a list of 1 to {MAX_EXPECT_BASE} regexes")
    for pattern in patterns:
        try:
            vacuous = re.search(pattern, "", re.MULTILINE) is not None
        except re.error as exc:
            raise TaskError(f"{what}: acceptance.expect_base {pattern!r} is not a regex ({exc})") from exc
        _need(not vacuous, f"{what}: acceptance.expect_base {pattern!r} matches an empty output: it proves nothing")
    return tuple(patterns)


def _tool_probe(raw: Any, what: str) -> tuple[tuple[str, ...], ...]:
    """One command (a list of strings) or a list of commands."""
    def is_argv(x: Any) -> bool:
        return isinstance(x, list) and bool(x) and all(isinstance(c, str) and c for c in x)

    probes = [raw] if is_argv(raw) else raw
    _need(isinstance(probes, list) and 1 <= len(probes) <= MAX_TOOL_PROBES and all(is_argv(x) for x in probes),
          f"{what}: acceptance.tool_probe must be a command (a list of strings) or a list of 1 to {MAX_TOOL_PROBES} commands")
    return tuple(tuple(x) for x in probes)


def task_content_sha256(obj: Mapping[str, Any]) -> str:
    """Hash of a task row without its loop number, so an anchor task keeps its identity across loops."""
    body = {k: v for k, v in obj.items() if k != "loop"}
    return hashlib.sha256(json.dumps(body, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def parse_task(obj: Any) -> Task:  # noqa: C901, PLR0915 - one flat list of schema rules
    """Validate one task row.  Unknown keys are refused: the file is frozen as written."""
    _need(isinstance(obj, dict), "task row must be a JSON object")
    unknown = sorted(set(obj) - TASK_KEYS)
    _need(not unknown, f"unknown task keys: {unknown}")
    missing = [k for k in REQUIRED_TASK_KEYS if k not in obj]
    _need(not missing, f"missing task keys: {missing}")
    tid = obj["id"]
    _need(isinstance(tid, str) and bool(_ID_RE.match(tid)), f"bad task id {tid!r}")
    what = f"task {tid}"
    loop = obj["loop"]
    _need(isinstance(loop, int) and not isinstance(loop, bool) and 1 <= loop <= 10, f"{what}: loop must be 1..10")
    repo = obj["repo"]
    _need(isinstance(repo, str) and bool(_REPO_RE.match(repo)), f"{what}: repo must be owner/name")
    base_branch = obj.get("base_branch", "main")
    _need(isinstance(base_branch, str) and bool(_BRANCH_NAME_RE.match(base_branch)) and ".." not in base_branch,
          f"{what}: bad base_branch")
    _need(isinstance(obj["base_sha"], str) and bool(_SHA_RE.match(obj["base_sha"])),
          f"{what}: base_sha must be a full 40-hex commit id")
    _need(obj["category"] in CATEGORIES, f"{what}: category must be one of {CATEGORIES}")
    _need(obj["specialisation"] in SPECIALISATIONS, f"{what}: specialisation must be one of {SPECIALISATIONS}")
    role = obj.get("set", "main")
    _need(role in ROLES, f"{what}: set must be one of {ROLES}")
    pilot = obj.get("pilot", False)
    _need(isinstance(pilot, bool), f"{what}: pilot must be true or false")
    _need(not pilot or role == "main", f"{what}: only a main task can be a pilot task")

    allowed = obj["allowed_files"]
    _need(isinstance(allowed, list) and 1 <= len(allowed) <= ow.MAX_FILES,
          f"{what}: allowed_files must list 1 to {ow.MAX_FILES} files")
    allowed_files = tuple(_rel(p, f"{what} allowed_files") for p in allowed)
    _need(len(set(allowed_files)) == len(allowed_files), f"{what}: duplicate allowed_files")
    for p in allowed_files:
        try:
            ow.check_path_policy(p)
        except ow.PolicyViolation as exc:  # the diff policy would refuse every candidate
            raise TaskError(f"{what}: allowed file is off limits for the diff policy: {exc}") from exc

    context: list[ContextFile] = []
    raw_context = obj.get("context_files", [])
    _need(isinstance(raw_context, list), f"{what}: context_files must be a list")
    for i, c in enumerate(raw_context):
        _need(isinstance(c, dict) and not set(c) - {"path", "lines"} and "path" in c,
              f"{what}: context_files[{i}] must be {{path, lines}}")
        ranges = _line_ranges(c["lines"], f"{what}: context_files[{i}]") if c.get("lines") is not None else ()
        context.append(ContextFile(_rel(c["path"], f"{what} context_files[{i}]"), ranges))
    _need(len({c.path for c in context}) == len(context), f"{what}: duplicate context_files")

    guide = obj["guide"]
    _need(isinstance(guide, str) and bool(guide.strip()) and len(guide) <= MAX_GUIDE_CHARS,
          f"{what}: guide must be a non-empty text of at most {MAX_GUIDE_CHARS} characters")
    try:
        check_no_solution(guide, what="guide", max_chars=MAX_GUIDE_CHARS)
    except FeedbackRefused as exc:
        raise TaskError(f"{what}: {exc}") from exc

    checks = _commands(obj.get("checks", []), f"{what} checks")
    prepare = _commands(obj.get("prepare", []), f"{what} prepare")
    acc = obj["acceptance"]
    _need(isinstance(acc, dict) and not set(acc) - ACCEPTANCE_KEYS and "cmd" in acc,
          f"{what}: acceptance must be {{cmd, files, visible, timeout_s, expect_base, tool_probe}}")
    acc_cmd = _command({k: v for k, v in acc.items() if k in ("cmd", "timeout_s")}, f"{what} acceptance")
    acc_files_raw = acc.get("files", {})
    _need(isinstance(acc_files_raw, dict) and all(isinstance(v, str) for v in acc_files_raw.values()),
          f"{what}: acceptance.files must map a path to its text")
    acc_files = tuple((_rel(p, f"{what} acceptance.files"), v) for p, v in sorted(acc_files_raw.items()))
    overlap = sorted({p for p, _ in acc_files} & set(allowed_files))
    _need(not overlap, f"{what}: acceptance file is also an allowed file (it would replace the candidate's): {overlap}")
    visible = acc.get("visible", False)
    _need(isinstance(visible, bool), f"{what}: acceptance.visible must be true or false")
    expect_base = _expect_base(acc["expect_base"], what) if acc.get("expect_base") is not None else ()
    tool_probe = _tool_probe(acc["tool_probe"], what) if acc.get("tool_probe") is not None else ()
    acceptance = Acceptance(acc_cmd.cmd, acc_files, visible, acc_cmd.timeout_s, expect_base, tool_probe)

    mutation = None
    raw_mut = obj.get("mutation")
    if raw_mut is not None:
        _need(isinstance(raw_mut, dict) and set(raw_mut) == {"path", "search", "replace"}
              and all(isinstance(raw_mut[k], str) for k in raw_mut), f"{what}: mutation must be {{path, search, replace}}")
        _need(bool(raw_mut["search"].strip()) and raw_mut["search"] != raw_mut["replace"],
              f"{what}: mutation needs a non-empty search text and a different replace text")
        # The mutated file may be an allowed file (controls in the file of the code under test, as in a
        # Lean module).  The search text is then a region the candidate must leave as it is: see apply_mutation.
        mutation = Mutation(_rel(raw_mut["path"], f"{what} mutation"), raw_mut["search"], raw_mut["replace"])
    _need(obj["category"] != "tests" or mutation is not None,
          f"{what}: a tests task needs a mutation (the new test must fail on a seeded mutant)")

    agreement = None
    raw_agr = obj.get("agreement")
    if raw_agr is not None:
        _need(isinstance(raw_agr, dict) and not set(raw_agr) - AGREEMENT_KEYS and "cmd" in raw_agr,
              f"{what}: agreement must be {{cmd, files, timeout_s}}")
        agr_cmd = _command({k: v for k, v in raw_agr.items() if k in ("cmd", "timeout_s")}, f"{what} agreement")
        agr_files_raw = raw_agr.get("files", {})
        _need(isinstance(agr_files_raw, dict) and all(isinstance(v, str) for v in agr_files_raw.values()),
              f"{what}: agreement.files must map a path to its text")
        agr_files = tuple((_rel(p, f"{what} agreement.files"), v) for p, v in sorted(agr_files_raw.items()))
        reserved = sorted(p for p in [*allowed_files, *(q for q, _ in agr_files)]
                          if p == AGREEMENT_OTHER_DIR or p.startswith(AGREEMENT_OTHER_DIR + "/"))
        _need(not reserved, f"{what}: {AGREEMENT_OTHER_DIR}/ is where the second candidate's tree is put: {reserved}")
        overlap = sorted({p for p, _ in agr_files} & set(allowed_files))
        _need(not overlap, f"{what}: agreement file is also an allowed file (it would replace the candidate's): {overlap}")
        agreement = Agreement(agr_cmd.cmd, agr_files, agr_cmd.timeout_s)

    title, body = obj["pr_title"], obj["pr_body"]
    _need(isinstance(title, str) and bool(title.strip()) and len(title) <= 120 and "\n" not in title,
          f"{what}: pr_title must be one line of at most 120 characters")
    _need(isinstance(body, str) and bool(body.strip()) and len(body) <= 3000, f"{what}: pr_body must be 1..3000 characters")
    _need("```yaml" not in body, f"{what}: pr_body must not hold a yaml block (the runner adds the agora_task contract)")
    bad = public_text_violations(title + "\n" + body)
    _need(not bad, f"{what}: PR title or body is not safe for a public repository: {bad}")

    cluster = obj.get("cluster") or f"{repo}::{allowed_files[0]}"
    _need(isinstance(cluster, str) and len(cluster) <= 200, f"{what}: cluster must be a short string")
    raw_dirs = obj.get("prepared_dirs", [])
    _need(isinstance(raw_dirs, list), f"{what}: prepared_dirs must be a list")
    prepared_dirs = tuple(_rel(p, f"{what} prepared_dirs") for p in raw_dirs)
    raw_env = obj.get("env", {})
    _need(isinstance(raw_env, dict) and all(isinstance(k, str) and isinstance(v, str) for k, v in raw_env.items()),
          f"{what}: env must map names to strings")
    for name in raw_env:
        _need(bool(_ENV_NAME_RE.match(name)) and not ow.FRONTIER_KEY_RE.search(name)
              and name not in ("PATH", "HOME", "LD_PRELOAD", "LD_LIBRARY_PATH"),
              f"{what}: env name {name!r} is not allowed")
    raw_tools = obj.get("tools", {})
    _need(isinstance(raw_tools, dict) and all(isinstance(k, str) and isinstance(v, str) for k, v in raw_tools.items()),
          f"{what}: tools must map a placeholder name to the absolute path of an executable")
    for name, path in raw_tools.items():
        _need(bool(_TOOL_NAME_RE.match(name)), f"{what}: tool name {name!r} must be lower case letters, digits and '_'")
        _need(path.startswith("/") and len(path) <= 400 and not any(ch in path for ch in "\n\r\x00"),
              f"{what}: tools[{name!r}] must be an absolute path")
    task = Task(id=tid, loop=loop, repo=repo, base_branch=base_branch, base_sha=obj["base_sha"],
                category=obj["category"], specialisation=obj["specialisation"], role=role, pilot=pilot,
                allowed_files=allowed_files, context_files=tuple(context), guide=guide, checks=checks,
                acceptance=acceptance, mutation=mutation, pr_title=title.strip(), pr_body=body.strip(),
                cluster=cluster, prepare=prepare, prepared_dirs=prepared_dirs,
                env=tuple(sorted(raw_env.items())), content_sha256=task_content_sha256(obj),
                tools=tuple(sorted(raw_tools.items())), agreement=agreement)
    for label, cmd in task_commands(task):
        unknown_tools = sorted(n for n in placeholders(cmd) if n != "python" and n not in raw_tools)
        _need(not unknown_tools, f"{what}: {label} uses a placeholder that tools does not define: "
                                 + ", ".join("{" + n + "}" for n in unknown_tools))
    return task


def placeholders(cmd: Sequence[str]) -> set[str]:
    """Names of the ``{name}`` placeholders of a command (a whole argument, never a part of one)."""
    return {m.group(1) for m in (_PLACEHOLDER_RE.match(c) for c in cmd) if m}


def task_commands(task: Task) -> list[tuple[str, tuple[str, ...]]]:
    """Every command of a task with a label: prepare, checks, tool probes, acceptance, agreement."""
    rows = [(f"prepare '{c.name}'", c.cmd) for c in task.prepare]
    rows += [(f"check '{c.name}'", c.cmd) for c in task.checks]
    rows += [(f"tool probe {i + 1}", cmd) for i, cmd in enumerate(task.acceptance.tool_probe)]
    rows.append(("the acceptance check", task.acceptance.cmd))
    return rows + ([("the agreement check", task.agreement.cmd)] if task.agreement is not None else [])


def resolve_argv(task: Task, cmd: Sequence[str], default_python: str) -> list[str]:
    """Replace the ``{name}`` placeholders of a command by the task's own tool paths.  ``{python}``
    falls back to ``default_python`` (the runner's ``--test-python``) when the task names no python."""
    tools = dict(task.tools)
    out = []
    for c in cmd:
        m = _PLACEHOLDER_RE.match(c)
        out.append(c if m is None else tools.get(m.group(1), default_python))
    return out


def strict_warnings(tasks: Sequence[Task]) -> list[str]:
    """What ``--strict`` reports: tasks whose base-tree failure ``selfcheck`` cannot tell from a missing tool."""
    return [f"task {t.id}: neither acceptance.expect_base nor acceptance.tool_probe: selfcheck cannot tell the "
            "designed failure on the base tree from a missing tool" for t in tasks
            if not t.acceptance.expect_base and not t.acceptance.tool_probe]


def expect_base_missing(task: Task, output: str) -> list[str]:
    """The ``expect_base`` regexes that the acceptance output on the base tree does not match (all must)."""
    text = output[-EXPECT_BASE_CHARS:]
    return [p for p in task.acceptance.expect_base if re.search(p, text, re.MULTILINE) is None]


def range_problems(task: Task, files: Mapping[str, str | None]) -> list[str]:
    """Line ranges of ``context_files`` that start after the last line of the file at the base commit."""
    out = []
    for c in task.context_files:
        content = files.get(c.path)
        n = len(content.splitlines()) if content is not None else 0
        out += [f"context file {c.path}: lines {a}-{b} start after its last line ({n})"
                for a, b in c.ranges if content is not None and a > n]
    return out


def dryrun_overlap(dry_receipt: Mapping[str, Any], ids: Iterable[str]) -> list[str]:
    """Task ids of a dry-run receipt that are also in ``ids`` (a loop's task file or inventory).
    A dry-run task is never counted in a loop, and its branch name would collide."""
    if dry_receipt.get("kind") != "junior_loop_dryrun_receipt":
        raise ValueError("not the receipt of a dry run")
    dry = {str(r.get("task_id")) for r in dry_receipt.get("tasks", [])}
    return sorted(dry & {str(i) for i in ids})


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def parse_tasks_text(text: str) -> list[Task]:
    """Parse a JSONL task file.  Every line must be a task; ids must be unique."""
    tasks: list[Task] = []
    seen: set[str] = set()
    for n, line in enumerate(text.splitlines(), 1):
        if not line.strip():
            raise TaskError(f"line {n}: blank line in a task file")
        try:
            obj = json.loads(line)
        except json.JSONDecodeError as exc:
            raise TaskError(f"line {n}: not JSON ({exc.msg})") from exc
        try:
            task = parse_task(obj)
        except TaskError as exc:
            raise TaskError(f"line {n}: {exc}") from exc
        _need(task.id not in seen, f"line {n}: duplicate task id {task.id!r}")
        seen.add(task.id)
        tasks.append(task)
    _need(bool(tasks), "task file is empty")
    return tasks


def load_tasks(path: Path) -> tuple[list[Task], str]:
    """Tasks of a JSONL file and the sha256 of its bytes."""
    data = Path(path).read_bytes()
    return parse_tasks_text(data.decode("utf-8")), sha256_bytes(data)


def check_loop_size(loop_size: Any) -> int:
    """The number of main tasks of a loop (``freeze --loop-size``): a whole number from ``MIN_LOOP_SIZE`` to
    ``LOOP_SIZE``.  The pilot, anchor and reserve sets keep their sizes."""
    _need(isinstance(loop_size, int) and not isinstance(loop_size, bool) and MIN_LOOP_SIZE <= loop_size <= LOOP_SIZE,
          f"a loop size is a whole number from {MIN_LOOP_SIZE} to {LOOP_SIZE}, found {loop_size!r}")
    return int(loop_size)


def check_task_set(tasks: Sequence[Task], *, shape: str = "loop", loop_size: int | None = None) -> dict[str, Any]:
    """Set-level rules.  ``shape="loop"`` enforces the pre-registered shape of a real loop;
    ``shape="dryrun"`` the dry run that comes before it (5 tasks, one repository, one specialisation);
    ``shape="free"`` (toy runs, tests) keeps only the rules that protect the measurement.

    ``loop_size`` (shape ``loop`` only; owner decision (a) of PREREG_LOOP2 section 13): the number of main tasks
    when it is not ``LOOP_SIZE``.  The summary then carries ``loop_size``; without it (or with ``LOOP_SIZE``) the
    summary is the one of loop 1, key for key."""
    _need(shape in ("loop", "free", "dryrun"), f"unknown shape {shape!r}")
    _need(loop_size is None or shape == "loop", "a loop size is given for the shape 'loop' only")
    main_size = LOOP_SIZE if loop_size is None else check_loop_size(loop_size)
    loops = sorted({t.loop for t in tasks})
    _need(len(loops) == 1, f"all tasks must belong to one loop, found {loops}")
    by_role = {r: [t for t in tasks if t.role == r] for r in ROLES}
    pilot = [t for t in by_role["main"] if t.pilot]
    anchor_clusters = {t.cluster for t in by_role["anchor"]}
    leaked = sorted(anchor_clusters & {t.cluster for t in tasks if t.role != "anchor"})
    _need(not leaked, f"anchor clusters are shared with tasks that are exported for training: {leaked}")

    def per_repo(rows: Sequence[Task]) -> dict[str, int]:
        out: dict[str, int] = {}
        for t in rows:
            out[t.repo] = out.get(t.repo, 0) + 1
        return dict(sorted(out.items()))

    summary = {"loop": loops[0], "shape": shape, "n_tasks": len(tasks),
               "main": len(by_role["main"]), "pilot": len(pilot), "anchor": len(by_role["anchor"]),
               "reserve": len(by_role["reserve"]), "dryrun": len(by_role["dryrun"]),
               "repos": per_repo(by_role["main"]),
               "pilot_per_repo": per_repo(pilot), "reserve_per_repo": per_repo(by_role["reserve"]),
               "categories": {c: sum(1 for t in by_role["main"] if t.category == c) for c in CATEGORIES},
               "specialisations": {s: sum(1 for t in by_role["main"] if t.specialisation == s)
                                   for s in SPECIALISATIONS}}
    if shape == "dryrun":
        _need(len(tasks) == DRYRUN_SIZE, f"a dry run has exactly {DRYRUN_SIZE} tasks, found {len(tasks)}")
        _need(all(t.role in ("main", "dryrun") and not t.pilot for t in tasks),
              "a dry-run task is not an anchor, a reserve or a pilot task (leave 'set' out or write \"set\": \"dryrun\")")
        _need(len({t.repo for t in tasks}) == 1, "a dry run is on one repository")
        _need(len({t.specialisation for t in tasks}) == 1, "a dry run is on one specialisation")
        summary.update(dryrun=DRYRUN_SIZE, main=0, pilot=0, repos={}, pilot_per_repo={},
                       dryrun_repo=tasks[0].repo, dryrun_specialisation=tasks[0].specialisation,
                       categories={c: sum(1 for t in tasks if t.category == c) for c in CATEGORIES})
    if shape == "loop":
        _need(summary["dryrun"] == 0, "a loop file holds no dry-run task: the dry run has its own file")
        _need(summary["main"] == main_size, f"a loop has {main_size} main tasks, found {summary['main']}")
        _need(summary["anchor"] == ANCHOR_SIZE, f"the anchor set has {ANCHOR_SIZE} tasks, found {summary['anchor']}")
        _need(len(summary["repos"]) == N_REPOS, f"a loop runs on {N_REPOS} repositories, found {len(summary['repos'])}")
        for label, rows, size in (("pilot", summary["pilot_per_repo"], PILOT_SIZE),
                                  ("reserve", summary["reserve_per_repo"], RESERVE_SIZE)):
            per = size // N_REPOS
            _need(sorted(rows) == sorted(summary["repos"]) and all(v == per for v in rows.values()),
                  f"the {label} set must hold {per} tasks for each of the {N_REPOS} repositories, found {rows}")
        if main_size != LOOP_SIZE:
            summary["loop_size"] = main_size
    return summary



def as_dryrun(tasks: Sequence[Task]) -> list[Task]:
    """The tasks of a dry-run file, all with the role ``dryrun``: never counted in a loop, never an
    anchor, PRs opened as drafts with the dry-run label, not merged without ``--include-dryrun``."""
    return [replace(t, role="dryrun") for t in tasks]


def assign_sets(rows: Sequence[Mapping[str, Any]], *, seed: int, anchor_per_repo: int = ANCHOR_SIZE // N_REPOS,
                reserve_per_repo: int = RESERVE_SIZE // N_REPOS, pilot_per_repo: int = PILOT_SIZE // N_REPOS,
                ) -> list[dict[str, Any]]:
    """Draw the anchor, reserve and pilot sets from an inventory, with a seed and no hand picking.

    Per repository: clusters are put in a seeded order and whole clusters go to the anchor set
    until it holds ``anchor_per_repo`` tasks (so no anchor cluster is shared with a task that is
    exported for training).  The other tasks are put in a seeded order: the first ones are the
    reserve, the next ones the pilot, the rest the main set.  The input order is kept.
    """
    def key(*parts: str) -> str:
        return hashlib.sha256("\x00".join((str(seed), *parts)).encode()).hexdigest()

    out = [dict(r) for r in rows]
    by_repo: dict[str, list[dict[str, Any]]] = {}
    for r in out:
        _need(isinstance(r.get("id"), str) and isinstance(r.get("repo"), str)
              and isinstance(r.get("allowed_files"), list) and bool(r["allowed_files"]),
              "an inventory row needs id, repo and allowed_files")
        _need("set" not in r and "pilot" not in r, f"inventory row {r['id']} already carries 'set' or 'pilot'")
        r.setdefault("cluster", f"{r['repo']}::{r['allowed_files'][0]}")
        by_repo.setdefault(r["repo"], []).append(r)
    for repo, tasks in sorted(by_repo.items()):
        clusters: dict[str, list[dict[str, Any]]] = {}
        for r in tasks:
            clusters.setdefault(str(r["cluster"]), []).append(r)
        anchors: list[dict[str, Any]] = []
        for name in sorted(clusters, key=lambda c: key("cluster", repo, c)):
            if len(anchors) + len(clusters[name]) <= anchor_per_repo:
                anchors += clusters[name]
        _need(len(anchors) == anchor_per_repo,
              f"{repo}: cannot fill an anchor set of {anchor_per_repo} with whole clusters (got {len(anchors)})")
        anchor_ids = {r["id"] for r in anchors}
        rest = sorted((r for r in tasks if r["id"] not in anchor_ids), key=lambda r: key("task", repo, r["id"]))
        _need(len(rest) >= reserve_per_repo + pilot_per_repo, f"{repo}: too few tasks for the reserve and the pilot")
        for r in anchors:
            r["set"] = "anchor"
        for i, r in enumerate(rest):
            r["set"] = "reserve" if i < reserve_per_repo else "main"
            if reserve_per_repo <= i < reserve_per_repo + pilot_per_repo:
                r["pilot"] = True
    return out


# --- freeze ------------------------------------------------------------------------------

def harness_file_hashes(paths: Iterable[Path]) -> dict[str, str]:
    """sha256 of each harness source file, to say which file changed between two runs."""
    return {Path(p).name: sha256_bytes(Path(p).read_bytes()) for p in sorted(Path(x) for x in paths)}


def harness_changes(before: Mapping[str, Any], after: Mapping[str, Any]) -> dict[str, Any]:
    """What changed in the harness between an earlier receipt (the dry run) and now: source files and
    generation settings.  The words that explain the change belong in the pre-registration."""
    files_a, files_b = before.get("harness_files") or {}, after.get("harness_files") or {}
    cfg_a, cfg_b = before.get("run_config") or {}, after.get("run_config") or {}
    files = sorted(n for n in set(files_a) | set(files_b) if files_a.get(n) != files_b.get(n))
    settings = sorted(k for k in set(cfg_a) | set(cfg_b) if cfg_a.get(k) != cfg_b.get(k))
    return {"harness_changed": bool(files or settings), "files_changed": files, "settings_changed": settings,
            "compared_with_receipt": before.get("receipt_sha256")}


def harness_fingerprint(paths: Iterable[Path]) -> str:
    """sha256 over the harness source files (name and bytes), to tell whether the harness changed."""
    h = hashlib.sha256()
    for p in sorted(Path(x) for x in paths):
        h.update(p.name.encode() + b"\x00" + p.read_bytes() + b"\x00")
    return h.hexdigest()


def config_fingerprint(code_fingerprint: str, config: Mapping[str, Any]) -> str:
    """Harness code plus the generation settings: one value per way of producing a draw."""
    return hashlib.sha256((code_fingerprint + "\x00" + json.dumps(dict(config), sort_keys=True)).encode()).hexdigest()


def freeze_record(tasks_sha256: str, summary: Mapping[str, Any], code_fingerprint: str, now: dt.datetime,
                  switches: Mapping[str, Any] | None = None) -> dict[str, Any]:
    """The lock of a run.  ``switches`` (loop 2 on) is written only when given: a run frozen without it has the
    lock of loop 1, and every switch reads as off."""
    record = {"schema": SCHEMA, "kind": "task_freeze", "tasks_sha256": tasks_sha256, "summary": dict(summary),
              "harness_code_sha256": code_fingerprint, "frozen_at": iso_utc(now)}
    if switches is not None:
        record["switches"] = dict(switches)
        record["switches_sha256"] = switches_sha256(switches)
    return record


# --- switches of a run (loop 2 on) -------------------------------------------------------
#
# Every behaviour added for loop 2 is off unless the run's switches say otherwise.  The switches are frozen with
# the task file (``freeze --switches FILE``, key ``switches`` of ``tasks.lock.json``) and copied into
# ``run_config.json`` at the first model call.  A run frozen without them (loop 1) has no such key and keeps the
# harness of loop 1: same prompts, same ``run_config.json``, same gates.  Plan:
# ``docs/junior_pr_loops/IMPLEMENTATION_PLAN_LOOP2.md``.

class SwitchError(ValueError):
    """A switch file names an unknown switch or a bad value."""


MAX_ATTEMPTS = 5  # attempt 1, mechanical attempts 2 to 4, the frontier-feedback attempt (5 at most)


@dataclass(frozen=True)
class SelfRepair:
    """Mechanical self-repair (B of LOOP2_PROPOSAL.md): after attempt 1, up to ``max_mechanical`` attempts with the
    output of the gates that is not hidden, with no reviewer; then the frontier review and one feedback attempt, the
    whole at most ``max_total`` attempts.  ``draws``: draws per mechanical attempt."""

    max_mechanical: int = 3
    max_total: int = 5
    draws: int = 1


@dataclass(frozen=True)
class Switches:
    prompt_heuristics: bool = False  # C1, C3, C4: a final checklist and the conventions of the task's languages
    test_skeleton: bool = False      # C2: a skeleton of a new test file, from a test file of the same folder
    fewshot: bool = False            # C5: one past success of the same repository and category (freeze --fewshot-file)
    draws_by_category: tuple[tuple[str, int], ...] = ()  # C6: K per category; a category not named keeps the run's K
    think_for: tuple[str, ...] = ()  # C7: Ollama's ``think`` for these categories only (measured apart)
    strict_blocks: bool = False      # A1: a block without its own FILE: line is attached or refused, never dropped
    lint_new_files: bool = False     # A2: a check's lint allow-list applies to the files of the base tree only
    doc_check: str = "off"           # A3: selfcheck on a guide that asks for a doc comment the acceptance does not test
    post_edit_tools: tuple[str, ...] = ()  # D: deterministic tools after the edit, before the gates (owner, 25 Dec)
    self_repair: SelfRepair | None = None  # B: mechanical attempts 2 to 4 on the visible gates' output, then the review
    # v1.0.0 (lesson of loop 2): a few-shot row whose guide is longer than FEWSHOT_MAX_GUIDE_CHARS is shown with its
    # guide cut at the cap, instead of being left out (every tests and improvement row of loop 2 was left out)
    fewshot_guide_cut: bool = False


LOOP1_SWITCHES = Switches()
_BOOL_SWITCHES = ("prompt_heuristics", "test_skeleton", "fewshot", "strict_blocks", "lint_new_files", "fewshot_guide_cut")
# Switches added after loop 2 was frozen: written into a lock only when they are on, so a switch file of loop 2
# still gives the very lock of loop 2 (same keys, same switches_sha256).
LATE_SWITCHES = ("fewshot_guide_cut",)
DOC_CHECK_MODES = ("off", "warn", "refuse")
POST_EDIT_TOOLS = ("ruff_fix", "ruff_format", "cargo_fmt")
MAX_DRAWS = 10


def parse_switches(obj: Any) -> Switches:
    """Validate a switch object.  An unknown key is refused: a typo must not become a default."""
    if not isinstance(obj, Mapping):
        raise SwitchError("the switches must be a JSON object")
    known = {f for f in Switches.__dataclass_fields__}
    unknown = sorted(set(obj) - known)
    if unknown:
        raise SwitchError(f"unknown switches: {unknown}")
    out: dict[str, Any] = {}
    for name in _BOOL_SWITCHES:
        if name in obj:
            if not isinstance(obj[name], bool):
                raise SwitchError(f"{name} must be true or false")
            out[name] = obj[name]
    draws = obj.get("draws_by_category")
    if draws is not None:
        if not isinstance(draws, Mapping) or not set(draws) <= set(CATEGORIES) or not all(
                isinstance(v, int) and not isinstance(v, bool) and 1 <= v <= MAX_DRAWS for v in draws.values()):
            raise SwitchError(f"draws_by_category must map categories of {CATEGORIES} to 1..{MAX_DRAWS}")
        out["draws_by_category"] = tuple(sorted(draws.items()))
    think = obj.get("think_for", [])
    if not isinstance(think, list) or not set(think) <= set(CATEGORIES) or len(set(think)) != len(think):
        raise SwitchError(f"think_for must be a list of distinct categories of {CATEGORIES}")
    out["think_for"] = tuple(sorted(think))
    if "doc_check" in obj:
        if obj["doc_check"] not in DOC_CHECK_MODES:
            raise SwitchError(f"doc_check must be one of {DOC_CHECK_MODES}")
        out["doc_check"] = obj["doc_check"]
    tools = obj.get("post_edit_tools", [])
    if not isinstance(tools, list) or not set(tools) <= set(POST_EDIT_TOOLS) or len(set(tools)) != len(tools):
        raise SwitchError(f"post_edit_tools must be a list of distinct tools of {POST_EDIT_TOOLS}")
    out["post_edit_tools"] = tuple(t for t in POST_EDIT_TOOLS if t in tools)  # always run in this order
    repair = obj.get("self_repair")
    if repair is not None:
        if not isinstance(repair, Mapping) or set(repair) - {"max_mechanical", "max_total", "draws"} or not all(
                isinstance(v, int) and not isinstance(v, bool) for v in repair.values()):
            raise SwitchError("self_repair must be {max_mechanical, max_total, draws} with whole numbers")
        sr = SelfRepair(**repair)
        if not (2 <= sr.max_total <= MAX_ATTEMPTS and 0 <= sr.max_mechanical <= sr.max_total - 2
                and 1 <= sr.draws <= MAX_DRAWS):
            raise SwitchError(f"self_repair: max_total 2..{MAX_ATTEMPTS}, max_mechanical 0..max_total-2 (one attempt is "
                              f"kept for the frontier's feedback), draws 1..{MAX_DRAWS}")
        out["self_repair"] = sr
    return Switches(**out)


def switches_dict(switches: Switches) -> dict[str, Any]:
    """Every switch with its value, as written into the lock and into ``run_config.json``; a switch of
    ``LATE_SWITCHES`` only when it is on."""
    out: dict[str, Any] = {name: getattr(switches, name) for name in sorted(Switches.__dataclass_fields__)
                           if name not in LATE_SWITCHES or getattr(switches, name) != getattr(LOOP1_SWITCHES, name)}
    out["draws_by_category"] = dict(switches.draws_by_category) or None
    out["think_for"] = list(switches.think_for)
    out["post_edit_tools"] = list(switches.post_edit_tools)
    out["self_repair"] = None if switches.self_repair is None else {
        "max_mechanical": switches.self_repair.max_mechanical, "max_total": switches.self_repair.max_total,
        "draws": switches.self_repair.draws}
    return out


def draws_for(task: Task, switches: Switches, k: int) -> int:
    """K of a task: from ``draws_by_category`` when it names the task's category, else the run's K."""
    return dict(switches.draws_by_category).get(task.category, k)


def think_for(task: Task, switches: Switches, default: bool | None) -> bool | None:
    """Ollama's ``think`` field for a task: on for the categories of ``think_for``, else the run's setting."""
    return True if task.category in switches.think_for else default


def switches_sha256(switches: Mapping[str, Any]) -> str:
    return sha256_bytes(json.dumps(dict(switches), sort_keys=True).encode())


def switches_from_lock(lock: Mapping[str, Any] | None) -> Switches:
    """The switches of a frozen run: those of its lock, or every switch off (a run frozen without them)."""
    raw = (lock or {}).get("switches")
    return LOOP1_SWITCHES if raw is None else parse_switches(raw)


def check_frozen(lock: Mapping[str, Any], tasks_bytes: bytes) -> None:
    """Refuse to go on when the task file is not the frozen one."""
    actual = sha256_bytes(tasks_bytes)
    if lock.get("tasks_sha256") != actual:
        raise TaskError(f"task file changed after the freeze: frozen {str(lock.get('tasks_sha256'))[:12]}, "
                        f"found {actual[:12]}")


# --- time --------------------------------------------------------------------------------

def iso_utc(t: dt.datetime) -> str:
    """ISO-8601 in UTC with an explicit ``+00:00`` offset (never ``Z``)."""
    return t.astimezone(dt.timezone.utc).replace(microsecond=0).isoformat()


def parse_utc(text: str) -> dt.datetime:
    """Parse an ISO time that ends with ``+00:00``.  ``Z`` and naive times are refused."""
    if not isinstance(text, str) or not text.endswith("+00:00"):
        raise ValueError(f"time must be ISO-8601 ending with +00:00 (never 'Z'): {text!r}")
    return dt.datetime.fromisoformat(text)


def parse_github_time(text: str) -> dt.datetime:
    """GitHub writes ``2026-12-24T14:09:44Z``; accept that form (and ``+00:00``) for data we read."""
    return dt.datetime.fromisoformat(text[:-1] + "+00:00" if text.endswith("Z") else text)


# --- feedback and guide rule -------------------------------------------------------------

_SR_MARK_RE = re.compile(r"^\s*(<<<<<<<|>>>>>>>|=======\s*$)", re.MULTILINE)
_UDIFF_RE = re.compile(r"^(diff --git |@@ -\d|\+\+\+ [ab]/|--- [ab]/)", re.MULTILINE)
_FENCE_RE = re.compile(r"^\s*(```|~~~)")


def longest_fence(text: str) -> int:
    """Number of lines in the longest fenced code block (an unclosed fence runs to the end)."""
    longest = current = 0
    inside = False
    for line in text.splitlines():
        if _FENCE_RE.match(line):
            if inside:
                longest = max(longest, current)
            inside, current = not inside, 0
        elif inside:
            current += 1
    return max(longest, current) if inside else longest


def check_no_solution(text: str, *, what: str = "feedback", max_chars: int = MAX_FEEDBACK_CHARS) -> None:
    """Raise :class:`FeedbackRefused` when ``text`` could carry the solution itself."""
    if len(text) > max_chars:
        raise FeedbackRefused(f"{what} is too long: {len(text)} > {max_chars} characters")
    if _SR_MARK_RE.search(text):
        raise FeedbackRefused(f"{what} contains a SEARCH/REPLACE block marker")
    if _UDIFF_RE.search(text):
        raise FeedbackRefused(f"{what} contains a unified diff")
    n = longest_fence(text)
    if n > MAX_FEEDBACK_FENCE_LINES:
        raise FeedbackRefused(f"{what} contains a code fence of {n} lines (limit {MAX_FEEDBACK_FENCE_LINES})")


def hidden_files(task: Task) -> list[tuple[str, str, str]]:
    """(kind, path, text) of the files the junior never sees: the acceptance files unless the task shows
    them, and the files of the behavioural agreement check."""
    rows = [] if task.acceptance.visible else [("acceptance", p, c) for p, c in task.acceptance.files]
    return rows + ([("agreement", p, c) for p, c in task.agreement.files] if task.agreement is not None else [])


def hidden_line_quoted(task: Task, text: str) -> tuple[str, str] | None:
    """(kind, path) of the first hidden file of which ``text`` holds a whole line of
    ``HIDDEN_LINE_MIN_CHARS`` characters or more (white space aside), or None."""
    flat = " ".join(text.split())
    for kind, path, content in hidden_files(task):
        for line in content.splitlines():
            probe = " ".join(line.split())
            if len(probe) >= HIDDEN_LINE_MIN_CHARS and probe in flat:
                return kind, path
    return None


def check_feedback(task: Task, feedback: str) -> None:
    """The feedback rule, plus: a hidden acceptance or agreement file must not be quoted line by line."""
    check_no_solution(feedback, what="feedback")
    hit = hidden_line_quoted(task, feedback)
    if hit is not None:
        raise FeedbackRefused(f"feedback quotes a line of the hidden {hit[0]} file {hit[1]}")


# --- prompt ------------------------------------------------------------------------------

# The two edit-format rules (Amendment 4 of the loop-1 pre-registration, after the cross-repository run of
# 25 Dec 2026): in the system prompt, in every task prompt, and again right before the reviewer's feedback.
RULE_SEARCH_ORIGINAL = ("SEARCH must copy text of the ORIGINAL file as shown in this prompt, never text of an "
                        "earlier answer.")
RULE_CREATE_FILE = "To create a new file, leave SEARCH empty and put the whole file in REPLACE."
EDIT_RULE_LINES = f"- {RULE_SEARCH_ORIGINAL}\n- {RULE_CREATE_FILE}\n"
EDIT_RULES = "Edit rules:\n" + EDIT_RULE_LINES

JUNIOR_SYSTEM_PROMPT = (
    "You are a junior software maintainer. A senior reviewer gives you one small, precise task on "
    "an open-source repository. Do exactly that task and nothing else. "
    "Rules: change only the files listed as allowed; keep the change small (under 100 changed "
    "lines); never touch CI/workflow files, dependency or lock files, secrets, data files or binary "
    "files; never delete or rename a file; never invent functions or APIs that you have not seen in "
    "the files shown to you. You cannot run code. In RATIONALE, describe only what your edit really "
    "changes: a description that does not match the edit makes the work useless. "
    f"Edit rules: {RULE_SEARCH_ORIGINAL} {RULE_CREATE_FILE} "
    "Be precise and conservative."
)


@dataclass(frozen=True)
class Correction:
    """What the junior gets for its second and last try."""

    previous_answer: str
    mechanical: str
    feedback: str


@dataclass(frozen=True)
class Repair:
    """What the junior gets for a mechanical attempt (loop 2, switch ``self_repair``): the output of a gate that is
    not hidden, and its own previous answer.  No reviewer wrote anything."""

    previous_answer: str
    output: str
    attempt: int    # the attempt being drawn (2 to 4)
    max_total: int


def prompt_paths(task: Task) -> list[ContextFile]:
    """Files shown to the junior: the context files, then the allowed files not already listed."""
    shown = list(task.context_files)
    listed = {c.path for c in shown}
    shown += [ContextFile(p) for p in task.allowed_files if p not in listed]
    return shown


def show_file(path: str, content: str | None, ranges: Sequence[Any] | None = None) -> str:
    """One block per line range (``ranges`` is one ``(start, end)`` pair or several), or the whole file.

    A file that does not exist gets one line and no FILE block: in the cross-repository run of 25 Dec 2026
    the junior copied a note written inside such a block into SEARCH, as if it were the file's text."""
    if content is None:
        return f"{path}: this file does not exist yet, there is no text to copy into SEARCH. {RULE_CREATE_FILE}"
    rows = content.splitlines()
    pairs = [tuple(ranges)] if ranges and isinstance(ranges[0], int) else [tuple(r) for r in ranges or ()]
    if not pairs or (len(pairs) == 1 and pairs[0][0] == 1 and pairs[0][1] >= len(rows)):
        return f"=== FILE: {path} ===\n{content.rstrip(chr(10))}\n=== END FILE ==="
    blocks = []
    for first, last in pairs:
        start, end = first, min(last, len(rows))
        body = "\n".join(rows[start - 1:end])
        blocks.append(f"=== FILE: {path} (lines {start}-{end} of {len(rows)}) ===\n{body}\n=== END FILE ===")
    return "\n\n".join(blocks)


# --- prompt heuristics (loop 2, switch ``prompt_heuristics``: C1, C3, C4 of LOOP2_PROPOSAL.md) -------------
#
# Loop 1 lost most draws to mechanical causes (an unused import, the size, the format, a lint, the edit format),
# not to reasoning.  These texts name those causes.  They go at the end of the user prompt; the system prompt does
# not change.

CHECKLIST = (
    "Before you answer, check each point:\n"
    "- every name you use is defined in the file or imported;\n"
    "- no unused import and no unused variable is left;\n"
    "- the change has at most 100 changed lines;\n"
    "- there is one FILE: line before EACH SEARCH/REPLACE block, also before a second block for the same file;\n"
    "- SEARCH is copied character for character from the ORIGINAL file shown above;\n"
    "- SEARCH is empty for a new file, and REPLACE then holds the whole file;\n"
    "- no absolute path (a path that starts with /) in code, tests or text.\n")

LANGUAGE_CONVENTIONS = {
    "rust": (
        "Rust conventions (rustfmt and clippy run on your change):\n"
        "- rustfmt: lines of at most 100 characters; a method chain that does not fit on one line is broken before "
        "each `.`, one call per line; a struct literal stays on one line when it fits;\n"
        "- clippy, the lints seen most often: loop over the items, not over indexes (`needless_range_loop`); an "
        "array or a slice instead of `vec![...]` when nothing is pushed (`useless_vec`); `else if` instead of "
        "`else { if ... }` (`collapsible_else_if`); no `.clone()` of a value that is not used afterwards "
        "(`redundant_clone`); `std::f64::consts::PI` and the other constants, never a literal close to them "
        "(`approx_constant`).\n"),
    "lean": (
        "Lean conventions:\n"
        "- every new `def`, `theorem` or `lemma` has a doc comment `/-- ... -/` right above it;\n"
        "- a control or a sanity check is an `example`, not a named theorem;\n"
        "- a new declaration goes next to the related ones, in the same `namespace` and `section`, after the "
        "declarations it uses;\n"
        "- never `sorry`, `admit` or `native_decide`.\n"),
    "python": (
        "Python conventions (ruff runs on your change):\n"
        "- imports stay at the top of the file, after the module docstring (E402);\n"
        "- never `l`, `O` or `I` as a name (E741);\n"
        "- no trailing white space, no white space on a blank line, one newline at the end of the file (W291, W293);\n"
        "- `import pytest` when the tests use `pytest`.\n"),
}
_LANGUAGE_SUFFIXES = {".rs": "rust", ".lean": "lean", ".py": "python", ".pyi": "python"}


def task_languages(task: Task) -> list[str]:
    """Languages whose conventions a prompt shows: those of the allowed files, and Rust or Lean when the task's
    specialisation names it.  In a fixed order (Rust, Lean, Python)."""
    found = {_LANGUAGE_SUFFIXES.get(Path(p).suffix) for p in task.allowed_files}
    if task.specialisation in ("rust", "lean"):
        found.add(task.specialisation)
    return [lang for lang in ("rust", "lean", "python") if lang in found]


def heuristics_text(task: Task) -> str:
    """The conventions of the task's languages, then the final checklist."""
    return "".join(LANGUAGE_CONVENTIONS[lang] + "\n" for lang in task_languages(task)) + CHECKLIST


@dataclass(frozen=True)
class PromptExtras:
    """What the switches of a run add to a task prompt.  Empty for loop 1."""

    heuristics: bool = False
    skeleton: str = ""        # the text block of a test skeleton (switch ``test_skeleton``)
    skeleton_from: str = ""   # the existing test file it was made from
    fewshot: str = ""         # the text block of one past success (switch ``fewshot``)
    fewshot_task: str = ""    # the task id of that success
    self_repair: bool = False  # the run has mechanical attempts: the feedback attempt is the last of several
    repair: Repair | None = None  # a mechanical attempt (switch ``self_repair``)


def prompt_extras(switches: Switches) -> PromptExtras | None:
    """The prompt additions of a run's switches that need no file, or None when the run has no switch at all
    (loop 1: the prompt of loop 1).  The skeleton and the few-shot example are added per task by the runner."""
    if switches == LOOP1_SWITCHES:
        return None
    return PromptExtras(heuristics=switches.prompt_heuristics, self_repair=switches.self_repair is not None)


# --- test skeleton (switch ``test_skeleton``, C2) ----------------------------------------------------------
#
# A tests task whose test file does not exist yet gets a skeleton made mechanically from an existing test file of
# the same folder at the base commit: its header line(s), its import block reduced to the names its tests use, and
# one empty test function.  The junior then fills in tests instead of inventing the frame.

SKELETON_HEADER_LINES = 3


def is_test_file(path: str) -> bool:
    """A Python test file (``test_*.py``, ``*_test.py``) or a Rust file of a ``tests`` folder."""
    p = Path(path)
    if p.suffix == ".py":
        return p.name.startswith("test_") or p.name.endswith("_test.py")
    return p.suffix == ".rs" and "tests" in p.parts[:-1]


def skeleton_target(task: Task, files: Mapping[str, str | None]) -> str | None:
    """The new test file of a tests task: its first allowed file that does not exist at the base commit and is a
    Python or Rust test file.  None for any other task."""
    if task.category != "tests":
        return None
    return next((p for p in task.allowed_files if files.get(p) is None and is_test_file(p)), None)


def skeleton_source(target: str, folder_files: Iterable[str]) -> str | None:
    """The existing test file of the target's folder, in the same language, first by name."""
    folder, suffix = str(Path(target).parent), Path(target).suffix
    same = sorted(p for p in folder_files
                  if p != target and str(Path(p).parent) == folder and Path(p).suffix == suffix and is_test_file(p))
    return same[0] if same else None


def _test_name(target: str) -> str:
    stem = re.sub(r"[^A-Za-z0-9_]", "_", Path(target).stem)
    return stem if stem.startswith("test_") else f"test_{stem}"


def python_skeleton(source: str, target: str) -> str | None:
    """Header comment lines, the imports whose names the file uses, one empty test function."""
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            tree = ast.parse(source)
    except (SyntaxError, ValueError):
        return None
    header = []
    for line in source.splitlines():
        if not line.startswith("#"):
            break
        header.append(line)
    used = {n.id for n in ast.walk(tree) if isinstance(n, ast.Name)}
    imports = []
    for node in tree.body:
        if isinstance(node, ast.Import):
            keep = [a for a in node.names if (a.asname or a.name.split(".")[0]) in used]
            if keep:
                imports.append(ast.unparse(ast.Import(names=keep)))
        elif isinstance(node, ast.ImportFrom) and node.module != "__future__":
            keep = [a for a in node.names if a.name != "*" and (a.asname or a.name) in used]
            if keep:
                imports.append(ast.unparse(ast.ImportFrom(module=node.module, names=keep, level=node.level)))
    body = f"def {_test_name(target)}():\n    ...  # call the code under test, then assert on the result\n"
    parts = ["\n".join(header[:SKELETON_HEADER_LINES]), "\n".join(imports), body]
    return "\n\n\n".join(p for p in parts if p).rstrip() + "\n"


_RUST_USE_RE = re.compile(r"^use\s+([^;]+);\s*$")


def rust_skeleton(source: str, target: str) -> str | None:
    """Header comment lines, the top-level ``use`` lines whose names the file uses, one empty ``#[test]``."""
    lines = source.splitlines()
    header = []
    for line in lines:
        if not line.startswith("//"):
            break
        header.append(line)
    rest = "\n".join(line for line in lines if not _RUST_USE_RE.match(line))
    uses = []
    for line in lines:
        m = _RUST_USE_RE.match(line)
        if m is None:
            continue
        spec = m.group(1)
        inner = re.search(r"\{([^{}]*)\}", spec)
        names = [x.strip() for x in (inner.group(1).split(",") if inner else [spec.rsplit("::", 1)[-1]]) if x.strip()]
        idents = [n.split(" as ")[-1].strip() for n in names]
        if "*" in idents or any(re.search(rf"\b{re.escape(i)}\b", rest) for i in idents if i != "self"):
            uses.append(line)
    name = _test_name(target).removeprefix("test_")
    body = f"#[test]\nfn {name}() {{\n    // call the code under test, then assert on the result\n}}\n"
    parts = ["\n".join(header[:SKELETON_HEADER_LINES]), "\n".join(uses), body]
    return "\n\n".join(p for p in parts if p).rstrip() + "\n"


def make_test_skeleton(target: str, source_path: str, source_text: str) -> str | None:
    """The skeleton of a new test file, or None (another language, a source that does not parse)."""
    maker = {".py": python_skeleton, ".rs": rust_skeleton}.get(Path(target).suffix)
    return None if maker is None or Path(source_path).suffix != Path(target).suffix else maker(source_text, target)


def skeleton_block(target: str, source_path: str, skeleton: str) -> str:
    return (f"A skeleton for the new test file {target}, made from {source_path} of the same folder (its header, the "
            "imports its tests use, one empty test function). Start from it, and drop an import you do not use:\n"
            f"```\n{skeleton.rstrip()}\n```\n")


# --- one few-shot example (switch ``fewshot``, C5) ----------------------------------------------------------
#
# At most one example per prompt: an accepted answer of another task of the same repository and category, from a
# JSONL of past successes frozen with the run (``freeze --fewshot-file``).  A row is either a row of this form or a
# row of a training export (``export-training``), of which only ``junior_success`` rows are kept.

FEWSHOT_KEYS = frozenset({"task_id", "repo", "category", "role", "guide", "answer", "first_file", "content_sha256",
                          "cluster", "loop"})
FEWSHOT_MAX_GUIDE_CHARS = 1500
FEWSHOT_MAX_ANSWER_CHARS = 2400
_GUIDE_IN_PROMPT_RE = re.compile(r"What to do and why \(from the senior reviewer\):\n-----\n(.*?)\n-----\n", re.DOTALL)


def guide_of_prompt(prompt: str) -> str | None:
    """The guide of a task prompt (a training export keeps the prompt, not the guide)."""
    m = _GUIDE_IN_PROMPT_RE.search(prompt)
    return m.group(1).strip() if m else None


def first_file_of(answer: str) -> str:
    m = re.search(r"^\s*FILE:\s*`?([^`\n]+?)`?\s*$", answer, re.MULTILINE)
    return m.group(1).strip() if m else ""


def fewshot_row(obj: Any, n: int = 0) -> dict[str, Any] | None:
    """One row of a few-shot file, normalised; None for a training-export row that is not a junior success.
    A row without a role is refused: the anchor and reserve sets must be recognisable."""
    what = f"few-shot line {n}"
    _need(isinstance(obj, dict), f"{what}: not a JSON object")
    if "label_kind" in obj:  # a row of a training export
        if obj.get("label_kind") != "junior_success" or obj.get("source") != "junior":
            return None
        guide = guide_of_prompt(str(obj.get("prompt") or ""))
        _need(guide is not None, f"{what}: the guide cannot be read from the prompt of the export row")
        obj = {"task_id": obj.get("task_id"), "repo": obj.get("repo"), "category": obj.get("category"),
               "role": obj.get("role"), "guide": guide, "answer": obj.get("candidate_text"),
               "cluster": obj.get("cluster"), "loop": obj.get("loop")}
        obj = {k: v for k, v in obj.items() if v is not None}
    unknown = sorted(set(obj) - FEWSHOT_KEYS)
    _need(not unknown, f"{what}: unknown keys {unknown}")
    for key in ("task_id", "repo", "category", "role", "guide", "answer"):
        _need(isinstance(obj.get(key), str) and bool(obj[key].strip()), f"{what}: {key} must be a non-empty string")
    _need(obj["category"] in CATEGORIES, f"{what}: category must be one of {CATEGORIES}")
    _need(obj["role"] in ROLES, f"{what}: role must be one of {ROLES}")
    try:
        ow.parse_proposal(obj["answer"])
    except ow.PolicyViolation as exc:
        raise TaskError(f"{what}: the answer is not a SEARCH/REPLACE answer ({exc})") from exc
    row = {"first_file": first_file_of(obj["answer"]), **obj}
    return {k: row[k] for k in sorted(row)}


def parse_fewshot_text(text: str) -> list[dict[str, Any]]:
    """The successes of a few-shot file (JSONL), normalised, in file order."""
    rows = []
    for n, line in enumerate(text.splitlines(), 1):
        if not line.strip():
            continue
        try:
            obj = json.loads(line)
        except json.JSONDecodeError as exc:
            raise TaskError(f"few-shot line {n}: not JSON ({exc.msg})") from exc
        row = fewshot_row(obj, n)
        if row is not None:
            rows.append(row)
    return rows


def held_out(tasks: Sequence[Task]) -> dict[str, set[str]]:
    """Ids, content hashes and clusters of the anchor and reserve tasks of a run: never a few-shot example."""
    rows = [t for t in tasks if t.role in ("anchor", "reserve")]
    return {"ids": {t.id for t in rows}, "hashes": {t.content_sha256 for t in rows}, "clusters": {t.cluster for t in rows}}


def _shared_folders(a: str, b: str) -> int:
    n = 0
    for x, y in zip(Path(a).parts[:-1], Path(b).parts[:-1]):
        if x != y:
            break
        n += 1
    return n


def choose_fewshot(task: Task, rows: Sequence[Mapping[str, Any]], excluded: Mapping[str, set[str]], *,
                   cut_guide: bool = False) -> Mapping[str, Any] | None:
    """The example of a task, by a fixed rule.  Eligible: same repository and category; not a row of the anchor or
    reserve set (by its role, or by the id, content hash or cluster of a held-out task of the run); not the task
    itself or its cluster (id, content hash, cluster); guide and answer short enough; no line of a hidden file of the
    task.  Chosen: the
    most leading folders shared by the two first files, then the same file name, then the smallest task id.

    ``cut_guide`` (switch ``fewshot_guide_cut``): a guide longer than ``FEWSHOT_MAX_GUIDE_CHARS`` does not make a row
    ineligible (``fewshot_block`` then shows it cut).  The hidden-line rule still reads the whole guide."""
    first = task.allowed_files[0]
    ok = [r for r in rows
          if r["repo"] == task.repo and r["category"] == task.category and r["role"] not in ("anchor", "reserve")
          and r["task_id"] != task.id and r["task_id"] not in excluded.get("ids", ())
          and r.get("content_sha256") not in ({task.content_sha256} | set(excluded.get("hashes", ())))
          and r.get("cluster") not in ({task.cluster} | set(excluded.get("clusters", ())))
          and (cut_guide or len(r["guide"]) <= FEWSHOT_MAX_GUIDE_CHARS) and len(r["answer"]) <= FEWSHOT_MAX_ANSWER_CHARS
          and hidden_line_quoted(task, r["guide"] + "\n" + r["answer"]) is None]
    if not ok:
        return None
    return min(ok, key=lambda r: (-_shared_folders(str(r.get("first_file") or ""), first),
                                  Path(str(r.get("first_file") or "")).name != Path(first).name, r["task_id"]))


FEWSHOT_GUIDE_CUT_MARK = "[... the rest of this guide is cut]"


def shown_guide(guide: str, *, cut_guide: bool = False) -> str:
    """The guide of a few-shot row as the prompt shows it: whole, or (``cut_guide``) cut at
    ``FEWSHOT_MAX_GUIDE_CHARS`` characters with a visible mark."""
    text = str(guide).strip()
    if not cut_guide or len(text) <= FEWSHOT_MAX_GUIDE_CHARS:
        return text
    return text[:FEWSHOT_MAX_GUIDE_CHARS].rstrip() + "\n" + FEWSHOT_GUIDE_CUT_MARK


def fewshot_block(row: Mapping[str, Any], *, cut_guide: bool = False) -> str:
    return (f"An example: an answer that was accepted for another task of this repository ({row['category']}). It shows "
            "the format and the size of a good change; your task is different.\n"
            f"Its guide:\n-----\n{shown_guide(str(row['guide']), cut_guide=cut_guide)}\n-----\n"
            f"Its answer:\n-----\n{str(row['answer']).strip()}\n-----\n")


def task_prompt(task: Task, files: Mapping[str, str | None], correction: Correction | None = None,
                *, with_previous: bool = True, extras: PromptExtras | None = None) -> str:
    """The user prompt.  The acceptance check appears only when the task marks it visible."""
    allowed = "\n".join(
        f"- {p}" + ("" if files.get(p) is not None else " (does not exist yet: create it with an empty SEARCH)")
        for p in task.allowed_files)
    shown = "\n\n".join(show_file(c.path, files.get(c.path), c.ranges) for c in prompt_paths(task))
    parts = [
        f"Repository: {task.repo}\nTask {task.id} ({task.category}, {task.specialisation})\n",
        f"What to do and why (from the senior reviewer):\n-----\n{task.guide.strip()}\n-----\n",
        f"Files you may change (only these):\n{allowed}\n",
        f"Files shown to you:\n\n{shown}\n",
    ]
    if task.acceptance.visible:
        acc = "\n\n".join(show_file(p, c) for p, c in task.acceptance.files)
        parts.append("Your change must pass this acceptance check:\ncommand: "
                     + " ".join(task.acceptance.cmd) + ("\n\n" + acc if acc else "") + "\n")
    if correction is not None:
        prev = ""
        if with_previous and correction.previous_answer.strip():
            cut = correction.previous_answer.strip()[:PREVIOUS_ANSWER_CHARS]
            prev = ("Here is your previous answer (NOT the current file content); it may be cut here:\n"
                    f"-----\n{cut}\n-----\n\n")
        opening = ("This is your last try. Your earlier answers were not accepted and they were NOT applied: the files "
                   "shown above are the original files.\n\n") if extras is not None and extras.self_repair else (
            "This is your second and last try. Your first answer was not accepted and it was NOT applied: "
            "the files shown above are the original files.\n\n")
        parts.append(
            opening + prev
            + f"What the automatic checks said:\n{correction.mechanical.strip() or '(nothing)'}\n\n"
            + "Before the feedback, the edit rules again:\n" + EDIT_RULE_LINES + "\n"
            + f"Feedback from the senior reviewer:\n-----\n{correction.feedback.strip()}\n-----\n"
            + "Read the feedback, fix the problem and answer again in the same format, as a complete answer "
              "on the original files.\n")
    repair = extras.repair if extras is not None else None
    if repair is not None:
        prev = ""
        if with_previous and repair.previous_answer.strip():
            cut = repair.previous_answer.strip()[:PREVIOUS_ANSWER_CHARS]
            prev = ("Here is your previous answer (NOT the current file content); it may be cut here:\n"
                    f"-----\n{cut}\n-----\n\n")
        parts.append(
            f"This is attempt {repair.attempt} of at most {repair.max_total}. Your previous answer was NOT applied: the "
            "files shown above are the original files. It failed an automatic check; no reviewer has read it.\n\n"
            + prev + f"What the automatic check said:\n-----\n{repair.output.strip()}\n-----\n\n"
            + "Fix what the check says, keep the rest of your answer, and answer again in the same format, as a "
              "complete answer on the original files. The edit rules again:\n" + EDIT_RULE_LINES)
    if extras is not None and extras.skeleton:
        parts.append(extras.skeleton)
    if extras is not None and extras.fewshot:
        parts.append(extras.fewshot)
    parts.append("Implement the task.\n" + EDIT_RULES + ow.EDIT_FORMAT)
    if extras is not None and extras.heuristics:
        parts.append("\n" + heuristics_text(task))
    return "\n".join(parts)


def estimate_tokens(text: str) -> int:
    """Conservative token estimate for code and prose (3 characters per token)."""
    return math.ceil(len(text) / 3)


def build_prompt(task: Task, files: Mapping[str, str | None], correction: Correction | None = None, *,
                 num_ctx: int = NUM_CTX, num_predict: int = NUM_PREDICT,
                 extras: PromptExtras | None = None) -> dict[str, Any]:
    """Prompt plus its size check.  A prompt that leaves no room for the answer is not sent:
    Ollama would cut it silently and the draw would measure nothing.

    ``extras`` (the switches of loop 2): the result then also says how many estimated tokens they added
    (``extras.heuristics_tokens``).  Without extras the result is the one of loop 1."""
    budget = num_ctx - num_predict - PROMPT_MARGIN_TOKENS
    system_tokens = estimate_tokens(JUNIOR_SYSTEM_PROMPT)
    repair = extras.repair if extras is not None else None
    reserve = CORRECTION_RESERVE_TOKENS if correction is None and repair is None else 0
    prompt = task_prompt(task, files, correction, extras=extras)
    dropped_extras: list[str] = []
    while extras is not None and system_tokens + estimate_tokens(prompt) > budget - reserve \
            and (extras.fewshot or extras.skeleton):  # the example goes first, then the skeleton
        drop = "fewshot" if extras.fewshot else "skeleton"
        extras = replace(extras, **({"fewshot": "", "fewshot_task": ""} if drop == "fewshot"
                                    else {"skeleton": "", "skeleton_from": ""}))
        dropped_extras.append(drop)
        prompt = task_prompt(task, files, correction, extras=extras)
    dropped = False
    if (correction is not None or repair is not None) and system_tokens + estimate_tokens(prompt) > budget:
        prompt, dropped = task_prompt(task, files, correction, with_previous=False, extras=extras), True
    over = system_tokens + estimate_tokens(prompt) - budget
    if repair is not None and over > 0:  # the gate's output is cut to the room left, never below 600 characters
        keep = max(600, len(repair.output) - 3 * over - 3)
        extras = replace(extras, repair=replace(repair, output=repair.output[:keep]))
        prompt = task_prompt(task, files, correction, with_previous=False, extras=extras)
        dropped_extras.append("repair_output_cut")
    tokens = system_tokens + estimate_tokens(prompt)
    out = {"prompt": prompt, "estimated_tokens": tokens, "budget_tokens": budget, "fits": tokens <= budget,
           "leaves_room_for_correction": tokens <= budget - reserve,
           "dropped_previous_answer": dropped, "prompt_sha256": ow.prompt_hash(JUNIOR_SYSTEM_PROMPT, prompt)}
    if extras is not None:
        out["extras"] = {"heuristics": extras.heuristics,
                         "heuristics_tokens": estimate_tokens("\n" + heuristics_text(task)) if extras.heuristics else 0,
                         "skeleton_from": extras.skeleton_from or None, "fewshot_task": extras.fewshot_task or None,
                         "dropped": dropped_extras}
        if extras.repair is not None:
            out["extras"]["repair_attempt"] = extras.repair.attempt
    return out


def prompt_token_block(draws: Sequence[Mapping[str, Any]], *, num_ctx: int, num_predict: int) -> dict[str, Any]:
    """Measured prompt sizes of a set of draws, against the context that was used.

    ``measured`` is Ollama's ``prompt_eval_count``.  A draw whose measured prompt leaves less than
    ``num_predict`` tokens of context is counted in ``answers_with_less_room``; one whose prompt
    reaches the context is counted in ``prompts_at_or_over_context`` (Ollama then cut the prompt).
    """
    called = [d for d in draws if int(d.get("tokens", {}).get("prompt", 0)) > 0]
    measured = [int(d["tokens"]["prompt"]) for d in called]
    return {"num_ctx": num_ctx, "num_predict": num_predict,
            "budget_tokens": num_ctx - num_predict - PROMPT_MARGIN_TOKENS, "draws_with_a_model_call": len(called),
            "max_measured_prompt_tokens": max(measured, default=0),
            "max_estimated_prompt_tokens": max((int(d.get("estimated_prompt_tokens", 0)) for d in draws), default=0),
            "answers_with_less_room": sum(1 for n in measured if n > num_ctx - num_predict),
            "prompts_at_or_over_context": sum(1 for n in measured if n >= num_ctx),
            "prompt_gate_failures": sum(1 for d in draws if d.get("failed_gate") == "prompt")}


def draw_params(attempt: int, candidate: int, *, seed_base: int = SEED_BASE,
                temperatures: Sequence[float] = DEFAULT_TEMPERATURES) -> dict[str, Any]:
    """Seed and temperature of one draw: fixed in advance, different for every candidate."""
    temperature = temperatures[min(candidate, len(temperatures) - 1)]
    return {"seed": seed_base + 100 * (attempt - 1) + candidate, "temperature": float(temperature)}


def strip_thinking(content: str) -> tuple[str, int]:
    """(text after the thinking block, thinking characters).  An unclosed ``<think>`` (cut by the
    token limit) leaves no text: the draw then fails at the parse gate, which is the honest reading."""
    if "</think>" in content:
        head, tail = content.rsplit("</think>", 1)
        return tail.lstrip("\n"), len(head.replace("<think>", "").strip())
    if "<think>" in content:
        return "", len(content.split("<think>", 1)[1].strip())
    return content, 0


# --- A2: the lint allow-list of a check applies to the files of the base tree only (switch ``lint_new_files``) ---
#
# In loop 1 a check such as ``cargo clippy ... -- -D warnings -A clippy::needless_range_loop`` allowed a lint in the
# whole crate, so a new test file could carry it unseen.  When an edit creates a file, such a check runs a second
# time with the allowed lints at the warning level, no ``-D warnings`` and JSON output; a diagnostic whose primary
# place is in a created file fails the gate ``checks``.  Diagnostics in files of the base tree stay allowed.  Only
# ``cargo clippy`` allow-lists are read (``-A lint``, ``--allow lint``, ``-Alint`` after ``--``).

def created_files(diff_text: str) -> list[str]:
    """Files a diff creates (``new file mode``)."""
    out, current = [], None
    for line in diff_text.splitlines():
        if line.startswith("diff --git "):
            m = re.match(r"^diff --git a/(\S+) b/(\S+)$", line)
            current = m.group(2) if m else None
        elif line.startswith("new file mode") and current:
            out.append(current)
    return out


def lint_new_files_cmd(cmd: Sequence[str]) -> list[str] | None:
    """The second pass of a ``cargo clippy`` check with an allow-list, or None for any other command."""
    if "clippy" not in cmd or "--" not in cmd:
        return None
    cut = list(cmd).index("--")
    head, tail = list(cmd[:cut]), list(cmd[cut + 1:])
    out: list[str] = []
    allowed = False
    i = 0
    while i < len(tail):
        arg = tail[i]
        if arg in ("-A", "--allow") and i + 1 < len(tail):
            out += ["-W", tail[i + 1]]
            allowed, i = True, i + 2
            continue
        if arg.startswith("-A") and len(arg) > 2:
            out.append("-W" + arg[2:])
            allowed = True
        elif arg in ("-D", "--deny") and i + 1 < len(tail) and tail[i + 1] == "warnings":
            i += 2
            continue
        elif arg != "-Dwarnings":
            out.append(arg)
        i += 1
    if not allowed:
        return None
    # --cap-lints warn: a crate that denies warnings (#![deny(warnings)]) would make the allowed lints of its base
    # files errors and stop the build before the new files are linted; capped, they stay warnings
    return [*head, "--message-format=json", "--", *out, "--cap-lints", "warn"]


def _same_file(reported: str, created: str) -> bool:
    a, b = Path(reported).as_posix().lstrip("./"), Path(created).as_posix()
    return a == b or b.endswith("/" + a) or a.endswith("/" + b)


def compiler_messages(output: str) -> list[dict[str, Any]]:
    """The ``compiler-message`` diagnostics of a ``--message-format=json`` output."""
    rows = []
    for line in output.splitlines():
        if not line.startswith("{"):
            continue
        try:
            row = json.loads(line)
        except json.JSONDecodeError:
            continue
        message = row.get("message") if isinstance(row, dict) and row.get("reason") == "compiler-message" else None
        if isinstance(message, dict):
            rows.append(message)
    return rows


def second_pass_verdict(rc: int | None, output: str, created: Sequence[str]) -> tuple[bool, list[str], str]:
    """(fails, findings, why) of the second clippy pass, decided on its parsed diagnostics: a warning or an error
    whose primary place is in a created file fails (a lint or a compile error of the new file).  A non-zero exit
    caused only by lints of base files does not.  A pass that timed out, or that ended non-zero with no diagnostic or
    with a compile error that is not a lint, checked nothing and fails."""
    hits = new_file_diagnostics(output, created)
    if hits:
        return True, hits, f"{len(hits)} finding(s)"
    if rc is None:
        return True, [], "it timed out"
    if rc != 0:
        errors = [m for m in compiler_messages(output) if m.get("level") == "error"]
        lint_only = bool(errors) and all(_is_lint(m) for m in errors)
        if not lint_only:
            return True, [], f"it ended with rc={rc} and {'no diagnostic' if not errors else 'a compile error'}"
    return False, [], ""


def _is_lint(message: Mapping[str, Any]) -> bool:
    """A diagnostic of a lint (``clippy::x``, ``unused_variables``), not a compile error (``E0425``, no code)."""
    code = str((message.get("code") or {}).get("code") or "")
    return bool(code) and re.fullmatch(r"E\d{4}", code) is None


def new_file_diagnostics(output: str, created: Sequence[str]) -> list[str]:
    """The rendered warnings and errors of a ``--message-format=json`` output whose primary span is in a created
    file."""
    hits = []
    for line in output.splitlines():
        if not line.startswith("{"):
            continue
        try:
            row = json.loads(line)
        except json.JSONDecodeError:
            continue
        message = row.get("message") if isinstance(row, dict) and row.get("reason") == "compiler-message" else None
        if not isinstance(message, dict) or message.get("level") not in ("warning", "error"):
            continue
        spans = [sp for sp in message.get("spans") or [] if isinstance(sp, dict) and sp.get("is_primary")]
        if any(_same_file(str(sp.get("file_name", "")), f) for sp in spans for f in created):
            hits.append(str(message.get("rendered") or message.get("message") or "").rstrip())
    return hits


# --- A3: a guide that asks for a doc comment the acceptance check does not test (switch ``doc_check``) ---------

_DOC_ASKED_RE = re.compile(r"\bdoc[ -]?comments?\b|\bdocstrings?\b|\bdocumentation comments?\b|`///`|`/--", re.IGNORECASE)
_DOC_TESTED_RE = re.compile(r"__doc__|docstring|get_doc|///|//!|/--|#\[doc|doc[ _-]?comment", re.IGNORECASE)


def doc_check_gap(task: Task) -> str | None:
    """A sentence when the guide asks for a doc comment or a docstring and the acceptance check (its command and its
    files) tests none; else None.  A heuristic on the texts: it can miss a check written another way."""
    if not _DOC_ASKED_RE.search(task.guide):
        return None
    tested = " ".join(task.acceptance.cmd) + "\n" + "\n".join(text for _, text in task.acceptance.files)
    if _DOC_TESTED_RE.search(tested):
        return None
    return (f"task {task.id}: the guide asks for a doc comment or a docstring, and the acceptance check tests none "
            "(the review then has to catch a missing one)")


# --- D: deterministic tools after the junior's edit (switch ``post_edit_tools``; owner, 25 Dec 2026) ----------
#
# After the edit is applied and before the gates, the runner may run ruff and cargo fmt on the changed files, in a
# throw-away copy of the tree with no network, and copy back the changed files only.  A tool runs on an existing file
# only when the base version of that file is already clean for it (a new file always qualifies), so that it never
# rewrites code the junior did not touch.  Ruff marks the fix of F841 unsafe: the owner's command is run as written,
# without ``--unsafe-fixes``, so an unused variable is left to the gate ``checks``.  Every draw keeps both measures:
# the gates on the raw edit (``raw``) and on the tool-fixed edit (the draw itself: success counts on it).

TOOL_SUFFIXES = {"ruff_fix": (".py", ".pyi"), "ruff_format": (".py", ".pyi"), "cargo_fmt": (".rs",)}
RUFF_FIX_SELECT = "F401,F841,I001"
TOOL_TIMEOUT_S = 120.0


def tool_files(tool: str, files: Iterable[str]) -> list[str]:
    """The changed files a tool works on, by suffix."""
    return [f for f in files if f.endswith(TOOL_SUFFIXES[tool])]


def ruff_argv(task: Task, default_python: str) -> list[str]:
    """How to call ruff for a task: the task's own ``ruff`` tool, else ``{python} -m ruff``."""
    tools = dict(task.tools)
    return [tools["ruff"]] if "ruff" in tools else [*resolve_argv(task, ("{python}",), default_python), "-m", "ruff"]


def cargo_program(task: Task) -> str | None:
    """The cargo of a task: its own ``cargo`` tool, else ``cargo`` on the sandbox's PATH when the task's environment
    names a ``CARGO_`` variable (a Rust task that relies on the cargo of the machine); else none."""
    tools = dict(task.tools)
    if "cargo" in tools:
        return tools["cargo"]
    return "cargo" if any(name.startswith("CARGO_") for name, _ in task.env) else None


def tools_needed(task: Task, switches: Switches) -> list[str]:
    """The switched-on tools that would run on a file the task allows (by suffix)."""
    return [tool for tool in switches.post_edit_tools if tool_files(tool, task.allowed_files)]


TOOL_OK_RC = {"ruff_fix": (0, 1), "ruff_format": (0,), "cargo_fmt": (0,)}  # ruff check exits 1 on what it leaves


def tool_failed(tool: str, rc: int | None) -> bool:
    """A tool that did not end normally (a timeout, or an exit code it uses for an error)."""
    return rc is None or rc not in TOOL_OK_RC[tool]


def tool_argv(tool: str, task: Task, files: Sequence[str], default_python: str, *, manifest: str = "") -> list[str]:
    """The command of one tool on some files (``cargo_fmt``: on the crate of ``manifest``)."""
    if tool == "ruff_fix":
        return [*ruff_argv(task, default_python), "check", "--no-cache", "--fix", "--select", RUFF_FIX_SELECT, *files]
    if tool == "ruff_format":
        return [*ruff_argv(task, default_python), "format", "--no-cache", *files]
    if tool == "cargo_fmt":
        return [cargo_program(task) or "cargo", "fmt", "--manifest-path", manifest]
    raise ValueError(f"unknown tool {tool!r}")


def tool_probe_argv(tool: str, task: Task, default_python: str) -> list[str] | None:
    """A command that succeeds when the tool is in the task's environment; None when it cannot be (no cargo)."""
    if tool == "cargo_fmt":
        cargo = cargo_program(task)
        return None if cargo is None else [cargo, "fmt", "--version"]
    return [*ruff_argv(task, default_python), "--version"]


def nearest_manifest(path: str, exists: Callable[[str], bool]) -> str | None:
    """The ``Cargo.toml`` of the crate a Rust file belongs to: the nearest one in its folder or above."""
    parts = Path(path).parts[:-1]
    for n in range(len(parts), -1, -1):
        candidate = "/".join([*parts[:n], "Cargo.toml"])
        if exists(candidate):
            return candidate
    return None


def raw_passed(draw: Mapping[str, Any]) -> bool:
    """Did the junior's own edit, without the tools, pass every gate?"""
    raw = draw.get("raw")
    if raw is None or raw.get("same_as_fixed"):
        return bool(draw.get("passed"))
    return bool(raw.get("passed"))


def tools_changed(draw: Mapping[str, Any]) -> bool:
    raw = draw.get("raw")
    return raw is not None and not raw.get("same_as_fixed")


def tools_block(draws: Sequence[Mapping[str, Any]], rows: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    """"Junior alone" and "junior + tools", side by side: draws that passed every gate, and direct successes whose
    reviewed candidate also passed without the tools.  Reported; the success definitions use the tool-fixed edit."""
    gated = [d for d in draws if "post_edit_tools" in d]
    by_tool: dict[str, dict[str, int]] = {}
    for d in gated:
        for rec in d.get("post_edit_tools") or []:
            cell = by_tool.setdefault(str(rec.get("tool")), {"ran": 0, "changed": 0, "skipped_files": 0, "not_available": 0,
                                                             "errors": 0})
            cell["ran"] += 1 if rec.get("status") == "ran" else 0
            cell["errors"] += 1 if rec.get("status") in ("error", "timeout") else 0
            cell["changed"] += 1 if rec.get("changed") else 0
            cell["skipped_files"] += len(rec.get("skipped") or {})
            cell["not_available"] += 1 if rec.get("status") == "not_available" else 0
    direct = [r for r in rows if r.get("outcome") == "direct" and "direct_raw_passed" in r]
    return {"draws": len(gated), "changed_by_tools": sum(1 for d in gated if tools_changed(d)),
            "passed_junior_alone": sum(1 for d in gated if raw_passed(d)),
            "passed_junior_plus_tools": sum(1 for d in gated if d.get("passed")),
            "direct_junior_plus_tools": len(direct),
            "direct_junior_alone": sum(1 for r in direct if r["direct_raw_passed"]),
            "by_tool": dict(sorted(by_tool.items())), "fix_select": RUFF_FIX_SELECT, "unsafe_fixes": False}


def tools_line(records: Sequence[Mapping[str, Any]], *, raw_ok: bool, author: str = "model") -> str:
    """One line of a PR body on the tools that ran after the edit of the model (or of the frontier)."""
    said = []
    for rec in records:
        status = str(rec.get("status", ""))
        if status == "ran":
            state = "changed the diff" if rec.get("changed") else "no change"
        elif status in ("error", "timeout"):
            codes = ", ".join(str(r.get("rc")) for r in rec.get("runs") or []) or str(rec.get("rc"))
            state = f"error: exit {codes}; its changes were dropped" if status == "error" else "error: timed out"
        else:
            state = status.replace("_", " ")
        said.append(f"`{rec.get('tool')}` ({state})")
    head = f"- Deterministic tools after the {author}'s edit, before the checks: " + ", ".join(said) + "."
    if not any(rec.get("changed") for rec in records):
        return head + f" No tool changed the diff: it is the {author}'s own edit."
    return (head + f" The diff includes their changes; the {author}'s own edit, without them, "
            f"{'also passed' if raw_ok else 'did not pass'} the gates.")


# --- gates -------------------------------------------------------------------------------

def gate(name: str, status: str, detail: str = "", **extra: Any) -> dict[str, Any]:
    if name not in GATES or status not in ("passed", "failed", "not_applicable", "not_run"):
        raise ValueError(f"bad gate record {name!r} / {status!r}")
    return {"gate": name, "status": status, "detail": detail[:600], **extra}


def apply_passed_gate(created: Sequence[str] | None) -> dict[str, Any]:
    """The ``apply`` record of an edit that applied.  ``created``: the files the create rule of Amendment 4 (a)
    made from a block whose SEARCH was not empty (``None`` for a unified diff, which that rule does not touch)."""
    if created is None:
        return gate("apply", "passed")
    if not created:
        return gate("apply", "passed", created_from_nonempty_search=False)
    return gate("apply", "passed", f"created {', '.join(created)} from a block whose SEARCH was not empty: REPLACE "
                                   "taken as the whole file (create rule, Amendment 4)",
                created_from_nonempty_search=True, created_files=list(created))


def create_rule_block(draws: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    """Draws whose edit went through the create rule of Amendment 4 (a), and how many of them passed every gate."""
    flagged = [d for d in draws if any(g.get("gate") == "apply" and g.get("created_from_nonempty_search")
                                       for g in d.get("gates", []))]
    return {"draws": len(flagged), "passed": sum(1 for d in flagged if d.get("passed")),
            "by_draw": sorted(f"{d.get('task_id')}/a{d.get('attempt')}-c{d.get('candidate')}" for d in flagged)}


def required_gates(task: Task) -> tuple[str, ...]:
    """Gates a draw must pass, in order.  ``mutation`` exists only for a tests task."""
    base = ("parse", "apply", "policy", "public", "scope", "checks", "acceptance")
    return (*base, "mutation") if task.mutation is not None else base


def draw_verdict(task: Task, gates: Sequence[Mapping[str, Any]]) -> tuple[bool, str | None]:
    """(passed, first gate that did not pass).  Fail closed: a missing or ``not_run`` gate fails.
    ``not_applicable`` is accepted for ``checks`` only, when the task declares no repository check."""
    by_name = {g["gate"]: g for g in gates}
    if by_name.get("prompt", {}).get("status") == "failed":
        return False, "prompt"
    first_not_passed: str | None = None
    for name in required_gates(task):
        status = by_name.get(name, {}).get("status", "not_run")
        if status == "passed" or (status == "not_applicable" and name == "checks" and not task.checks):
            continue
        if status == "failed":
            return False, name  # the gate that said no (an earlier gate may have been skipped on purpose)
        first_not_passed = first_not_passed or name
    return (False, first_not_passed) if first_not_passed else (True, None)


def check_scope(task: Task, files: Sequence[str]) -> None:
    """The diff may touch the allowed files only."""
    outside = sorted(set(files) - set(task.allowed_files))
    if outside:
        raise ow.PolicyViolation(f"diff touches files outside the task scope: {outside}")


def apply_mutation(task: Task, source: str | None) -> tuple[str | None, dict[str, Any] | None]:
    """(text of the mutant, None), or (None, the ``mutation`` gate record that says why there is no mutant).

    ``source`` is the file under test after the candidate's edit.  The search text must be there
    exactly once.  When the mutated file is one the junior may edit (controls in the same file as
    the code under test), a candidate that removed, changed or repeated that text edited the region
    it had to leave alone: the gate is then ``not_run``, which never passes.  When the junior may not
    edit the file, a search text that does not apply is a defect of the task: ``failed``."""
    mutation = task.mutation
    if mutation is None:
        raise ValueError(f"task {task.id} has no mutation")
    if source is not None and source.count(mutation.search) == 1:
        return source.replace(mutation.search, mutation.replace, 1), None
    if mutation.path in task.allowed_files:
        return None, gate("mutation", "not_run", "the candidate changed the code under test: the text the seeded mutant "
                                                 "replaces must still be in the file exactly once after the edit")
    return None, gate("mutation", "failed", "the seeded mutant does not apply to the code under test")


def furthest_draw(draws: Sequence[Mapping[str, Any]]) -> Mapping[str, Any] | None:
    """The draw that got furthest through the gates (first one on a tie)."""
    best, best_rank = None, -1
    for d in draws:
        failed = d.get("failed_gate")
        rank = len(GATES) if d.get("passed") else GATES.index(failed) if failed in GATES else 0
        if rank > best_rank:
            best, best_rank = d, rank
    return best


def mechanical_summary(task: Task, draw: Mapping[str, Any] | None) -> str:
    """What the automatic gates said, for the second try.  A hidden acceptance check stays hidden:
    only the fact that it failed is told, never its output."""
    if draw is None:
        return "No answer was produced."
    if draw.get("passed"):
        return "The automatic checks passed. The reviewer did not accept the change (see the feedback)."
    failed = str(draw.get("failed_gate") or "")
    record = next((g for g in draw.get("gates", []) if g.get("gate") == failed), {})
    if failed == "mutation" and record.get("status") == "not_run":
        return ("Your edit changed the existing code that the new tests are about. Leave that code exactly as it is "
                "and only add what the task asks for.")
    if failed in ("acceptance", "mutation") and not task.acceptance.visible:
        return ("The change did not pass the reviewer's acceptance check (not shown to you)."
                if failed == "acceptance" else
                "The new test does not detect a deliberately broken version of the code under test.")
    tail = str(record.get("tail") or "")[-600:]
    return f"Gate '{failed}' failed: {record.get('detail', '')}".strip() + (f"\nOutput tail:\n{tail}" if tail else "")


# --- mechanical self-repair (loop 2, switch ``self_repair``: B of LOOP2_PROPOSAL.md) -------------------------
#
# After attempt 1, when no draw passed every gate and the furthest draw failed a gate whose output is not hidden,
# the junior gets that output (cut to the failing lines) with the original files, and tries again: attempts 2 to 4,
# no reviewer.  A draw that fails only the hidden acceptance check or the mutation goes straight to the frontier
# review.  Two attempts in a row with the same normalised output end the repairs.  The output of a hidden check never
# reaches the junior: only the gates of an allow-list are used, and a text that holds a line of a hidden file is
# withheld.  Files: ``draws/<task>/a1r<r>-c<i>.json`` for repair round r (attempt r + 1), ``repairs/<task>.json``.

REPAIR_GATES = ("parse", "apply", "policy", "scope", "checks")
REPAIR_OUTPUT_CHARS = 4500  # about 1,500 tokens at 3 characters per token
_FAILING_LINE_RE = re.compile(
    r"error|warning|fail|panicked|assert|traceback|exception|^\s*E\s|-->|^\s*\d+\s*\||^[^\s:]+:\d+(:\d+)?:|"
    r"^Diff in|^[+-](?![+-])|\b[A-Z]{1,3}\d{3,4}\b", re.IGNORECASE)


def failing_lines(text: str, limit: int = REPAIR_OUTPUT_CHARS) -> str:
    """The lines of a tool's output that say what failed, with one line before and two after each; the last lines
    when none looks like a failure.  At most ``limit`` characters (the end is kept)."""
    lines = text.splitlines()
    keep: set[int] = set()
    for i, line in enumerate(lines):
        if _FAILING_LINE_RE.search(line):
            keep.update(range(max(0, i - 1), min(len(lines), i + 3)))
    chosen = [lines[i] for i in sorted(keep)] if keep else lines[-40:]
    return "\n".join(chosen)[-limit:]


def repair_visible(task: Task, draw: Mapping[str, Any]) -> bool:
    """Is the gate that stopped this draw one whose output the junior may see?"""
    failed = draw.get("failed_gate")
    return failed in REPAIR_GATES or (failed == "acceptance" and task.acceptance.visible)


def repair_output(task: Task, draw: Mapping[str, Any]) -> str:
    """What a mechanical attempt is told: the gate, its one-line detail and the failing lines of its output.  Empty
    for a gate that is not on the allow-list.  Fail-closed: a text that holds a line of a hidden file is withheld."""
    if not repair_visible(task, draw):
        return ""
    failed = str(draw.get("failed_gate"))
    record = next((g for g in draw.get("gates", []) if g.get("gate") == failed), {})
    head = f"Gate '{failed}' failed: {record.get('detail', '')}".strip()
    lines = failing_lines(str(record.get("repair_output") or record.get("tail") or ""))
    text = (head + (f"\nOutput (the failing lines):\n{lines}" if lines.strip() else ""))[:REPAIR_OUTPUT_CHARS]
    if hidden_line_quoted(task, text) is not None:
        return f"Gate '{failed}' failed (its output is withheld: it quotes a file the junior does not see)."
    return text


def failure_signature(draw: Mapping[str, Any] | None) -> str:
    """The failure of a draw with paths, addresses, times and positions taken out: two attempts with the same
    signature made no progress."""
    if draw is None:
        return "none"
    failed = str(draw.get("failed_gate"))
    record = next((g for g in draw.get("gates", []) if g.get("gate") == failed), {})
    text = f"{record.get('detail', '')}\n{record.get('repair_output') or record.get('tail') or ''}"
    text = re.sub(r"(?<![\w.])/[^\s:'\"`)]+", "<path>", text)
    text = re.sub(r"\b0x[0-9a-fA-F]+\b", "<addr>", text)
    text = re.sub(r"\b\d+(\.\d+)?\s*(ms|s|sec|seconds)\b", "<time>", text)
    text = re.sub(r":\d+(:\d+)?", ":<pos>", text)
    text = re.sub(r"\bline \d+", "line <n>", text)
    return failed + "|" + re.sub(r"\s+", " ", text).strip()


def repair_decision(task: Task, rounds: Sequence[Sequence[Mapping[str, Any]]], switches: Switches) -> dict[str, Any]:
    """After the last gated round of attempt 1 (``rounds[0]``: attempt 1, ``rounds[r]``: repair round r, attempt
    r + 1): is a mechanical attempt due?  ``{"due", "why", "round", "attempt", ...}``."""
    sr = switches.self_repair
    last = list(rounds[-1])
    r = len(rounds) - 1
    out: dict[str, Any] = {"round": r, "attempt": r + 1, "due": False}
    best = furthest_draw(last)
    out["signature"] = failure_signature(best) if best is not None and not best.get("passed") else None
    if sr is None:
        return {**out, "why": "no self-repair in this run"}
    if task.role == "anchor":
        return {**out, "why": "an anchor task has attempt 1 only"}
    if any(d.get("passed") for d in last):
        return {**out, "why": "a draw passed every gate"}
    if best is None:
        return {**out, "why": "no answer"}
    out["gate"] = best.get("failed_gate")
    if not repair_visible(task, best):
        return {**out, "why": f"stopped at the gate '{best.get('failed_gate')}', whose output is hidden or not useful: "
                              "straight to the frontier review"}
    if r >= sr.max_mechanical:
        return {**out, "why": f"{sr.max_mechanical} mechanical attempt(s) made"}
    if r >= 1 and out["signature"] == failure_signature(furthest_draw(list(rounds[-2]))):
        return {**out, "why": "two attempts in a row failed with the same output: no progress"}
    return {**out, "due": True, "why": "a gate whose output the junior may see failed", "next_attempt": r + 2,
            "output": repair_output(task, best)}


def feedback_attempt_number(selection1: Mapping[str, Any] | None) -> int:
    """The physical number of the frontier-feedback attempt: 2, or 2 plus the repair rounds of attempt 1."""
    return 2 + int((selection1 or {}).get("repair_round") or 0)


def self_repair_block(rows: Sequence[Mapping[str, Any]], draws: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    """Reported measures of the mechanical self-repair: success after mechanical repair only, after the frontier's
    feedback, the draws and model seconds per attempt, and why the repairs stopped."""
    per: dict[str, dict[str, Any]] = {}
    for d in draws:
        n = str(d.get("physical_attempt") or d.get("attempt"))
        cell = per.setdefault(n, {"draws": 0, "passed": 0, "model_seconds": 0.0})
        cell["draws"] += 1
        cell["passed"] += 1 if d.get("passed") else 0
        cell["model_seconds"] = round(cell["model_seconds"] + float(d.get("model_seconds") or 0.0), 1)
    stops: dict[str, int] = {}
    for r in rows:
        why = r.get("repair_stop")
        if why:
            stops[why] = stops.get(why, 0) + 1
    n = len(rows)
    mechanical = sum(1 for r in rows if r.get("outcome") == "corrected" and r.get("corrected_by") == "mechanical")
    frontier = sum(1 for r in rows if r.get("outcome") == "corrected" and r.get("corrected_by") != "mechanical")
    return {"tasks_with_repairs": sum(1 for r in rows if (r.get("repair_rounds") or 0) > 0),
            "repair_rounds": sum(int(r.get("repair_rounds") or 0) for r in rows),
            "success_after_mechanical_repair_only": rate(mechanical, n),
            "success_after_frontier_feedback": rate(frontier, n),
            "by_attempt": dict(sorted(per.items())), "stops": dict(sorted(stops.items()))}


# --- selection ---------------------------------------------------------------------------

def parse_judge_scores(rows: Iterable[Mapping[str, Any]]) -> dict[tuple[str, int, int], float]:
    """Judge scores from the caller's JSONL: ``{task_id, attempt, candidate, score}`` per row."""
    out: dict[tuple[str, int, int], float] = {}
    for row in rows:
        score = row.get("score")
        if not isinstance(score, (int, float)) or isinstance(score, bool) or not math.isfinite(score):
            raise ValueError(f"judge row without a finite score: {dict(row)}")
        out[(str(row["task_id"]), int(row["attempt"]), int(row["candidate"]))] = float(score)
    return out


def normalise_text(content: str) -> str:
    """Text with line ends, trailing white space and runs of blank lines normalised."""
    out: list[str] = []
    for line in content.replace("\r\n", "\n").replace("\r", "\n").split("\n"):
        line = line.rstrip()
        if line or (out and out[-1]):
            out.append(line)
    while out and not out[-1]:
        out.pop()
    return "\n".join(out)


def result_class(path: str, content: str | None) -> str:
    """Class of one file after a candidate's edit.  Two contents in the same class are the same result.

    Python (``.py``, ``.pyi``): the syntax tree without positions, so formatting and comments do not
    matter (a docstring does: it is part of the tree).  A Python file that does not parse, and every
    other file: the normalised text.  ``absent``: the file does not exist.  The class of a Python file
    depends on the interpreter that parsed it, so classes are compared within one run only."""
    if content is None:
        return "absent"
    if path.endswith(PYTHON_SUFFIXES):
        try:
            with warnings.catch_warnings():
                warnings.simplefilter("ignore")
                dumped = ast.dump(ast.parse(content), include_attributes=False)
        except (SyntaxError, ValueError, RecursionError, MemoryError):
            dumped = None
        if dumped is not None:
            return "py-ast:" + sha256_bytes(dumped.encode())
    return "text:" + sha256_bytes(normalise_text(content).encode())


def result_classes(files: Mapping[str, str | None]) -> dict[str, str]:
    """Classes of the files a candidate may change, after its edit (path -> class)."""
    return {path: result_class(path, content) for path, content in sorted(files.items())}


def draw_key(draw: Mapping[str, Any]) -> str:
    """One value per normalised result of a draw.  A draw without ``result_classes`` (written before the
    agreement control) falls back to its diff as normalised text."""
    classes = draw.get("result_classes")
    if isinstance(classes, Mapping) and classes:
        return "classes:" + sha256_bytes(json.dumps(sorted(classes.items())).encode())
    return "diff:" + sha256_bytes(normalise_text(str(draw.get("diff", ""))).encode())


def agreement_groups(draws: Sequence[Mapping[str, Any]], pairs: Sequence[Mapping[str, Any]] = ()) -> list[list[int]]:
    """Groups of the draws that passed every gate: lists of draw indexes, each sorted, in the order of
    their earliest draw.

    Two passing draws are in one group when every file they may change is in the same class after the
    edit (:func:`result_class`).  ``pairs`` holds the behavioural agreement runs of the task, if it has
    one: a row ``{a, b, agree}`` with ``agree`` true joins the groups of the draws ``a`` and ``b``.  The
    groups are the connected components of "agree"; a row that names a draw that did not pass is ignored."""
    keys = {int(d["candidate"]): draw_key(d) for d in draws if d.get("passed")}
    passing = sorted(keys)
    parent = {i: min(j for j in passing if keys[j] == keys[i]) for i in passing}

    def find(i: int) -> int:
        while parent[i] != i:
            i = parent[i]
        return i

    for row in pairs:
        a, b = row.get("a"), row.get("b")
        if row.get("agree") is True and a in parent and b in parent:
            ra, rb = find(a), find(b)
            parent[max(ra, rb)] = min(ra, rb)
    groups: dict[int, list[int]] = {}
    for i in passing:
        groups.setdefault(find(i), []).append(i)
    return [groups[r] for r in sorted(groups)]


def agreement_pairs_due(draws: Sequence[Mapping[str, Any]]) -> list[tuple[int, int]]:
    """Pairs of passing draws a behavioural agreement check runs on: the earliest draw of each textual
    class against the earliest draw of every later class.  Draws of one class already agree."""
    firsts = [g[0] for g in agreement_groups(draws)]
    return [(a, b) for n, a in enumerate(firsts) for b in firsts[n + 1:]]


def agreement_status(groups: Sequence[Sequence[int]], candidate: int | None) -> dict[str, Any] | None:
    """Agreement record of one draw: ``AGREED`` when its group holds at least two passing draws,
    ``SINGLE`` when it passed alone in its group; None for a draw that did not pass."""
    group = next((list(g) for g in groups if candidate in g), None)
    if group is None:
        return None
    return {"status": AGREED if len(group) >= 2 else SINGLE, "group": group, "group_size": len(group),
            "passing": sum(len(g) for g in groups)}


def select_candidate(draws: Sequence[Mapping[str, Any]], scores: Mapping[int, float] | None = None, *,
                     rule: str = FIRST_PASSING_RULE, pairs: Sequence[Mapping[str, Any]] = ()) -> dict[str, Any]:
    """Pick the junior candidate among the draws that passed every gate.

    ``rule="agreement_then_first"`` (every run started with the agreement control): the earliest draw of
    the largest agreement group; between groups of the same size, the group whose earliest draw comes
    first.  The record holds the groups and the status of the selected draw (``AGREED`` or ``SINGLE``).
    ``rule="first_passing"`` (runs started before the control): the first passing draw, as before.

    With scores (never in loop 1): the passing draw with the highest score (draw order breaks ties; a
    passing draw without a score ranks last); under the agreement rule the groups and the status of
    that draw are recorded as well.  Neither a score nor the agreement accepts a draw that failed a
    gate or rejects one that passed: the agreement is a control, it only chooses which passing draw
    is reviewed.
    """
    if rule not in (FIRST_PASSING_RULE, AGREEMENT_RULE):
        raise ValueError(f"unknown selection rule {rule!r}")
    passing = [int(d["candidate"]) for d in draws if d.get("passed")]
    with_groups = rule == AGREEMENT_RULE
    groups = agreement_groups(draws, pairs) if with_groups else []
    extra: dict[str, Any] = {"groups": groups} if with_groups else {}
    if not passing:
        return {"selected": None, "rule": "none_passed", "passing": [], **extra, **({"agreement": None} if with_groups else {})}
    if scores:
        ranked = sorted(passing, key=lambda i: (-scores[i] if i in scores else math.inf, i))
        out = {"selected": ranked[0], "rule": "judge_ranked", "passing": passing,
               "scores": {str(i): scores.get(i) for i in passing}, **extra}
    elif with_groups:
        best = max(groups, key=lambda g: (len(g), -g[0]))
        out = {"selected": best[0], "rule": AGREEMENT_RULE, "passing": passing, **extra}
    else:
        return {"selected": passing[0], "rule": FIRST_PASSING_RULE, "passing": passing}
    if with_groups:
        out["agreement"] = agreement_status(groups, out["selected"])
    return out


# --- reviews -----------------------------------------------------------------------------

@dataclass(frozen=True)
class Review:
    task_id: str
    attempt: int
    candidate: int | None
    verdict: str
    feedback: str
    description_true: bool | None
    reviewer: str
    reviewed_at: str
    usefulness_0_3: int | None = None
    correctness_0_3: int | None = None
    notes: str = ""
    source: str = "control-center"  # "remote": the verdict of another AI coding agent, taken from a signed AMCP event


# Where an attempt review comes from.  "remote" is written only by ``review-ingest --accept-remote-after-hours``
# of the loop supervisor (off by default, an owner decision); it is then shown in the receipt and in the PR body.
REVIEW_SOURCES = ("control-center", "remote")
REVIEW_KEYS = frozenset({"task_id", "attempt", "candidate", "verdict", "feedback", "description_true",
                         "reviewer", "reviewed_at", "usefulness_0_3", "correctness_0_3", "notes", "source"})


def parse_review(obj: Any) -> Review:
    if not isinstance(obj, dict) or set(obj) - REVIEW_KEYS:
        raise ReviewError(f"review row has unknown keys: {sorted(set(obj) - REVIEW_KEYS) if isinstance(obj, dict) else obj}")
    for key in ("task_id", "attempt", "verdict", "reviewer", "reviewed_at"):
        if key not in obj:
            raise ReviewError(f"review row lacks {key!r}")
    tid = str(obj["task_id"])
    if obj["attempt"] not in (1, 2) or obj["verdict"] not in ("ok", "defect"):
        raise ReviewError(f"review {tid}: attempt must be 1 or 2 and verdict 'ok' or 'defect'")
    candidate = obj.get("candidate")
    if candidate is not None and (not isinstance(candidate, int) or isinstance(candidate, bool) or candidate < 0):
        raise ReviewError(f"review {tid}: candidate must be a draw index or null")
    truth = obj.get("description_true")
    if truth is not None and not isinstance(truth, bool):
        raise ReviewError(f"review {tid}: description_true must be true, false or null")
    scores = []
    for key in ("usefulness_0_3", "correctness_0_3"):
        v = obj.get(key)
        if v is not None and (not isinstance(v, int) or isinstance(v, bool) or not 0 <= v <= 3):
            raise ReviewError(f"review {tid}: {key} must be 0..3 or null")
        scores.append(v)
    try:
        parse_utc(obj["reviewed_at"])
    except ValueError as exc:
        raise ReviewError(f"review {tid}: {exc}") from exc
    reviewer = str(obj["reviewer"]).strip()
    if not reviewer:
        raise ReviewError(f"review {tid}: reviewer is empty")
    source = obj.get("source", REVIEW_SOURCES[0])
    if source not in REVIEW_SOURCES:
        raise ReviewError(f"review {tid}: source must be one of {REVIEW_SOURCES}")
    return Review(task_id=tid, attempt=obj["attempt"], candidate=candidate, verdict=obj["verdict"],
                  feedback=str(obj.get("feedback") or ""), description_true=truth, reviewer=reviewer,
                  reviewed_at=obj["reviewed_at"], usefulness_0_3=scores[0], correctness_0_3=scores[1],
                  notes=str(obj.get("notes") or ""), source=source)


def parse_reviews_text(text: str, attempt: int) -> dict[str, Review]:
    """Reviews of one attempt, keyed by task id (one row per task)."""
    out: dict[str, Review] = {}
    for n, line in enumerate(text.splitlines(), 1):
        if not line.strip():
            continue
        try:
            review = parse_review(json.loads(line))
        except json.JSONDecodeError as exc:
            raise ReviewError(f"reviews line {n}: not JSON ({exc.msg})") from exc
        if review.attempt != attempt:
            raise ReviewError(f"reviews line {n}: attempt {review.attempt} in the file of attempt {attempt}")
        if review.task_id in out:
            raise ReviewError(f"reviews line {n}: second review for task {review.task_id}")
        out[review.task_id] = review
    return out


def check_review(task: Task, review: Review, selected: int | None) -> None:
    """A review must match what the run recorded.

    * No candidate passed the gates: the verdict can only be ``defect`` and it reviews no candidate.
    * A candidate was selected: the review names that candidate.  ``ok`` needs a description judged
      true; a false description is a defect.  The reviewer cannot edit: a PR is built from the
      stored diff of the candidate, byte for byte.
    * Feedback is needed after the first attempt (it is what the junior gets for its second try)
      and it must not carry the solution.
    """
    tid = task.id
    if selected is None:
        if review.verdict != "defect" or review.candidate is not None or review.description_true is not None:
            raise ReviewError(f"review {tid}: no candidate passed the gates, so the row must be a 'defect' "
                              "with candidate null and description_true null")
    else:
        if review.candidate != selected:
            raise ReviewError(f"review {tid}: it reviews candidate {review.candidate}, the selected one is {selected}")
        if review.description_true is None:
            raise ReviewError(f"review {tid}: description_true must be answered for a reviewed candidate")
        if review.verdict == "ok" and review.description_true is not True:
            raise ReviewError(f"review {tid}: a candidate with a false description cannot be 'ok'")
    if review.verdict == "defect" and review.attempt == 1 and not review.feedback.strip():
        raise ReviewError(f"review {tid}: a 'defect' after the first attempt needs feedback for the second try")
    if review.feedback.strip():
        try:
            check_feedback(task, review.feedback)
        except FeedbackRefused as exc:
            raise ReviewError(f"review {tid}: {exc}") from exc


def review_markdown(task: Task, attempt: int, draws: Sequence[Mapping[str, Any]], selection: Mapping[str, Any],
                    history: Sequence[Mapping[str, Any]] = ()) -> str:
    """The file the reviewer reads for one task: the guide, every draw with its gates, the selected diff.
    ``history`` (loop 2): the earlier draws of the mechanical repair rounds of this review round."""
    selected = selection.get("selected")
    lines = [f"# Review: task {task.id}, attempt {attempt}", "",
             f"- repository: {task.repo} at {task.base_sha[:12]} ({task.category}, {task.specialisation}, set {task.role})",
             f"- allowed files: {', '.join(task.allowed_files)}",
             f"- selected candidate: {selected if selected is not None else 'none (no draw passed the gates)'}"
             f" (rule: {selection.get('rule')})", "", "## Guide given to the junior", "", task.guide.strip(), "",
             "## Draws", "", "| candidate | passed | first gate not passed | detail |", "|---|---|---|---|"]
    for d in draws:
        failed = d.get("failed_gate")
        detail = next((g.get("detail", "") for g in d.get("gates", []) if g.get("gate") == failed), "")
        lines.append(f"| {d.get('candidate')} | {'yes' if d.get('passed') else 'no'} | {failed or ''} | "
                     f"{str(detail).replace('|', '/')[:160]} |")
    if history:
        lines += ["", f"## Mechanical repair: earlier attempts (no reviewer; the draws above are of attempt "
                      f"{int(selection.get('repair_round') or 0) + 1})", "",
                  "| attempt | candidate | first gate not passed | detail |", "|---|---|---|---|"]
        for d in history:
            failed = d.get("failed_gate")
            detail = next((g.get("detail", "") for g in d.get("gates", []) if g.get("gate") == failed), "")
            lines.append(f"| {d.get('physical_attempt', d.get('attempt'))} | {d.get('candidate')} | {failed or ''} | "
                         f"{str(detail).replace('|', '/')[:160]} |")
        if selection.get("repair_stop"):
            lines.append(f"\nRepairs stopped: {selection['repair_stop']}.")
    if "groups" in selection:
        lines += ["", *agreement_markdown(task, selection)]
    chosen = next((d for d in draws if d.get("candidate") == selected), None) if selected is not None else None
    if chosen is not None:
        lines += ["", "## Selected candidate: the junior's own description", "",
                  f"**{chosen.get('title', '')}**", "", str(chosen.get("rationale", "")), "",
                  "## Selected candidate: diff", "", "```diff", _fence_safe(str(chosen.get("diff", ""))).rstrip(), "```"]
    lines += ["", "## What to write", "",
              f"One row for this task in `reviews_attempt{attempt}.jsonl` (see `docs/junior_pr_loops/REVIEW_RUBRIC.md`):",
              "`ok` only if the change does what the guide asks, is correct, and the junior's description is true.",
              f"Feedback must not hold the solution: no SEARCH/REPLACE block, no diff, no code fence over "
              f"{MAX_FEEDBACK_FENCE_LINES} lines.", ""]
    return "\n".join(lines)


def agreement_markdown(task: Task, selection: Mapping[str, Any]) -> list[str]:
    """The agreement section of a review file: one row per group of passing draws."""
    groups = [list(g) for g in selection.get("groups") or []]
    selected = selection.get("selected")
    lines = ["## Agreement control (reported; it accepts and rejects nothing)", ""]
    if not groups:
        return [*lines, "No draw passed the gates: there is nothing to compare."]
    lines += ["| group | passing draws | size | status |", "|---|---|---|---|"]
    for n, group in enumerate(groups, 1):
        status = AGREED if len(group) >= 2 else SINGLE
        mark = f" (selected: {selected})" if selected in group else ""
        lines.append(f"| {n} | {', '.join(str(i) for i in group)} | {len(group)} | {status}{mark} |")
    lines += ["", "Two passing draws are in one group when every file they may change is the same after the edit, once "
                  "normalised (Python: the syntax tree without positions, so formatting and comments do not matter; "
                  "other files: the text without trailing spaces and repeated blank lines)."]
    pairs = selection.get("agreement_pairs") or []
    if task.agreement is not None:
        said = "; ".join(f"draws {r['a']} and {r['b']}: {'same behaviour' if r.get('agree') else 'different or not run'}"
                         for r in pairs) or "no pair of different results to compare"
        lines.append(f"This task also has a behavioural agreement check (hidden from the junior): {said}.")
    record = selection.get("agreement") or {}
    if record:
        lines.append(f"Selected candidate {selected}: **{record['status']}** ({record['group_size']} of "
                     f"{record['passing']} passing draw(s) in its group). `SINGLE` is a reason to read the diff twice.")
    return lines


def remote_reviewers(reviews: Iterable[Review | None]) -> list[str]:
    """The ``reviewer`` fields of the reviews whose ``source`` is ``remote`` (sorted, each once)."""
    return sorted({r.reviewer for r in reviews if r is not None and r.source == "remote"})


def review_template_row(task: Task, attempt: int, selected: int | None) -> dict[str, Any]:
    """Row for the reviewer to fill in (verdict left empty on purpose: an empty verdict is invalid)."""
    return {"task_id": task.id, "attempt": attempt, "candidate": selected, "verdict": "",
            "feedback": "", "description_true": None, "reviewer": "", "reviewed_at": ""}


# --- outcomes ----------------------------------------------------------------------------

def task_outcome(*, selected1: int | None, review1: Review | None, attempt2_done: bool = False,
                 selected2: int | None = None, review2: Review | None = None,
                 frontier_passed: bool = False, anchor: bool = False,
                 repair_round1: int | None = None) -> dict[str, Any]:
    """Final state of one task.

    ``direct``: a candidate of the first attempt passed every gate and its review is ``ok``.
    ``corrected``: not direct, and a candidate of the second attempt passed and its review is ``ok``.
    ``frontier``: neither, and a frontier-written patch passed the same gates.  Never a junior success.
    ``failed``: none of the above.  ``complete`` is false while a junior step is still owed.
    An anchor task has one attempt only: it is ``direct`` or ``failed``.

    ``repair_round1`` (a run with mechanical self-repair, loop 2): the repair round of the reviewed candidate of the
    first review round.  A candidate of a repair round that is reviewed ``ok`` is ``corrected`` with
    ``corrected_by: mechanical`` (never ``direct``); after the frontier's feedback ``corrected_by: frontier``.
    Without it (loop 1) the result is as it always was.
    """
    if review1 is None:
        return {"outcome": "failed", "complete": False, "owed": "review of attempt 1"}
    if selected1 is not None and review1.verdict == "ok":
        if repair_round1:
            return {"outcome": "corrected", "complete": True, "owed": None, "corrected_by": "mechanical"}
        return {"outcome": "direct", "complete": True, "owed": None}
    if anchor:
        return {"outcome": "failed", "complete": True, "owed": None}
    owed = None
    if not attempt2_done:
        owed = "attempt 2"
    elif selected2 is not None and review2 is None:
        owed = "review of attempt 2"
    elif selected2 is not None and review2 is not None and review2.verdict == "ok":
        return {"outcome": "corrected", "complete": True, "owed": None,
                **({"corrected_by": "frontier"} if repair_round1 is not None else {})}
    return {"outcome": "frontier" if frontier_passed else "failed", "complete": owed is None, "owed": owed}


def counted_tasks(tasks: Sequence[Task], fingerprints: Mapping[str, Iterable[str]]) -> dict[str, Any]:
    """Which tasks count in the loop's 100.

    The pilot tasks count only if every pilot draw was made by the same harness (code and
    generation settings) as the other main tasks.  Otherwise the pilot is reported apart and the
    reserve tasks take its place.
    """
    main = [t for t in tasks if t.role == "main"]
    pilot = [t.id for t in main if t.pilot]
    rest = [t.id for t in main if not t.pilot]
    reserve = [t.id for t in tasks if t.role == "reserve"]

    def fps(ids: Sequence[str]) -> set[str]:
        return {f for i in ids for f in fingerprints.get(i, ())}

    rest_fp, pilot_fp, reserve_fp = fps(rest), fps(pilot), fps(reserve)
    pilot_counts = len(pilot_fp | rest_fp) <= 1
    counted = pilot + rest if pilot_counts else rest + reserve
    used_fp = (pilot_fp | rest_fp) if pilot_counts else (rest_fp | reserve_fp)
    return {"pilot_counts": pilot_counts, "counted": counted, "pilot": pilot, "reserve": reserve,
            "dryrun": [t.id for t in tasks if t.role == "dryrun"],
            "harness_consistent": len(used_fp) <= 1, "harness_fingerprints": sorted(used_fp),
            "pilot_fingerprints": sorted(pilot_fp)}


# --- metrics -----------------------------------------------------------------------------

def wilson(k: int, n: int, z: float = 1.959963984540054) -> tuple[float, float]:
    """Wilson score interval (95 % by default).  ``n == 0`` gives the uninformative (0, 1)."""
    if n <= 0:
        return 0.0, 1.0
    p = k / n
    denom = 1 + z * z / n
    centre = (p + z * z / (2 * n)) / denom
    half = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / denom
    return max(0.0, centre - half), min(1.0, centre + half)


def rate(k: int, n: int) -> dict[str, Any]:
    lo, hi = wilson(k, n)
    return {"k": k, "n": n, "rate": round(k / n, 4) if n else None, "wilson95": [round(lo, 4), round(hi, 4)]}


def target_verdict(k: int, n: int, target: float) -> dict[str, Any]:
    """MET when the observed rate reaches the target.  The interval says how firm that is."""
    lo, hi = wilson(k, n)
    met = n > 0 and k >= target * n - 1e-9
    return {**rate(k, n), "target": target, "verdict": "MET" if met else "NOT_MET",
            "wilson_lower_reaches_target": lo >= target - 1e-12, "wilson_upper_below_target": hi < target}


def count_block(rows: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    n = len(rows)
    counts = {o: sum(1 for r in rows if r["outcome"] == o) for o in OUTCOMES}
    return {"n": n, **counts,
            "direct_rate": rate(counts["direct"], n),
            "after_correction_rate": rate(counts["direct"] + counts["corrected"], n),
            "incomplete": sum(1 for r in rows if not r.get("complete", True)),
            "prs_opened": sum(1 for r in rows if r.get("pr_opened")),
            "prs_merged": sum(1 for r in rows if r.get("merged")),
            "tokens_prompt": sum(int(r.get("tokens_prompt", 0)) for r in rows),
            "tokens_completion": sum(int(r.get("tokens_completion", 0)) for r in rows),
            "gpu_seconds": round(sum(float(r.get("model_seconds", 0.0)) for r in rows), 1)}


def group_metrics(rows: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    """Counts and rates overall and per category, specialisation and repository."""
    out: dict[str, Any] = {"all": count_block(rows)}
    for key in ("category", "specialisation", "repo"):
        values = sorted({str(r[key]) for r in rows})
        out[f"by_{key}"] = {v: count_block([r for r in rows if r[key] == v]) for v in values}
    return out


def description_block(reviews: Iterable[Review], *, final: bool = False) -> dict[str, Any]:
    """False descriptions among the junior candidates that passed the gates and were reviewed.
    ``rate_for_kill`` is the rate once enough candidates were reviewed (or at the end), else ``None``."""
    judged = [r for r in reviews if r.candidate is not None]
    false = sum(1 for r in judged if r.description_true is False)
    block = rate(false, len(judged))
    readable = final or len(judged) >= FALSE_DESCRIPTION_MIN_REVIEWED
    return {"reviewed_candidates": len(judged), "false_descriptions": false, "rate": block["rate"],
            "wilson95": block["wilson95"], "rate_for_kill": block["rate"] if readable else None}


def agreement_block(rows: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    """Agreement control of a set of task rows, reported only: how many selected candidates were
    ``AGREED`` and ``SINGLE``, and for each status the rate of frontier reviews that said ``ok``, with
    its Wilson 95 % interval.  A row holds ``selection: {"1": {selected, rule, agreement, review}, ..}``;
    a row without it (a receipt written before the control) counts nowhere."""
    cells = [(n, s) for r in rows for n, s in sorted((r.get("selection") or {}).items())]
    chosen = [(n, s) for n, s in cells if s.get("selected") is not None]

    def part(items: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
        reviewed = [s for s in items if s.get("review") in ("ok", "defect")]
        return {"selected": len(items), "reviewed": len(reviewed),
                "review_ok": rate(sum(1 for s in reviewed if s["review"] == "ok"), len(reviewed))}

    statuses = (AGREED, SINGLE)
    return {"reported_only": True,
            "by_status": {st: part([s for _, s in chosen if s.get("agreement") == st]) for st in statuses},
            "by_attempt": {n: {st: part([s for m, s in chosen if m == n and s.get("agreement") == st]) for st in statuses}
                           for n in ("1", "2")},
            "none_passed": sum(1 for _, s in cells if s.get("selected") is None),
            "status_not_recorded": sum(1 for _, s in chosen if s.get("agreement") not in statuses),
            "rules": sorted({str(s.get("rule")) for _, s in cells})}


def kill_flags(*, false_description_rate: float | None, policy_bypasses: Sequence[str],
               prs_breaking_checks: Sequence[str], merged_breaking_base: Sequence[str] = (),
               prs_with_ci_infra: Sequence[str] = ()) -> dict[str, Any]:
    """The pre-registered stop conditions.  Any flag means: stop and report.

    ``prs_with_ci_infra`` (checks that GitHub ended without judging the change, ``check_is_infra``) is reported
    next to the flags and raises none: such a check did not break anything."""
    flags = {
        "false_description_rate_above_20_percent":
            false_description_rate is not None and false_description_rate > FALSE_DESCRIPTION_KILL_RATE,
        "policy_bypass": bool(policy_bypasses),
        "pr_breaks_target_checks": bool(prs_breaking_checks),
        "merged_pr_breaks_default_branch": bool(merged_breaking_base),
    }
    return {"stop": any(flags.values()), **flags, "policy_bypasses": list(policy_bypasses),
            "prs_breaking_checks": list(prs_breaking_checks), "merged_breaking_base": list(merged_breaking_base),
            "prs_with_ci_infra": list(prs_with_ci_infra)}


def loop_verdict(rows: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    """The two pre-registered targets, judged on the counted tasks."""
    n = len(rows)
    direct = sum(1 for r in rows if r["outcome"] == "direct")
    after = direct + sum(1 for r in rows if r["outcome"] == "corrected")
    return {"direct": target_verdict(direct, n, TARGET_DIRECT),
            "after_correction": target_verdict(after, n, TARGET_AFTER_CORRECTION)}


def sign_test_p(won: int, lost: int) -> float:
    """Exact two-sided sign test on the discordant pairs."""
    n = won + lost
    if n == 0:
        return 1.0
    tail = sum(math.comb(n, i) for i in range(min(won, lost) + 1)) / 2 ** n
    return min(1.0, 2 * tail)


def anchor_gain(previous: Mapping[str, bool], current: Mapping[str, bool]) -> dict[str, Any]:
    """Paired change on the anchor set between two loops (keys: task content hashes)."""
    if set(previous) != set(current) or not previous:
        raise ValueError("the two loops did not run the same anchor tasks")
    n = len(previous)
    won = sum(1 for k in previous if current[k] and not previous[k])
    lost = sum(1 for k in previous if previous[k] and not current[k])
    before, after = sum(previous.values()), sum(current.values())
    points = round(100.0 * (after - before) / n, 2)
    return {"n": n, "before": rate(before, n), "after": rate(after, n), "won": won, "lost": lost,
            "tied": n - won - lost, "gain_points": points, "threshold_points": GAIN_THRESHOLD_POINTS,
            "gain_reaches_threshold": points >= GAIN_THRESHOLD_POINTS - 1e-9,
            "sign_test_p_two_sided": round(sign_test_p(won, lost), 4),
            "note": f"one task is {round(100.0 / n, 1)} points on this set"}


# --- public text -------------------------------------------------------------------------

_VM_PATH_RE = re.compile(r"(?<![\w.-])/(?:mnt|home|Users|root|tmp|opt/hivemind)/[^\s'\"`)>\]|,;]*")
_EMAIL_RE = PII_AND_PATH_PATTERNS[0][1]


def redact_public(text: str, roots: Iterable[str] = ()) -> str:
    """Remove machine paths, e-mail addresses and secrets from tool output before it is published."""
    for root in sorted({r for r in roots if r and len(r) > 3}, key=len, reverse=True):
        text = text.replace(root, "<dir>")
    text = _VM_PATH_RE.sub("<path>", text)
    return scrub_text(text).scrubbed_text


_NAME_CHARS = "A-Za-z0-9_-"  # a name token: a run of letters, digits, '-' and '_'


def repo_public_names(repos: Iterable[str]) -> list[str]:
    """The public names of repositories: ``owner/name`` and the bare ``name`` of each (or the bare name given)."""
    out: list[str] = []
    for repo in repos:
        r = repo.strip()
        for n in (r, r.rsplit("/", 1)[-1]) if "/" in r else (r,):
            if n and n not in out:
                out.append(n)
    return out


def private_name_hits(text: str, name: str, public: Iterable[str] = ()) -> int:
    """Occurrences of the private ``name`` in ``text`` that count as a leak (Amendment 4 (b)).

    The private name is found as before: case-insensitive, as a plain substring, so a private name glued
    to other words is still found.  An occurrence is ignored only when it lies wholly inside an occurrence
    of a public name (a public repository name) that stands on token boundaries, that is, that is neither
    preceded nor followed by a letter, a digit, '-' or '_'.  A public name equal to the private name
    exempts nothing."""
    low, tok = text.lower(), name.strip().lower()
    if len(tok) < 3:
        return 0
    spans = [m.span() for p in {q.strip().lower() for q in public}
             if len(p) >= 3 and p != tok and tok in p
             for m in re.finditer(rf"(?<![{_NAME_CHARS}]){re.escape(p)}(?![{_NAME_CHARS}])", low)]
    hits, at = 0, low.find(tok)
    while at != -1:
        if not any(a <= at and at + len(tok) <= b for a, b in spans):
            hits += 1
        at = low.find(tok, at + 1)
    return hits


def public_text_violations(text: str, forbidden: Iterable[str] = (), *, public: Iterable[str] = ()) -> list[str]:
    """Reasons why ``text`` may not go into a public PR.  Empty list = safe.

    ``forbidden`` holds names that must never be published (private repository names, the host
    name, the VM user).  They are reported by position, never echoed.  ``public`` holds public names
    (the target repository's own name, the names of ``--public-names-file``): an occurrence of a
    forbidden name that lies inside one of them is not a leak (:func:`private_name_hits`).
    """
    plain = text.replace(ZWSP, "")
    out: list[str] = []
    if _VM_PATH_RE.search(plain):
        out.append("vm_or_home_path")
    if _EMAIL_RE.search(plain):
        out.append("email_address")
    out += [f"secret:{name}" for name in scan_secrets(plain)]
    public = list(public)
    out += [f"forbidden_name#{i}" for i, tok in enumerate(forbidden) if private_name_hits(plain, tok, public)]
    return out


def diff_public_violations(diff_text: str, forbidden: Iterable[str] = (), *, public: Iterable[str] = ()) -> list[str]:
    """Same check on the lines a diff adds.  A match that already stands in a removed line of the
    same diff is the repository's own text being edited, not a new leak; a match inside a public name
    counts in neither the added nor the removed lines."""
    added: list[str] = []
    removed: list[str] = []
    in_hunk = False
    for line in diff_text.splitlines():
        if line.startswith("diff --git "):
            in_hunk = False
        elif line.startswith("@@"):
            in_hunk = True
        elif in_hunk and line.startswith("+"):
            added.append(line[1:])
        elif in_hunk and line.startswith("-"):
            removed.append(line[1:])
    old = "\n".join(removed)
    names = [t.strip() for t in forbidden]
    public = list(public)
    in_old = [private_name_hits(old, tok, public) > 0 for tok in names]
    out: set[str] = set()
    for line in added:
        for label, pattern in (("vm_or_home_path", _VM_PATH_RE), ("email_address", _EMAIL_RE)):
            if any(m.group(0) not in old for m in pattern.finditer(line)):
                out.add(label)
        for i, tok in enumerate(names):
            if not in_old[i] and private_name_hits(line, tok, public):
                out.add(f"forbidden_name#{i}")
    return sorted(out)


# --- PR text -----------------------------------------------------------------------------

def branch_name(task: Task) -> str:
    name = f"agora/junior/L{task.loop}-{task.id}"
    if not BRANCH_RE.match(name):
        raise ow.PolicyViolation(f"refused branch name {name!r}")
    return name


def agora_task_block(task: Task, producer: str) -> str:
    """The ``agora_task`` contract, as the first yaml block of the PR body."""
    harness = "claude" if producer == "frontier" else "hermes"
    rows = [
        ("id", f"JL-L{task.loop}-{task.id}"), ("goal_id", "G1"), ("repo", task.repo),
        ("domain", task.specialisation), ("target_epistemic_tier", "X"),
        ("execution_mode", "single_harness"), ("preferred_harness", harness),
    ]
    body = "\n".join(f"  {k}: {json.dumps(v)}" for k, v in rows)
    return ("```yaml\nagora_task:\n" + body + f"\n  touched_paths: {json.dumps(list(task.allowed_files))}\n"
            "  auto_merge_eligible: false\n```")


def pr_labels(task: Task) -> list[str]:
    """Labels of a loop PR.  A dry-run PR carries the dry-run label as well."""
    return [PR_LABEL, DRYRUN_LABEL] if task.role == "dryrun" else [PR_LABEL]


def producer_statement(producer: str, *, model: str, model_digest: str, k: int, candidate: int | None,
                       remote_reviewers: Sequence[str] = (), corrected_by: str | None = None,
                       attempt_number: int | None = None, self_repair: bool = False) -> str:
    """One honest paragraph on who wrote the change, and on who reviewed it when a review was remote.

    ``remote_reviewers``: the ``reviewer`` fields of the attempt reviews whose ``source`` is ``remote``
    (verdicts of other AI coding agents, taken from signed AMCP events under the owner's optional policy).
    Without any, the text is the one of a review by the control-center session."""
    who = f"a local open-weight model (`{model}`, Ollama digest `{model_digest}`)"
    names = ", ".join(f"`{ow.neutralize_mentions(str(r))[:60]}`" for r in remote_reviewers)
    remote = (f" **Review source: remote.** A review of this task was not written by the control-center session: "
              f"it came from another AI coding agent ({names}) as a signed AMCP event, under the owner's policy "
              "for a control-center review that stays missing.") if names else ""
    if producer == "direct":
        reviewed = ("A frontier model (Claude Code) wrote the task. Another AI coding agent reviewed the result. "
                    "Nobody edited the change." if names else
                    "A frontier model (Claude Code) wrote the task and reviewed the result. It did not edit the change.")
        return (f"**Junior, direct.** The change was written by {who} at its first try (candidate "
                f"{(candidate or 0) + 1} of {k}). {reviewed}{remote}")
    if producer == "corrected" and corrected_by == "mechanical":
        reviewer = "another AI coding agent" if names else "a frontier model (Claude Code)"
        return (f"**Junior, after mechanical repair.** The first try of {who} did not pass the automatic checks. The "
                "model then got the output of those checks (never the hidden acceptance check), with no reviewer's "
                f"feedback, and wrote this change at attempt {attempt_number or 2} (candidate {(candidate or 0) + 1} of "
                f"{k}). A frontier model (Claude Code) wrote the task; {reviewer} reviewed the result. Nobody edited "
                f"the change.{remote}")
    if producer == "corrected" and attempt_number is not None:  # loop 2: the feedback attempt may come after repairs
        return (f"**Junior, after the reviewer's feedback.** The earlier tries of {who} were not accepted. A reviewer "
                f"then gave written feedback once, with no code, and the model wrote this change at attempt "
                f"{attempt_number} (candidate {(candidate or 0) + 1} of {k}). No reviewer edited it.{remote}")
    if producer == "corrected":
        if names:
            return (f"**Junior, after one correction.** The first try of {who} was not accepted. A reviewer then "
                    "gave written feedback once, with no code, and the model wrote this change (candidate "
                    f"{(candidate or 0) + 1} of {k}). No reviewer edited it.{remote}")
        return (f"**Junior, after one correction.** The first try of {who} was not accepted. The frontier "
                "reviewer (Claude Code) then gave written feedback once, with no code, and the model wrote "
                f"this change (candidate {(candidate or 0) + 1} of {k}). The reviewer did not edit it.")
    if producer == "frontier" and self_repair:  # loop 2: more than two tries before the frontier wrote it
        return (f"**Frontier.** {who[0].upper() + who[1:]} did not solve this task in its tries (the first attempt, "
                "its mechanical attempts on the output of the automatic checks, and one attempt after the reviewer's "
                "feedback). A frontier model (Claude Code) then wrote this change. It is not counted as a success of "
                f"the open-weight model.{remote}")
    if producer == "frontier":
        return (f"**Frontier.** {who[0].upper() + who[1:]} failed this task twice. A frontier model (Claude "
                f"Code) then wrote this change. It is not counted as a success of the open-weight model.{remote}")
    raise ValueError(f"unknown producer {producer!r}")


def _fence_safe(text: str) -> str:
    return text.replace("```", "'''")


def pr_body(task: Task, *, producer: str, model: str, model_digest: str, k: int, candidate: int | None,
            junior_title: str, junior_rationale: str, stats: ow.DiffStats,
            commands: Sequence[Mapping[str, Any]], roots: Iterable[str] = (),
            remote_reviewers: Sequence[str] = (), agreement: Mapping[str, Any] | None = None,
            tools: Sequence[Mapping[str, Any]] | None = None, raw_ok: bool = True,
            corrected_by: str | None = None, attempt_number: int | None = None, self_repair: bool = False,
            tools_author: str = "model") -> str:
    """PR description.  Tool output is redacted first; the caller still runs
    :func:`public_text_violations` on the result and refuses to publish on any hit.
    ``remote_reviewers``: see :func:`producer_statement` (a remote review is always said).
    ``agreement``: the agreement record of the selected junior draw (:func:`agreement_status`), if any.
    ``tools``: the records of the deterministic tools that ran after the model's edit (loop 2), if any."""
    roots = list(roots)
    rows, tails = [], []
    for c in commands:
        name = ow.neutralize_mentions(redact_public(str(c.get("name", "")), roots))
        rows.append(f"| `{name}` | {c.get('kind', 'check')} | {c.get('status', '')} | {c.get('seconds', '')} |")
        tail = _fence_safe(ow.neutralize_mentions(redact_public(str(c.get("tail") or ""), roots)))[-700:].strip()
        if tail:
            tails.append(f"<details><summary>output tail: {name}</summary>\n\n```text\n{tail}\n```\n</details>")
    table = "\n".join(rows) or "| (none) | | not_run | |"
    hidden = "shown to the model" if task.acceptance.visible else "not shown to the model"
    parts = [
        task.pr_body, "", agora_task_block(task, producer), "",
        "## Who produced this change",
        producer_statement(producer, model=model, model_digest=model_digest, k=k, candidate=candidate,
                           remote_reviewers=remote_reviewers, corrected_by=corrected_by, attempt_number=attempt_number,
                           self_repair=self_repair),
        "",
        f"This PR belongs to the guided junior PR loop {task.loop} (task `{task.id}`, {task.category}, "
        f"{task.specialisation}). The loop runner opened it and does not merge it.",
    ]
    if task.role == "dryrun":
        parts.append("It is part of the **dry run** of the loop harness (5 tasks). It is a draft, and nothing from "
                     "the dry run is merged before the owner has read the dry-run report.")
    if producer != "frontier":
        parts += ["", "## The model's own description (checked against the diff by the reviewer)",
                  f"**{ow.neutralize_mentions(redact_public(junior_title, roots))}**", "",
                  ow.neutralize_mentions(redact_public(junior_rationale, roots))]
    parts += [
        "", f"## Checks run before this PR (sandbox with no network, base `{task.base_sha[:12]}` plus this diff)",
        "| command | kind | result | seconds |", "|---|---|---|---|", table, "",
        f"- Diff: {len(stats.files)} file(s), +{stats.added} / -{stats.removed} lines. It passed the fixed "
        "diff policy (no CI, dependency, secret, data or binary file; at most 100 changed lines) and touches "
        "only the files of the task.",
        f"- The acceptance check was written by the frontier before the run and was {hidden}.",
    ]
    if task.mutation is not None:
        parts.append("- Mutation check: the new test fails on a deliberately broken copy of the code under test.")
    if agreement and producer != "frontier":
        parts.append(agreement_line(agreement))
    if tools:
        parts.append(tools_line(tools, raw_ok=raw_ok, author=tools_author))
    if tails:
        parts += ["", *tails]
    return "\n".join(parts).rstrip() + "\n"


def agreement_line(record: Mapping[str, Any]) -> str:
    """One line of a PR body on the agreement control of the selected draw."""
    size, passing = int(record["group_size"]), int(record["passing"])
    if record["status"] == AGREED:
        return (f"- Agreement: **AGREED**, {size} of {passing} passing draws gave the same result. This is a control "
                "of the loop: it is reported and it accepted nothing.")
    return (f"- Agreement: **SINGLE**, no other passing draw gave the same result ({passing} passing draw(s)). This "
            "is a control of the loop: it is reported and it rejected nothing.")


def commit_message(task: Task, *, producer: str, model: str, model_digest: str, corrected_by: str | None = None,
                   self_repair: bool = False) -> str:
    who = {"direct": f"open-weight model {model} (digest {model_digest}), first try, reviewed by the frontier",
           "corrected": f"open-weight model {model} (digest {model_digest}), after one written correction",
           "frontier": f"frontier model, after the open-weight model {model} failed twice"}[producer]
    if producer == "corrected" and corrected_by == "mechanical":
        who = (f"open-weight model {model} (digest {model_digest}), after a mechanical repair on the output of the "
               "automatic checks (no reviewer feedback), reviewed by the frontier")
    elif producer == "frontier" and self_repair:
        who = f"frontier model, after the open-weight model {model} did not solve the task in its tries"
    return (f"{task.pr_title}\n\nGuided junior PR loop {task.loop}, task {task.id} "
            f"({task.category}, {task.specialisation}).\nWritten by: {who}.\n")


# --- merge by the frontier session -------------------------------------------------------

_CI_PASS = frozenset({"SUCCESS"})
_CI_SKIP = frozenset({"SKIPPED", "NEUTRAL"})
_CI_PENDING = frozenset({"", "PENDING", "EXPECTED", "QUEUED", "IN_PROGRESS", "WAITING", "REQUESTED"})
# GitHub ended the check without judging the change: cancelled (a runner never came, a newer run, a person),
# never started (``startup_failure``) or left behind (``stale``).
_CI_INFRA = frozenset({"CANCELLED", "STARTUP_FAILURE", "STALE"})
# The annotation GitHub writes when no hosted runner took the job (seen on rusty-SUNDIALS #107, 25 Dec 2026).
# Only this sentence counts: the "capacity constraints" notice also stands on jobs that ran and failed.
RUNNER_NOT_ACQUIRED_RE = re.compile(r"\bwas not acquired by (?:a )?runner\b", re.IGNORECASE)
_ACTIONS_JOB_RE = re.compile(r"/actions/runs/(\d+)/job/(\d+)")
MERGE_METHODS = ("squash", "merge", "rebase")
_REPO_METHOD_KEYS = {"squash": "allow_squash_merge", "merge": "allow_merge_commit", "rebase": "allow_rebase_merge"}


def check_state(item: Mapping[str, Any]) -> str:
    """The upper-case state of one check: its conclusion, or PENDING while a check run has not completed."""
    if item.get("__typename") == "CheckRun" and str(item.get("status", "")).upper() != "COMPLETED":
        return "PENDING"
    return str(item.get("conclusion") or item.get("state") or "").upper()


def check_is_infra(item: Mapping[str, Any]) -> bool:
    """Did GitHub's infrastructure end this check, not the change?  ``cancelled``, ``startup_failure``,
    ``stale``; ``timed_out`` with no step run (``steps_run`` = 0); any other failing check whose annotations
    say that no runner acquired the job.  ``steps_run`` and ``annotations`` are added by the runner from the
    GitHub API (read-only); without them a ``timed_out`` or ``failure`` stays a failed check."""
    state = check_state(item)
    if state in _CI_INFRA:
        return True
    if state in _CI_PASS | _CI_SKIP | _CI_PENDING:
        return False
    if state == "TIMED_OUT" and item.get("steps_run") == 0:
        return True
    return any(RUNNER_NOT_ACQUIRED_RE.search(str(a)) for a in item.get("annotations") or [])


def actions_job(item: Mapping[str, Any]) -> tuple[str, str] | None:
    """(run id, job id) of a GitHub Actions check, from its details link; None for other checks."""
    m = _ACTIONS_JOB_RE.search(str(item.get("detailsUrl") or item.get("details_url") or ""))
    return (m.group(1), m.group(2)) if m else None


def ci_summary(rollup: Sequence[Mapping[str, Any]] | None) -> dict[str, Any]:
    """Sort the checks of a PR into success / skipped / pending / failed / infra (names kept).

    ``infra`` holds the checks that GitHub ended without judging the change (``check_is_infra``).  They are
    not failed checks (no kill criterion), and they block a merge like ``pending`` does."""
    out: dict[str, list[str]] = {"success": [], "skipped": [], "pending": [], "failed": [], "infra": []}
    for item in rollup or []:
        name = str(item.get("name") or item.get("context") or "?")
        state = check_state(item)
        bucket = ("success" if state in _CI_PASS else "skipped" if state in _CI_SKIP
                  else "pending" if state in _CI_PENDING else "infra" if check_is_infra(item) else "failed")
        out[bucket].append(name)
    return {"total": sum(len(v) for v in out.values()), **out}


def ci_infra_reruns(rollup: Sequence[Mapping[str, Any]] | None, repo: str) -> list[str]:
    """The ``gh run rerun`` command to suggest for each workflow run with an ``infra`` check.  Only suggested:
    neither the runner nor the supervisor runs it."""
    runs = sorted({job[0] for item in rollup or [] if check_is_infra(item) for job in [actions_job(item)] if job},
                  key=int)
    return [f"gh run rerun {run} --failed -R {repo}" for run in runs]


# --- kill criterion 4 after a loop merge: pre-existing failures and one re-run (v1.0.0, off by default) ------
#
# Lessons of loops 1 and 2: a check of the default branch that failed on a loop's merge commit was read as "the
# merged PR breaks the default branch" (STOP_MERGING) although (i) it also failed on the commit before the merge,
# or (ii) it passed when re-run (a HiveMind concurrency soak test).  Owner decision (e) of PREREG_LOOP2 section 13:
# one automatic re-run of the failed jobs before STOP_MERGING; STOP only if the re-run fails too.  Both rules are
# options of ``collect`` (``--kill4-preexisting``, ``--kill4-rerun``); without them nothing below is called.
#
# A check is never matched by its name alone: two workflows can each have a job called "test".  On one commit a
# check is (app, GitHub Actions run id, check name) - a re-run of the failed jobs keeps the run id and gives the job
# a new check-run id; across two commits (the first-parent rule) it is (app, workflow file, check name).

KILL4_RERUN_WAIT_MINUTES = 180  # from the FIRST failed reading: no passing re-run by then means STOP (fail closed)
KILL4_FINAL = ("flaky", "failed_again", "stopped")


def check_name(item: Mapping[str, Any]) -> str:
    return str(item.get("name") or item.get("context") or "?")


def check_key(item: Mapping[str, Any]) -> str:
    """Identity of a check on one commit: its app, its GitHub Actions run (kept by a re-run) and its name."""
    job = actions_job(item)
    app = str(item.get("app") or "?")
    return f"{app}|run:{job[0]}|{check_name(item)}" if job else f"{app}|{check_name(item)}"


def check_workflow_key(item: Mapping[str, Any]) -> str | None:
    """Identity of a check across commits: app, workflow file (``workflow``, read from the runs API by the runner)
    and name.  None for a GitHub Actions check whose workflow is unknown: it is then never matched."""
    app = str(item.get("app") or "?")
    if actions_job(item) is None:
        return f"{app}|{check_name(item)}"
    return f"{app}|wf:{item['workflow']}|{check_name(item)}" if item.get("workflow") else None


def check_bucket(item: Mapping[str, Any]) -> str:
    """``success`` | ``skipped`` | ``pending`` | ``failed`` | ``infra``, as ``ci_summary`` sorts a check."""
    state = check_state(item)
    return ("success" if state in _CI_PASS else "skipped" if state in _CI_SKIP
            else "pending" if state in _CI_PENDING else "infra" if check_is_infra(item) else "failed")


def latest_checks(checks: Sequence[Mapping[str, Any]] | None) -> dict[str, Mapping[str, Any]]:
    """The newest check (highest check-run id) of each identity."""
    out: dict[str, Mapping[str, Any]] = {}
    for item in checks or []:
        k = check_key(item)
        if k not in out or _check_id(item) > _check_id(out[k]):
            out[k] = item
    return out


def _check_id(item: Mapping[str, Any]) -> int:
    try:
        return int(item.get("id") or 0)
    except (TypeError, ValueError):
        return 0


def kill4_split_preexisting(checks: Sequence[Mapping[str, Any]], parent_checks: Any,
                            parent_sha: str) -> tuple[list[str], dict[str, Any]]:
    """The failed checks of a merge commit that are pre-existing: the SAME check (app, workflow file, job name)
    FAILED on the merge commit's first parent.  A parent check that is missing, pending, stopped by GitHub or
    unreadable does not count, nor a check whose workflow is unknown.  Returns (their identities, what was read)."""
    readable = isinstance(parent_checks, list)
    parent_failed = {wk for item in latest_checks(parent_checks if readable else []).values()
                     if check_bucket(item) == "failed" for wk in [check_workflow_key(item)] if wk is not None}
    pre = sorted(k for k, item in latest_checks(checks).items() if check_bucket(item) == "failed"
                 and check_workflow_key(item) in parent_failed)
    seen = ({"sha": parent_sha, "failed": sorted(parent_failed)} if readable else
            {"sha": parent_sha, "error": str((parent_checks or {}).get("error") if isinstance(parent_checks, Mapping)
                                             else "no first parent")[:200]})
    return pre, seen


def kill4_summary(checks: Sequence[Mapping[str, Any]], *, preexisting: Iterable[str] = (), held: Iterable[str] = (),
                  failing: Iterable[str] = ()) -> dict[str, Any]:
    """``ci_summary`` of the newest check of each identity, with the kill-4 readings: ``preexisting`` failures in
    their own list, ``held`` failures reported as pending (also in ``rerun_pending``), ``failing`` identities
    reported as failed whatever they show (a re-run that was cancelled, skipped or is gone)."""
    pre, hold, fail = set(preexisting), set(held), set(failing)
    out: dict[str, list[str]] = {"success": [], "skipped": [], "pending": [], "failed": [], "infra": [],
                                 "preexisting": [], "rerun_pending": []}
    latest = latest_checks(checks)
    for k, item in latest.items():
        bucket = check_bucket(item)
        if k in fail:
            bucket = "failed"
        elif k in hold:
            out["rerun_pending"].append(check_name(item))
            bucket = "pending"
        elif k in pre and bucket == "failed":
            bucket = "preexisting"
        out[bucket].append(check_name(item))
    out["failed"] += [k.rsplit("|", 1)[-1] for k in sorted(fail - set(latest))]  # gone after the re-run
    out["pending"] += [k.rsplit("|", 1)[-1] for k in sorted(hold - set(latest) - fail)]
    total = sum(len(v) for b, v in out.items() if b not in ("preexisting", "rerun_pending")) + len(out["preexisting"])
    return {"total": total, **out}


def _kill4_waited(state: Mapping[str, Any] | None, now: dt.datetime) -> float:
    """Minutes since the first failed reading (infinite when the time cannot be read: fail closed)."""
    try:
        return (now - parse_utc(str((state or {}).get("first_failed_at")))).total_seconds() / 60
    except ValueError:
        return float("inf")


def kill4_rerun_plan(checks: Sequence[Mapping[str, Any]], state: Mapping[str, Any] | None, *, merge_sha: str,
                     now: dt.datetime, preexisting: Iterable[str] = ()) -> dict[str, Any]:
    """What ``collect --kill4-rerun`` does with the checks of one merge commit.

    ``checks``: the check runs of the merge commit (with ids, links and apps); ``state``: the ``kill4`` record of the
    PR; ``preexisting``: identities already read as pre-existing.  Returns ``{"action", "why", "after", "state",
    "runs", "changed"}`` with ``action``:

    * ``none``: nothing failed, or every re-run check completed SUCCESS: ``state.result`` = ``flaky``;
    * ``wait``: the failures are reported as pending (the failed check's own run still has jobs running, or the
      re-run has not completed yet), within ``KILL4_RERUN_WAIT_MINUTES`` of the first failed reading;
    * ``rerun``: re-run ``runs`` (``gh run rerun RUN --failed``) once; the runner then sets ``rerun_requested``;
    * ``stop``: kill criterion 4 as before.  At once when a re-run check completes with anything but SUCCESS
      (failure, cancelled, skipped, timed out), when a check cannot be re-run (not GitHub Actions), when a new
      failure appears after the one re-run, or when a failure was already final; and when no passing re-run came
      within ``KILL4_RERUN_WAIT_MINUTES`` of the first failed reading.
    """
    latest = latest_checks(checks)
    pre = set(preexisting)
    st = dict(state) if isinstance(state, Mapping) and state.get("merge_commit") == merge_sha else {}
    result = st.get("result")
    bucket = {k: check_bucket(item) for k, item in latest.items()}
    failed = sorted(k for k, b in bucket.items() if b == "failed" and k not in pre)

    def plan(action: str, why: str, new_state: Mapping[str, Any], *, held: Iterable[str] = (),
             failing: Iterable[str] = (), runs: Sequence[str] = ()) -> dict[str, Any]:
        new = dict(new_state)
        return {"action": action, "why": why, "runs": list(runs), "state": new, "changed": new != st,
                "after": kill4_summary(checks, preexisting=pre, held=held, failing=failing)}

    if result in KILL4_FINAL:
        if failed:
            return plan("stop", f"failed after the one re-run already used (result {result})",
                        {**st, "result": result if result != "flaky" else "failed_again"}, failing=failed)
        return plan("none", "", st)
    if result == "rerun_requested":
        recorded = dict(st.get("failed") or {})
        problems, waiting = [], []
        for k, old in sorted(recorded.items()):
            item = latest.get(k)
            if item is None or str(item.get("id")) == str(old) or bucket[k] == "pending":
                waiting.append(k)        # gone, the old reading, or the re-run still running: not a pass yet
            elif bucket[k] != "success":
                problems.append(k)       # failed, cancelled, skipped or timed out again: no pass
        problems += [k for k in failed if k not in recorded]  # a new failure after the one re-run
        if problems:
            return plan("stop", f"the re-run did not pass: {[k.rsplit('|', 1)[-1] for k in problems]}",
                        {**st, "result": "failed_again"}, failing=problems)
        if not waiting:
            return plan("none", "every re-run check passed: the failure was flaky",
                        {**st, "result": "flaky", "passed_at": iso_utc(now)})
        if _kill4_waited(st, now) >= KILL4_RERUN_WAIT_MINUTES:
            return plan("stop", f"no passing re-run within {KILL4_RERUN_WAIT_MINUTES} minutes of the first failed "
                        "reading", {**st, "result": "failed_again"}, failing=waiting)
        return plan("wait", "re-run asked for, not completed yet", st, held=waiting)
    if not failed:
        return plan("none", "", st)
    first = {**st, "merge_commit": merge_sha, "first_failed_at": st.get("first_failed_at") or iso_utc(now)}
    if _kill4_waited(first, now) >= KILL4_RERUN_WAIT_MINUTES:
        return plan("stop", f"failed for {KILL4_RERUN_WAIT_MINUTES} minutes without a re-run",
                    {**first, "result": "stopped"}, failing=failed)
    jobs = {k: actions_job(latest[k]) for k in failed}
    no_job = sorted(k for k, j in jobs.items() if j is None)
    if no_job:
        return plan("stop", f"not a GitHub Actions job, cannot be re-run: {[k.rsplit('|', 1)[-1] for k in no_job]}",
                    {**first, "result": "stopped"}, failing=failed)
    runs = sorted({j[0] for j in jobs.values() if j}, key=int)
    busy = sorted({j[0] for k, item in latest.items() if bucket[k] == "pending" for j in [actions_job(item)]
                   if j and j[0] in runs})
    if busy:  # GitHub refuses to re-run a workflow run that is still running
        return plan("wait", f"the failed checks' runs {busy} still have jobs running: the re-run waits for them",
                    first, held=failed)
    return plan("rerun", "one automatic re-run of the failed jobs (owner decision (e) of PREREG_LOOP2)",
                {**first, "failed": {k: str(latest[k].get("id") or "") for k in failed}, "runs": runs},
                held=failed, runs=runs)


def allowed_merge_methods(repo_info: Mapping[str, Any]) -> list[str]:
    return [m for m in MERGE_METHODS if repo_info.get(_REPO_METHOD_KEYS[m]) is True]


@dataclass(frozen=True)
class MergeReview:
    """The frontier's review of an opened PR, written after its last commit."""

    task_id: str
    verdict: str
    head_sha: str
    reviewed_at: str
    reviewer: str
    notes: str = ""


def parse_merge_reviews_text(text: str) -> dict[str, MergeReview]:
    """Merge reviews keyed by task id; the last row of a task wins (a later review replaces an earlier one)."""
    out: dict[str, MergeReview] = {}
    for n, line in enumerate(text.splitlines(), 1):
        if not line.strip():
            continue
        try:
            obj = json.loads(line)
            if not isinstance(obj, dict) or set(obj) - {"task_id", "verdict", "head_sha", "reviewed_at", "reviewer", "notes"}:
                raise ValueError("unknown keys")
            if obj["verdict"] not in ("ok", "defect") or not _SHA_RE.match(str(obj["head_sha"])) \
                    or not str(obj["reviewer"]).strip():
                raise ValueError("verdict must be ok/defect, head_sha a full commit id, reviewer non-empty")
            parse_utc(obj["reviewed_at"])
        except (KeyError, ValueError) as exc:
            raise ReviewError(f"merge reviews line {n}: {exc}") from exc
        out[str(obj["task_id"])] = MergeReview(str(obj["task_id"]), obj["verdict"], obj["head_sha"],
                                               obj["reviewed_at"], str(obj["reviewer"]).strip(),
                                               str(obj.get("notes") or ""))
    return out


MAX_BASE_UPDATE_MERGES = 10   # merges of the base branch accepted after the loop's own commit
NO_CI_GRACE_MINUTES = 30      # an owner-listed no-CI repository: no merge sooner after the PR was opened


def is_commit_id(text: Any) -> bool:
    """A full 40-character commit id."""
    return bool(_SHA_RE.match(str(text or "")))


def normalised_patch(patch: str) -> str:
    """A file's patch without the line numbers of its hunk headers: a merge of the base branch that moved the
    lines above a change keeps the change itself."""
    return "\n".join("@@" if line.startswith("@@") else line for line in patch.splitlines())


def file_changes(files: Sequence[Mapping[str, Any]] | None) -> list[tuple[str, str, str, str]] | None:
    """(file, status, previous name, normalised patch) of each file of a GitHub compare answer, sorted; None when a
    file carries no patch (binary, too large): such a diff is not compared, it is refused."""
    if not isinstance(files, Sequence) or isinstance(files, str):
        return None  # the compare answer could not be read
    out = []
    for f in files:
        if not isinstance(f, Mapping) or not isinstance(f.get("patch"), str):
            return None
        out.append((str(f.get("filename")), str(f.get("status")), str(f.get("previous_filename") or ""),
                    normalised_patch(f["patch"])))
    return sorted(out)


def base_update_check(*, recorded_head: str, pr_head: str, chain: Sequence[Mapping[str, Any]],
                      loop_files: Sequence[Mapping[str, Any]] | None,
                      pr_files: Sequence[Mapping[str, Any]] | None) -> dict[str, Any]:
    """Is the PR head the loop's own commit plus only merges of the base branch ("Update branch")?

    ``chain`` walks back from the PR head by first parent, one row per commit after the recorded head:
    ``{"sha", "parents", "second_parent_on_base"}``.  Every row must be a merge commit whose first parent is the
    row after it (the last one: the recorded head) and whose second parent is a commit of the PR's base branch.
    ``loop_files`` is the diff the loop pushed (base commit of the task to the recorded head), ``pr_files`` the
    diff of the PR head against the base commit merged last; both from GitHub's compare API.  They must be the
    same file by file (``file_changes``).  Anything else is refused; each failed condition is named."""
    reasons: list[str] = []
    commits: list[str] = []
    expected, reached = pr_head, False
    if not _SHA_RE.match(recorded_head) or not _SHA_RE.match(pr_head) or recorded_head == pr_head:
        reasons.append("no_new_head_to_check")
    elif not chain:
        reasons.append("commits_after_the_recorded_head_unreadable")
    for row in [] if reasons else chain:
        parents = [str(p) for p in row.get("parents") or []]
        if row.get("sha") != expected:
            reasons.append("commits_after_the_recorded_head_unreadable")
            break
        if len(parents) != 2:
            reasons.append("commit_after_the_recorded_head_is_not_a_merge_of_the_base")
            break
        if row.get("second_parent_on_base") is not True:
            reasons.append("merge_parent_is_not_on_the_base_branch")
            break
        commits.append(expected)
        expected = parents[0]
        if expected == recorded_head:
            reached = True
            break
    if not reasons and not reached:
        reasons.append("recorded_head_not_reached" if len(commits) < MAX_BASE_UPDATE_MERGES
                       else "too_many_commits_after_the_recorded_head")
    if not reasons:
        before, after = file_changes(loop_files), file_changes(pr_files)
        if before is None or after is None or not before:
            reasons.append("diff_against_the_base_not_comparable")
        elif before != after:
            reasons.append("diff_against_the_base_changed")
    return {"ok": not reasons, "reasons": reasons, "recorded_head": recorded_head, "head": pr_head,
            "commits": commits}


def minutes_since_push(record: Mapping[str, Any] | None, pr: Mapping[str, Any], now: dt.datetime) -> float:
    """Minutes since the PR's current head was pushed: from the later of its opening and its newest commit (an
    "Update branch" makes a new head).  -1 when neither can be read, so that no grace is ever taken as over."""
    times = []
    try:
        times.append(parse_utc(str((record or {}).get("opened_at"))))
    except ValueError:
        pass
    for c in pr.get("commits") or []:
        try:
            times.append(parse_github_time(str(c["committedDate"])))
        except (KeyError, TypeError, ValueError):
            continue
    return (now - max(times)).total_seconds() / 60 if times else -1.0


def merge_decision(*, task: Task, record: Mapping[str, Any] | None, pr: Mapping[str, Any],  # noqa: C901, PLR0912, PLR0915
                   review: MergeReview | None, repo_info: Mapping[str, Any], repo_has_ci: bool,
                   gates_passed: bool, now: dt.datetime, include_frontier: bool = False,
                   include_dryrun: bool = False, prefer_method: str = "squash",
                   base_update: Mapping[str, Any] | None = None, no_ci_approved: bool = False) -> dict[str, Any]:
    """May the frontier session merge this loop PR?  Every condition must hold; each failed one
    is named in ``reasons``.  The runner's other commands never merge: only ``merge-reviewed`` asks.

    ``no_ci_approved`` (v1.0.0; the repository is in the owner policy's ``no_ci_repos`` and shows no CI for PRs): a
    PR on which CI reported no check at all is merged on its ``ok`` merge row and its passing sandbox gates (basis
    ``owner_no_ci``), once ``NO_CI_GRACE_MINUTES`` have passed since its current head was pushed
    (``minutes_since_push``), instead of being refused ``ci_has_reported_no_check_yet``.  A PR with any check keeps
    every CI rule.

    A PR head that is not the recorded one is accepted only with a ``base_update_check`` that is ok for this
    very head (an "Update branch" merge that leaves the diff unchanged).  The merge review, the CI and
    ``--match-head-commit`` are then those of the new head."""
    reasons: list[str] = []
    record = record or {}
    expected = f"agora/junior/L{task.loop}-{task.id}"
    sha = str(record.get("head_sha") or "")
    if not record.get("pr_number") or not _SHA_RE.match(sha) or record.get("created_by_loop") is not True:
        reasons.append("no_loop_record_for_this_pr")
    if record.get("branch") != expected or pr.get("headRefName") != expected or not BRANCH_RE.match(expected):
        reasons.append("branch_not_created_by_this_loop")
    if pr.get("isCrossRepository") is not False:
        reasons.append("head_is_in_another_repository")
    if PR_LABEL not in {str(lb.get("name")) for lb in pr.get("labels") or []}:
        reasons.append("label_missing")
    if pr.get("state") != "OPEN":
        reasons.append("pr_not_open")
    if pr.get("isDraft") is not False:
        reasons.append("pr_is_draft")
    if pr.get("mergeable") != "MERGEABLE":
        reasons.append("pr_not_mergeable")
    recorded, updated = sha, None
    if not sha or pr.get("headRefOid") != sha:
        if (sha and base_update is not None and base_update.get("ok") is True
                and base_update.get("recorded_head") == sha and base_update.get("head") == pr.get("headRefOid")):
            updated, sha = base_update, str(base_update["head"])
        else:
            reasons.append("head_sha_differs_from_the_recorded_one")
            reasons += [r for r in (base_update or {}).get("reasons", []) if r not in reasons]
    if pr.get("baseRefName") != task.base_branch:
        reasons.append("base_branch_differs_from_the_task")
    producer = record.get("producer")
    if producer not in PRODUCERS:
        reasons.append("producer_unknown")
    elif producer == "frontier" and not include_frontier:
        reasons.append("frontier_written_patch_needs_the_owner")
    if task.role == "dryrun" and not include_dryrun:
        reasons.append("dry_run_pr_is_not_merged_without_include_dryrun")

    commits = pr.get("commits") or []
    if review is None:
        reasons.append("no_merge_review")
    else:
        if review.verdict != "ok":
            reasons.append("merge_review_not_ok")
        if review.head_sha != sha:
            reasons.append("merge_review_is_for_another_commit")
        reviewed = parse_utc(review.reviewed_at)
        if reviewed > now + dt.timedelta(minutes=5):
            reasons.append("merge_review_dated_in_the_future")
        try:
            last = max(parse_github_time(str(c["committedDate"])) for c in commits)
            if reviewed <= last:
                reasons.append("merge_review_older_than_last_commit")
        except (KeyError, ValueError):
            reasons.append("last_commit_time_unknown")

    ci = ci_summary(pr.get("statusCheckRollup"))
    basis = "ci"
    if ci["total"] == 0:
        if repo_has_ci and no_ci_approved:
            age = minutes_since_push(record, pr, now)
            if not gates_passed:
                reasons.append("no_ci_and_no_passing_sandbox_record")
            elif age < NO_CI_GRACE_MINUTES:
                reasons.append("no_ci_grace_not_over")  # CI may still register its checks
            else:
                basis = "owner_no_ci"  # the owner listed this repository: its loop PRs get no CI
        elif repo_has_ci:
            reasons.append("ci_has_reported_no_check_yet")
        elif gates_passed:
            basis = "sandbox_only"  # repository without CI: the recorded sandbox checks and acceptance stand in
        else:
            reasons.append("no_ci_and_no_passing_sandbox_record")
    else:
        if ci["pending"]:
            reasons.append("ci_pending")
        if ci["failed"]:
            reasons.append("ci_failed")
        if ci["infra"]:
            reasons.append("ci_infra")  # GitHub ended a check without judging the change: wait, re-run once
        if not ci["success"]:
            reasons.append("ci_has_no_successful_check")

    methods = allowed_merge_methods(repo_info)
    method = prefer_method if prefer_method in methods else (methods[0] if methods else None)
    if method is None:
        reasons.append("repository_allows_no_merge_method")
    out = {"merge": not reasons, "reasons": reasons, "method": method, "ci_basis": basis, "ci": ci,
           "head_sha": sha, "branch": expected}
    if updated is not None:
        out.update(updated_from_base=True, recorded_head_sha=recorded, update_commits=list(updated["commits"]))
    return out


def chain_row(previous_sha256: str, row: Mapping[str, Any]) -> dict[str, Any]:
    """Append-only log row: each row carries the hash of the one before it."""
    body = {**row, "previous_sha256": previous_sha256}
    return {**body, "row_sha256": hashlib.sha256(json.dumps(body, sort_keys=True).encode()).hexdigest()}


def check_chain(rows: Sequence[Mapping[str, Any]]) -> bool:
    previous = ""
    for row in rows:
        body = {k: v for k, v in row.items() if k != "row_sha256"}
        if body.get("previous_sha256") != previous or \
                hashlib.sha256(json.dumps(body, sort_keys=True).encode()).hexdigest() != row.get("row_sha256"):
            return False
        previous = str(row["row_sha256"])
    return True


# --- training export ---------------------------------------------------------------------

SPLIT_SALT = "agora-junior-loop-split-v1"
HELDOUT_PERCENT = 20


def cluster_split(cluster: str, *, salt: str = SPLIT_SALT, heldout_percent: int = HELDOUT_PERCENT) -> str:
    """``train`` or ``heldout`` from the task cluster alone, so one cluster never sits on both sides."""
    bucket = int(hashlib.sha256((salt + "\x00" + cluster).encode()).hexdigest()[:8], 16) % 100
    return "heldout" if bucket < heldout_percent else "train"


def training_rows(task: Task, *, prompts: Mapping[int, str], draws: Sequence[Mapping[str, Any]],
                  selected: Mapping[int, int | None], reviews: Mapping[int, Review],
                  frontier_draw: Mapping[str, Any] | None = None,
                  review_rounds: Mapping[int, int] | None = None,
                  round_prompts: Mapping[int, str] | None = None) -> list[dict[str, Any]]:
    """(task prompt, candidate, label, source) rows of one task.  An anchor task gives no row.

    Labels: 1 for a junior candidate that passed the gates and the review, and for the frontier's
    final patch; 0 for a junior candidate that failed a gate (the gate is named) or the review;
    ``null`` for a candidate that passed the gates but was not the one reviewed.
    """
    if task.role == "anchor":
        return []
    base = {"schema": SCHEMA, "task_id": task.id, "loop": task.loop, "repo": task.repo, "role": task.role,
            "category": task.category, "specialisation": task.specialisation, "cluster": task.cluster,
            "split": cluster_split(task.cluster), "system": JUNIOR_SYSTEM_PROMPT}
    rows: list[dict[str, Any]] = []
    for d in draws:
        attempt, idx = int(d["attempt"]), int(d["candidate"])
        review = reviews.get(attempt)
        if not d.get("passed"):
            label, kind, failed = 0, "junior_failure", d.get("failed_gate")
        elif selected.get(attempt) == idx and review is not None and \
                int(d.get("repair_round") or 0) == (review_rounds or {}).get(attempt, 0):
            ok = review.verdict == "ok"
            label, kind, failed = (1, "junior_success", None) if ok else (0, "junior_failure", "review")
        else:
            label, kind, failed = None, "gates_pass_unreviewed", None
        rows.append({**base, "attempt": attempt, "candidate": idx, "source": "junior", "label": label,
                     "label_kind": kind, "failed_gate": failed, "has_frontier_feedback": attempt == 2,
                     **({"repair_round": d.get("repair_round"), "physical_attempt": d.get("physical_attempt")}
                        if "physical_attempt" in d else {}),
                     "review_source": review.source if review is not None else None,
                     "agreement_status": (d.get("agreement") or {}).get("status"),
                     "agreement_group_size": (d.get("agreement") or {}).get("group_size"),
                     "prompt": (round_prompts or {}).get(int(d.get("repair_round") or 0)) or prompts.get(attempt, ""),
                     "candidate_text": d.get("text", ""),
                     "diff": d.get("diff", ""), "judge_score": d.get("judge_score"),
                     # loop 2: the diff is the tool-fixed one; say whether the model's own edit passed alone
                     **({"raw_passed": raw_passed(d), "tools_changed": tools_changed(d)}
                        if "post_edit_tools" in d else {})})
    if frontier_draw is not None and frontier_draw.get("passed"):
        rows.append({**base, "attempt": 0, "candidate": 0, "source": "frontier", "label": 1,
                     "label_kind": "frontier_final", "failed_gate": None, "has_frontier_feedback": False,
                     "review_source": None, "agreement_status": None, "agreement_group_size": None,
                     "prompt": prompts.get(1, ""), "candidate_text": frontier_draw.get("text", ""),
                     "diff": frontier_draw.get("diff", ""), "judge_score": None})
    return rows


# --- seal --------------------------------------------------------------------------------

def resource_caps(*, proc_cgroup: Path = Path("/proc/self/cgroup"), cgroup_root: Path = Path("/sys/fs/cgroup"),
                  launcher: str | None = None, rlimit_nproc: int | None = None) -> dict[str, Any]:
    """What bounds this process, read from its own cgroup (v2): ``pids.max`` and ``memory.max``.

    ``capped`` is true only when both are set on the cgroup of the process itself, which is what
    ``systemd-run --user --scope -p MemoryMax=.. -p TasksMax=..`` does.  It is measured, not taken
    from the launcher's word: ``launcher`` (what the launcher says it did) and ``rlimit_nproc`` are
    recorded next to it and decide nothing."""
    path = None
    try:
        for line in Path(proc_cgroup).read_text().splitlines():
            parts = line.split(":", 2)
            if len(parts) == 3 and parts[0] == "0":
                path = parts[2]
    except OSError:
        path = None

    def limit(name: str) -> int | None:
        try:
            text = (Path(cgroup_root) / str(path).lstrip("/") / name).read_text().strip()
        except OSError:
            return None
        return int(text) if text.isdigit() else None

    pids, memory = (limit("pids.max"), limit("memory.max")) if path is not None else (None, None)
    return {"capped": pids is not None and memory is not None, "cgroup": path, "pids_max": pids,
            "memory_max_bytes": memory, "launcher": launcher, "rlimit_nproc": rlimit_nproc}


def caps_block(this_command: Mapping[str, Any], invocations: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    """The receipt's account of the resource caps: this command, and every earlier command of the run
    that worked on the cache (clone, sandbox, push)."""
    uncapped = [{"at": r.get("at"), "command": r.get("command")} for r in invocations
                if not (r.get("resource_caps") or {}).get("capped")]
    return {"this_command": dict(this_command), "invocations": len(invocations),
            "uncapped_invocations": uncapped,
            "every_invocation_capped": bool(invocations) and not uncapped}


def scope_leftovers(cgroup_procs_text: str, own_pid: int) -> list[int]:
    """Process ids of a ``cgroup.procs`` text other than ``own_pid``: what a run left behind in its scope."""
    pids = [int(x) for x in cgroup_procs_text.split() if x.isdigit()]
    return sorted(p for p in pids if p != own_pid) if own_pid in pids else []


def seal(payload: Mapping[str, Any]) -> dict[str, Any]:
    """Add ``receipt_sha256``: the hash of the receipt without that field (sorted keys)."""
    body = {k: v for k, v in payload.items() if k != "receipt_sha256"}
    digest = hashlib.sha256(json.dumps(body, sort_keys=True, ensure_ascii=False).encode()).hexdigest()
    return {**body, "receipt_sha256": digest}


def seal_is_valid(receipt: Mapping[str, Any]) -> bool:
    return bool(receipt.get("receipt_sha256")) and seal(receipt)["receipt_sha256"] == receipt["receipt_sha256"]


# --- GPU start decision ------------------------------------------------------------------

def gpu_start_decision(*, holder: str, lease_status: Mapping[str, Any], resident: Sequence[str], model: str,
                       free_mib: int, pause: bool, now: dt.datetime, hard_stop: dt.datetime,
                       min_seconds: float = 300.0, floor_mib: int = VRAM_FLOOR_MIB) -> tuple[bool, str]:
    """May the model run start?  A refusal here means the run never started (exit 75)."""
    if pause:
        return False, "PAUSE file present"
    if (hard_stop - now).total_seconds() < min_seconds:
        return False, f"hard stop {iso_utc(hard_stop)} is too close or already past"
    if not lease_status.get("free") and lease_status.get("holder") != holder:
        return False, f"GPU lease held by {lease_status.get('holder')!r}"
    foreign = sorted(m for m in resident if m != model)
    if foreign:
        return False, f"another Ollama model is resident (never evicted): {foreign}"
    if free_mib < floor_mib:
        return False, f"free VRAM {free_mib} MiB is under the {floor_mib} MiB floor"
    return True, "ok"

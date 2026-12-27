#!/usr/bin/env python3
"""Solution B: a GitHub PR loop for sessions that cannot reach AMCP (Kafka or the GCS events prefix).

One tracking issue per task carries the 7 stages as a checklist and one label ``agora:stage/<stage>``. Each stage is a PR
(or a commit on the task PR) whose body holds the ``agora_task`` block plus ``agora_stage``, ``stage_owner`` and
``previous_stage``.

  agora_pr_loop.py body   --task-id ID --repo OWNER/NAME --goal G4 --stage design --owner claude [--previous URL] [--producer claude]
  agora_pr_loop.py check  --pr-body FILE [--producer claude]          (offline; exit 0 ok, 1 rule broken, 2 unreadable)
  agora_pr_loop.py issue  --task-id ID --repo OWNER/NAME              (find or create the tracking issue; prints its number)
  agora_pr_loop.py advance --task-id ID --repo OWNER/NAME --stage S --owner O --ref '#12'

Rules: review and verification are done by another harness than the one that implemented; the test stage quotes real
test output; the verification stage quotes receipt hashes; the owner merges (auto_merge_eligible stays false).
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any, Callable

import yaml

from agora_control.loops.pr_swarm_loop import parse_pr_task_contract

STAGES = ("demande", "design", "architecture", "implementation", "review", "test", "verification")
OWNERS = ("claude", "agy", "owner")
LOOP_LABEL = "agora:loop"
TITLE = "[agora-loop] {task_id}"
LINE_RE = re.compile(r"^- \[( |x)\] (\w+)(?: — (.+?) \(stage_owner: (\w+)\))?\s*$")
TEST_OUTPUT_RE = re.compile(r"```[^\n]*\n(?:(?!```).)*?\b\d+ (?:passed|failed)\b(?:(?!```).)*?```", re.DOTALL)
HASH_RE = re.compile(r"\b[0-9a-f]{64}\b")
_YAML_BLOCK_RE = re.compile(r"```yaml\s*\n(.*?)\n```", flags=re.DOTALL)

Runner = Callable[..., subprocess.CompletedProcess]
run: Runner = subprocess.run  # replaced in tests: no network there


def stage_label(stage: str) -> str:
    return f"agora:stage/{stage}"


def render_body(*, task_id: str, repo: str, goal: str, stage: str, owner: str, previous: str = "", producer: str = "",
                touched: list[str] | None = None) -> str:
    """A PR body whose FIRST yaml fence is the contract (loop plan reads the first fence only)."""
    if stage not in STAGES or owner not in OWNERS:
        raise ValueError(f"stage must be one of {STAGES}, owner one of {OWNERS}")
    task: dict[str, Any] = {
        "id": f"{task_id}-{stage}", "goal_id": goal, "repo": repo, "domain": "general_code", "target_epistemic_tier": "B",
        "execution_mode": "single_harness", "preferred_harness": owner if owner != "owner" else "auto",
        "touched_paths": list(touched or []), "auto_merge_eligible": False,
        "agora_stage": stage, "stage_owner": owner, "previous_stage": previous,
    }
    if producer:
        task["producer"] = producer
    block = yaml.safe_dump({"agora_task": task}, sort_keys=False, allow_unicode=True).strip()
    extra = {
        "test": "## Test output\n\nPaste the real output of the test command here, in a code block (for example the `N passed` line).\n",
        "verification": "## Receipts checked\n\nList the sha256 of every receipt you checked, and say how you checked it.\n",
        "review": "## Review\n\nFindings, each with file and line. Say what you did not check.\n",
    }.get(stage, "")
    prev = f"Previous stage: {previous}\n" if previous else ""
    return f"## Agora PR loop: {task_id}, stage {stage}\n\n```yaml\n{block}\n```\n\n{prev}\n{extra}\nThe owner merges.\n"


def stage_fields(body: str) -> dict[str, Any]:
    m = _YAML_BLOCK_RE.search(body)
    parsed = yaml.safe_load(m.group(1) if m else body)
    task = parsed.get("agora_task") if isinstance(parsed, dict) else None
    if not isinstance(task, dict):
        raise ValueError("no agora_task block")
    return task


def check_body(body: str, *, producer: str = "") -> list[str]:
    """Offline rule check of one stage PR body. Returns the list of broken rules (empty = ok)."""
    parse_pr_task_contract(body)  # same parser as `agora-ctl loop plan`; raises on a broken contract
    task = stage_fields(body)
    stage, owner = str(task.get("agora_stage", "")), str(task.get("stage_owner", ""))
    producer = producer or str(task.get("producer", ""))
    errors = []
    if stage not in STAGES:
        errors.append(f"agora_stage must be one of {', '.join(STAGES)}")
    if owner not in OWNERS:
        errors.append(f"stage_owner must be one of {', '.join(OWNERS)}")
    if stage != "demande" and not str(task.get("previous_stage") or "").strip():
        errors.append("previous_stage must link the previous stage (PR or commit URL)")
    if task.get("auto_merge_eligible") is not False:
        errors.append("auto_merge_eligible must be false: the owner merges")
    if stage in ("review", "verification"):
        if not producer:
            errors.append(f"{stage}: name the implementing harness (producer field or --producer)")
        elif producer == owner:
            errors.append(f"{stage}: producer and {stage} owner are both '{owner}'; the other harness must do it")
    if stage == "test" and not TEST_OUTPUT_RE.search(body):
        errors.append("test: quote the real test output in a code block (a line with 'N passed' or 'N failed')")
    if stage == "verification" and not HASH_RE.search(body):
        errors.append("verification: quote the sha256 of the receipts checked")
    return errors


# --- tracking issue -------------------------------------------------------------------------------------------------

def render_issue(task_id: str, done: dict[str, tuple[str, str]]) -> str:
    lines = [f"<!-- agora-pr-loop task_id={task_id} -->",
             f"Tracking issue of the Agora PR loop for `{task_id}` (docs/REMOTE_SESSIONS.md, solution B).",
             "One PR (or PR commit) per stage. Review and verification by the other harness. The owner merges.", ""]
    for s in STAGES:
        if s in done:
            ref, owner = done[s]
            lines.append(f"- [x] {s} — {ref} (stage_owner: {owner})")
        else:
            lines.append(f"- [ ] {s}")
    return "\n".join(lines) + "\n"


def parse_issue(body: str) -> dict[str, tuple[str, str]]:
    done = {}
    for line in body.splitlines():
        m = LINE_RE.match(line.strip())
        if m and m.group(1) == "x" and m.group(2) in STAGES and m.group(3):
            done[m.group(2)] = (m.group(3), m.group(4))
    return done


def advance_state(done: dict[str, tuple[str, str]], stage: str, owner: str, ref: str) -> dict[str, tuple[str, str]]:
    if stage not in STAGES or owner not in OWNERS:
        raise ValueError(f"stage must be one of {STAGES}, owner one of {OWNERS}")
    idx = STAGES.index(stage)
    missing = [s for s in STAGES[:idx] if s not in done]
    if missing:
        raise ValueError(f"earlier stages not done: {', '.join(missing)}")
    if stage in ("review", "verification"):
        impl_owner = done["implementation"][1]
        if owner == impl_owner:
            raise ValueError(f"{stage} by '{owner}', who also implemented: the other harness must do it")
    return {**done, stage: (ref, owner)}


def gh(args: list[str]) -> str:
    res = run(["gh", *args], capture_output=True, text=True, timeout=120)
    if res.returncode != 0:
        raise RuntimeError(f"gh {' '.join(args[:2])}: {res.stderr.strip()[-400:]}")
    return res.stdout


def ensure_labels(repo: str) -> None:
    gh(["label", "create", LOOP_LABEL, "--repo", repo, "--force", "--color", "5319e7", "--description", "Agora PR loop task"])
    for s in STAGES:
        gh(["label", "create", stage_label(s), "--repo", repo, "--force", "--color", "c5def5", "--description", f"Agora PR loop: {s}"])


def find_issue(repo: str, task_id: str) -> dict | None:
    out = gh(["issue", "list", "--repo", repo, "--state", "open", "--label", LOOP_LABEL, "--search", f"in:title {task_id}",
              "--json", "number,title,body,labels", "--limit", "50"])
    for item in json.loads(out or "[]"):
        if item.get("title") == TITLE.format(task_id=task_id):
            return item
    return None


def _body_file(text: str) -> str:
    fh = tempfile.NamedTemporaryFile("w", suffix=".md", delete=False)
    with fh:
        fh.write(text)
    return fh.name


def ensure_issue(repo: str, task_id: str) -> int:
    found = find_issue(repo, task_id)
    if found:
        return int(found["number"])
    ensure_labels(repo)
    path = _body_file(render_issue(task_id, {}))
    try:
        out = gh(["issue", "create", "--repo", repo, "--title", TITLE.format(task_id=task_id), "--body-file", path,
                  "--label", LOOP_LABEL, "--label", stage_label("demande")])
    finally:
        Path(path).unlink(missing_ok=True)
    return int(out.strip().rstrip("/").rsplit("/", 1)[-1])


def advance(repo: str, task_id: str, stage: str, owner: str, ref: str) -> int:
    found = find_issue(repo, task_id)
    if not found:
        raise ValueError(f"no open tracking issue for {task_id}; run: agora_pr_loop.py issue --task-id {task_id} --repo {repo}")
    done = advance_state(parse_issue(found.get("body", "")), stage, owner, ref)
    nxt = STAGES[STAGES.index(stage) + 1] if stage != STAGES[-1] else stage
    present = {lbl.get("name") for lbl in found.get("labels", [])}
    path = _body_file(render_issue(task_id, done))
    args = ["issue", "edit", str(found["number"]), "--repo", repo, "--body-file", path, "--add-label", stage_label(nxt)]
    for s in STAGES:
        if s != nxt and stage_label(s) in present:
            args += ["--remove-label", stage_label(s)]
    try:
        gh(args)
    finally:
        Path(path).unlink(missing_ok=True)
    return int(found["number"])


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    b = sub.add_parser("body", help="print a stage PR body")
    for p in (b, sub.add_parser("issue", help="find or create the tracking issue"), sub.add_parser("advance", help="tick a stage")):
        p.add_argument("--task-id", required=True)
        p.add_argument("--repo", required=True)
    b.add_argument("--goal", required=True)
    b.add_argument("--stage", choices=STAGES, required=True)
    b.add_argument("--owner", choices=OWNERS, required=True)
    b.add_argument("--previous", default="")
    b.add_argument("--producer", choices=OWNERS, default=None)
    b.add_argument("--touched", nargs="*", default=[])
    adv = sub.choices["advance"]
    adv.add_argument("--stage", choices=STAGES, required=True)
    adv.add_argument("--owner", choices=OWNERS, required=True)
    adv.add_argument("--ref", required=True, help="the stage PR or commit, e.g. '#12' or a URL")
    c = sub.add_parser("check", help="offline rule check of a stage PR body")
    c.add_argument("--pr-body", type=Path, required=True)
    c.add_argument("--producer", choices=OWNERS, default="")
    a = ap.parse_args(argv)
    try:
        if a.cmd == "body":
            print(render_body(task_id=a.task_id, repo=a.repo, goal=a.goal, stage=a.stage, owner=a.owner, previous=a.previous,
                              producer=a.producer or "", touched=a.touched), end="")
        elif a.cmd == "check":
            errors = check_body(a.pr_body.read_text(encoding="utf-8"), producer=a.producer)
            print(json.dumps({"ok": not errors, "errors": errors}))
            return 1 if errors else 0
        elif a.cmd == "issue":
            print(ensure_issue(a.repo, a.task_id))
        else:
            print(advance(a.repo, a.task_id, a.stage, a.owner, a.ref))
    except (OSError, ValueError, KeyError, RuntimeError, yaml.YAMLError, subprocess.SubprocessError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

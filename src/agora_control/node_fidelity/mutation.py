"""Mutation of Lean statements: change one statement or definition, keep the proof, and see whether the file still compiles.

A mutant that does not compile is **killed**: the proof depended on what was changed. A mutant that compiles is a **survivor**: for a removed
hypothesis it means the hypothesis was not used (to be reported, not necessarily a fault); for a strengthened statement it is a strong alarm.
A failure for a reason unrelated to the statement (a hypothesis name left free, a timeout, a missing package) is **not conclusive**.

Rules this module enforces (they come from the preregistration of the node, not from taste):
- the predictions are written before the run and the spec file's SHA-256 can be pinned (`expected_sha256`);
- the unmutated file must compile first, else nothing is run (`not_run`, exit 2);
- the negative control, a mutant that is false on purpose, must be killed, else the chain tests nothing and the run stops;
- one mutant that takes longer than the time limit stops the run and says the format does not scale;
- a run writes into a new directory and never into the project it was given.
"""

from __future__ import annotations

from dataclasses import dataclass, field
import hashlib
import json
import math
import os
from pathlib import Path
import re
import shutil
import signal
import subprocess
import time
from typing import Callable

from agora_control.node_fidelity.families import distinct

KILLED, SURVIVED, INCONCLUSIVE = "tué", "survivant", "non_concluant"
PREDICTION_ALIASES = {"tué": KILLED, "tue": KILLED, "killed": KILLED, "survit": SURVIVED, "survivant": SURVIVED, "survived": SURVIVED}
DEFAULT_TIMEOUT_S = 3600.0
FORMAT_MIN_CONCLUSIVE = 0.8  # fiche, section 9: at least 8 of 10
INFRA_MARKERS = ("failed to fetch", "could not resolve host", "no such file or directory", "permission denied", "out of memory", "cannot allocate")
_UNKNOWN = re.compile(r"unknown (?:identifier|constant) ['`‘]([^'`’]+)['`’]", re.I)  # Lean 4.34 prints: Unknown identifier `h`
_DIAG_LAKE = re.compile(r"^error: (?P<loc>\S+?:\d+:\d+): (?P<msg>.*)$", re.M)
_DIAG_LEAN = re.compile(r"^(?P<loc>\S+?:\d+:\d+): error: (?P<msg>.*)$", re.M)


class SpecError(ValueError):
    """The mutation spec is not usable."""


class PatchError(ValueError):
    """The text to replace is not in the file."""


@dataclass(frozen=True)
class Mutant:
    id: str
    file: str
    find: str
    replace: str
    prediction: frozenset[str]
    occurrence: int = 1
    removed_names: tuple[str, ...] = ()
    note: str = ""
    proposed_by: str = ""
    reviewed_by: str = ""


@dataclass(frozen=True)
class Spec:
    targets: tuple[str, ...]
    negative_control: Mutant
    mutants: tuple[Mutant, ...]
    sha256: str


@dataclass(frozen=True)
class BuildResult:
    returncode: int
    output: str
    seconds: float
    timed_out: bool = False
    available: bool = True


Builder = Callable[[Path, tuple[str, ...], float], BuildResult]


def _prediction(raw: object, where: str) -> frozenset[str]:
    items = raw if isinstance(raw, list) else [raw]
    out = set()
    for item in items:
        key = str(item).strip().lower()
        if key not in PREDICTION_ALIASES:
            raise SpecError(f"{where}: prediction {item!r} must be one of {sorted(set(PREDICTION_ALIASES))}")
        out.add(PREDICTION_ALIASES[key])
    return frozenset(out)


def _mutant(raw: dict, where: str) -> Mutant:
    for key in ("id", "file", "find", "replace", "prediction"):
        if key not in raw:
            raise SpecError(f"{where}: missing '{key}'")
    if not isinstance(raw["find"], str) or not raw["find"] or raw["find"] == raw["replace"]:
        raise SpecError(f"{where}: 'find' must be a non-empty text that 'replace' changes")
    occurrence = raw.get("occurrence", 1)
    if isinstance(occurrence, bool) or not isinstance(occurrence, int) or occurrence < 1:
        raise SpecError(f"{where}: occurrence must be an integer >= 1")
    return Mutant(
        id=str(raw["id"]),
        file=str(raw["file"]),
        find=raw["find"],
        replace=str(raw["replace"]),
        prediction=_prediction(raw["prediction"], where),
        occurrence=occurrence,
        removed_names=tuple(str(x) for x in raw.get("removed_names", ())),
        note=str(raw.get("note", "")),
        proposed_by=str(raw.get("proposed_by", "")),
        reviewed_by=str(raw.get("reviewed_by", "")),
    )


def load_spec(path: Path) -> Spec:
    """Read and check a spec: `{"targets": [module, ...], "negative_control": {...}, "mutants": [{...}, ...]}`."""
    data = path.read_bytes()
    try:
        doc = json.loads(data)
    except json.JSONDecodeError as exc:
        raise SpecError(f"not JSON: {exc}") from exc
    if not isinstance(doc, dict):
        raise SpecError("the spec must be a JSON object")
    targets = doc.get("targets")
    if not isinstance(targets, list) or not targets or not all(isinstance(t, str) and t for t in targets):
        raise SpecError("'targets' must be a non-empty list of modules or Lake targets")
    if not isinstance(doc.get("negative_control"), dict):
        raise SpecError("'negative_control' is required: a mutant that is false on purpose and must be killed")
    mutants = doc.get("mutants")
    if not isinstance(mutants, list) or not mutants:
        raise SpecError("'mutants' must be a non-empty list")
    parsed = tuple(_mutant(m, f"mutants[{i}]") for i, m in enumerate(mutants))
    control = _mutant(doc["negative_control"], "negative_control")
    ids = [control.id, *(m.id for m in parsed)]
    if len(set(ids)) != len(ids):
        raise SpecError("mutant ids must be distinct")
    return Spec(tuple(targets), control, parsed, hashlib.sha256(data).hexdigest())


def apply_patch(text: str, mutant: Mutant) -> str:
    """Replace the `occurrence`-th appearance of `find` (1-based). Exactly one place changes."""
    pos = -1
    for _ in range(mutant.occurrence):
        pos = text.find(mutant.find, pos + 1)
        if pos < 0:
            raise PatchError(f"{mutant.id}: occurrence {mutant.occurrence} of the text to replace was not found in {mutant.file}")
    return text[:pos] + mutant.replace + text[pos + len(mutant.find) :]


def diagnostics(output: str) -> list[tuple[str, str]]:
    """(location, message) of each located error, in order. Both layouts are read: `error: file:l:c: msg` (Lake) and `file:l:c: error: msg` (Lean).
    Summary lines such as `error: build failed` have no location and are not diagnostics."""
    found = [(m.start(), m.group("loc"), m.group("msg")) for m in _DIAG_LAKE.finditer(output)]
    found += [(m.start(), m.group("loc"), m.group("msg")) for m in _DIAG_LEAN.finditer(output)]
    return [(loc, msg) for _, loc, msg in sorted(found)]


def classify(result: BuildResult, mutant: Mutant) -> tuple[str, str]:
    """(outcome, reason). Killed: the build failed with an error located in the sources. Survivor: it compiled.

    Not conclusive (never counted as a kill): a timeout, an infrastructure error, an output with no located error, or a first error that is a
    removed name left free (the proof only broke because a name vanished; the later errors, if any, may follow from it: read the log).
    """
    if result.timed_out:
        return INCONCLUSIVE, "timeout"
    if result.returncode == 0:
        return SURVIVED, ""
    if any(marker in result.output.lower() for marker in INFRA_MARKERS):
        return INCONCLUSIVE, "infrastructure error (see the log)"
    diags = diagnostics(result.output)
    if not diags:
        return INCONCLUSIVE, "the build failed without a located error (see the log)"
    free = _UNKNOWN.search(diags[0][1])
    if free and free.group(1) in mutant.removed_names:
        return INCONCLUSIVE, f"the first error is the removed name '{free.group(1)}' left free: no statement was tested (later errors may follow from it; read the log)"
    return KILLED, ""


def first_error(output: str) -> str:
    diags = diagnostics(output)
    return f"{diags[0][0]}: {diags[0][1]}"[:240] if diags else ""


def default_builder(project: Path, targets: tuple[str, ...], timeout_s: float) -> BuildResult:
    """`lake build <targets>` in `project`, in its own process group so that a timeout also stops the Lean workers."""
    exe = shutil.which("lake")
    if not exe:
        return BuildResult(2, "lake not found on PATH", 0.0, available=False)
    start = time.monotonic()
    proc = subprocess.Popen([exe, "build", *targets], cwd=project, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, start_new_session=True)
    try:
        out, _ = proc.communicate(timeout=timeout_s)
        return BuildResult(proc.returncode, out or "", time.monotonic() - start)
    except subprocess.TimeoutExpired:
        os.killpg(proc.pid, signal.SIGKILL)
        out, _ = proc.communicate()
        return BuildResult(-9, out or "", time.monotonic() - start, timed_out=True)


def copy_project(src: Path, dst: Path) -> None:
    """Copy a Lake project for the run. `.git` is left out and `.lake/packages` (Mathlib and friends) is linked, not copied: it is read-only here."""
    def ignore(directory: str, names: list[str]) -> list[str]:
        skip = [n for n in names if n == ".git"]
        if Path(directory).name == ".lake":
            skip += [n for n in names if n == "packages"]
        return skip
    shutil.copytree(src, dst, symlinks=True, ignore=ignore)
    packages = src / ".lake" / "packages"
    if packages.exists():
        (dst / ".lake").mkdir(exist_ok=True)
        (dst / ".lake" / "packages").symlink_to(packages.resolve(), target_is_directory=True)


def toolchain_info(project: Path) -> dict:
    info: dict = {"lean_toolchain": None, "mathlib_rev": None}
    tc = project / "lean-toolchain"
    if tc.exists():
        info["lean_toolchain"] = tc.read_text(encoding="utf-8").strip()
    manifest = project / "lake-manifest.json"
    if manifest.exists():
        try:
            for pkg in json.loads(manifest.read_text(encoding="utf-8")).get("packages", []):
                if pkg.get("name") == "mathlib":
                    info["mathlib_rev"] = pkg.get("rev")
        except (json.JSONDecodeError, AttributeError):
            info["mathlib_rev"] = "unreadable lake-manifest.json"
    return info


@dataclass
class MutantRun:
    mutant: Mutant
    outcome: str
    reason: str
    seconds: float
    error: str
    matches_prediction: bool | None
    review_independent: bool | None


@dataclass
class RunReport:
    status: str
    exit_code: int
    spec_sha256: str
    predictions_frozen: bool
    baseline: dict = field(default_factory=dict)
    negative_control: dict = field(default_factory=dict)
    runs: list[MutantRun] = field(default_factory=list)
    toolchain: dict = field(default_factory=dict)
    note: str = ""

    def counts(self) -> dict:
        n = {KILLED: 0, SURVIVED: 0, INCONCLUSIVE: 0}
        for r in self.runs:
            n[r.outcome] += 1
        return n


def _review_independent(m: Mutant) -> bool | None:
    if not (m.proposed_by and m.reviewed_by):
        return None
    return distinct(m.proposed_by, m.reviewed_by)


def run_mutation(
    project: Path,
    spec: Spec,
    out_dir: Path,
    *,
    expected_sha256: str | None = None,
    builder: Builder = default_builder,
    timeout_s: float = DEFAULT_TIMEOUT_S,
) -> RunReport:
    """Run the preregistered mutants on a copy of `project` placed in the new directory `out_dir`."""
    frozen = expected_sha256 is not None
    report = RunReport("not_run", 2, spec.sha256, frozen, toolchain=toolchain_info(project))
    if frozen and expected_sha256 != spec.sha256:
        report.status, report.exit_code = "prereg_mismatch", 1
        report.note = f"the spec has SHA-256 {spec.sha256}, the frozen one is {expected_sha256}: nothing was run"
        return report
    if out_dir.exists() and any(out_dir.iterdir()):
        raise FileExistsError(f"{out_dir} is not empty: a run writes into a new directory")
    out_dir.mkdir(parents=True, exist_ok=True)
    work = out_dir / "project"
    copy_project(project, work)
    originals: dict[str, str] = {}

    def original(rel: str) -> str:
        if rel not in originals:
            target = work / rel
            if not target.is_file() or not target.resolve().is_relative_to(work.resolve()):
                raise PatchError(f"{rel}: not a file of the project")
            originals[rel] = target.read_text(encoding="utf-8")
        return originals[rel]

    base = builder(work, spec.targets, timeout_s)
    report.baseline = {"returncode": base.returncode, "seconds": round(base.seconds, 1), "timed_out": base.timed_out}
    if not base.available or base.returncode != 0:
        report.note = "the unmutated project does not build here (or there is no Lean chain): nothing was tested (E5)"
        (out_dir / "baseline.log").write_text(base.output[-20000:], encoding="utf-8")
        return report

    def attempt(m: Mutant) -> BuildResult | PatchError:
        try:
            patched = apply_patch(original(m.file), m)
        except PatchError as exc:
            return exc
        target = work / m.file
        tmp = target.with_suffix(target.suffix + ".mutant")
        tmp.write_text(patched, encoding="utf-8")
        tmp.replace(target)
        result = builder(work, spec.targets, timeout_s)
        target.write_text(original(m.file), encoding="utf-8")
        return result

    control = attempt(spec.negative_control)
    if isinstance(control, PatchError):
        report.status, report.exit_code, report.note = "negative_control_not_applied", 2, str(control)
        return report
    outcome, reason = classify(control, spec.negative_control)
    report.negative_control = {"id": spec.negative_control.id, "outcome": outcome, "reason": reason, "seconds": round(control.seconds, 1)}
    if outcome != KILLED:
        report.status, report.exit_code = "negative_control_not_killed", 1
        report.note = "the mutant that is false on purpose was not killed: this chain tests nothing, stop"
        return report

    for m in spec.mutants:
        res = attempt(m)
        if isinstance(res, PatchError):
            report.runs.append(MutantRun(m, INCONCLUSIVE, f"patch not applied: {res}", 0.0, "", None, _review_independent(m)))
            continue
        outcome, reason = classify(res, m)
        report.runs.append(
            MutantRun(m, outcome, reason, round(res.seconds, 1), first_error(res.output), outcome in m.prediction, _review_independent(m))
        )
        (out_dir / f"{m.id}.log").write_text(res.output[-20000:], encoding="utf-8")
        if res.timed_out:
            report.status, report.exit_code = "stopped_too_slow", 1
            report.note = f"{m.id} took more than {timeout_s:.0f} s: the format does not scale to this node, and that is the finding"
            return report
    counts = report.counts()
    concluded = counts[KILLED] + counts[SURVIVED]
    report.status = "completed"
    report.exit_code = 0 if concluded >= math.ceil(FORMAT_MIN_CONCLUSIVE * len(spec.mutants)) else 1
    report.note = (
        f"{concluded} of {len(spec.mutants)} mutants conclusive; the threshold of the format is {math.ceil(FORMAT_MIN_CONCLUSIVE * len(spec.mutants))}. "
        "This measures the format on this node, not the faithfulness of any statement."
    )
    return report


def report_to_dict(report: RunReport) -> dict:
    return {
        "status": report.status,
        "exit_code": report.exit_code,
        "spec_sha256": report.spec_sha256,
        "predictions_frozen": report.predictions_frozen,
        "toolchain": report.toolchain,
        "baseline": report.baseline,
        "negative_control": report.negative_control,
        "counts": report.counts(),
        "mutants": [
            {
                "id": r.mutant.id,
                "file": r.mutant.file,
                "find": r.mutant.find,
                "replace": r.mutant.replace,
                "prediction": sorted(r.mutant.prediction),
                "outcome": r.outcome,
                "reason": r.reason,
                "matches_prediction": r.matches_prediction,
                "first_error": r.error,
                "seconds": r.seconds,
                "proposed_by": r.mutant.proposed_by,
                "reviewed_by": r.mutant.reviewed_by,
                "review_independent": r.review_independent,
                "note": r.mutant.note,
            }
            for r in report.runs
        ],
        "note": report.note,
    }


def report_table(report: RunReport) -> str:
    """Markdown table: prediction against outcome, one line per mutant. Survivors and mismatches are the lines to read."""
    head = "| Mutant | Change | Predicted | Outcome | Match | First error | s |\n|---|---|---|---|---|---|---|\n"
    rows = []
    for r in report.runs:
        match = {True: "yes", False: "**no**", None: "n/a"}[r.matches_prediction]
        change = f"`{r.mutant.find}` → `{r.mutant.replace}`".replace("|", "\\|").replace("\n", " ")
        outcome = r.outcome + (f" ({r.reason})" if r.reason else "")
        error = r.error.replace("|", "\\|")[:100]
        predicted = "/".join(sorted(r.mutant.prediction))
        rows.append(f"| {r.mutant.id} | {change[:120]} | {predicted} | {outcome} | {match} | {error} | {r.seconds} |")
    pin = "" if report.predictions_frozen else "\n> The spec's hash was not checked against a frozen value: these predictions are not shown to precede the run.\n"
    return f"Spec SHA-256 `{report.spec_sha256}`. Status: **{report.status}**.{pin}\n\n{head}" + "\n".join(rows) + "\n"

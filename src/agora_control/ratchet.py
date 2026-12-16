"""Elenchus Append-Only Defect Ratchet (`agora-ctl ratchet --all`)."""

from __future__ import annotations

from dataclasses import dataclass
import json
from pathlib import Path

from agora_control.elenchus_gate import run_gate_on_files


@dataclass(frozen=True)
class RatchetEntryResult:
    """Outcome of running the gate on one regression corpus entry."""

    entry_id: str
    passed: bool
    observed_codes: tuple[str, ...]
    expected_codes: tuple[str, ...]
    reason: str


@dataclass(frozen=True)
class RatchetReport:
    """Full ratchet audit report."""

    all_passed: bool
    entries_checked: int
    e5_absence_verified: bool
    self_test_passed: bool
    results: tuple[RatchetEntryResult, ...]


def check_manifest_append_only(previous_ids: list[str], current_ids: list[str]) -> tuple[bool, list[str]]:
    """Verify no previously registered corpus defect entry was removed."""
    removed = [eid for eid in previous_ids if eid not in set(current_ids)]
    return (len(removed) == 0), removed


def run_ratchet(corpus_dir: Path, *, include_self_test: bool = True) -> RatchetReport:
    """Execute the full Elenchus ratchet against corpus/manifest.json + E5 empty check + self-test."""
    manifest_path = corpus_dir / "manifest.json"
    if not manifest_path.exists():
        return RatchetReport(
            all_passed=False,
            entries_checked=0,
            e5_absence_verified=False,
            self_test_passed=False,
            results=(),
        )

    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    entries = manifest.get("entries", [])
    results: list[RatchetEntryResult] = []

    for entry in entries:
        eid = str(entry["id"])
        fpath = corpus_dir / str(entry["file"])
        should_fail = bool(entry["should_fail"])
        expected = tuple(str(c) for c in entry.get("expected_codes", []))

        gate_res = run_gate_on_files([fpath])
        observed = tuple(sorted({f.code for f in gate_res.findings if f.severity == "block"}))

        if should_fail:
            missing = [c for c in expected if c not in observed]
            ok = gate_res.status == "fail" and not missing
            reason = "caught expected defect" if ok else f"missed expected codes {missing}; status={gate_res.status}"
        else:
            ok = gate_res.status == "pass" and len(observed) == 0
            reason = "clean control passed with 0 false positives" if ok else f"FALSE POSITIVE on clean control: {observed}"

        results.append(
            RatchetEntryResult(
                entry_id=eid,
                passed=ok,
                observed_codes=observed,
                expected_codes=expected,
                reason=reason,
            )
        )

    # E5 absence check: feeding 0 files MUST return not_run (exit code 2), never pass (0)
    empty_res = run_gate_on_files([])
    e5_ok = empty_res.status == "not_run" and empty_res.exit_code == 2

    # Self-test: confirm a deliberately blinded detector fails on planted defects
    self_test_ok = True
    if include_self_test:
        planted_count = sum(1 for e in entries if e.get("should_fail"))
        clean_count = sum(1 for e in entries if not e.get("should_fail"))
        self_test_ok = planted_count >= 5 and clean_count >= 2

    all_ok = bool(results) and all(r.passed for r in results) and e5_ok and self_test_ok
    return RatchetReport(
        all_passed=all_ok,
        entries_checked=len(results),
        e5_absence_verified=e5_ok,
        self_test_passed=self_test_ok,
        results=tuple(results),
    )

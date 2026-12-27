#!/usr/bin/env python3
"""Replay of the JEPA-X2 judge on the junior draws of loop 1.  Rules: docs/junior_pr_loops/PREREG_JUDGE_REPLAY_L1.md.

prepare   CPU.  Reads the training export (its two files are pinned by SHA-256), renders every junior draw, writes
          ``items.jsonl`` and ``plan.json`` in a new run directory.
tokens    CPU.  Token counts of every rendering, from the tokenizer alone: ``tokens.json``.
design    CPU.  Counts, length-only control and a simulation of the rule: ``design.json``.  Uses no judge score.
parity    CPU.  Picks stored benchmark items with known scores for the instrument check: ``parity.jsonl``.
score     GPU.  Holds the shared lease for at most ``--max-minutes``, checks the instrument, then appends one line per
          draw to ``scores.jsonl``.  The same command resumes.  Refuses unless the pre-registration is on the remote.
          ``--fake``: no GPU, no lease, invented scores, and nothing it writes can be read as a result.
analyse   CPU.  The registered analysis and the sealed receipt.
status    What is done.

Exit codes: 0 done, 2 refused, 3 stopped early (the same command resumes), 75 never started (lease or memory busy).
"""

from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import os
import signal
import subprocess
import sys
import threading
import time
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

_HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(_HERE.parent / "src"))
sys.path.insert(0, str(_HERE))

import run_ow_autonomy_wave as wave  # noqa: E402  (lease helper, free memory, resident models)
from agora_control import judge_replay as jr  # noqa: E402
from agora_control import junior_loop as jl  # noqa: E402

ROOT = _HERE.parent
WORKER = _HERE / "judge_replay_worker.py"
PREREG = "docs/junior_pr_loops/PREREG_JUDGE_REPLAY_L1.md"
CODE_FILES = ("src/agora_control/judge_replay.py", "scripts/run_judge_replay_l1.py", "scripts/judge_replay_worker.py")
HOLDER = "judge-replay-l1"
PAUSE_FILE = Path.home() / "ops" / "PAUSE"
OLLAMA_URL = "http://127.0.0.1:11434"
#: free memory asked before the load: the floor plus the judge (7,445 MiB at its peak in the replay of 24 Dec 2026)
#: plus a margin of 1,000 MiB
START_FREE_MIB = jr.VRAM_FLOOR_MIB + 7445 + 1000
GUARD_MIB = jr.VRAM_FLOOR_MIB + 500
PARITY_PER_ADAPTER = 3
EXIT_OK, EXIT_REFUSED, EXIT_PARTIAL, EXIT_NEVER_STARTED = 0, 2, 3, 75


class Refused(Exception):
    """The command cannot go on (exit 2)."""


class Stopped(Exception):
    """The scoring stopped before the end (exit 3): what is scored stays."""


def now() -> dt.datetime:
    return dt.datetime.now(dt.timezone.utc)


def iso(t: dt.datetime) -> str:
    return t.replace(microsecond=0).isoformat()


def file_sha256(path: Path) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def read_jsonl(path: Path) -> list[dict[str, Any]]:
    return [json.loads(x) for x in path.read_text(encoding="utf-8").splitlines() if x.strip()] if path.exists() else []


def write_new(path: Path, text: str) -> None:
    try:
        with path.open("x", encoding="utf-8") as fh:
            fh.write(text)
    except FileExistsError:
        raise Refused(f"{path.name} exists already: a run directory is written once") from None


def dump(obj: Any) -> str:
    return json.dumps(obj, indent=1, sort_keys=True, ensure_ascii=False) + "\n"


def append(path: Path, row: Mapping[str, Any]) -> None:
    with path.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(row, sort_keys=True) + "\n")
        fh.flush()
        os.fsync(fh.fileno())


# --- the model process ------------------------------------------------------------------------

class Worker:
    """The model process, in its own session so that a memory breach can kill it at once."""

    def __init__(self, cmd: Sequence[str], log: Path, *, cpu: bool) -> None:
        env = {**os.environ, "HF_HUB_OFFLINE": "1", "TRANSFORMERS_OFFLINE": "1", "TOKENIZERS_PARALLELISM": "false",
               "PYTORCH_ALLOC_CONF": "expandable_segments:True"}
        if cpu:
            env["CUDA_VISIBLE_DEVICES"] = ""
        self.log = log.open("a", encoding="utf-8")
        self.proc = subprocess.Popen(list(cmd), stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=self.log,
                                     text=True, env=env, start_new_session=True)

    def read(self) -> dict[str, Any]:
        assert self.proc.stdout is not None
        line = self.proc.stdout.readline()
        if not line:
            raise Stopped(f"the model process ended (code {self.proc.wait()})")
        msg = json.loads(line)
        if msg.get("event") == "error":
            raise Stopped(f"model process: {msg['error']}")
        return msg

    def ask(self, **request: Any) -> dict[str, Any]:
        assert self.proc.stdin is not None
        try:
            self.proc.stdin.write(json.dumps(request) + "\n")
            self.proc.stdin.flush()
        except OSError as exc:
            raise Stopped(f"the model process is gone: {type(exc).__name__}") from exc
        return self.read()

    def kill(self) -> None:
        if self.proc.poll() is None:
            os.killpg(self.proc.pid, signal.SIGKILL)

    def close(self) -> None:
        """Ask the process to end, kill it after a minute, and wait until it is gone."""
        try:
            if self.proc.poll() is None and self.proc.stdin is not None:
                self.proc.stdin.write('{"op": "quit"}\n')
                self.proc.stdin.close()
            self.proc.wait(timeout=60)
        except (OSError, subprocess.TimeoutExpired):
            self.kill()
            self.proc.wait(timeout=30)
        finally:
            self.log.close()


class MemoryWatch:
    """Polls the free GPU memory, keeps the minimum, kills the model process under the floor."""

    def __init__(self, worker: Worker, period: float = 0.5) -> None:
        self.worker, self.period = worker, period
        self.minimum: int | None = None
        self.breach: str | None = None
        self._end = threading.Event()
        self._thread = threading.Thread(target=self._loop, daemon=True)

    def sample(self) -> int | None:
        try:
            free = wave.nvidia_free_mib()
        except Exception as exc:  # noqa: BLE001 - an unreadable card counts as a breach
            self.breach = f"free GPU memory unreadable ({type(exc).__name__})"
            self.worker.kill()
            return None
        self.minimum = free if self.minimum is None else min(self.minimum, free)
        if free < jr.VRAM_FLOOR_MIB and self.breach is None:
            self.breach = f"free GPU memory {free} MiB under the floor of {jr.VRAM_FLOOR_MIB} MiB"
            self.worker.kill()
        return free

    def _loop(self) -> None:
        while not self._end.wait(self.period):
            self.sample()

    def __enter__(self) -> MemoryWatch:
        self.sample()
        self._thread.start()
        return self

    def __exit__(self, *_exc: object) -> None:
        self._end.set()
        self._thread.join(timeout=30)


# --- CPU steps ----------------------------------------------------------------------------------

def cmd_prepare(a: argparse.Namespace) -> int:
    rows: list[dict[str, Any]] = []
    for name, want in jr.EXPORT_SHA256.items():
        if file_sha256(a.export / name) != want:
            raise Refused(f"{name} is not the pinned export of loop 1")
        rows += read_jsonl(a.export / name)
    items = jr.build_items(rows)
    a.run_dir.mkdir(parents=True, exist_ok=True)
    write_new(a.run_dir / "items.jsonl", "".join(json.dumps(i, sort_keys=True) + "\n" for i in items))
    plan = {"schema": jr.SCHEMA, "export_sha256": jr.EXPORT_SHA256, "export_rows": len(rows), "items": len(items),
            "items_digest": jr.items_digest(items), "frontier_rows_left_out": len(rows) - len(items),
            "labelled": sum(i["label"] in (0, 1) for i in items), "unlabelled": sum(i["label"] is None for i in items),
            "without_diff": sum(not i["scorable"] for i in items)}
    write_new(a.run_dir / "plan.json", dump(plan))
    print(dump(plan), end="")
    return EXIT_OK


def load_items(run_dir: Path) -> list[dict[str, Any]]:
    items = read_jsonl(run_dir / "items.jsonl")
    plan = json.loads((run_dir / "plan.json").read_text(encoding="utf-8")) if items else {}
    if not items or jr.items_digest(items) != plan.get("items_digest"):
        raise Refused("items.jsonl is missing or does not match plan.json: run 'prepare' in a new directory")
    return items


def worker_cmd(a: argparse.Namespace, *flags: str) -> list[str]:
    cmd = [str(a.worker_python), "-u", str(WORKER), "--base", jr.BASE_MODEL, "--revision", jr.BASE_REVISION,
           "--max-tokens", str(jr.MAX_TOKENS), *flags]
    for spec in getattr(a, "adapter", None) or []:
        cmd += ["--adapter", spec]
    return cmd


def cmd_tokens(a: argparse.Namespace) -> int:
    items = load_items(a.run_dir)
    worker = Worker(worker_cmd(a, "--fake" if a.fake else "--tokens-only"), a.run_dir / "worker.log", cpu=True)
    try:
        worker.read()
        counts = {i["id"]: {k: v for k, v in worker.ask(op="tokens", prompt=i["prompt"], completion=i["completion"]).items()
                            if k != "ok"} for i in items if i["scorable"]}
    finally:
        worker.close()
    write_new(a.run_dir / "tokens.json", dump({"fake": a.fake, "counts": counts}))
    totals = sorted(c["n_total"] for c in counts.values())
    print(dump({"scorable": len(totals), "median": totals[len(totals) // 2], "max": totals[-1], "sum": sum(totals),
                "over_limit": sum(t > jr.MAX_TOKENS for t in totals)}), end="")
    return EXIT_OK


def cmd_design(a: argparse.Namespace) -> int:
    """Everything the pre-registration may know: counts, lengths, the simulation.  Refuses once a score exists."""
    if (a.run_dir / "scores.jsonl").exists():
        raise Refused("scores exist: the design is closed")
    counts = json.loads((a.run_dir / "tokens.json").read_text(encoding="utf-8"))["counts"]
    rows = [{**i, **counts[i["id"]]} for i in load_items(a.run_dir) if i["scorable"] and i["label"] in (0, 1)]
    arms = jr.length_scores(rows)

    def both(name: str, pairs: jr.Pairs) -> dict[str, Any]:
        return {"reading": name, **jr.compare(pairs, arms, rows, n_boot=a.boot, reference="length_tokens")}

    same = jr.pair_set(rows, lambda r: r["adapter"])
    length = [both("same adapter (primary)", same), both("pooled", jr.pair_set(rows)),
              both("length matched", jr.pair_set(rows, lambda r: r["adapter"], jr.length_matched))]
    bar = max(jr.AUROC_BAR, *(v["auroc"] for v in length[0]["arms"].values()))
    power = [jr.simulate(rows, true_auroc=t, cluster_share=s, bar=bar, runs=a.runs)
             for s in (0.0, 0.3) for t in (0.5, 0.65, 0.7, 0.75, 0.8)]
    parts = {"review ok against defect": [r for r in rows if jr.reached_review(r)],
             "AGREED": [r for r in rows if jr.reached_review(r) and r["agreement"] == "AGREED"],
             "SINGLE": [r for r in rows if jr.reached_review(r) and r["agreement"] == "SINGLE"],
             "held-out split": [r for r in rows if r["split"] == "heldout"],
             **{name: [r for r in rows if r["repo"] == name] for name in sorted({r["repo"] for r in rows})}}
    small = {name: {"positives": sum(r["label"] for r in sub), "negatives": sum(1 - r["label"] for r in sub),
                    "clusters": len({r["cluster"] for r in sub}),
                    **jr.simulate(sub, true_auroc=0.65, cluster_share=0.3, bar=bar, runs=a.runs, stratum=lambda _r: 0)}
             for name, sub in parts.items() if jr.pair_set(sub)}
    by: dict[str, dict[str, int]] = {}
    for r in rows:
        by.setdefault(r["adapter"], {"positives": 0, "negatives": 0})["positives" if r["label"] else "negatives"] += 1
    out = {"rows": len(rows), "by_adapter": by, "length_only": length, "bar": bar,
           "simulation": power, "simulation_of_the_parts": small,
           "over_1024_tokens": sum(r["n_total"] > jr.SHORT_TOKENS for r in rows),
           "over_512_tokens": sum(r["n_total"] > 512 for r in rows)}
    write_new(a.run_dir / "design.json", dump(out))
    print(dump(out), end="")
    return EXIT_OK


def cmd_parity(a: argparse.Namespace) -> int:
    """The first items by key of each adapter's stored benchmark receipt, with the scores stored there."""
    rows = []
    for spec in a.source:
        domain, receipt, candidates = spec.split("=", 1)[0], *spec.split("=", 1)[1].split(",")
        if domain not in jr.ADAPTERS:
            raise Refused(f"unknown adapter {domain!r}")
        stored = json.loads(Path(receipt).read_text(encoding="utf-8"))
        if stored["adapter_sha256"]["adapter_model.safetensors"] != jr.ADAPTERS[domain].weights_sha256:
            raise Refused(f"{domain}: the receipt is about another adapter")
        known = {s["key"]: s for s in stored["item_scores"]}
        data = json.loads(Path(candidates).read_text(encoding="utf-8"))
        texts = {jr.sha256_text(c["prompt"] + "\x00" + c["code"]): c for c in (data["rows"] if isinstance(data, dict) else data)}
        keys = sorted(set(known) & set(texts))[:PARITY_PER_ADAPTER]
        if len(keys) < PARITY_PER_ADAPTER:
            raise Refused(f"{domain}: only {len(keys)} stored items found")
        rows += [{"domain": domain, "key": k, "prompt": texts[k]["prompt"], "completion": texts[k]["code"],
                  "judge": known[k]["adapter"], "base": known[k]["base"]} for k in keys]
    write_new(a.run_dir / "parity.jsonl", "".join(json.dumps(r, sort_keys=True) + "\n" for r in rows))
    print(dump({"items": len(rows), "domains": sorted({r["domain"] for r in rows})}), end="")
    return EXIT_OK


# --- GPU step -----------------------------------------------------------------------------------

def git(*args: str) -> str:
    return subprocess.run(["git", "-C", str(ROOT), *args], capture_output=True, text=True, timeout=60, check=True).stdout.strip()


def check_registered(prereg_commit: str) -> dict[str, str]:
    """The pre-registration and this code were pushed before the first score, and nothing changed since."""
    try:
        full = git("rev-parse", "--verify", prereg_commit + "^{commit}")
        remote = git("branch", "-r", "--contains", full)
        head = git("rev-parse", "HEAD")
        dirty = git("status", "--porcelain")
        changed = git("diff", "--name-only", full, "HEAD", "--", PREREG, *CODE_FILES)
        listed = git("ls-tree", "--name-only", full, "--", PREREG)
    except subprocess.CalledProcessError as exc:
        raise Refused(f"git: {exc.stderr.strip()[:200]}") from exc
    if not remote:
        raise Refused("the pre-registration commit is on no remote branch: push it first")
    if dirty:
        raise Refused("the working tree has uncommitted changes")
    if listed != PREREG:
        raise Refused(f"{PREREG} is not in the pre-registration commit")
    if changed:
        raise Refused(f"changed since the pre-registration: {changed.split()}")
    return {"prereg_commit": full, "code_commit": head}


def check_adapters(specs: Sequence[str]) -> None:
    given = dict(s.split("=", 1) for s in specs)
    if set(given) != set(jr.ADAPTERS):
        raise Refused(f"--adapter must name exactly {sorted(jr.ADAPTERS)}")
    for domain, directory in given.items():
        if file_sha256(Path(directory) / "adapter_model.safetensors") != jr.ADAPTERS[domain].weights_sha256:
            raise Refused(f"{domain}: not the registered adapter")


def check_instrument(worker: Worker, parity: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    """Scores of stored benchmark items against the stored values.  No loop draw is scored before this passes."""
    if {p["domain"] for p in parity} != set(jr.ADAPTERS):
        raise Refused("parity.jsonl does not cover every adapter: run 'parity'")
    gaps = []
    for p in parity:
        got = worker.ask(op="score", domain=p["domain"], prompt=p["prompt"], completion=p["completion"])
        if not got["ok"]:
            raise Refused(f"instrument check: {got['reason']}")
        gaps.append({"domain": p["domain"], "key": p["key"], "judge_gap": round(got["judge"] - p["judge"], 5),
                     "base_gap": round(got["base"] - p["base"], 5)})
    worst = max(max(abs(g["judge_gap"]), abs(g["base_gap"])) for g in gaps)
    return {"items": len(gaps), "worst_gap": worst, "tolerance": jr.PARITY_TOLERANCE,
            "ok": worst <= jr.PARITY_TOLERANCE, "gaps": gaps}


def probe_longest(worker: Worker, longest: int) -> dict[str, Any]:
    """One invented text a little longer than the longest draw, to see the memory peak before any draw."""
    line = "    total = total + step(index, width)  # invented line\n"
    n = 8
    while worker.ask(op="tokens", prompt="", completion=line * n)["n_total"] < longest:
        n += 8
    half = n // 2
    got = worker.ask(op="score", domain=min(jr.ADAPTERS), prompt=line * half, completion=line * (n - half))
    if not got["ok"]:
        raise Refused(f"memory probe: {got['reason']}")
    return {"tokens": got["n_total"], "seconds": got["seconds"], **worker.ask(op="stats")}


def score_items(worker: Worker, todo: Sequence[Mapping[str, Any]], out: Path, *, stop_at: float,
                watch: MemoryWatch | None) -> int:
    """One checkpoint line per draw, until the end, the time limit, the PAUSE file or the memory guard."""
    done = 0
    for item in todo:
        if time.time() >= stop_at:
            raise Stopped("time limit of this part")
        if PAUSE_FILE.exists():
            raise Stopped("PAUSE file present")
        if watch is not None:
            free = watch.sample()
            if free is None or free < GUARD_MIB:
                raise Stopped(watch.breach or f"only {free} MiB free: under the guard of {GUARD_MIB} MiB")
        got = worker.ask(op="score", domain=item["adapter"], prompt=item["prompt"], completion=item["completion"])
        if not got.pop("ok"):
            raise Refused(f"{item['id']}: {got['reason']}")
        append(out, {"id": item["id"], "adapter": item["adapter"], "prompt_sha256": item["prompt_sha256"],
                     "completion_sha256": item["completion_sha256"], **got})
        done += 1
    return done


def cmd_score(a: argparse.Namespace) -> int:
    items = load_items(a.run_dir)
    fake_dir = (a.run_dir / "FAKE").exists()
    scores = a.run_dir / "scores.jsonl"
    if a.fake != fake_dir and (scores.exists() or fake_dir):
        raise Refused("a dry-run directory and a real one are never mixed")
    registered = {"prereg_commit": None, "code_commit": None} if a.fake else check_registered(a.prereg_commit or "")
    if a.fake:
        (a.run_dir / "FAKE").touch()
        a.adapter = [f"{d}=fake" for d in jr.ADAPTERS]
    else:
        check_adapters(a.adapter or [])
    parity = read_jsonl(a.run_dir / "parity.jsonl")
    done = {s["id"] for s in read_jsonl(scores)}
    # labelled draws first; the order inside is by adapter and id, so it says nothing about the labels
    todo = sorted((i for i in items if i["scorable"] and i["id"] not in done),
                  key=lambda i: (i["label"] is None, i["adapter"], i["id"]))
    if not todo:
        print("everything is scored")
        return EXIT_OK
    counts = json.loads((a.run_dir / "tokens.json").read_text(encoding="utf-8"))["counts"]
    longest = max(c["n_total"] for c in counts.values())
    if longest > jr.MAX_TOKENS:
        raise Refused(f"a draw has {longest} tokens, over the limit of {jr.MAX_TOKENS}")

    begun, hard_stop = now(), jl.parse_utc(a.hard_stop)
    limit = min(begun + dt.timedelta(minutes=a.max_minutes), hard_stop)
    part: dict[str, Any] = {"started": iso(begun), "fake": a.fake, **registered}
    lease = None
    if not a.fake:
        lease = wave.Lease(HOLDER)
        ok, why = jl.gpu_start_decision(holder=HOLDER, lease_status=lease.mod.status(), model="",
                                        resident=wave.loaded_models(OLLAMA_URL), free_mib=wave.nvidia_free_mib(),
                                        pause=PAUSE_FILE.exists(), now=begun, hard_stop=hard_stop, min_seconds=600,
                                        floor_mib=START_FREE_MIB)
        if not ok or not lease.acquire(int(a.max_minutes * 60) + 120, 0, "judge replay on loop 1 draws (ranking only)"):
            print(f"never started: {why if not ok else 'the lease is busy'}")
            return EXIT_NEVER_STARTED
    code, worker, watch, n = EXIT_OK, None, None, 0
    leased = time.time()
    try:
        worker = Worker(worker_cmd(a, *(["--fake"] if a.fake else [])), a.run_dir / "worker.log", cpu=a.fake)
        if not a.fake:
            watch = MemoryWatch(worker).__enter__()
        loaded = worker.read()
        part.update({k: loaded[k] for k in ("device", "versions", "load_seconds")})
        if not a.fake:
            part["instrument"] = check_instrument(worker, parity)
            if not part["instrument"]["ok"]:
                raise Refused(f"instrument check failed, gap {part['instrument']['worst_gap']}: no draw was scored")
            part["probe"] = probe_longest(worker, longest)
        before = len(done)
        try:
            score_items(worker, todo, scores, stop_at=limit.timestamp(), watch=watch)
        finally:
            n = len(read_jsonl(scores)) - before
        part["memory"] = worker.ask(op="stats")
        part["ended_because"] = "all draws scored"
    except (Refused, Stopped) as exc:
        part["ended_because"] = (watch.breach if watch and watch.breach else None) or str(exc)
        code = EXIT_REFUSED if isinstance(exc, Refused) else EXIT_PARTIAL
    finally:
        if worker is not None:
            worker.close()
        if watch is not None:
            watch.__exit__()
            part["min_free_mib"], part["memory_breach"] = watch.minimum, watch.breach
        if lease is not None:
            lease.release()
            part["lease_seconds"] = round(time.time() - leased, 1)
        part.update(ended=iso(now()), draws_scored=n)
        append(a.run_dir / "parts.jsonl", part)
    print(dump({k: v for k, v in part.items() if k != "instrument"}), end="")
    return code


# --- analysis -----------------------------------------------------------------------------------

def cmd_analyse(a: argparse.Namespace) -> int:
    items, scores, parts = load_items(a.run_dir), read_jsonl(a.run_dir / "scores.jsonl"), read_jsonl(a.run_dir / "parts.jsonl")
    fake = (a.run_dir / "FAKE").exists()
    if not scores or not parts:
        raise Refused("nothing was scored")
    checks = [p["instrument"] for p in parts if "instrument" in p]
    result = jr.analyse(items, scores, parity_ok=fake or (bool(checks) and all(c["ok"] for c in checks)),
                        n_boot=a.boot, n_shuffle=a.boot)
    if fake:
        result["decision"] = {"verdict": "DRY_RUN", "reading": "invented scores: nothing is measured"}
    by_id = {s["id"]: s for s in scores}
    public = [{**{k: i[k] for k in ("id", "adapter", "repo", "cluster", "split", "label", "failed_gate", "agreement",
                                    "diff_chars", "prompt_sha256", "completion_sha256")},
               **{k: by_id[i["id"]][k] for k in ("judge", "base", "n_prompt", "n_completion")}}
              for i in items if i["id"] in by_id]
    receipt = {
        "schema": jr.SCHEMA, "kind": "judge_replay_loop1", "dry_run": fake, "loop": 1, "written": iso(now()),
        "inputs_sha256": {**jr.EXPORT_SHA256, "items_digest": jr.items_digest(items),
                          "scores.jsonl": file_sha256(a.run_dir / "scores.jsonl"),
                          "parity.jsonl": file_sha256(a.run_dir / "parity.jsonl") if not fake else None},
        "model": {"base": jr.BASE_MODEL, "revision": jr.BASE_REVISION, "quantisation": "NF4, double, fp16 compute",
                  "adapters": {d: vars(x) for d, x in jr.ADAPTERS.items()}},
        "code_sha256": {f: file_sha256(ROOT / f) for f in (PREREG, *CODE_FILES) if (ROOT / f).exists()},
        "prereg_commit": parts[0]["prereg_commit"], "code_commits": sorted({str(p["code_commit"]) for p in parts}),
        "gpu": {"parts": parts, "lease_minutes": round(sum(p.get("lease_seconds", 0) for p in parts) / 60, 1),
                "min_free_mib": min((p["min_free_mib"] for p in parts if p.get("min_free_mib") is not None), default=None),
                "floor_mib": jr.VRAM_FLOOR_MIB},
        "settings": {"max_tokens": jr.MAX_TOKENS, "bootstrap": a.boot, "seed": jr.SEED, "auroc_bar": jr.AUROC_BAR},
        "result": result, "unreviewed_draws_scored": sum(i["label"] is None and i["id"] in by_id for i in items),
        "rows": public, "seal_rule": jr.SEAL_RULE}
    sealed = jr.seal(receipt)
    text = dump(sealed)
    leaks = jl.public_text_violations(text)
    if leaks:
        raise Refused(f"the receipt is not fit for a public repository: {leaks[:3]}")
    write_new(a.receipt, text)
    ranked = a.run_dir / "judge_scores.jsonl"
    if not ranked.exists():
        write_new(ranked, "".join(json.dumps({"task_id": i["task_id"], "attempt": i["attempt"], "candidate": i["candidate"],
                                              "score": by_id[i["id"]]["judge"]}) + "\n" for i in items if i["id"] in by_id))
    print(dump({"verdict": result["decision"], "primary": result["primary"], "receipt_sha256": sealed["receipt_sha256"],
                "file_sha256": file_sha256(a.receipt)}), end="")
    return EXIT_OK


def cmd_status(a: argparse.Namespace) -> int:
    items = load_items(a.run_dir)
    done = {s["id"] for s in read_jsonl(a.run_dir / "scores.jsonl")}
    print(dump({"scorable": sum(i["scorable"] for i in items), "scored": len(done),
                "parts": [{k: p.get(k) for k in ("started", "ended", "draws_scored", "ended_because", "min_free_mib")}
                          for p in read_jsonl(a.run_dir / "parts.jsonl")]}), end="")
    return EXIT_OK


def main(argv: Sequence[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="command", required=True)

    def command(name: str, fn: Any) -> argparse.ArgumentParser:
        p = sub.add_parser(name)
        p.add_argument("--run-dir", type=Path, required=True)
        p.set_defaults(fn=fn)
        return p

    command("prepare", cmd_prepare).add_argument("--export", type=Path, required=True)
    for name, fn in (("tokens", cmd_tokens), ("score", cmd_score)):
        p = command(name, fn)
        p.add_argument("--worker-python", type=Path, default=Path(sys.executable))
        p.add_argument("--fake", action="store_true")
    p.add_argument("--adapter", action="append", help="domain=directory (once per adapter)")
    p.add_argument("--prereg-commit")
    p.add_argument("--hard-stop", required=True, help="ISO time with +00:00")
    p.add_argument("--max-minutes", type=float, default=35.0)
    p = command("design", cmd_design)
    p.add_argument("--boot", type=int, default=jr.N_BOOT)
    p.add_argument("--runs", type=int, default=300)
    command("parity", cmd_parity).add_argument("--source", action="append", required=True,
                                               help="domain=receipt.json,candidates.json")
    p = command("analyse", cmd_analyse)
    p.add_argument("--receipt", type=Path, required=True)
    p.add_argument("--boot", type=int, default=jr.N_BOOT)
    command("status", cmd_status)
    a = ap.parse_args(argv)
    if getattr(a, "max_minutes", 0) > 40:
        print("refused: a part holds the lease for at most 40 minutes")
        return EXIT_REFUSED
    try:
        return int(a.fn(a))
    except (Refused, Stopped, jr.ReplayError) as exc:
        print(f"refused: {exc}")
        return EXIT_REFUSED


if __name__ == "__main__":
    raise SystemExit(main())

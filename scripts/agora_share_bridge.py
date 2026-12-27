#!/usr/bin/env python3
"""Mirror signed AMCP share events between the Kafka broker of this VM and the GCS events prefix, once per call.

  agora_share_bridge.py --once [--window-days 3] [--dry-run]

Kafka -> GCS and GCS -> Kafka. Only events whose signature verifies with the shared key are copied, and they are copied
unchanged: the bridge never signs anything. Events are deduped by event id against both sides and a state file of ids
already mirrored (Kafka keeps 7 days, the bucket 90 days: without the state file old GCS events would be pushed back into
Kafka on every run). Run it from a systemd timer every few minutes; see docs/REMOTE_SESSIONS.md.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import agora_share as share  # noqa: E402

from agora_control.config import AgoraPaths  # noqa: E402


def state_path() -> Path:
    return Path(os.environ.get("AGORA_SHARE_BRIDGE_STATE", str(AgoraPaths.resolve().control_root / "amcp_share_bridge" / "state.json")))


def load_state(path: Path) -> dict[str, dict[str, float]]:
    try:
        data = json.loads(path.read_text())
        return {"to_gcs": dict(data.get("to_gcs", {})), "to_kafka": dict(data.get("to_kafka", {}))}
    except (OSError, ValueError, AttributeError):
        return {"to_gcs": {}, "to_kafka": {}}


def save_state(path: Path, state: dict[str, dict[str, float]], keep_after: float) -> None:
    pruned = {side: {k: v for k, v in ids.items() if v >= keep_after} for side, ids in state.items()}
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(pruned, sort_keys=True))
    tmp.replace(path)


def run_once(*, window_days: float = 3.0, dry_run: bool = False, now: float | None = None) -> dict:
    now = time.time() if now is None else now
    since = now - window_days * 86400
    secret = share.key()
    from_kafka = share.verified(share.raw_kafka(), secret, since)
    from_gcs = share.verified(share.raw_gcs(since), secret, since)
    k_ids, g_ids = {e.event_id for e in from_kafka}, {e.event_id for e in from_gcs}
    path = state_path()
    state = load_state(path)
    to_gcs = [e for e in from_kafka if e.event_id not in g_ids and e.event_id not in state["to_gcs"]]
    to_kafka = [e for e in from_gcs if e.event_id not in k_ids and e.event_id not in state["to_kafka"]]
    if not dry_run:
        for e in to_gcs:
            share.write_gcs_event(e)
            state["to_gcs"][e.event_id] = e.issued_at
        if to_kafka:
            share.kafka("kafka-console-producer.sh", ["--topic", share.TOPIC], "".join(json.dumps(e.__dict__) + "\n" for e in to_kafka))
            for e in to_kafka:
                state["to_kafka"][e.event_id] = e.issued_at
        # ids present on both sides need no copy later either
        for e in from_kafka:
            if e.event_id in g_ids:
                state["to_gcs"].setdefault(e.event_id, e.issued_at)
                state["to_kafka"].setdefault(e.event_id, e.issued_at)
        save_state(path, state, keep_after=now - 2 * window_days * 86400)
    return {"kafka_valid": len(from_kafka), "gcs_valid": len(from_gcs), "to_gcs": [e.event_id for e in to_gcs],
            "to_kafka": [e.event_id for e in to_kafka], "dry_run": dry_run}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--once", action="store_true", required=True, help="one pass, then exit (the only mode)")
    ap.add_argument("--window-days", type=float, default=3.0, help="only events issued in this window (keep below Kafka retention)")
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args(argv)
    if share.resolve_transport("auto") != "kafka":
        print("error: the Kafka broker does not answer; the bridge runs on the control-center VM only", file=sys.stderr)
        return 2
    try:
        print(json.dumps(run_once(window_days=a.window_days, dry_run=a.dry_run)))
    except (ValueError, RuntimeError, OSError, share.subprocess.SubprocessError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

"""Live Redis STM Collector & Multi-Harness Transcript Parser (Claude Code + Antigravity agy)."""

from __future__ import annotations

from dataclasses import dataclass
import json
from pathlib import Path
import shutil
import subprocess
from typing import Any

from agora_control.scrubber import scrub_text


@dataclass(frozen=True)
class NormalizedTurn:
    """Scrubbed conversation turn normalized across Claude Code, agy, OpenCode, and Hermes."""

    harness: str
    session_id: str
    role: str
    content: str
    secret_hits: tuple[str, ...]


def parse_jsonl_transcript(path: Path, *, harness: str = "auto") -> list[NormalizedTurn]:
    """Parse Claude Code or Antigravity JSONL transcript lines with deterministic zero-trust scrubbing."""
    if not path.exists():
        return []
    turns: list[NormalizedTurn] = []
    session_id = path.stem

    for raw in path.read_text(encoding="utf-8", errors="replace").splitlines():
        raw = raw.strip()
        if not raw:
            continue
        try:
            obj = json.loads(raw)
        except json.JSONDecodeError:
            continue
        if not isinstance(obj, dict):
            continue

        detected = harness
        role = "system"
        text = ""

        # Claude Code JSONL shape: {"message": {"role": "...", "content": ...}}
        if "message" in obj and isinstance(obj["message"], dict):
            if detected == "auto":
                detected = "claude_code"
            msg = obj["message"]
            role = str(msg.get("role", "system"))
            content = msg.get("content", "")
            if isinstance(content, str):
                text = content
            elif isinstance(content, list):
                parts = [str(b.get("text", "")) for b in content if isinstance(b, dict) and b.get("type") == "text"]
                text = "\n".join(p for p in parts if p)
        # Antigravity / generic JSONL shape: {"role": "...", "content": "..."}
        elif "role" in obj and "content" in obj:
            if detected == "auto":
                detected = "agy_cli"
            role = str(obj["role"])
            text = str(obj["content"])

        if not text.strip():
            continue
        scrub = scrub_text(text)
        turns.append(
            NormalizedTurn(
                harness=detected,
                session_id=session_id,
                role=role,
                content=scrub.scrubbed_text,
                secret_hits=scrub.secret_hits,
            )
        )
    return turns


class RedisCliClient:
    """Zero-dependency Redis client using local `redis-cli` (supports :6379 local & :16379 central GCP tunnel)."""

    def __init__(self, *, host: str = "127.0.0.1", port: int = 6379, timeout_s: float = 5.0) -> None:
        self.host = host
        self.port = port
        self.timeout_s = timeout_s

    def _run(self, *args: str) -> str:
        exe = shutil.which("redis-cli")
        if not exe:
            raise RuntimeError("redis-cli binary not found on PATH")
        proc = subprocess.run(
            [exe, "-h", self.host, "-p", str(self.port), *args],
            capture_output=True,
            text=True,
            timeout=self.timeout_s,
            check=True,
        )
        return proc.stdout.strip()

    def ping(self) -> bool:
        try:
            return self._run("PING") == "PONG"
        except Exception:
            return False

    def keyspace_summary(self) -> dict[str, Any]:
        raw = self._run("INFO", "keyspace")
        dbs: dict[str, str] = {}
        for line in raw.splitlines():
            if line.startswith("db") and ":" in line:
                k, v = line.split(":", 1)
                dbs[k.strip()] = v.strip()
        return {"host": self.host, "port": self.port, "keyspace": dbs}

    def xadd_turn(self, stream_key: str, turn: NormalizedTurn, *, maxlen: int = 10000) -> str:
        """Append a scrubbed turn into a Redis Stream (`agora:stream:turns` or `stm:distill:queue`)."""
        payload = json.dumps(
            {
                "harness": turn.harness,
                "session_id": turn.session_id,
                "role": turn.role,
                "content": turn.content,
            },
            ensure_ascii=False,
        )
        return self._run("XADD", stream_key, "MAXLEN", "~", str(maxlen), "*", "payload", payload)

    def xlen(self, stream_key: str) -> int:
        return int(self._run("XLEN", stream_key))

    def delete_key(self, key: str) -> int:
        return int(self._run("DEL", key))

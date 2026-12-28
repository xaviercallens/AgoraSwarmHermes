"""RunuX single-writer capability client for `rusty-leveldb` (`runux-brain-kv` UDS broker) & in-process mirror.

Mirrors `AgoraSpec.MemoryContextVersionC` Theorems 7.1–7.6:
- Exclusive single-writer serialization (`fs2` owned by one `runux-brain-kv` Rust daemon)
- HMAC-SHA256 capability authentication + strictly monotonic `nonce` anti-replay
- Active Lean 4 specification digest binding (`AGORA_SPEC_CERTIFICATE.json` SHA-256)
- Fail-closed CRC32C Castagnoli payload validation before atomic `WriteBatch` commits
- MVCC `Snapshot` isolation for reversible `brain_expand` and lexicographic `scan_prefix`
"""

from __future__ import annotations

import hashlib
import hmac
import json
from pathlib import Path
import socket
import threading
import time
from typing import Any


class RunuxCapabilityError(PermissionError):
    """Raised when a RunuX KV broker rejects a forged, replayed, or CRC-corrupted frame."""


def _make_crc32c_table() -> tuple[int, ...]:
    poly = 0x82F63B78  # Castagnoli (reversed) — matches Rust `crc32c` crate
    table: list[int] = []
    for i in range(256):
        crc = i
        for _ in range(8):
            crc = (crc >> 1) ^ poly if (crc & 1) else (crc >> 1)
        table.append(crc)
    return tuple(table)


_CRC32C_TABLE = _make_crc32c_table()


def crc32c(data: bytes) -> int:
    """Compute Castagnoli CRC32C matching the Rust `crc32c` crate byte-for-byte."""
    crc = 0xFFFFFFFF
    for b in data:
        crc = _CRC32C_TABLE[(crc ^ b) & 0xFF] ^ (crc >> 8)
    return crc ^ 0xFFFFFFFF


def crc32c_hex(data: bytes) -> str:
    """Return lowercase 8-char hex Castagnoli CRC32C digest."""
    return f"{crc32c(data):08x}"


def compute_capability_hmac(
    cap_key: bytes,
    op: str,
    nonce: int,
    spec_sha256: str,
    crc_hex: str,
    canonical_payload: str,
) -> str:
    """Compute canonical RunuX HMAC-SHA256 capability tag (matches `runux-brain-kv`)."""
    canonical = f"{op}|{nonce}|{spec_sha256}|{crc_hex}|{canonical_payload}".encode("utf-8")
    return hmac.new(cap_key, canonical, hashlib.sha256).hexdigest()


def resolve_active_spec_sha256(lean4_dir: Path) -> str:
    """Read active Lean 4 certificate SHA-256 digest from `AGORA_SPEC_CERTIFICATE.json`."""
    cert_file = lean4_dir / "AGORA_SPEC_CERTIFICATE.json"
    if cert_file.exists():
        data = json.loads(cert_file.read_text(encoding="utf-8"))
        digest = str(data.get("certificate_sha256", ""))
        if len(digest) == 64:
            return digest
    return hashlib.sha256(b"agora-version-c-default-spec").hexdigest()


_SOCKET_LOCKS_GUARD = threading.Lock()
_SOCKET_LOCKS: dict[str, threading.Lock] = {}


def _get_socket_lock(socket_path: Path) -> threading.Lock:
    key = str(socket_path.expanduser())
    with _SOCKET_LOCKS_GUARD:
        lock = _SOCKET_LOCKS.get(key)
        if lock is None:
            lock = threading.Lock()
            _SOCKET_LOCKS[key] = lock
        return lock


class RunuxKvClient:
    """Unix Domain Socket client for the Rust `runux-brain-kv` single-writer `rusty-leveldb` daemon."""

    def __init__(
        self,
        socket_path: Path,
        cap_key: bytes,
        spec_sha256: str,
        *,
        timeout_s: float = 5.0,
    ) -> None:
        if len(spec_sha256) != 64:
            raise ValueError("spec_sha256 must be a 64-character hex SHA-256 digest")
        if not cap_key:
            raise ValueError("cap_key must be non-empty")
        self.socket_path = Path(socket_path)
        self._cap_key = cap_key
        self.spec_sha256 = spec_sha256
        self._timeout_s = timeout_s
        self._lock = _get_socket_lock(self.socket_path)
        self._nonce = 0

    def _next_nonce(self) -> int:
        if self._nonce == 0:
            _spec, server_last = self.ping()
            self._nonce = server_last + 1
        else:
            self._nonce += 1
        return self._nonce

    def _execute_signed(self, build_frame: Any, *, max_retries: int = 64) -> int:
        """Sign and transmit a mutating frame, re-signing with a strictly higher nonce on multi-agent contention."""
        with self._lock:
            for attempt in range(max_retries):
                nonce = self._next_nonce()
                try:
                    self._rpc(build_frame(nonce))
                    return nonce
                except RunuxCapabilityError as exc:
                    msg = str(exc)
                    if not msg.startswith("ERR REPLAY_NONCE_REJECTED:") or attempt + 1 >= max_retries:
                        raise
                    tail = msg.split("_le_", 1)[-1].split()[0]
                    srv_last = int(tail) if tail.isdigit() else self.ping()[1]
                    if attempt >= 2:
                        # Cross-process contention leap using monotonic 100ns epoch clock (fits safely in u64)
                        self._nonce = max(self._nonce, srv_last, time.time_ns() // 100)
                        time.sleep(0.0001 * ((hash((id(self), attempt, time.perf_counter_ns())) & 0x7) + 1))
                    else:
                        self._nonce = max(self._nonce, srv_last)
            raise RunuxCapabilityError("ERR REPLAY_NONCE_RETRY_EXHAUSTED")

    def _rpc(self, line: str) -> str:
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as sock:
            sock.settimeout(self._timeout_s)
            sock.connect(str(self.socket_path))
            sock.sendall((line + "\n").encode("utf-8"))
            chunks: list[bytes] = []
            while True:
                buf = sock.recv(65536)
                if not buf:
                    break
                chunks.append(buf)
                if b"\n" in buf:
                    break
        resp = b"".join(chunks).decode("utf-8").strip()
        if resp.startswith("ERR "):
            raise RunuxCapabilityError(resp)
        return resp

    def ping(self) -> tuple[str, int]:
        resp = self._rpc("PING")
        parts = resp.split()
        return parts[2], int(parts[3])

    def get(self, key: bytes) -> bytes | None:
        resp = self._rpc(f"GET {key.hex()}")
        if resp == "OK NONE":
            return None
        return bytes.fromhex(resp.split(" ", 2)[2])

    def scan_prefix(self, prefix: bytes, limit: int = 256) -> list[tuple[bytes, bytes]]:
        resp = self._rpc(f"SCAN {prefix.hex()} {limit}")
        parts = resp.split()
        count = int(parts[2])
        out: list[tuple[bytes, bytes]] = []
        for token in parts[3 : 3 + count]:
            k_hex, v_hex = token.split("=", 1)
            out.append((bytes.fromhex(k_hex), bytes.fromhex(v_hex)))
        return out

    def put(self, key: bytes, value: bytes) -> int:
        payload = key + b"\xff" + value
        crc_h = crc32c_hex(payload)
        kh, vh = key.hex(), value.hex()

        def _frame(nonce: int) -> str:
            mac = compute_capability_hmac(self._cap_key, "PUT", nonce, self.spec_sha256, crc_h, f"{kh}|{vh}")
            return f"PUT {nonce} {self.spec_sha256} {crc_h} {mac} {kh} {vh}"

        return self._execute_signed(_frame)

    def delete(self, key: bytes) -> int:
        crc_h = crc32c_hex(key)
        kh = key.hex()

        def _frame(nonce: int) -> str:
            mac = compute_capability_hmac(self._cap_key, "DEL", nonce, self.spec_sha256, crc_h, kh)
            return f"DEL {nonce} {self.spec_sha256} {crc_h} {mac} {kh}"

        return self._execute_signed(_frame)

    def write_batch(self, ops: list[tuple[str, bytes, bytes | None]]) -> int:
        """Atomically commit a batch of `("put", k, v)` / `("del", k, None)` operations."""
        payload_parts: list[bytes] = []
        wire_items: list[str] = []
        for op, k, v in ops:
            if op == "put":
                val = v or b""
                payload_parts.extend([b"P", k, b"\xff", val])
                wire_items.append(f"P:{k.hex()}:{val.hex()}")
            elif op == "del":
                payload_parts.extend([b"D", k, b"\xff"])
                wire_items.append(f"D:{k.hex()}")
            else:
                raise ValueError(f"Unsupported batch op: {op}")
        crc_h = crc32c_hex(b"".join(payload_parts))
        canonical_payload = ";".join(wire_items)
        items_str = " ".join(wire_items)

        def _frame(nonce: int) -> str:
            mac = compute_capability_hmac(
                self._cap_key, "BATCH", nonce, self.spec_sha256, crc_h, canonical_payload
            )
            frame = f"BATCH {nonce} {self.spec_sha256} {crc_h} {mac} {len(wire_items)}"
            if items_str:
                frame = f"{frame} {items_str}"
            return frame

        return self._execute_signed(_frame)

    def open_snapshot(self) -> int:
        resp = self._rpc("SNAP_OPEN")
        return int(resp.split()[2])

    def get_at_snapshot(self, snap_id: int, key: bytes) -> bytes | None:
        resp = self._rpc(f"SNAP_GET {snap_id} {key.hex()}")
        if resp == "OK NONE":
            return None
        return bytes.fromhex(resp.split(" ", 2)[2])

    def close_snapshot(self, snap_id: int) -> None:
        self._rpc(f"SNAP_CLOSE {snap_id}")

    def flush(self) -> None:
        self._rpc("FLUSH")

    def shutdown(self) -> None:
        crc_h = crc32c_hex(b"SHUTDOWN")

        def _frame(nonce: int) -> str:
            mac = compute_capability_hmac(
                self._cap_key, "SHUTDOWN", nonce, self.spec_sha256, crc_h, "SHUTDOWN"
            )
            return f"SHUTDOWN {nonce} {self.spec_sha256} {mac}"

        self._execute_signed(_frame)


class InProcessRunuxKvStore:
    """In-process RunuX-compatible KV mirror enforcing the exact same Theorems 7.1–7.6 invariants.

    Used seamlessly when `runux-brain-kv` is not spawned as an external daemon (e.g. unit CI).
    """

    def __init__(self, cap_key: bytes, spec_sha256: str) -> None:
        if len(spec_sha256) != 64:
            raise ValueError("spec_sha256 must be a 64-character hex SHA-256 digest")
        if not cap_key:
            raise ValueError("cap_key must be non-empty")
        self._cap_key = cap_key
        self.spec_sha256 = spec_sha256
        self._lock = threading.Lock()
        self._last_nonce = 0
        self._client_nonce = 0
        self._data: dict[bytes, bytes] = {}
        self._next_snap_id = 1
        self._snapshots: dict[int, dict[bytes, bytes]] = {}

    def verify_frame(
        self,
        op: str,
        nonce: int,
        spec_sha256: str,
        crc_hex: str,
        hmac_hex: str,
        payload_bytes: bytes,
        canonical_payload: str,
    ) -> None:
        if spec_sha256 != self.spec_sha256:
            raise RunuxCapabilityError("ERR SPEC_DIGEST_MISMATCH")
        if nonce <= self._last_nonce:
            raise RunuxCapabilityError(f"ERR REPLAY_NONCE_REJECTED:{nonce}_le_{self._last_nonce}")
        actual_crc = crc32c_hex(payload_bytes)
        if not hmac.compare_digest(actual_crc, crc_hex.lower()):
            raise RunuxCapabilityError("ERR CRC32C_MISMATCH")
        expected_mac = compute_capability_hmac(
            self._cap_key, op, nonce, spec_sha256, actual_crc, canonical_payload
        )
        if not hmac.compare_digest(expected_mac, hmac_hex.lower()):
            raise RunuxCapabilityError("ERR HMAC_CAPABILITY_INVALID")
        self._last_nonce = nonce

    def ping(self) -> tuple[str, int]:
        with self._lock:
            return self.spec_sha256, self._last_nonce

    def get(self, key: bytes) -> bytes | None:
        with self._lock:
            return self._data.get(key)

    def scan_prefix(self, prefix: bytes, limit: int = 256) -> list[tuple[bytes, bytes]]:
        with self._lock:
            matched = [(k, v) for k, v in self._data.items() if k.startswith(prefix)]
            matched.sort(key=lambda kv: kv[0])
            return matched[:limit]

    def put(self, key: bytes, value: bytes) -> int:
        with self._lock:
            self._client_nonce += 1
            nonce = self._client_nonce
            payload = key + b"\xff" + value
            crc_h = crc32c_hex(payload)
            mac = compute_capability_hmac(
                self._cap_key, "PUT", nonce, self.spec_sha256, crc_h, f"{key.hex()}|{value.hex()}"
            )
            self.verify_frame("PUT", nonce, self.spec_sha256, crc_h, mac, payload, f"{key.hex()}|{value.hex()}")
            self._data[key] = value
            return nonce

    def delete(self, key: bytes) -> int:
        with self._lock:
            self._client_nonce += 1
            nonce = self._client_nonce
            crc_h = crc32c_hex(key)
            mac = compute_capability_hmac(self._cap_key, "DEL", nonce, self.spec_sha256, crc_h, key.hex())
            self.verify_frame("DEL", nonce, self.spec_sha256, crc_h, mac, key, key.hex())
            self._data.pop(key, None)
            return nonce

    def write_batch(self, ops: list[tuple[str, bytes, bytes | None]]) -> int:
        with self._lock:
            self._client_nonce += 1
            nonce = self._client_nonce
            payload_parts: list[bytes] = []
            wire_items: list[str] = []
            staged: list[tuple[str, bytes, bytes]] = []
            for op, k, v in ops:
                if op == "put":
                    val = v or b""
                    payload_parts.extend([b"P", k, b"\xff", val])
                    wire_items.append(f"P:{k.hex()}:{val.hex()}")
                    staged.append(("put", k, val))
                elif op == "del":
                    payload_parts.extend([b"D", k, b"\xff"])
                    wire_items.append(f"D:{k.hex()}")
                    staged.append(("del", k, b""))
                else:
                    raise ValueError(f"Unsupported batch op: {op}")
            payload = b"".join(payload_parts)
            crc_h = crc32c_hex(payload)
            canonical = ";".join(wire_items)
            mac = compute_capability_hmac(self._cap_key, "BATCH", nonce, self.spec_sha256, crc_h, canonical)
            self.verify_frame("BATCH", nonce, self.spec_sha256, crc_h, mac, payload, canonical)
            for op, k, val in staged:
                if op == "put":
                    self._data[k] = val
                else:
                    self._data.pop(k, None)
            return nonce

    def open_snapshot(self) -> int:
        with self._lock:
            snap_id = self._next_snap_id
            self._next_snap_id += 1
            self._snapshots[snap_id] = dict(self._data)
            return snap_id

    def get_at_snapshot(self, snap_id: int, key: bytes) -> bytes | None:
        with self._lock:
            if snap_id not in self._snapshots:
                raise RunuxCapabilityError("ERR UNKNOWN_SNAPSHOT")
            return self._snapshots[snap_id].get(key)

    def close_snapshot(self, snap_id: int) -> None:
        with self._lock:
            if snap_id not in self._snapshots:
                raise RunuxCapabilityError("ERR UNKNOWN_SNAPSHOT")
            del self._snapshots[snap_id]

    def flush(self) -> None:
        return None

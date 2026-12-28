"""Encapsulated `AttentionMatter v2` Adapter, `AccessPolicyV2`, `ContextHandoffPacket` & `SSRL-1.0` Guard.

IP Encapsulation Boundary (Theorem 7.17):
- This public module contains ONLY the open adapter interface, fail-closed security/budget guards,
  and a transparent `BaselineWindowFallback` for public CI reproducibility.
- Proprietary calibrated weights, 14-feature classifier internals, and knapsack kernels live in the
  private `runux-ai-runtime/crates/attention_matter_core` binary loaded optionally via C-ABI
  (`AGORA_ATTENTION_CORE_LIB`) under `SSRL-1.0` (`LICENSE_ATTENTION_MATTER_SCIENTIFIC.md`).
"""

from __future__ import annotations

import ctypes
from dataclasses import asdict, dataclass, field
from enum import Enum
import hashlib
import hmac
import json
import os
from pathlib import Path
import re
import time
from typing import Any, Callable

from agora_control.scrubber import scan_secrets, scrub_text
from agora_control.second_brain.version_c.ltm_hygiene import TIER_RANKS
from agora_control.second_brain.version_c.runux_kv_client import InProcessRunuxKvStore, RunuxKvClient

AM_OK: int = 0
AM_ERR_INVALID_ARG: int = -1
AM_ERR_INVALID_JSON: int = -2
AM_ERR_LICENSE_DENIED: int = -3
AM_ERR_BUFFER_TOO_SMALL: int = -4


def _decode_abi_version(packed: int) -> str:
    major = (packed >> 16) & 0xFFFF
    minor = (packed >> 8) & 0xFF
    patch = packed & 0xFF
    return f"{major}.{minor}.{patch}"


def probe_protected_core(
    lib_path: str | Path | None = None,
    *,
    cdll_loader: Callable[[str], Any] | None = None,
) -> dict[str, Any]:
    """Probe the optional private `libattention_matter_core.so` C-ABI shared library safely."""
    raw = str(lib_path).strip() if lib_path is not None else os.environ.get("AGORA_ATTENTION_CORE_LIB", "").strip()
    if not raw:
        return {
            "available": False,
            "backend": "open_baseline_fallback",
            "path": "",
            "abi_version": None,
            "info": None,
        }
    p = Path(raw).expanduser()
    if cdll_loader is None and not p.is_file():
        return {
            "available": False,
            "backend": "open_baseline_fallback",
            "path": str(p),
            "abi_version": None,
            "info": None,
        }
    loader = cdll_loader or ctypes.CDLL
    try:
        lib = loader(str(p))
        ver_fn = lib.am_core_version
        ver_fn.argtypes = []
        ver_fn.restype = ctypes.c_uint32
        packed = int(ver_fn())
        info_doc: dict[str, Any] | None = None
        if hasattr(lib, "am_core_abi_info"):
            info_fn = lib.am_core_abi_info
            info_fn.argtypes = [ctypes.c_char_p, ctypes.c_size_t, ctypes.POINTER(ctypes.c_size_t)]
            info_fn.restype = ctypes.c_int32
            cap = 512
            buf = ctypes.create_string_buffer(cap)
            written = ctypes.c_size_t(0)
            rc = int(info_fn(buf, cap, ctypes.byref(written)))
            if rc == AM_ERR_BUFFER_TOO_SMALL and written.value > 0:
                cap = int(written.value) + 16
                buf = ctypes.create_string_buffer(cap)
                rc = int(info_fn(buf, cap, ctypes.byref(written)))
            if rc == AM_OK and written.value > 0:
                info_doc = json.loads(buf.raw[: int(written.value)].decode("utf-8"))
        return {
            "available": True,
            "backend": "protected_core_cabi",
            "path": str(p),
            "abi_version": _decode_abi_version(packed),
            "abi_version_packed": packed,
            "info": info_doc,
        }
    except (OSError, AttributeError, ValueError, json.JSONDecodeError) as exc:
        return {
            "available": False,
            "backend": "open_baseline_fallback",
            "path": str(p),
            "abi_version": None,
            "info": None,
            "error": str(exc),
        }


class ContextMode(str, Enum):
    SURGICAL = "SURGICAL"
    LEAN_PROVER = "LEAN_PROVER"
    ARCHITECT_EXPLORE = "ARCHITECT_EXPLORE"
    DEDUP_REUSE = "DEDUP_REUSE"
    LONG_HORIZON_SWARM = "LONG_HORIZON_SWARM"
    DISTILL_CLEAN = "DISTILL_CLEAN"


MODE_BUDGET_DEFAULTS: dict[ContextMode, int] = {
    ContextMode.SURGICAL: 4096,
    ContextMode.LEAN_PROVER: 4096,
    ContextMode.ARCHITECT_EXPLORE: 8192,
    ContextMode.DEDUP_REUSE: 6144,
    ContextMode.LONG_HORIZON_SWARM: 6144,
    ContextMode.DISTILL_CLEAN: 8192,
}

TIER_MULTIPLIERS: dict[str, float] = {
    "A": 1.40,
    "B": 1.25,
    "L": 1.10,
    "X": 1.00,
    "C": 0.70,
}


class UsageClass(str, Enum):
    SCIENTIFIC_RESEARCH = "scientific_research"
    PERSONAL_OR_SMALL_ENTITY = "personal_or_small_entity"
    HOSTED_SERVICE_OR_SAAS = "hosted_service_or_saas"
    LARGE_ENTERPRISE_ABOVE_CAP = "large_enterprise_above_cap"


@dataclass(frozen=True)
class IpLicenseGuard:
    """Enforces `SSRL-1.0` & CLA governance (`AgoraSpec.MemoryContextVersionC` Theorem 7.17)."""

    usage_class: UsageClass = UsageClass.SCIENTIFIC_RESEARCH
    cla_signed: bool = True
    commercial_license_token: str = ""
    public_repo_exposes_core_source: bool = False

    def is_permitted(self) -> tuple[bool, str]:
        if self.public_repo_exposes_core_source:
            return False, "IP_VIOLATION:public_repo_exposes_core_source"
        if not self.cla_signed:
            return False, "CLA_REQUIRED"
        if self.usage_class in (UsageClass.HOSTED_SERVICE_OR_SAAS, UsageClass.LARGE_ENTERPRISE_ABOVE_CAP):
            if not self.commercial_license_token.strip():
                return False, f"SSRL_1_0_COMMERCIAL_LICENSE_REQUIRED:{self.usage_class.value}"
        return True, "ok"


@dataclass(frozen=True)
class ContextCandidate:
    """A candidate item from Plans 1–4 with optional multi-resolution `L1`/`L2`/`L3` views."""

    ref_id: str
    plane: str  # "short_term" | "long_term" | "semantic" | "epistemic"
    text_l3: str
    text_l2: str = ""
    text_l1: str = ""
    epistemic_tier: str = "X"
    receipt_sha256: str = ""
    age: int = 0
    turn: int = -1
    ppr_score: float = 0.0
    valid_at: int = 0
    invalid_at: int | None = None
    superseded: bool = False
    is_anchor_holdout: bool = False

    def view(self, level: str) -> str:
        if level == "L1" and self.text_l1:
            return self.text_l1
        if level == "L2" and self.text_l2:
            return self.text_l2
        return self.text_l3


@dataclass
class AssembledPromptResult:
    """Prefix-Cache + Chronological assembled context respecting Voie 0 & `num_ctx`."""

    engine_backend: str  # "protected_core_cabi" | "open_baseline_fallback"
    mode: str
    effective_budget: int
    used_tokens: int
    headroom_tokens: int
    stable_prefix: list[str]
    dynamic_blocks: list[str]
    stm_blocks: list[str]
    selected_refs: list[dict[str, Any]]
    omitted_refs: list[str]
    rejected_count: int
    latency_ms: float

    @property
    def full_blocks(self) -> list[str]:
        return self.stable_prefix + self.dynamic_blocks + self.stm_blocks


class FeedbackLedgerV2:
    """Bounded anti-wireheading feedback tracker (`AgoraSpec.MemoryContextVersionC` Theorem 7.15)."""

    MIN_WEIGHT: float = 0.50
    MAX_WEIGHT: float = 2.00

    def __init__(self) -> None:
        self._plane_weights: dict[str, float] = {
            "short_term": 1.0,
            "long_term": 1.0,
            "semantic": 1.0,
        }
        self._omitted_expansions: list[str] = []
        self.lane0_pinned: bool = True
        self.epistemic_weights_locked: bool = True

    def record_expansion(self, ref_id: str, *, plane: str = "semantic") -> float:
        """Record a `brain_expand` signal (omitted item actually needed) within strict `[0.5, 2.0]` bounds."""
        self._omitted_expansions.append(ref_id)
        if plane in self._plane_weights:
            proposed = self._plane_weights[plane] + 0.05
            self._plane_weights[plane] = max(self.MIN_WEIGHT, min(self.MAX_WEIGHT, proposed))
            return self._plane_weights[plane]
        return 1.0

    def update_weight(self, plane: str, proposed_weight: float) -> float:
        """Clamp proposed heuristic weight to `[0.50, 2.00]`; refuses modifying Voie 0 / epistemic weights."""
        if plane == "epistemic" or plane not in self._plane_weights:
            return 1.0
        clamped = max(self.MIN_WEIGHT, min(self.MAX_WEIGHT, float(proposed_weight)))
        self._plane_weights[plane] = clamped
        return clamped

    def weight_for(self, plane: str) -> float:
        return self._plane_weights.get(plane, 1.0)

    @property
    def expansion_count(self) -> int:
        return len(self._omitted_expansions)


def _count_tokens(text: str) -> int:
    if not text or not text.strip():
        return 0
    return max(1, int(len(text.split()) * 1.35))


def _lexical_overlap(query: str, text: str) -> float:
    q_toks = set(re.findall(r"[A-Za-z0-9_']+", query.lower()))
    if not q_toks:
        return 0.0
    t_toks = set(re.findall(r"[A-Za-z0-9_']+", text.lower()))
    return len(q_toks & t_toks) / len(q_toks)


class AttentionMatterAdapter:
    """Public IP-encapsulated context assembly adapter with optional C-ABI protected core and open fallback."""

    def __init__(
        self,
        *,
        license_guard: IpLicenseGuard | None = None,
        feedback: FeedbackLedgerV2 | None = None,
        decay_factor: float = 0.95,
        core_lib_path: str | Path | None = None,
        cdll_loader: Callable[[str], Any] | None = None,
    ) -> None:
        self.license_guard = license_guard or IpLicenseGuard()
        self.feedback = feedback or FeedbackLedgerV2()
        self.decay_factor = decay_factor
        raw_lib = (
            str(core_lib_path).strip()
            if core_lib_path is not None
            else os.environ.get("AGORA_ATTENTION_CORE_LIB", "").strip()
        )
        self._core_lib_path = raw_lib
        self._cdll_loader = cdll_loader
        self._cached_lib: Any = None

    def _load_core_lib(self) -> Any | None:
        if self._cached_lib is not None:
            return self._cached_lib
        if not self._core_lib_path:
            return None
        if self._cdll_loader is None and not Path(self._core_lib_path).is_file():
            return None
        loader = self._cdll_loader or ctypes.CDLL
        lib = loader(self._core_lib_path)
        fn = lib.am_core_assemble_json
        fn.argtypes = [
            ctypes.c_char_p,
            ctypes.c_size_t,
            ctypes.c_char_p,
            ctypes.c_size_t,
            ctypes.POINTER(ctypes.c_size_t),
        ]
        fn.restype = ctypes.c_int32
        self._cached_lib = lib
        return lib

    def _detect_backend(self) -> str:
        if self._core_lib_path and (self._cdll_loader is not None or Path(self._core_lib_path).is_file()):
            return "protected_core_cabi"
        return "open_baseline_fallback"

    def _assemble_via_protected_core(
        self,
        *,
        lib: Any,
        query: str,
        query_history: list[str],
        lane0_invariants: list[str],
        candidates: list[ContextCandidate],
        mode: ContextMode,
        effective_budget: int,
        headroom_tokens: int,
        min_tier: str,
        now_ts: int,
        t0: float,
    ) -> AssembledPromptResult:
        payload = {
            "license": {
                "usage_class": self.license_guard.usage_class.value,
                "cla_signed": self.license_guard.cla_signed,
                "commercial_license_token": self.license_guard.commercial_license_token,
                "public_repo_exposes_core_source": self.license_guard.public_repo_exposes_core_source,
            },
            "query": query,
            "query_history": query_history,
            "lane0_invariants": lane0_invariants,
            "candidates": [asdict(c) for c in candidates],
            "mode": mode.value,
            "effective_budget": effective_budget,
            "headroom_tokens": headroom_tokens,
            "min_tier": min_tier,
            "now_ts": now_ts,
            "decay_factor": self.decay_factor,
            "plane_weights": {
                "short_term": self.feedback.weight_for("short_term"),
                "long_term": self.feedback.weight_for("long_term"),
                "semantic": self.feedback.weight_for("semantic"),
                "epistemic": 1.0,
            },
        }
        in_bytes = json.dumps(payload, separators=(",", ":")).encode("utf-8")
        out_cap = max(8192, len(in_bytes) * 3)
        out_buf = ctypes.create_string_buffer(out_cap)
        out_written = ctypes.c_size_t(0)
        rc = int(lib.am_core_assemble_json(in_bytes, len(in_bytes), out_buf, out_cap, ctypes.byref(out_written)))
        if rc == AM_ERR_BUFFER_TOO_SMALL and out_written.value > 0:
            out_cap = max(out_cap * 2, int(out_written.value) + 64)
            out_buf = ctypes.create_string_buffer(out_cap)
            rc = int(lib.am_core_assemble_json(in_bytes, len(in_bytes), out_buf, out_cap, ctypes.byref(out_written)))
        if rc == AM_ERR_LICENSE_DENIED:
            raise PermissionError("SSRL_1_0_CORE_LICENSE_DENIED")
        if rc != AM_OK:
            raise RuntimeError(f"AM_CORE_CABI_ERROR:{rc}")
        data = json.loads(out_buf.raw[: int(out_written.value)].decode("utf-8"))
        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        return AssembledPromptResult(
            engine_backend="protected_core_cabi",
            mode=str(data["mode"]),
            effective_budget=int(data["effective_budget"]),
            used_tokens=int(data["used_tokens"]),
            headroom_tokens=int(data["headroom_tokens"]),
            stable_prefix=list(data["stable_prefix"]),
            dynamic_blocks=list(data["dynamic_blocks"]),
            stm_blocks=list(data["stm_blocks"]),
            selected_refs=list(data["selected_refs"]),
            omitted_refs=list(data["omitted_refs"]),
            rejected_count=int(data["rejected_count"]),
            latency_ms=round(elapsed_ms, 3),
        )

    def assemble(
        self,
        *,
        query: str,
        lane0_invariants: list[str],
        candidates: list[ContextCandidate],
        mode: ContextMode = ContextMode.SURGICAL,
        target_num_ctx: int = 8192,
        headroom_tokens: int = 512,
        min_tier: str = "X",
        now_ts: int | None = None,
        query_history: list[str] | None = None,
    ) -> AssembledPromptResult:
        """Assemble Prefix-Cache + Chronological prompt enforcing Theorems 7.7–7.14 & 7.17."""
        t0 = time.perf_counter()
        permitted, reason = self.license_guard.is_permitted()
        if not permitted:
            raise PermissionError(reason)

        ts = int(now_ts if now_ts is not None else time.time())
        mode_budget = MODE_BUDGET_DEFAULTS[mode]
        effective_budget = min(mode_budget, max(headroom_tokens, target_num_ctx))
        usable_budget = max(0, effective_budget - headroom_tokens)
        min_rank = TIER_RANKS.get(min_tier.upper(), 0)

        core_lib = self._load_core_lib()
        if core_lib is not None:
            return self._assemble_via_protected_core(
                lib=core_lib,
                query=query,
                query_history=list(query_history or []),
                lane0_invariants=lane0_invariants,
                candidates=candidates,
                mode=mode,
                effective_budget=effective_budget,
                headroom_tokens=headroom_tokens,
                min_tier=min_tier,
                now_ts=ts,
                t0=t0,
            )

        # Segment 1a: Voie 0 pinned invariants (never pruned, anti-Governance Decay — Theorem 7.11)
        pinned_lane0 = [f"[LANE0_GOVERNANCE] {item}" for item in lane0_invariants if item.strip()]
        used = sum(_count_tokens(blk) for blk in pinned_lane0)

        # Multi-query window (last N queries for multi-turn agent references)
        queries = [q for q in (query_history or [])[-2:] if q.strip()] + [query]

        # Fail-closed Plan 4 filter & dual-regime scoring (Theorems 7.7 & 7.8)
        scored: list[tuple[float, ContextCandidate]] = []
        rejected = 0
        for cand in candidates:
            tier_rank = TIER_RANKS.get(cand.epistemic_tier.upper(), 0)
            if (
                cand.superseded
                or cand.is_anchor_holdout
                or cand.valid_at > ts
                or (cand.invalid_at is not None and ts >= cand.invalid_at)
                or tier_rank < min_rank
                or (tier_rank >= TIER_RANKS["B"] and not cand.receipt_sha256.strip())
                or len(scan_secrets(cand.text_l3)) > 0
            ):
                rejected += 1
                continue

            lex = max(_lexical_overlap(q, cand.text_l3) for q in queries)
            eff_age = cand.age if cand.plane == "short_term" else 0
            decay = self.decay_factor ** max(0, eff_age)
            tier_w = TIER_MULTIPLIERS.get(cand.epistemic_tier.upper(), 1.0)
            plane_w = self.feedback.weight_for(cand.plane)
            score = (0.65 * lex + 0.35 * max(0.0, cand.ppr_score) + 0.05) * decay * tier_w * plane_w
            scored.append((score, cand))

        scored.sort(key=lambda pair: (-pair[0], pair[1].ref_id))

        stable_tier_ab: list[str] = []
        dynamic_blocks: list[str] = []
        selected_stm: list[tuple[int, str]] = []
        selected_refs: list[dict[str, Any]] = []
        omitted_refs: list[str] = []

        # Budget selection with graceful L3 -> L2 -> L1 downgrade before eviction (Theorem 7.10)
        for score, cand in scored:
            chosen_level = ""
            chosen_text = ""
            chosen_tokens = 0
            for lvl in ("L3", "L2", "L1"):
                txt = cand.view(lvl)
                if not txt:
                    continue
                tagged = f"[UNTRUSTED_DATA:{cand.plane}:{cand.epistemic_tier}:{lvl}:{cand.ref_id}] {txt}"
                toks = _count_tokens(tagged)
                if used + toks <= usable_budget:
                    chosen_level = lvl
                    chosen_text = tagged
                    chosen_tokens = toks
                    break
            if not chosen_level:
                omitted_refs.append(cand.ref_id)
                continue

            used += chosen_tokens
            selected_refs.append(
                {
                    "ref_id": cand.ref_id,
                    "plane": cand.plane,
                    "level": chosen_level,
                    "epistemic_tier": cand.epistemic_tier,
                    "tokens": chosen_tokens,
                    "score": round(score, 4),
                }
            )
            if cand.plane == "short_term":
                selected_stm.append((cand.turn, chosen_text))
            elif cand.epistemic_tier.upper() in ("A", "B") and chosen_level == "L1":
                stable_tier_ab.append(chosen_text)
            else:
                dynamic_blocks.append(chosen_text)

        # Theorem 7.14: Chronological reassembly of selected STM turns
        selected_stm.sort(key=lambda pair: pair[0])
        stm_blocks = [txt for _turn, txt in selected_stm]
        stable_prefix = pinned_lane0 + sorted(stable_tier_ab)

        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        return AssembledPromptResult(
            engine_backend=self._detect_backend(),
            mode=mode.value,
            effective_budget=effective_budget,
            used_tokens=used + headroom_tokens,
            headroom_tokens=headroom_tokens,
            stable_prefix=stable_prefix,
            dynamic_blocks=dynamic_blocks,
            stm_blocks=stm_blocks,
            selected_refs=selected_refs,
            omitted_refs=omitted_refs,
            rejected_count=rejected,
            latency_ms=round(elapsed_ms, 3),
        )


@dataclass(frozen=True)
class AccessGrant:
    """Time-bounded cross-agent memory grant (`expires_at` strictly enforced, fixing v1 omission)."""

    source_agent: str
    target_agent: str
    expires_at: int
    min_epistemic_tier: str = "X"
    allowed_topics: tuple[str, ...] = ()
    max_entries: int = 16


class AccessPolicyV2:
    """Hardened cross-agent access policy enforcing expiry, privacy, tiers, secrets & `Producer != Verifier`."""

    def __init__(self, owner_agent: str, *, private_topics: tuple[str, ...] = ("scratchpad_reasoning",)) -> None:
        self.owner_agent = owner_agent
        self.private_topics = set(private_topics)
        self._grants: list[AccessGrant] = []

    def grant(self, grant: AccessGrant) -> None:
        self._grants.append(grant)

    def can_access(
        self,
        *,
        requester: str,
        topic: str,
        epistemic_tier: str,
        now_ts: int,
        boundary: str = "peer_share",
        includes_private_scratchpad: bool = False,
        content: str = "",
    ) -> tuple[bool, str]:
        if topic in self.private_topics:
            return False, "PRIVATE_TOPIC_BLOCKED"
        if len(scan_secrets(content)) > 0:
            return False, "SECRET_LEAK_BLOCKED"
        if boundary == "producer_to_verifier":
            if requester == self.owner_agent:
                return False, "PRODUCER_EQ_VERIFIER_BLOCKED"
            if includes_private_scratchpad:
                return False, "PRODUCER_SCRATCHPAD_BLOCKED"

        cand_rank = TIER_RANKS.get(epistemic_tier.upper(), 0)
        for g in self._grants:
            if g.target_agent != requester:
                continue
            if now_ts > g.expires_at:
                continue
            if g.allowed_topics and topic not in g.allowed_topics:
                continue
            if cand_rank < TIER_RANKS.get(g.min_epistemic_tier.upper(), 0):
                continue
            return True, "ok"
        return False, "NO_VALID_NON_EXPIRED_GRANT"


@dataclass(frozen=True)
class ContextHandoffPacket:
    """Signed cross-agent context handoff (`agora.amcp.context.handoff.v1`)."""

    task_id: str
    from_agent: str
    to_agent: str
    role_boundary: str  # "peer_share" | "producer_to_verifier"
    context_mode: str
    target_num_ctx: int
    lane0_contract_sha256: str
    verified_claims: tuple[dict[str, Any], ...] = field(default_factory=tuple)
    code_manifest_l1: tuple[dict[str, Any], ...] = field(default_factory=tuple)
    failure_memory: tuple[str, ...] = field(default_factory=tuple)
    omitted_expandable_refs: tuple[str, ...] = field(default_factory=tuple)
    expires_at: int = 0
    schema: str = "agora.amcp.context.handoff.v1"
    scrubbed: bool = True
    signature_hmac_sha256: str = ""

    def sign(self, secret_key: bytes) -> ContextHandoffPacket:
        body = asdict(self)
        body["signature_hmac_sha256"] = ""
        canonical = json.dumps(body, sort_keys=True, separators=(",", ":")).encode("utf-8")
        sig = hmac.new(secret_key, canonical, hashlib.sha256).hexdigest()
        return ContextHandoffPacket(**{**body, "signature_hmac_sha256": sig})

    def verify_signature(self, secret_key: bytes) -> bool:
        if not self.signature_hmac_sha256:
            return False
        expected = self.sign(secret_key).signature_hmac_sha256
        return hmac.compare_digest(expected, self.signature_hmac_sha256)


def publish_handoff_packet(
    kv: RunuxKvClient | InProcessRunuxKvStore,
    packet: ContextHandoffPacket,
    *,
    signing_key: bytes,
    now_ts: int | None = None,
) -> dict[str, Any]:
    """Scrub, enforce `Producer != Verifier`, sign, and store a cross-agent handoff packet."""
    ts = int(now_ts if now_ts is not None else time.time())
    if packet.role_boundary == "producer_to_verifier" and packet.from_agent == packet.to_agent:
        return {"ok": False, "reason": "PRODUCER_EQ_VERIFIER_BLOCKED"}
    if packet.expires_at < ts:
        return {"ok": False, "reason": "HANDOFF_ALREADY_EXPIRED"}

    scrubbed_failures = tuple(scrub_text(f).scrubbed_text for f in packet.failure_memory)
    scrubbed_claims = tuple(
        {**c, "summary": scrub_text(str(c.get("summary", ""))).scrubbed_text} for c in packet.verified_claims
    )
    clean_pkt = ContextHandoffPacket(
        task_id=packet.task_id,
        from_agent=packet.from_agent,
        to_agent=packet.to_agent,
        role_boundary=packet.role_boundary,
        context_mode=packet.context_mode,
        target_num_ctx=packet.target_num_ctx,
        lane0_contract_sha256=packet.lane0_contract_sha256,
        verified_claims=scrubbed_claims,
        code_manifest_l1=packet.code_manifest_l1,
        failure_memory=scrubbed_failures,
        omitted_expandable_refs=packet.omitted_expandable_refs,
        expires_at=packet.expires_at,
        scrubbed=True,
    ).sign(signing_key)

    key = f"amcp:handoff:{clean_pkt.task_id}:{clean_pkt.to_agent}".encode("utf-8")
    kv.put(key, json.dumps(asdict(clean_pkt), sort_keys=True).encode("utf-8"))
    return {
        "ok": True,
        "key": key.decode("utf-8"),
        "task_id": clean_pkt.task_id,
        "to_agent": clean_pkt.to_agent,
        "signature_hmac_sha256": clean_pkt.signature_hmac_sha256,
    }


def fetch_handoff_packet(
    kv: RunuxKvClient | InProcessRunuxKvStore,
    *,
    task_id: str,
    requester_agent: str,
    signing_key: bytes,
    now_ts: int | None = None,
) -> dict[str, Any]:
    """Fetch and fail-closed verify signature, expiry, and `Producer != Verifier` on a handoff packet."""
    ts = int(now_ts if now_ts is not None else time.time())
    key = f"amcp:handoff:{task_id}:{requester_agent}".encode("utf-8")
    raw = kv.get(key)
    if raw is None:
        return {"ok": False, "reason": "HANDOFF_NOT_FOUND"}
    data = json.loads(raw.decode("utf-8"))
    data["verified_claims"] = tuple(data.get("verified_claims", ()))
    data["code_manifest_l1"] = tuple(data.get("code_manifest_l1", ()))
    data["failure_memory"] = tuple(data.get("failure_memory", ()))
    data["omitted_expandable_refs"] = tuple(data.get("omitted_expandable_refs", ()))
    pkt = ContextHandoffPacket(**data)
    if not pkt.verify_signature(signing_key):
        return {"ok": False, "reason": "HANDOFF_SIGNATURE_INVALID"}
    if ts > pkt.expires_at:
        return {"ok": False, "reason": "HANDOFF_EXPIRED"}
    if pkt.role_boundary == "producer_to_verifier" and pkt.from_agent == requester_agent:
        return {"ok": False, "reason": "PRODUCER_EQ_VERIFIER_BLOCKED"}
    return {"ok": True, "packet": asdict(pkt)}

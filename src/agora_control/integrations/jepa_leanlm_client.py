"""SSRF-guarded HTTP client for JEPA-LeanLM v2 (:8094), CPU Embedder (:8096), Ollama (:11434), and HiveMind OpenRouter."""

from __future__ import annotations

from dataclasses import dataclass
import json
from typing import Any
from urllib.parse import urlparse
import urllib.request


ALLOWED_LOCAL_HOSTS: frozenset[str] = frozenset({"127.0.0.1", "localhost", "::1"})
ALLOWED_REMOTE_HOSTS: frozenset[str] = frozenset({"hivemind-openrouter-cfhmhmvv5a-uc.a.run.app"})


def validate_endpoint_url(url: str, *, allow_remote_openrouter: bool = False) -> str:
    """Enforce loopback-only SSRF guard (with optional explicit allowlist for HiveMind OpenRouter HTTPS)."""
    parsed = urlparse(url)
    host = (parsed.hostname or "").lower()
    if parsed.scheme == "http" and host in ALLOWED_LOCAL_HOSTS:
        return url
    if allow_remote_openrouter and parsed.scheme == "https" and host in ALLOWED_REMOTE_HOSTS:
        return url
    raise ValueError(f"SSRF guard blocked disallowed endpoint URL: '{url}'")


def _http_json(
    url: str,
    *,
    payload: dict[str, Any] | None = None,
    timeout_s: float = 10.0,
    allow_remote_openrouter: bool = False,
) -> dict[str, Any]:
    safe_url = validate_endpoint_url(url, allow_remote_openrouter=allow_remote_openrouter)
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    headers = {"Accept": "application/json"}
    if data is not None:
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(safe_url, data=data, headers=headers, method="POST" if data is not None else "GET")
    with urllib.request.urlopen(req, timeout=timeout_s) as resp:
        return json.loads(resp.read().decode("utf-8"))


@dataclass(frozen=True)
class JepaLeanLMClient:
    """Client for local JEPA-LeanLM v2 (:8094), CPU-only Run 6F embedder (:8096, 0 MiB VRAM), and Ollama (:11434)."""

    jepa_base_url: str = "http://127.0.0.1:8094"
    embed_base_url: str = "http://127.0.0.1:8096"
    ollama_base_url: str = "http://127.0.0.1:11434"
    openrouter_base_url: str = "https://hivemind-openrouter-cfhmhmvv5a-uc.a.run.app"
    timeout_s: float = 45.0

    def v2_health(self) -> dict[str, Any]:
        return _http_json(f"{self.jepa_base_url}/v2/health", timeout_s=self.timeout_s)

    def retrieve_premises(self, query: str, *, domain_filter: str | None = None, top_k: int = 5) -> dict[str, Any]:
        body: dict[str, Any] = {"query": query, "top_k": top_k}
        if domain_filter:
            body["domain_filter"] = domain_filter
        return _http_json(f"{self.jepa_base_url}/v2/jepa/retrieve", payload=body, timeout_s=self.timeout_s)

    def score_trap(self, target_signature: str, candidate_proof: str) -> dict[str, Any]:
        return _http_json(
            f"{self.jepa_base_url}/v2/jepa/score_trap",
            payload={"target_signature": target_signature, "candidate_proof": candidate_proof},
            timeout_s=self.timeout_s,
        )

    def embed_cpu_1536(self, texts: list[str], *, model: str = "jepa-leanlm-v2-infonce:latest") -> list[list[float]]:
        """Compute 1536-dim Run 6F embeddings strictly on CPU (0 MiB GPU VRAM)."""
        resp = _http_json(
            f"{self.embed_base_url}/v1/embeddings",
            payload={"model": model, "input": texts},
            timeout_s=self.timeout_s,
        )
        return [list(item["embedding"]) for item in resp.get("data", [])]

    def list_ollama_models(self) -> list[str]:
        """List locally installed Ollama tags without loading any model into GPU VRAM."""
        resp = _http_json(f"{self.ollama_base_url}/api/tags", timeout_s=self.timeout_s)
        return [str(m.get("name", "")) for m in resp.get("models", []) if m.get("name")]

    def list_openrouter_models(self) -> list[str]:
        """Query HiveMind OpenRouter public /v1/models catalog."""
        resp = _http_json(
            f"{self.openrouter_base_url}/v1/models",
            timeout_s=self.timeout_s,
            allow_remote_openrouter=True,
        )
        return [str(m.get("id", "")) for m in resp.get("data", []) if m.get("id")]

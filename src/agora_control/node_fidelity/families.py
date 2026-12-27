"""Model families for the rule "producer and verifier come from different families", with the aliases the node files use."""

from __future__ import annotations

from agora_control.loops.egm_goldfish_verifier import canonical_model_family

ALIASES = {"agy": "gemini", "antigravity": "gemini", "hermes-gemini": "gemini"}
MODEL_FAMILIES = frozenset({"claude", "gemini", "openai", "qwen", "gemma", "llama", "deepseek", "mistral", "jepa_local", "gwaya_local", "deterministic_oracle"})


def family_of(name: str | None) -> str:
    """Canonical family of a model name ('' when empty). `agy` is Gemini."""
    if not name or not str(name).strip():
        return ""
    key = str(name).strip().lower()
    for alias, family in ALIASES.items():
        if key == alias or key.startswith(alias + ":") or key.startswith(alias + " "):
            return family
    return canonical_model_family(key)


def distinct(producer: str | None, verifier: str | None) -> bool:
    a, b = family_of(producer), family_of(verifier)
    return bool(a) and bool(b) and a != b


def is_model(name: str | None) -> bool:
    return family_of(name) in MODEL_FAMILIES

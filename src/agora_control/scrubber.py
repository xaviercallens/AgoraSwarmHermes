"""Zero-trust secret, credential, email, and machine-path scrubber for STM/Wiki/PR safety."""

from __future__ import annotations

from dataclasses import dataclass
import re


SECRET_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("github_pat", re.compile(r"\b(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{20,}\b")),
    ("github_fine_pat", re.compile(r"\bgithub_pat_[A-Za-z0-9_]{20,}\b")),
    ("hf_token", re.compile(r"\bhf_[A-Za-z0-9]{20,}\b")),
    ("openai_like_key", re.compile(r"\bsk-[A-Za-z0-9_-]{20,}\b")),
    ("gcp_api_key", re.compile(r"\bAIza[0-9A-Za-z_-]{30,}\b")),
    ("aws_access_key", re.compile(r"\bAKIA[0-9A-Z]{16}\b")),
    ("slack_token", re.compile(r"\bxox[baprs]-[0-9A-Za-z-]{10,}\b")),
    ("hivemind_key", re.compile(r"\bhm-[A-Za-z0-9_-]{20,}\b")),
    ("private_key_block", re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----")),
    ("zenodo_env", re.compile(r"ZENODO_TOKEN=[A-Za-z0-9_-]{8,}")),
)

PII_AND_PATH_PATTERNS: tuple[tuple[str, re.Pattern[str], str], ...] = (
    ("email", re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b"), "[REDACTED_EMAIL]"),
    ("linux_home_path", re.compile(r"/home/[A-Za-z0-9._-]+"), "/home/[USER]"),
    ("macos_home_path", re.compile(r"/Users/[A-Za-z0-9._-]+"), "/Users/[USER]"),
)


@dataclass(frozen=True)
class ScrubReport:
    """Result of zero-trust scrubbing."""

    scrubbed_text: str
    secret_hits: tuple[str, ...]
    pii_hits: int

    @property
    def has_secrets(self) -> bool:
        return len(self.secret_hits) > 0


def scan_secrets(text: str) -> list[str]:
    """Return all secret pattern names matched in ``text`` without ever echoing raw secret values."""
    hits: list[str] = []
    for name, pattern in SECRET_PATTERNS:
        if pattern.search(text):
            hits.append(name)
    return hits


def scrub_text(text: str, *, redact_paths_and_emails: bool = True) -> ScrubReport:
    """Deterministically redact secrets, emails, and machine paths before Redis/GCS/Wiki persistence."""
    cleaned = text
    matched_secrets: list[str] = []
    for name, pattern in SECRET_PATTERNS:
        cleaned, count = pattern.subn(f"[REDACTED_{name.upper()}]", cleaned)
        if count > 0:
            matched_secrets.append(name)

    pii_count = 0
    if redact_paths_and_emails:
        for _name, pattern, replacement in PII_AND_PATH_PATTERNS:
            cleaned, count = pattern.subn(replacement, cleaned)
            pii_count += count

    return ScrubReport(
        scrubbed_text=cleaned,
        secret_hits=tuple(matched_secrets),
        pii_hits=pii_count,
    )

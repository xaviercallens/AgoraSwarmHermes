"""Input checks shared by the modules of the verification ladder (private).

Three rules, kept in one place so that the modules cannot drift apart:

- a text or a name holds no control character (Unicode category Cc, NUL included), no invisible
  format character such as a zero-width space (Cf), no line or paragraph separator (Zl, Zp), no lone
  surrogate (Cs) and none of the blank filler characters U+3164 and U+2800;
- a path is not empty, not blank and holds no NUL byte;
- a name has no leading or trailing blank;
- a repository is named ``name`` or ``owner/name``, in the ASCII characters GitHub allows, with no ``.`` or
  ``..`` component and no component that starts with a dash (it would read as a command option);
- a timestamp is ``YYYY-MM-DDTHH:MM:SSZ``, with 1 to 6 digits of fractional seconds as an option.
  Nothing else is read: no numeric offset, no compact form, no date alone.
"""

from __future__ import annotations

from datetime import datetime
import os
from pathlib import Path
import re
import unicodedata

_HIDDEN_CATEGORIES = frozenset({"Cc", "Cf", "Cs", "Zl", "Zp"})
# Printable-looking characters that draw nothing: the Hangul filler and the blank braille pattern.
_FILLER_CHARACTERS = frozenset({"\u3164", "\u2800"})
_REPO_RE = re.compile(r"[A-Za-z0-9._-]+(?:/[A-Za-z0-9._-]+)?")
_UTC_RE = re.compile(r"([0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2})(?:\.([0-9]{1,6}))?Z")


def require_text(value: object, name: str) -> str:
    """A non-blank string without control, invisible or separator characters."""
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{name} must be a non-empty string")
    if any(unicodedata.category(char) in _HIDDEN_CATEGORIES or char in _FILLER_CHARACTERS for char in value):
        raise ValueError(f"{name} holds a control or invisible character")
    return value


def require_name(value: object, name: str) -> str:
    """Like ``require_text``, and without a leading or trailing blank."""
    text = require_text(value, name)
    if text != text.strip():
        raise ValueError(f"{name} has a leading or trailing blank")
    return text


def require_repo(value: object, name: str) -> str:
    """A repository name: ``name`` or ``owner/name``; never a path, a dot component or a leading dash."""
    text = require_name(value, name)
    parts = text.split("/")
    if _REPO_RE.fullmatch(text) is None or any(part in (".", "..") or part.startswith("-") for part in parts):
        raise ValueError(f"{name} is not a repository name: {value!r}")
    return text


def parse_utc(value: object, name: str = "utc") -> datetime:
    """Read ``YYYY-MM-DDTHH:MM:SS[.f]Z`` as an aware datetime; anything else is refused."""
    match = _UTC_RE.fullmatch(value) if isinstance(value, str) else None
    if match is None:
        raise ValueError(f"{name} must be YYYY-MM-DDTHH:MM:SS[.ffffff]Z, got {value!r}")
    base, fraction = match.groups()
    try:
        return datetime.fromisoformat(f"{base}.{(fraction or '').ljust(6, '0')}+00:00")
    except ValueError:
        raise ValueError(f"{name} is not a real date and time: {value!r}") from None


def require_path(value: object, name: str) -> Path:
    """A path given as a string or a path-like object; any other type is refused with ``ValueError``.

    An empty or blank path (it would be the current directory) and a path with a NUL byte are refused.
    """
    if not isinstance(value, (str, os.PathLike)):
        raise ValueError(f"{name} must be a path, got {type(value).__name__}")
    try:
        text = os.fspath(value)
    except TypeError:  # a path-like object that gives neither text nor bytes
        raise ValueError(f"{name} must be a text path, got {value!r}") from None
    if not isinstance(text, str):  # a path-like object that gives bytes
        raise ValueError(f"{name} must be a text path, got {value!r}")
    if not text.strip():
        raise ValueError(f"{name} must not be empty or blank")
    if "\0" in text:
        raise ValueError(f"{name} holds a NUL character")
    return Path(text)

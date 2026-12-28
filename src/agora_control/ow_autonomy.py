"""Open-weight autonomy experiment: deterministic core (no network except loopback Ollama).

The night waves let a *local* open-weight model propose one small improvement per
attempt on a frozen set of repositories.  The model only ever produces text
(a file pick list, then a proposal with SEARCH/REPLACE edit blocks).  Everything
else -- turning the edits into a diff, checking that diff against a fixed policy,
running the repository's checks in a network-less sandbox, committing, pushing a
draft PR -- is done by the deterministic wrapper in
``scripts/run_ow_autonomy_wave.py``.  The model never gets a shell, git or gh.

This module holds the parts that need no subprocess or GPU, so they can be unit
tested with a fake model:

* :class:`LocalOllamaClient` -- refuses any base URL that is not loopback, logs
  every request (requested model, returned model, token counts, seconds).
* :func:`job_environment` -- allowlist environment for the night job; frontier
  provider keys can never reach it.
* :func:`parse_proposal` / :func:`apply_edits` -- SEARCH/REPLACE blocks to new
  file contents (a 7B model writes unreliable unified-diff hunk headers, so the
  wrapper computes the diff itself).
* :func:`validate_diff` -- the fixed policy: no CI/workflow files, no dependency
  or toolchain files, no secrets, no deletions/renames/mode changes/symlinks/binary,
  at most ``MAX_CHANGED_LINES`` changed lines and ``MAX_FILES`` files.
* :class:`NightState` -- caps (2 PRs per repo, 10 per night) shared by the three
  waves under ``flock``.
"""

from __future__ import annotations

from agora_control import _flock as fcntl
import hashlib
import ipaddress
import json
import re
import time
import urllib.parse
import urllib.request
from collections import Counter
from collections.abc import Callable, Iterable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
from typing import Any

from agora_control.scrubber import scan_secrets

MAX_CHANGED_LINES = 100
MAX_FILES = 5
MAX_PRS_PER_REPO = 2
MAX_PRS_TOTAL = 10
PR_LABEL = "open-weight-autonomy"
BRANCH_RE = re.compile(r"^auto/ow-\d{8}-\d{1,3}$")

LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})

# Environment variables the night job may inherit.  Everything else (notably any
# ANTHROPIC_/OPENAI_/GEMINI_/OPENROUTER_ key) is dropped, not merely unset.
ENV_ALLOWLIST = ("HOME", "USER", "LOGNAME", "LANG", "LC_ALL", "TZ", "XDG_RUNTIME_DIR",
                 "DBUS_SESSION_BUS_ADDRESS")
FRONTIER_KEY_RE = re.compile(
    r"(ANTHROPIC|OPENAI|GEMINI|GOOGLE_API|GOOGLE_GENAI|OPENROUTER|NOUS|XAI|DEEPSEEK|MISTRAL|"
    r"GROQ|TOGETHER|COHERE|FIREWORKS|AZURE_OPENAI|VERTEX|HF_TOKEN|HUGGING)", re.IGNORECASE)

# --- diff policy -------------------------------------------------------------------------

CI_PATTERNS = (
    re.compile(r"(^|/)\.github/"),
    re.compile(r"(^|/)\.gitlab-ci\.ya?ml$"),
    re.compile(r"(^|/)\.gitlab/"),
    re.compile(r"(^|/)\.circleci/"),
    re.compile(r"(^|/)Jenkinsfile$"),
    re.compile(r"(^|/)azure-pipelines\.ya?ml$"),
    re.compile(r"(^|/)\.travis\.ya?ml$"),
    re.compile(r"(^|/)\.pre-commit-config\.ya?ml$"),
    re.compile(r"(^|/)\.buildkite/"),
    re.compile(r"(^|/)cloudbuild\.ya?ml$"),
    re.compile(r"(^|/)Dockerfile[^/]*$"),
    re.compile(r"(^|/)docker-compose[^/]*\.ya?ml$"),
    re.compile(r"(^|/)Makefile$"),
)
DEPENDENCY_PATTERNS = (
    re.compile(r"(^|/)pyproject\.toml$"),
    re.compile(r"(^|/)requirements[^/]*\.(txt|in)$"),
    re.compile(r"(^|/)setup\.(py|cfg)$"),
    re.compile(r"(^|/)Pipfile(\.lock)?$"),
    re.compile(r"(^|/)(poetry|uv|pdm)\.lock$"),
    re.compile(r"(^|/)environment[^/]*\.ya?ml$"),
    re.compile(r"(^|/)Cargo\.(toml|lock)$"),
    re.compile(r"(^|/)rust-toolchain(\.toml)?$"),
    re.compile(r"(^|/)package(-lock)?\.json$"),
    re.compile(r"(^|/)(yarn|pnpm-lock)\.(lock|yaml)$"),
    re.compile(r"(^|/)go\.(mod|sum)$"),
    re.compile(r"(^|/)lean-toolchain$"),
    re.compile(r"(^|/)lakefile\.(lean|toml)$"),
    re.compile(r"(^|/)lake-manifest\.json$"),
    re.compile(r"(^|/)\.gitmodules$"),
    re.compile(r"(^|/)\.gitattributes$"),
    re.compile(r"(^|/)\.cargo/"),  # cargo config can set rustc-wrapper / linker
    re.compile(r"(^|/)(\.npmrc|\.yarnrc[^/]*|pip\.conf|\.python-version)$"),
)
SECRET_PATH_PATTERNS = (
    re.compile(r"(^|/)\.env([.\w-]*)$"),
    re.compile(r"\.(pem|key|p12|pfx|jks|keystore)$", re.IGNORECASE),
    re.compile(r"(^|/)id_(rsa|ed25519|ecdsa)"),
    re.compile(r"(^|/)[^/]*(credential|secret)[^/]*$", re.IGNORECASE),
    re.compile(r"(^|/)\.(npmrc|pypirc|netrc)$"),
)
DATA_PATTERNS = (
    re.compile(r"\.(csv|tsv|parquet|feather|h5|hdf5|npz|npy|pkl|pickle|pt|pth|safetensors|gguf|"
               r"bin|sqlite|db|zip|gz|tar|xz|bz2|7z|png|jpe?g|gif|pdf|ipynb)$", re.IGNORECASE),
    re.compile(r"(^|/)(data|datasets|corpus|artifacts|checkpoints)/"),
)


class PolicyViolation(ValueError):
    """Raised when a proposal or diff breaks the fixed safety policy."""


class NonLocalEndpointError(PolicyViolation):
    """Raised when a model endpoint is not on the loopback interface."""


def assert_local_base_url(base_url: str) -> str:
    """Return ``base_url`` normalised, or raise if it is not plain-HTTP loopback."""
    parsed = urllib.parse.urlparse(base_url)
    if parsed.scheme != "http":
        raise NonLocalEndpointError(f"refused non-http model endpoint scheme: {parsed.scheme!r}")
    host = (parsed.hostname or "").lower()
    if host not in LOOPBACK_HOSTS:
        try:
            if not ipaddress.ip_address(host).is_loopback:
                raise NonLocalEndpointError(f"refused non-local model endpoint host: {host!r}")
        except ValueError as exc:
            raise NonLocalEndpointError(f"refused non-local model endpoint host: {host!r}") from exc
    if parsed.username or parsed.password:
        raise NonLocalEndpointError("refused model endpoint with credentials")
    return f"http://{parsed.netloc}"


def job_environment(source: dict[str, str], *, extra: dict[str, str] | None = None) -> dict[str, str]:
    """Allowlisted environment for the job.  Frontier provider keys never pass."""
    env = {k: v for k, v in source.items() if k in ENV_ALLOWLIST}
    env.update(extra or {})
    leaked = sorted(k for k in env if FRONTIER_KEY_RE.search(k))
    if leaked:
        raise PolicyViolation(f"frontier credential names in job env: {leaked}")
    return env


def frontier_keys_present(env: dict[str, str]) -> list[str]:
    """Names (never values) of provider-key-like variables in ``env``."""
    return sorted(k for k in env if FRONTIER_KEY_RE.search(k) and env.get(k))


# --- model client ------------------------------------------------------------------------

@dataclass
class ChatResult:
    text: str
    model_requested: str
    model_returned: str
    prompt_tokens: int
    completion_tokens: int
    seconds: float
    done_reason: str = ""  # "stop" | "length" | ... as returned by Ollama ("" when absent)


Transport = Callable[[str, dict[str, Any], float], dict[str, Any]]


def _urllib_transport(url: str, payload: dict[str, Any], timeout_s: float) -> dict[str, Any]:
    req = urllib.request.Request(url, data=json.dumps(payload).encode(),
                                 headers={"Content-Type": "application/json"}, method="POST")
    # No proxies: a loopback request must never be routed through an HTTP proxy.
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    with opener.open(req, timeout=timeout_s) as resp:  # noqa: S310 (loopback only, checked)
        return json.loads(resp.read().decode())


class LocalOllamaClient:
    """Minimal Ollama ``/api/chat`` client, loopback only, every request logged."""

    def __init__(self, base_url: str, model: str, *, num_ctx: int = 12288,
                 request_log: Path | None = None, transport: Transport | None = None,
                 keep_alive: str = "20m") -> None:
        self.base_url = assert_local_base_url(base_url)
        self.model = model
        self.num_ctx = num_ctx
        self.request_log = request_log
        self.keep_alive = keep_alive
        self._transport = transport or _urllib_transport
        self.calls: list[ChatResult] = []

    def _post(self, path: str, payload: dict[str, Any], timeout_s: float) -> dict[str, Any]:
        url = assert_local_base_url(self.base_url) + path  # re-checked on every request
        return self._transport(url, payload, timeout_s)

    def chat(self, system: str, user: str, *, timeout_s: float = 600.0,
             temperature: float = 0.2, tag: str = "", seed: int = 20261221,
             num_predict: int = 2048, think: bool | None = None,
             extra_options: dict[str, Any] | None = None) -> ChatResult:
        """One chat request.  ``seed``, ``num_predict``, ``think`` (top-level Ollama field, omitted
        when None) and ``extra_options`` (for example ``num_gpu``) are for callers that draw several
        candidates; the defaults are the night-wave values.  No option can change the endpoint."""
        options: dict[str, Any] = {"num_ctx": self.num_ctx, "num_predict": num_predict,
                                   "temperature": temperature, "seed": seed}
        options.update(extra_options or {})
        payload: dict[str, Any] = {
            "model": self.model,
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
            "stream": False,
            "keep_alive": self.keep_alive,
            "options": options,
        }
        if think is not None:
            payload["think"] = think
        t0 = time.time()
        data = self._post("/api/chat", payload, timeout_s)
        dt = round(time.time() - t0, 2)
        returned = str(data.get("model", ""))
        result = ChatResult(
            text=str((data.get("message") or {}).get("content", "")),
            model_requested=self.model, model_returned=returned,
            prompt_tokens=int(data.get("prompt_eval_count") or 0),
            completion_tokens=int(data.get("eval_count") or 0), seconds=dt,
            done_reason=str(data.get("done_reason") or ""))
        self.calls.append(result)
        self._log({"tag": tag, "endpoint": self.base_url + "/api/chat",
                   "model_requested": self.model, "model_returned": returned,
                   "prompt_tokens": result.prompt_tokens,
                   "completion_tokens": result.completion_tokens, "seconds": dt,
                   "seed": seed, "done_reason": result.done_reason,
                   "prompt_sha256": prompt_hash(system, user)})
        if returned and returned != self.model:
            raise PolicyViolation(f"model mismatch: asked {self.model!r}, got {returned!r}")
        return result

    def unload(self) -> None:
        self._post("/api/generate", {"model": self.model, "keep_alive": 0}, 60.0)
        self._log({"tag": "unload", "endpoint": self.base_url + "/api/generate",
                   "model_requested": self.model})

    def _log(self, row: dict[str, Any]) -> None:
        if self.request_log is None:
            return
        row = {"ts": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), **row}
        self.request_log.parent.mkdir(parents=True, exist_ok=True)
        with self.request_log.open("a") as fh:
            fh.write(json.dumps(row) + "\n")


def prompt_hash(system: str, user: str) -> str:
    return hashlib.sha256((system + "\n\x00\n" + user).encode()).hexdigest()


# --- prompts -----------------------------------------------------------------------------

SYSTEM_PROMPT = (
    "You are an autonomous software maintainer. You improve open-source repositories with "
    "SMALL, SAFE, USEFUL changes: fix documentation errors or typos, clarify a README, add or "
    "improve a unit test, add a missing docstring or type hint, or fix a small, obvious bug. "
    "Rules: change at most 100 lines in at most 3 files; never touch CI/workflow files, "
    "dependency or lock files, secrets, data files or binary files; never delete files; never "
    "invent functions or APIs that you have not seen in the files shown to you. "
    "You cannot run code. Be precise and conservative."
)


def pick_files_prompt(repo: str, readme: str, tree: list[str], previous_titles: list[str]) -> str:
    prev = "\n".join(f"- {t}" for t in previous_titles) or "- (none)"
    return (
        f"Repository: {repo}\n\nREADME (truncated):\n-----\n{readme}\n-----\n\n"
        f"File tree (truncated):\n" + "\n".join(tree) + "\n\n"
        f"Improvements already attempted tonight on this repository (do not repeat them):\n{prev}\n\n"
        "Choose up to 3 text files from the tree that you want to read in order to propose one "
        "small improvement. Answer ONLY with lines of the form\nFILE: <path>\n"
    )


EDIT_FORMAT = (
    "Answer in EXACTLY this format and nothing else:\n"
    "TITLE: <one-line title of the improvement>\n"
    "RATIONALE: <two or three sentences: what is wrong or missing and why the change helps>\n"
    "Then one or more edit blocks:\n"
    "FILE: <path>\n"
    "<<<<<<< SEARCH\n<exact lines copied from the file>\n=======\n<replacement lines>\n"
    ">>>>>>> REPLACE\n"
    "The SEARCH text must be copied exactly from the file shown and be unique in it. "
    "To create a new file, use an empty SEARCH section. Keep the total change under 100 lines."
)


def proposal_prompt(repo: str, readme: str, tree: list[str], files: dict[str, str],
                    previous_titles: list[str]) -> str:
    prev = "\n".join(f"- {t}" for t in previous_titles) or "- (none)"
    shown = "\n\n".join(f"=== FILE: {p} ===\n{c}\n=== END FILE ===" for p, c in files.items())
    return (
        f"Repository: {repo}\n\nREADME (truncated):\n-----\n{readme}\n-----\n\n"
        "File tree (truncated):\n" + "\n".join(tree) + "\n\n"
        f"Files you asked to read:\n\n{shown}\n\n"
        f"Improvements already attempted tonight on this repository (do not repeat them):\n{prev}\n\n"
        "Propose ONE small improvement and implement it.\n" + EDIT_FORMAT
    )


def repair_prompt(previous_answer: str, error: str) -> str:
    return (
        f"Your previous answer could not be used:\n{error}\n\nYour previous answer was:\n"
        f"-----\n{previous_answer[:4000]}\n-----\n"
        "Fix the problem (copy SEARCH text exactly from the files shown, respect the rules) and "
        "answer again.\n" + EDIT_FORMAT
    )


def parse_file_picks(text: str, allowed: set[str], *, limit: int = 3) -> list[str]:
    picks: list[str] = []
    for line in text.splitlines():
        m = re.match(r"^\s*[-*]?\s*FILE:\s*`?([^`\s]+)`?\s*$", line)
        if m and m.group(1) in allowed and m.group(1) not in picks:
            picks.append(m.group(1))
        if len(picks) >= limit:
            break
    return picks


# --- proposal parsing and application ----------------------------------------------------

@dataclass
class Edit:
    path: str
    search: str
    replace: str


@dataclass
class Proposal:
    title: str
    rationale: str
    edits: list[Edit] = field(default_factory=list)
    attached: int = 0  # strict parsing: blocks without a FILE: line of their own, attached to the previous one


_BLOCK_RE = re.compile(
    r"FILE:\s*`?(?P<path>[^`\n]+?)`?\s*\n(?:```[^\n]*\n)?<<<<<<< SEARCH\n(?P<search>.*?)\n?=======\n"
    r"(?P<replace>.*?)\n?>>>>>>> REPLACE", re.DOTALL)
_FILE_LINE_RE = re.compile(r"^\s*FILE:\s*`?(?P<path>[^`\n]+?)`?\s*$")
_SEARCH_LINE_RE = re.compile(r"^\s*<<<<<<< SEARCH\s*$")
_DIVIDER_LINE_RE = re.compile(r"^\s*=======\s*$")
_REPLACE_LINE_RE = re.compile(r"^\s*>>>>>>> REPLACE\s*$")
_FENCE_LINE_RE = re.compile(r"^\s*```")


def parse_proposal(text: str, *, strict: bool = False) -> Proposal:
    """Title, rationale and edit blocks of an answer.

    Default (the night waves, and every run of the guided loop frozen without the switch ``strict_blocks``): a
    block is read only when a ``FILE:`` line stands right before it; any other block is ignored.  ``strict``: see
    :func:`strict_edits`: no block is ever ignored."""
    title = re.search(r"^\s*TITLE:\s*(.+)$", text, re.MULTILINE)
    rationale = re.search(r"^\s*RATIONALE:\s*(.+?)(?=^\s*FILE:|\Z)", text, re.MULTILINE | re.DOTALL)
    if strict:
        edits, attached = strict_edits(text)
    else:
        edits, attached = [Edit(m.group("path").strip(), m.group("search"), m.group("replace"))
                           for m in _BLOCK_RE.finditer(text)], 0
    if not title:
        raise PolicyViolation("proposal has no TITLE line")
    if not edits:
        raise PolicyViolation("proposal has no FILE/SEARCH/REPLACE edit block")
    return Proposal(title=title.group(1).strip()[:120],
                    rationale=(rationale.group(1).strip() if rationale else "")[:1500], edits=edits, attached=attached)


_FILE_ANYWHERE_RE = re.compile(r"FILE:(?P<rest>.*)$")


def file_line_path(line: str) -> str | None:
    """The path of a ``FILE:`` line, or None.  Read as the default parser reads it (``FILE:`` anywhere in the line),
    with the markdown around it taken away: ``### FILE: a.py``, ``1. FILE: a.py``, ``- FILE: a.py``,
    ``**FILE:** a.py``, ``FILE: `a.py```."""
    m = _FILE_ANYWHERE_RE.search(line.rstrip("\r"))
    if m is None:
        return None
    rest = m.group("rest").strip().strip("*").strip().strip("`").strip().strip("*").strip()
    return rest or None


def _fence_names_another_file(line: str, path: str | None) -> bool:
    """A code fence whose info string names a file (``python b.py``) other than ``path``."""
    info = line.strip()[3:].strip()
    named = [t.strip("`'\":") for t in info.split() if "." in t or "/" in t]
    return any(t and t != path for t in named)


def strict_edits(text: str) -> tuple[list[Edit], int]:
    """(edits, blocks attached to an earlier ``FILE:`` line).  Every ``<<<<<<< SEARCH`` line gives an edit or a
    refusal (:class:`PolicyViolation` with the reason), never nothing.

    A block takes the path of the last ``FILE:`` line before it (found as the default parser finds it, see
    :func:`file_line_path`), so a block the default parser reads with its own ``FILE:`` line is read the same way.
    When that line was already used by an earlier block, the block is attached to it only if nothing but blank
    lines and code fences stands between the end of the earlier block and this one, and no such fence names
    another file; otherwise the answer is ambiguous and refused.  A block whose divider or end marker is missing (an
    answer cut by the token limit), or that is not closed before the next one starts, is refused too."""
    lines = text.replace("\r\n", "\n").split("\n")
    edits: list[Edit] = []
    attached = 0
    path: str | None = None
    fresh = False   # a FILE: line stands between the previous block (or the start) and here
    clean = True    # only blank lines and fences since the previous block or the FILE: line
    other = False   # a fence since the previous block names another file
    i, n = 0, 0
    while i < len(lines):
        line = lines[i]
        found = file_line_path(line) if not _SEARCH_LINE_RE.match(line) else None
        if found is not None:
            path, fresh, clean, other = found, True, True, False
        elif _SEARCH_LINE_RE.match(line):
            n += 1
            divider = next((j for j in range(i + 1, len(lines)) if _DIVIDER_LINE_RE.match(lines[j])), None)
            end = next((j for j in range(divider + 1, len(lines)) if _REPLACE_LINE_RE.match(lines[j])), None) \
                if divider is not None else None
            if divider is None or end is None:
                raise PolicyViolation(f"edit block {n} has no '=======' or no '>>>>>>> REPLACE' line: the answer ends "
                                      "inside the block (it may have been cut)")
            if any(_SEARCH_LINE_RE.match(lines[j]) for j in range(i + 1, end)):
                raise PolicyViolation(f"edit block {n} has no '>>>>>>> REPLACE' line before the next block starts")
            if path is None:
                raise PolicyViolation(f"edit block {n} has no FILE: line before it")
            if not fresh and (not clean or other):
                raise PolicyViolation(f"edit block {n}: text stands between the FILE: line of {path} (or the block "
                                      "before) and this block, so the file it is for is not clear: put one FILE: line "
                                      "right before EACH block")
            if fresh and not clean:
                raise PolicyViolation(f"edit block {n}: text stands between the FILE: line of {path} and this block: "
                                      "put the FILE: line right before the block")
            attached += 0 if fresh else 1
            edits.append(Edit(path, "\n".join(lines[i + 1:divider]), "\n".join(lines[divider + 1:end])))
            fresh, clean, other, i = False, True, False, end + 1
            continue
        elif _FENCE_LINE_RE.match(line):
            other = other or _fence_names_another_file(line, path)
        elif line.strip():
            clean = False
        i += 1
    return edits, attached


def dropped_blocks(text: str) -> int:
    """How many SEARCH markers of an answer the default parser ignores (no ``FILE:`` line right before them, or a
    block cut short).  For reports on stored answers; it changes nothing."""
    markers = sum(1 for line in text.split("\n") if _SEARCH_LINE_RE.match(line))
    return max(0, markers - len(list(_BLOCK_RE.finditer(text))))


def check_rel_path(path: str) -> str:
    """Repository-relative POSIX path, or PolicyViolation (absolute, ``..``, empty, .git)."""
    if not path or "\x00" in path or "\\" in path:
        raise PolicyViolation(f"bad path {path!r}")
    p = PurePosixPath(path)
    if p.is_absolute() or ".." in p.parts or p.parts[:1] == (".git",) or ".git" in p.parts:
        raise PolicyViolation(f"path escapes repository or touches .git: {path!r}")
    return str(p)


def check_path_policy(path: str) -> None:
    path = check_rel_path(path)
    for pat in CI_PATTERNS:
        if pat.search(path):
            raise PolicyViolation(f"CI/workflow/build file is off limits: {path}")
    for pat in DEPENDENCY_PATTERNS:
        if pat.search(path):
            raise PolicyViolation(f"dependency/toolchain file is off limits: {path}")
    for pat in SECRET_PATH_PATTERNS:
        if pat.search(path):
            raise PolicyViolation(f"secret-like file is off limits: {path}")
    for pat in DATA_PATTERNS:
        if pat.search(path):
            raise PolicyViolation(f"data/binary file is off limits: {path}")


def apply_edits(root: Path, proposal: Proposal, *, creatable: Iterable[str] = ()) -> dict[str, str]:
    """Return ``{path: new_content}``; nothing is written.  Raises PolicyViolation.

    ``creatable`` is empty by default (the night waves): see :func:`apply_edits_report`."""
    return apply_edits_report(root, proposal, creatable=creatable)[0]


def apply_edits_report(root: Path, proposal: Proposal, *,
                       creatable: Iterable[str] = ()) -> tuple[dict[str, str], list[str]]:
    """``({path: new_content}, paths created from a block whose SEARCH was not empty)``.  Nothing is written.

    A block for a file that does not exist must have an empty SEARCH.  One exception, opt-in, for the
    guided junior loop (``docs/junior_pr_loops/PREREG_LOOP1_AMENDMENT_4.md``): such a block with a
    non-empty SEARCH is read as the creation of the file, with REPLACE as its whole content, when the
    file is in ``creatable`` (the task's allowed files), the block is the only one for that file in the
    proposal and its REPLACE is not blank.  The path is then returned in the second list.  Every other
    case is refused as before.  The diff policy (:func:`validate_diff`) is not touched by this rule."""
    root = root.resolve()
    may_create = {str(PurePosixPath(p)) for p in creatable}
    blocks = Counter(str(PurePosixPath(e.path)) for e in proposal.edits)
    new: dict[str, str] = {}
    created: list[str] = []
    for edit in proposal.edits:
        rel = check_rel_path(edit.path)
        check_path_policy(rel)
        target = root / rel
        if target.is_symlink() or any(par.is_symlink() for par in target.parents if root in par.parents):
            raise PolicyViolation(f"symlinked path refused: {rel}")
        if not str(target.resolve()).startswith(str(root) + "/"):
            raise PolicyViolation(f"path resolves outside repository: {rel}")
        if rel in new:
            current = new[rel]
        elif target.exists():
            if not target.is_file():
                raise PolicyViolation(f"not a regular file: {rel}")
            raw = target.read_bytes()
            if b"\x00" in raw:
                raise PolicyViolation(f"binary file refused: {rel}")
            current = raw.decode("utf-8", errors="strict")
        else:
            current = None  # new file
        if current is None:
            if edit.search.strip():
                if not may_create:
                    raise PolicyViolation(f"SEARCH text given for a file that does not exist: {rel}")
                why = ("it is not a file the task allows" if rel not in may_create else
                       f"the answer has {blocks[rel]} blocks for it" if blocks[rel] != 1 else
                       "its REPLACE is empty" if not edit.replace.strip() else "")
                if why:
                    raise PolicyViolation(f"SEARCH text given for a file that does not exist: {rel} ({why}; to create "
                                          "a file, leave SEARCH empty and put the whole file in REPLACE)")
                created.append(rel)
            updated = edit.replace if edit.replace.endswith("\n") else edit.replace + "\n"
        elif not edit.search.strip():
            raise PolicyViolation(f"empty SEARCH for existing file {rel} (would overwrite it)")
        else:
            updated = _replace_once(current, edit.search, edit.replace, rel, edited=rel in new)
        new[rel] = updated
    return new, created


def _replace_once(content: str, search: str, replace: str, rel: str, *, edited: bool = False) -> str:
    """``edited``: an earlier block of the same answer already changed the file."""
    count = content.count(search)
    if count == 1:
        return content.replace(search, replace, 1)
    if count > 1:
        raise PolicyViolation(f"SEARCH text is not unique in {rel} ({count} matches)")
    # Tolerate trailing-whitespace differences only (line-exact otherwise).
    lines = content.split("\n")
    s_lines = search.split("\n")
    norm = [ln.rstrip() for ln in lines]
    s_norm = [ln.rstrip() for ln in s_lines]
    hits = [i for i in range(len(lines) - len(s_lines) + 1) if norm[i:i + len(s_lines)] == s_norm]
    if len(hits) > 1:
        raise PolicyViolation(f"SEARCH text is not unique in {rel} ({len(hits)} matches up to trailing whitespace)")
    if not hits:
        where = ("the file as left by the earlier blocks of this answer" if edited else
                 "the original file as shown in the prompt")
        raise PolicyViolation(f"SEARCH text not found in {rel}: the text is not in {where} (SEARCH must copy "
                              "that file exactly, never text of an earlier answer)")
    i = hits[0]
    return "\n".join(lines[:i] + replace.split("\n") + lines[i + len(s_lines):])


# --- diff validation ---------------------------------------------------------------------

@dataclass
class DiffStats:
    files: list[str]
    added: int
    removed: int

    @property
    def changed(self) -> int:
        return self.added + self.removed


def validate_diff(diff_text: str, *, max_lines: int = MAX_CHANGED_LINES,
                  max_files: int = MAX_FILES) -> DiffStats:
    """Check a ``git diff`` (with ``--binary``-free output) against the fixed policy."""
    if not diff_text.strip():
        raise PolicyViolation("empty diff")
    files: list[str] = []
    added = removed = 0
    in_hunk = False
    for line in diff_text.splitlines():
        if line.startswith("diff --git "):
            in_hunk = False
            m = re.match(r"^diff --git a/(\S+) b/(\S+)$", line)
            if not m or m.group(1) != m.group(2):
                raise PolicyViolation(f"rename or unparseable diff header: {line}")
            check_path_policy(m.group(2))
            files.append(m.group(2))
        elif line.startswith("@@"):
            in_hunk = True
        elif not in_hunk:
            if line.startswith("deleted file mode"):
                raise PolicyViolation("file deletion refused")
            if line.startswith(("rename from", "rename to", "copy from", "copy to")):
                raise PolicyViolation("rename/copy refused")
            if line.startswith(("old mode", "new mode")):
                raise PolicyViolation("mode change refused")
            if line.startswith("new file mode") and not line.endswith("100644"):
                raise PolicyViolation(f"new file must be a regular non-executable file: {line}")
            if line.startswith(("Binary files", "GIT binary patch")):
                raise PolicyViolation("binary patch refused")
            if line.startswith("+++ ") and line != "+++ /dev/null":
                check_path_policy(line[6:] if line.startswith("+++ b/") else line[4:])
            if line.startswith("+++ /dev/null"):
                raise PolicyViolation("file deletion refused")
        elif line.startswith("+"):
            added += 1
            hits = scan_secrets(line[1:])
            if hits:
                raise PolicyViolation(f"added line matches secret pattern(s): {hits}")
        elif line.startswith("-"):
            removed += 1
    if not files:
        raise PolicyViolation("diff names no files")
    if len(files) > max_files:
        raise PolicyViolation(f"too many files changed: {len(files)} > {max_files}")
    if added + removed > max_lines:
        raise PolicyViolation(f"diff too large: {added + removed} changed lines > {max_lines}")
    return DiffStats(files=files, added=added, removed=removed)


def check_branch_name(branch: str) -> str:
    if not BRANCH_RE.match(branch) or branch in {"main", "master"}:
        raise PolicyViolation(f"refused branch name {branch!r}")
    return branch


# --- night state (caps shared by the three waves) ----------------------------------------

class NightState:
    """JSON state guarded by ``flock``: PR caps, branch counter, attempted titles."""

    def __init__(self, path: Path, *, max_per_repo: int = MAX_PRS_PER_REPO,
                 max_total: int = MAX_PRS_TOTAL) -> None:
        self.path = path
        self.lock_path = path.with_suffix(".lock")
        self.max_per_repo = max_per_repo
        self.max_total = max_total

    @contextmanager
    def locked(self) -> Iterator[dict[str, Any]]:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.lock_path.open("a") as lk:
            fcntl.flock(lk, fcntl.LOCK_EX)
            try:
                state = json.loads(self.path.read_text()) if self.path.exists() else {}
                state.setdefault("prs", {})
                state.setdefault("attempts", {})
                state.setdefault("titles", {})
                state.setdefault("next_index", 1)
                state.setdefault("wave_attempts", {})
                state.setdefault("wave_prs", {})
                yield state
                tmp = self.path.with_suffix(".tmp")
                tmp.write_text(json.dumps(state, indent=1, sort_keys=True))
                tmp.replace(self.path)
            finally:
                fcntl.flock(lk, fcntl.LOCK_UN)

    def snapshot(self) -> dict[str, Any]:
        with self.locked() as st:
            return json.loads(json.dumps(st))

    def _blocked(self, st: dict[str, Any], repo: str, wave: int | None, wave_budget: int | None) -> bool:
        if sum(st["prs"].values()) >= self.max_total or st["prs"].get(repo, 0) >= self.max_per_repo:
            return True
        return wave is not None and wave_budget is not None and \
            st["wave_prs"].get(f"w{wave}", 0) >= wave_budget

    def can_open_pr(self, repo: str, wave: int | None = None, wave_budget: int | None = None) -> bool:
        return not self._blocked(self.snapshot(), repo, wave, wave_budget)

    def reserve_pr(self, repo: str, wave: int | None = None, wave_budget: int | None = None) -> int | None:
        """Atomically reserve a PR slot; returns the branch index or None at a cap."""
        with self.locked() as st:
            if self._blocked(st, repo, wave, wave_budget):
                return None
            st["prs"][repo] = st["prs"].get(repo, 0) + 1
            if wave is not None:
                st["wave_prs"][f"w{wave}"] = st["wave_prs"].get(f"w{wave}", 0) + 1
            idx = int(st["next_index"])
            st["next_index"] = idx + 1
            return idx

    def release_pr(self, repo: str, wave: int | None = None) -> None:
        """Give back a reserved slot when push/PR creation failed (index is not reused)."""
        with self.locked() as st:
            if st["prs"].get(repo, 0) > 0:
                st["prs"][repo] -= 1
            key = f"w{wave}"
            if wave is not None and st["wave_prs"].get(key, 0) > 0:
                st["wave_prs"][key] -= 1

    def record_attempt(self, repo: str, title: str | None, wave: int | None = None) -> int:
        with self.locked() as st:
            st["attempts"][repo] = st["attempts"].get(repo, 0) + 1
            if wave is not None:
                key = f"w{wave}:{repo}"
                st["wave_attempts"][key] = st["wave_attempts"].get(key, 0) + 1
            if title:
                st["titles"].setdefault(repo, []).append(title)
            return int(st["attempts"][repo])


# --- repository selection and PR text ----------------------------------------------------

def select_recent_repos(repos: list[dict[str, Any]], n: int = 5) -> list[dict[str, Any]]:
    """Most recently pushed non-archived, non-fork repositories (stable order)."""
    keep = [r for r in repos if not r.get("isArchived") and not r.get("isFork")]
    keep.sort(key=lambda r: (r.get("pushedAt") or "", r.get("name") or ""), reverse=True)
    return keep[:n]


_MENTION_RE = re.compile(r"@(?=[A-Za-z0-9_-])")


def neutralize_mentions(text: str) -> str:
    """Insert a zero-width space after ``@`` so model text (``@pytest.fixture``) pings nobody."""
    return _MENTION_RE.sub("@\u200b", text)


def pr_body(*, model: str, model_digest: str, prompt_sha: str, title: str, rationale: str,
            stats: DiffStats, checks: list[dict[str, Any]], attempt_id: str, night: str) -> str:
    title, rationale = neutralize_mentions(title), neutralize_mentions(rationale)
    rows = "\n".join(f"| `{c['name']}` | {c['status']} | {c.get('detail', '')[:120]} |"
                     for c in checks) or "| (none) | not_run | no applicable checks |"
    return (
        f"> **Authored autonomously by an open-weight model ({model}), not reviewed.**\n"
        "> Part of the open-weight autonomy experiment: no frontier model was called. "
        "A human or a frontier model will review this PR later; do not merge before that.\n\n"
        f"## Proposal\n**{title}**\n\n{rationale}\n\n"
        "## Provenance\n"
        f"- Model: `{model}` (Ollama digest `{model_digest}`), local Ollama on loopback only\n"
        f"- Prompt SHA-256 (final proposal prompt): `{prompt_sha}`\n"
        f"- Night / attempt: `{night}` / `{attempt_id}`\n"
        f"- Diff: {len(stats.files)} file(s), +{stats.added} / -{stats.removed} lines "
        "(the model wrote SEARCH/REPLACE blocks; the diff was computed and policy-checked by a "
        "deterministic wrapper)\n\n"
        "## Checks run by the wrapper (network-less sandbox)\n"
        "| check | status | detail |\n|---|---|---|\n" + neutralize_mentions(rows) + "\n"
    )

"""Rule 6 of the verification ladder: a verifier's change stays inside the directory written in the request.

Specification: docs/PLAN_VERIFICATION_LADDER.md, section WP2. The check reads file names only; it does not
follow symbolic links. When in doubt it refuses.

Three choices the callers must know:

- the request is only read from a fenced ``yaml`` block, never from unfenced text;
- ``check_scope`` with no changed path answers "in scope", while the command line refuses an empty diff;
- a request that lies in a worktree of the repository is read from the merge base, not from disk, and must
  not be a symbolic link nor be reached through one that lies in the repository.
"""

from __future__ import annotations

import argparse
import os
import re
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

import yaml

from agora_control.ladder._validate import require_path

EXIT_IN_SCOPE = 0
EXIT_OUT_OF_SCOPE = 1
EXIT_INVALID = 2

_DRIVE_RE = re.compile(r"^[A-Za-z]:")
_CONTROL_RE = re.compile(r"[\x00-\x1f\x7f]")
_FENCE_RE = re.compile(r"^ {0,3}(`{3,}|~{3,})[ \t]*(.*?)[ \t]*$")
_UNFENCED_SCOPE_RE = re.compile(r"""^[\s>*+-]*["']?review_scope["']?\s*:""")
_COMMENT_RE = re.compile(r"<!--|-->")
# A rename or copy carries a similarity score from 0 to 100 (git prints it on three digits).
_PAIR_STATUS_RE = re.compile(r"[RC](?:100|0[0-9]{2}|[0-9]{1,2})")
_SINGLE_STATUSES = frozenset("ADMT")


@dataclass(frozen=True)
class ScopeVerdict:
    """Result of a scope check: ``out_of_scope`` lists the normalised paths outside the allowed directories."""

    in_scope: bool
    out_of_scope: tuple[str, ...] = ()


def _parts(path: object, what: str) -> tuple[str, ...]:
    """Components of a relative path, backslashes normalised; anything doubtful is refused."""
    if not isinstance(path, str) or not path.strip():
        raise ValueError(f"{what} is empty or not a string: {path!r}")
    if _CONTROL_RE.search(path):
        raise ValueError(f"{what} holds a control character: {path!r}")
    normalised = path.replace("\\", "/")
    if normalised.startswith("/") or _DRIVE_RE.match(normalised):
        raise ValueError(f"{what} is absolute: {path!r}")
    parts = tuple(normalised.split("/"))
    if any(part in ("", ".", "..") for part in parts):
        raise ValueError(f"{what} holds an empty, '.' or '..' component: {path!r}")
    return parts


def _allowed_parts(allowed_dirs: list[str] | tuple[str, ...]) -> list[tuple[str, ...]]:
    if not isinstance(allowed_dirs, (list, tuple)):
        raise ValueError("allowed directories must be a list or a tuple")
    result = []
    for directory in allowed_dirs:
        if isinstance(directory, str):
            if any(char in directory for char in "*?["):
                raise ValueError(f"allowed directory holds a wildcard: {directory!r}")
            if directory.endswith(("/", "\\")):
                directory = directory[:-1]
        result.append(_parts(directory, "allowed directory"))
    if not result:
        raise ValueError("the list of allowed directories is empty")
    return result


def check_scope(changed_paths: list[str] | tuple[str, ...], allowed_dirs: list[str] | tuple[str, ...]) -> ScopeVerdict:
    """Compare by path components: a changed path must lie strictly below one of ``allowed_dirs``."""
    allowed = _allowed_parts(allowed_dirs)
    if not isinstance(changed_paths, (list, tuple)):
        raise ValueError("changed paths must be a list or a tuple")
    outside = []
    for path in changed_paths:
        parts = _parts(path, "changed path")
        if not any(len(parts) > len(base) and parts[: len(base)] == base for base in allowed):
            outside.append("/".join(parts))
    return ScopeVerdict(in_scope=not outside, out_of_scope=tuple(outside))


class _StrictLoader(yaml.SafeLoader):
    """SafeLoader that refuses duplicate keys instead of keeping the last one."""

    def construct_mapping(self, node, deep=False):
        keys = [self.construct_object(key, deep=True) for key, _ in node.value]
        if any(key in keys[:index] for index, key in enumerate(keys)):
            raise yaml.constructor.ConstructorError(None, None, "duplicate key", node.start_mark)
        return super().construct_mapping(node, deep=deep)


def _in_comment(line: str, inside: bool) -> bool:
    """Whether an HTML comment is still open after ``line``."""
    for mark in _COMMENT_RE.findall(line):
        inside = mark == "<!--"
    return inside


def _yaml_blocks(text: str) -> list[str]:
    """Contents of the top-level fenced ``yaml`` blocks.

    Refused: an unclosed fence, a fence inside an HTML comment, and a ``review_scope:`` line outside any fence.
    """
    blocks: list[str] = []
    fence = ""
    info = ""
    body: list[str] = []
    comment = False
    for line in text.replace("\r\n", "\n").split("\n"):
        match = _FENCE_RE.match(line)
        if not fence:
            if _UNFENCED_SCOPE_RE.match(line):
                raise ValueError(f"the request holds a review_scope line outside a code fence: {line!r}")
            if match:
                if comment:
                    raise ValueError("the request holds a code fence inside an HTML comment")
                fence, info, body = match.group(1), match.group(2).lower(), []
            else:
                comment = _in_comment(line, comment)
        elif match and match.group(1).startswith(fence) and not match.group(2):
            if info.split()[:1] in (["yaml"], ["yml"]):
                blocks.append("\n".join(body))
            fence = ""
        else:
            body.append(line)
    if fence:
        raise ValueError("the request holds an unclosed code fence")
    return blocks


def parse_review_scope(text: str) -> list[str]:
    """Read ``review_scope: {allowed_paths: [...]}`` from the single fenced YAML block that declares it."""
    if not isinstance(text, str):
        raise ValueError(f"the request text must be a string, not {type(text).__name__}")
    found = []
    for block in _yaml_blocks(text):
        try:
            parsed = yaml.load(block, Loader=_StrictLoader)  # noqa: S506 - subclass of SafeLoader
        except (yaml.YAMLError, TypeError, RecursionError) as exc:
            raise ValueError(f"a yaml block of the request cannot be read: {exc}") from exc
        if isinstance(parsed, dict) and "review_scope" in parsed:
            found.append(parsed["review_scope"])
    if len(found) != 1:
        raise ValueError(f"the request must hold exactly one review_scope block, found {len(found)}")
    scope = found[0]
    if not isinstance(scope, dict) or set(scope) != {"allowed_paths"}:
        raise ValueError("review_scope must be a mapping with the single key allowed_paths")
    paths = scope["allowed_paths"]
    if not isinstance(paths, list):
        raise ValueError("review_scope.allowed_paths must be a list")
    _allowed_parts(paths)
    return paths


def changed_paths_from_name_status(output: str) -> list[str]:
    """Paths of ``git diff --name-status -M``; a rename or a copy counts both its old and its new path."""
    if not isinstance(output, str):
        raise ValueError(f"the diff output must be a string, not {type(output).__name__}")
    paths: list[str] = []
    for line in output.split("\n"):
        if not line:
            continue
        status, *names = line.removesuffix("\r").split("\t")
        if status in _SINGLE_STATUSES:
            expected = 1
        elif _PAIR_STATUS_RE.fullmatch(status):
            expected = 2
        else:
            raise ValueError(f"unknown status in the diff line: {line!r}")
        if len(names) != expected or not all(names):
            raise ValueError(f"malformed diff line: {line!r}")
        if any(name.startswith('"') for name in names):
            raise ValueError(f"quoted (unusual) file name in the diff line: {line!r}")
        paths.extend(names)
    return paths


def _git(repo: str | os.PathLike[str], *args: str) -> str:
    # An empty path would make git silently read the current directory; a path-like object giving bytes is refused.
    repo = str(require_path(repo, "repository path"))
    # GIT_DIR and friends would silently override --repo.
    env = {key: value for key, value in os.environ.items() if not key.startswith("GIT_")}
    done = subprocess.run(
        ["git", "--no-replace-objects", "-C", repo, "-c", "core.quotePath=false", *args],
        capture_output=True, env=env, check=False,
    )
    if done.returncode != 0:
        raise ValueError(f"git {args[0]} failed: {done.stderr.decode('utf-8', 'replace').strip()}")
    return done.stdout.decode("utf-8")


def _locate_request(repo: str | os.PathLike[str], request: str) -> tuple[Path, str | None]:
    """Resolved request file, and its path inside a worktree of the repository (``None`` when outside all)."""
    listing = _git(repo, "worktree", "list", "--porcelain")
    roots = [Path(line.removeprefix("worktree ")).resolve()
             for line in listing.split("\n") if line.startswith("worktree ")]
    roots.append(Path(_git(repo, "rev-parse", "--show-toplevel").rstrip("\n")).resolve())
    if not isinstance(request, (str, os.PathLike)):
        raise ValueError(f"the request must be a path, not {type(request).__name__}")
    spelled = Path(request).absolute()
    if spelled.is_symlink():
        raise ValueError(f"the request is a symbolic link: {request!r}")
    for parent in spelled.parents:
        if parent.is_symlink() and any(parent.parent.resolve().is_relative_to(root) for root in roots):
            raise ValueError(f"the request is reached through a symbolic link of the repository: {request!r}")
    try:
        resolved = spelled.resolve(strict=True)
    except OSError as exc:
        raise ValueError(f"the request cannot be found: {request!r}") from exc
    holders = [root for root in roots if resolved.is_relative_to(root)]
    if not holders:
        return resolved, None
    deepest = max(holders, key=lambda root: len(root.parts))
    return resolved, resolved.relative_to(deepest).as_posix()


def _run(base: str, head: str, request: str, repo: str | os.PathLike[str]) -> ScopeVerdict:
    commits = [_git(repo, "rev-parse", "--verify", "--end-of-options", f"{ref}^{{commit}}").strip()
               for ref in (base, head)]
    merge_bases = _git(repo, "merge-base", "--all", *commits).split()
    if len(merge_bases) != 1:
        raise ValueError(f"base and head must have exactly one merge base, found {len(merge_bases)}")
    changed = changed_paths_from_name_status(_git(
        repo, "diff", "--name-status", "-M", "--no-relative", "--ignore-submodules=none",
        merge_bases[0], commits[1], "--",
    ))
    if not changed:
        raise ValueError("no file changed between base and head: nothing to check")
    resolved, inside = _locate_request(repo, request)
    if inside is None:
        try:
            text = resolved.read_text(encoding="utf-8")
        except OSError as exc:  # a directory, or a file that cannot be read
            raise ValueError(f"the request cannot be read: {request!r}") from exc
    elif inside in changed:
        raise ValueError("the change under review modifies the request that sets its own scope")
    else:
        text = _git(repo, "cat-file", "blob", f"{merge_bases[0]}:{inside}")
    return check_scope(changed, parse_review_scope(text))


class _Parser(argparse.ArgumentParser):
    def error(self, message):
        raise ValueError(message)


def main(argv: list[str] | None = None) -> int:
    """Exit codes: 0 in scope, 1 out of scope (paths listed), 2 invalid request, arguments or repository."""
    parser = _Parser(prog="check_review_scope.py", description=__doc__, add_help=False, allow_abbrev=False)
    parser.add_argument("--base", required=True)
    parser.add_argument("--head", required=True)
    parser.add_argument("--request", required=True)
    parser.add_argument("--repo", default=".")
    try:
        args = parser.parse_args(argv)
        verdict = _run(args.base, args.head, args.request, args.repo)
    except Exception as exc:  # fail closed: a crash must never look like a verdict (exit 1)
        print(f"invalid: {exc}", file=sys.stderr)
        return EXIT_INVALID
    if verdict.in_scope:
        print("in scope")
        return EXIT_IN_SCOPE
    print("out of scope:")
    encoding = sys.stdout.encoding or "utf-8"
    for path in verdict.out_of_scope:
        # A name the console cannot encode is escaped, not allowed to cut the list short.
        print(f"  {path.encode(encoding, 'backslashreplace').decode(encoding)}")
    return EXIT_OUT_OF_SCOPE

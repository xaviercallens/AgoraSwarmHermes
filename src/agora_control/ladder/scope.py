"""Rule 6 of the verification ladder: a verifier's change stays inside the directory written in the request.

Specification: docs/PLAN_VERIFICATION_LADDER.md, section WP2. The check reads file names only; it does not
follow symbolic links. When in doubt it refuses.
"""

from __future__ import annotations

import argparse
import os
import re
import subprocess
import sys
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path

import yaml

EXIT_IN_SCOPE = 0
EXIT_OUT_OF_SCOPE = 1
EXIT_INVALID = 2

_DRIVE_RE = re.compile(r"^[A-Za-z]:")
_CONTROL_RE = re.compile(r"[\x00-\x1f\x7f]")
_FENCE_RE = re.compile(r"^ {0,3}(`{3,}|~{3,})[ \t]*(.*?)[ \t]*$")
_PAIR_STATUS_RE = re.compile(r"^[RC][0-9]{1,3}$")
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


def _allowed_parts(allowed_dirs: Iterable[str]) -> list[tuple[str, ...]]:
    if isinstance(allowed_dirs, str):
        raise ValueError("allowed directories must be a list, not a string")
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


def check_scope(changed_paths: Iterable[str], allowed_dirs: Iterable[str]) -> ScopeVerdict:
    """Compare by path components: a changed path must lie strictly below one of ``allowed_dirs``."""
    allowed = _allowed_parts(allowed_dirs)
    if isinstance(changed_paths, str):
        raise ValueError("changed paths must be a list, not a string")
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


def _yaml_blocks(text: str) -> list[str]:
    """Contents of the top-level fenced ``yaml`` blocks; an unclosed fence is refused."""
    blocks: list[str] = []
    fence = ""
    info = ""
    body: list[str] = []
    for line in text.replace("\r\n", "\n").split("\n"):
        match = _FENCE_RE.match(line)
        if not fence:
            if match:
                fence, info, body = match.group(1), match.group(2).lower(), []
        elif match and match.group(1).startswith(fence) and not match.group(2):
            if info in ("yaml", "yml"):
                blocks.append("\n".join(body))
            fence = ""
        else:
            body.append(line)
    if fence:
        raise ValueError("the request holds an unclosed code fence")
    return blocks


def parse_review_scope(text: str) -> list[str]:
    """Read ``review_scope: {allowed_paths: [...]}`` from the single fenced YAML block that declares it."""
    found = []
    for block in _yaml_blocks(text):
        try:
            parsed = yaml.load(block, Loader=_StrictLoader)  # noqa: S506 - subclass of SafeLoader
        except (yaml.YAMLError, TypeError) as exc:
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
    paths: list[str] = []
    for line in output.split("\n"):
        if not line:
            continue
        status, *names = line.removesuffix("\r").split("\t")
        if status in _SINGLE_STATUSES:
            expected = 1
        elif _PAIR_STATUS_RE.match(status):
            expected = 2
        else:
            raise ValueError(f"unknown status in the diff line: {line!r}")
        if len(names) != expected or not all(names):
            raise ValueError(f"malformed diff line: {line!r}")
        if any(name.startswith('"') for name in names):
            raise ValueError(f"quoted (unusual) file name in the diff line: {line!r}")
        paths.extend(names)
    return paths


def _git(repo: str, *args: str) -> str:
    # GIT_DIR and friends would silently override --repo.
    env = {key: value for key, value in os.environ.items() if not key.startswith("GIT_")}
    done = subprocess.run(
        ["git", "--no-replace-objects", "-C", repo, "-c", "core.quotePath=false", *args],
        capture_output=True, env=env, check=False,
    )
    if done.returncode != 0:
        raise ValueError(f"git {args[0]} failed: {done.stderr.decode('utf-8', 'replace').strip()}")
    return done.stdout.decode("utf-8")


def _run(base: str, head: str, request: str, repo: str) -> ScopeVerdict:
    allowed = parse_review_scope(Path(request).read_text(encoding="utf-8"))
    top = Path(_git(repo, "rev-parse", "--show-toplevel").rstrip("\n")).resolve()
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
    request_path = Path(request).resolve()
    if request_path.is_relative_to(top) and request_path.relative_to(top).as_posix() in changed:
        raise ValueError("the change under review modifies the request that sets its own scope")
    return check_scope(changed, allowed)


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
    for path in verdict.out_of_scope:
        print(f"  {path}")
    return EXIT_OUT_OF_SCOPE

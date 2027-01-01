"""Blind review archive built from a commit (rule 7 of the verification ladder, WP3).

The archive is read from git objects, never from the working tree, and is deterministic.
Every doubt is a refusal (``ValueError``); a refusal of ``build_blind_pack`` writes nothing.

Exclusion patterns are case-sensitive ``fnmatch`` patterns matched against the whole
repository-relative path: ``*`` also crosses ``/``, and ``**/`` also matches no directory.
A pattern with more than 6 ``**/`` segments is refused (each one doubles the patterns tried).
A path is excluded if it matches as stored or after Unicode normalisation (NFC or NFD).

Forbidden strings are case-sensitive; each is searched as given and in its NFC and NFD forms.

Limits: a result paraphrased, re-encoded, in another case or in mixed normalisation in a kept
file is not detected.
"""

from __future__ import annotations

import hashlib
import io
import json
import os
import re
import subprocess
import tarfile
import unicodedata
from collections.abc import Mapping
from fnmatch import fnmatchcase
from functools import lru_cache
from pathlib import Path

_FILE_MODES = {"100644": 0o644, "100755": 0o755}
_NORMAL_FORMS = ("NFC", "NFD")
# Each "**/" segment may match no directory, so k segments give up to 2**k patterns.
_MAX_STAR_SEGMENTS = 6


def _string_list(values, what: str) -> list[str]:
    if isinstance(values, (str, bytes)):
        raise ValueError(f"{what} must be a sequence of strings, not one string")
    try:
        items = list(values)
    except TypeError as exc:
        raise ValueError(f"{what} must be a sequence of strings") from exc
    if not all(isinstance(item, str) and item for item in items):
        raise ValueError(f"{what} must contain only non-empty strings")
    return items


def _exclusions(exclude_globs) -> list[str]:
    patterns = _string_list(exclude_globs, "exclude_globs")
    if not patterns:
        raise ValueError("no exclusion given: the archive would not be blind")
    for pattern in patterns:
        _variants(pattern)  # refuses a glob that is too expensive, before any file is read
    return patterns


def check_arguments(exclude_globs, forbidden_strings=()) -> None:
    """Refuse malformed exclusion globs or forbidden strings, before any archive is read.

    ``verify_blind_pack`` and ``build_blind_pack`` run the same checks; a front end calls this
    first to tell a bad call from a refused archive.
    """
    _exclusions(exclude_globs)
    _string_list(forbidden_strings, "forbidden_strings")


def _path(value) -> Path:
    try:
        return Path(value)
    except TypeError as exc:
        raise ValueError(f"not a path: {value!r}") from exc


@lru_cache(maxsize=None)
def _variants(pattern: str) -> frozenset[str]:
    """Return ``pattern`` with every choice of its ``**/`` segments removed.

    More than ``_MAX_STAR_SEGMENTS`` such segments are refused: the number of variants doubles with each.
    """
    segments = 0
    start = pattern.find("**/")
    while start != -1:
        segments += start == 0 or pattern[start - 1] == "/"
        start = pattern.find("**/", start + 1)
    if segments > _MAX_STAR_SEGMENTS:
        raise ValueError(f"exclusion glob has {segments} '**/' segments, at most {_MAX_STAR_SEGMENTS} are allowed")
    seen = {pattern}
    todo = [pattern]
    while todo:
        current = todo.pop()
        start = current.find("**/")
        while start != -1:
            if start == 0 or current[start - 1] == "/":
                shorter = current[:start] + current[start + 3 :]
                if shorter not in seen:
                    seen.add(shorter)
                    todo.append(shorter)
            start = current.find("**/", start + 1)
    return frozenset(seen)


def _matches(path: str, pattern: str) -> bool:
    # The raw pair comes first: normalising must only ever exclude more.
    pairs = [(path, pattern)]
    pairs += [
        (unicodedata.normalize(form, path), unicodedata.normalize(form, pattern))
        for form in _NORMAL_FORMS
    ]
    return any(
        fnmatchcase(name, variant) for name, glob in pairs for variant in _variants(glob)
    )


def _excluded(path: str, patterns: list[str]) -> bool:
    return any(_matches(path, pattern) for pattern in patterns)


def _check_name(name: str) -> None:
    try:
        name.encode("utf-8")
    except UnicodeEncodeError as exc:
        raise ValueError(f"path is not valid UTF-8: {name!r}") from exc
    if (
        "\\" in name
        or re.match("[A-Za-z]:", name)
        or any(part in ("", ".", "..") for part in name.split("/"))
    ):
        raise ValueError(f"unsafe or non-canonical path: {name!r}")


def _check_forbidden(number: int, name: str, data: bytes, forbidden: list[str]) -> None:
    """Refuse member ``number`` (from 0, in archive order) if it holds a forbidden string."""
    needles = [
        {
            form.encode("utf-8")
            for form in (text, *(unicodedata.normalize(f, text) for f in _NORMAL_FORMS))
        }
        for text in forbidden
    ]
    raw_name = name.encode("utf-8")
    # Neither message echoes the string: it may reach the reviewer. All strings are searched
    # in the path first, so that no message prints a path which holds one of them.
    for index, forms in enumerate(needles):
        if any(needle in raw_name for needle in forms):
            raise ValueError(f"forbidden string #{index} found in the path of member {number}")
    for index, forms in enumerate(needles):
        if any(needle in data for needle in forms):
            raise ValueError(f"forbidden string #{index} found in kept file {name!r}")


def _git(repo, *args: str, stdin: bytes | None = None) -> bytes:
    if str(repo) == "":
        raise ValueError("empty repository path: git would read the current directory")
    env = {key: value for key, value in os.environ.items() if not key.startswith("GIT_")}
    command = ["git", "--no-replace-objects", "-C", str(repo), *args]
    result = subprocess.run(command, input=stdin, capture_output=True, env=env, check=False)
    if result.returncode != 0:
        raise ValueError(f"git {args[0]} failed: {result.stderr.decode('utf-8', 'replace').strip()}")
    return result.stdout


def _list_tree(repo, sha: str) -> list[tuple[str, str, str]]:
    """Return ``(path, mode, oid)`` for every entry of the commit."""
    entries = []
    for record in _git(repo, "ls-tree", "-r", "-z", "--full-tree", sha).split(b"\0"):
        if not record:
            continue
        head, raw_path = record.split(b"\t", 1)
        mode, _kind, oid = head.decode("ascii").split()
        try:
            path = raw_path.decode("utf-8")
        except UnicodeDecodeError as exc:
            raise ValueError(f"path is not valid UTF-8: {raw_path!r}") from exc
        entries.append((path, mode, oid))
    return entries


def _read_blobs(repo, oids: list[str]) -> list[bytes]:
    stream = io.BytesIO(
        _git(repo, "cat-file", "--batch", stdin="".join(f"{oid}\n" for oid in oids).encode("ascii"))
    )
    blobs = []
    for oid in oids:
        header = stream.readline().split()
        if len(header) != 3 or header[1] != b"blob":
            raise ValueError(f"git object {oid} is missing or is not a file")
        blobs.append(stream.read(int(header[2])))
        stream.read(1)
    return blobs


def _tar_bytes(files: list[tuple[str, int, bytes]]) -> bytes:
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w", format=tarfile.PAX_FORMAT, encoding="utf-8") as tar:
        for name, mode, data in sorted(files):
            info = tarfile.TarInfo(name)
            info.size = len(data)
            info.mode = mode
            info.mtime = info.uid = info.gid = 0
            info.uname = info.gname = ""
            tar.addfile(info, io.BytesIO(data))
    return buffer.getvalue()


def _write_new(outputs) -> None:
    """Create every ``(path, data)`` file, or none of them."""
    created = []
    try:
        for target, data in outputs:
            with open(target, "xb") as handle:
                created.append(target)
                handle.write(data)
    except OSError as exc:
        for target in created:
            target.unlink(missing_ok=True)
        raise ValueError(f"cannot write the output: {exc}") from exc


def build_blind_pack(
    repo, commit, out_path, exclude_globs, overlay=None, forbidden_strings=(), manifest_out=None
):
    """Write the blind archive of ``commit`` and its manifest; return the manifest.

    ``overlay`` maps a kept path to the ``str`` or ``bytes`` that replaces its content in the
    archive only. Existing output files are never overwritten.

    The manifest holds the commit and the hash of every file, so it lets a reader of the repository
    find an overlaid file. By default it is written next to the archive; give ``manifest_out`` to
    write it elsewhere, and keep it with the orchestrator, out of the reviewer's reach.
    """
    patterns = _exclusions(exclude_globs)
    forbidden = _string_list(forbidden_strings, "forbidden_strings")
    if overlay is None:
        overlay = {}
    elif not isinstance(overlay, Mapping):
        raise ValueError("overlay must be a mapping of path to str or bytes")
    out = _path(out_path)
    manifest_path = Path(f"{out}.manifest.json") if manifest_out is None else _path(manifest_out)
    if os.path.abspath(manifest_path) == os.path.abspath(out):
        raise ValueError("the manifest and the archive cannot be the same file")
    for target in (out, manifest_path):
        if os.path.lexists(target):
            raise ValueError(f"output already exists: {target.name}")

    sha = _git(repo, "rev-parse", "--verify", "--end-of-options", f"{commit}^{{commit}}")
    sha = sha.decode("ascii").strip()
    entries = _list_tree(repo, sha)
    for pattern in patterns:
        if not any(_matches(path, pattern) for path, _mode, _oid in entries):
            raise ValueError(f"exclusion pattern matches no file: {pattern!r}")

    kept = [entry for entry in entries if not _excluded(entry[0], patterns)]
    if not kept:
        raise ValueError("every file is excluded: the archive would be empty")
    for path, mode, _oid in kept:
        _check_name(path)
        if mode not in _FILE_MODES:
            raise ValueError(f"not a regular file (symlink or submodule), exclude it: {path!r}")

    replacements = {}
    kept_paths = {path for path, _mode, _oid in kept}
    if len(kept_paths) != len(kept):
        raise ValueError("the commit tree has the same path twice")
    for path, content in overlay.items():
        if path not in kept_paths:
            raise ValueError(f"overlay path is absent from the commit or excluded: {path!r}")
        if not isinstance(content, (str, bytes)):
            raise ValueError(f"overlay content must be str or bytes: {path!r}")
        replacements[path] = content.encode("utf-8") if isinstance(content, str) else content

    files = []
    kept.sort()  # archive order, so that member numbers in refusals are those of the archive
    for (path, mode, _oid), data in zip(kept, _read_blobs(repo, [oid for *_, oid in kept])):
        if path in replacements:
            if replacements[path] == data:
                raise ValueError(f"overlay does not change the file: {path!r}")
            data = replacements[path]
        _check_forbidden(len(files), path, data, forbidden)
        files.append((path, _FILE_MODES[mode], data))

    archive = _tar_bytes(files)
    manifest = {
        "commit": sha,
        "archive_sha256": hashlib.sha256(archive).hexdigest(),
        "files": {path: hashlib.sha256(data).hexdigest() for path, _mode, data in sorted(files)},
        "exclude_globs": patterns,
        "excluded_count": len(entries) - len(kept),
        "overlay_applied": bool(replacements),
    }
    text = json.dumps(manifest, indent=2, sort_keys=True) + "\n"
    _write_new(((out, archive), (manifest_path, text.encode("utf-8"))))
    return manifest


class UnreadableArchiveError(ValueError):
    """The archive file cannot be read or is not a tar archive (a bad input, not a verdict on its content)."""


def verify_blind_pack(tar_path, exclude_globs, forbidden_strings=()):
    """Re-read an archive and return its member names, or refuse it.

    Besides excluded, absolute and ``..`` members, this refuses anything that the builder
    cannot produce: links, duplicates, extra metadata, another order or trailing bytes.
    """
    patterns = _exclusions(exclude_globs)
    forbidden = _string_list(forbidden_strings, "forbidden_strings")
    files = []
    seen = set()
    source = _path(tar_path)
    try:
        archive = source.read_bytes()
        with tarfile.open(fileobj=io.BytesIO(archive), mode="r:", encoding="utf-8") as tar:
            for member in tar.getmembers():
                name = member.name
                _check_name(name)
                if not member.isreg():
                    raise ValueError(f"member is not a regular file: {name!r}")
                if name in seen:
                    raise ValueError(f"duplicate member: {name!r}")
                if _excluded(name, patterns):
                    raise ValueError(f"excluded file present in the archive: {name!r}")
                data = tar.extractfile(member).read()
                _check_forbidden(len(files), name, data, forbidden)
                seen.add(name)
                files.append((name, member.mode, data))
    except (OSError, tarfile.TarError) as exc:
        raise UnreadableArchiveError(f"cannot read the archive: {exc}") from exc
    if not files:
        raise ValueError("the archive is empty")
    if any(mode not in _FILE_MODES.values() for _name, mode, _data in files):
        raise ValueError("member has an unexpected permission mode")
    if _tar_bytes(files) != archive:
        raise ValueError("archive is not canonical: extra metadata, order or trailing bytes")
    return sorted(seen)

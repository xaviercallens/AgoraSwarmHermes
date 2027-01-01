"""The shared input checks of the ladder (R3)."""

import os
from pathlib import Path

import pytest

from agora_control.ladder._validate import require_name, require_path, require_repo, require_text

FILLERS = ["\u3164", "\u2800"]
SURROGATES = ["\ud800", "a\udfffb"]


class PathLike:
    def __init__(self, value):
        self.value = value

    def __fspath__(self):
        return self.value


@pytest.mark.parametrize("bad", ["", " ", "\t", "\n", "   \n", "a\x00b", "\x00"])
def test_require_path_refuses_empty_blank_and_nul(bad):
    with pytest.raises(ValueError, match="path"):
        require_path(bad, "path")
    with pytest.raises(ValueError, match="path"):
        require_path(PathLike(bad), "path")


@pytest.mark.parametrize("bad", [b"x", 5, None, PathLike(b"x"), PathLike(5)])
def test_require_path_refuses_other_types_with_value_error(bad):
    with pytest.raises(ValueError, match="path"):
        require_path(bad, "path")


@pytest.mark.parametrize("good", ["a", ".", "dir/file.txt", " padded ", Path("x/y"), PathLike("p/q"), "caf\u00e9"])
def test_require_path_keeps_accepting_paths(good):
    assert require_path(good, "path") == Path(os.fspath(good))


@pytest.mark.parametrize("function", [require_text, require_name, require_repo])
@pytest.mark.parametrize("bad", FILLERS + SURROGATES)
def test_texts_names_and_repos_refuse_fillers_and_lone_surrogates(function, bad):
    with pytest.raises(ValueError, match="value"):
        function("a" + bad + "b" if len(bad) == 1 else bad, "value")
    with pytest.raises(ValueError, match="value"):
        function(bad, "value")


@pytest.mark.parametrize("function", [require_text, require_name])
@pytest.mark.parametrize("good", ["plain", "caf\u00e9", "\u65e5\u672c", "a b", "\U0001f600"])
def test_texts_and_names_keep_accepting_visible_characters(function, good):
    assert function(good, "value") == good

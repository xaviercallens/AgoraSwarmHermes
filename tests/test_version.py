"""The release version is written in three places; they must agree (v1.0.0 found them at 0.5.0, 0.1.0, 0.2.0)."""

import re
from pathlib import Path

import agora_control

ROOT = Path(__file__).resolve().parents[1]


def test_package_pyproject_and_citation_versions_agree():
    pyproject = re.search(r'^version = "([^"]+)"', (ROOT / "pyproject.toml").read_text(), re.M).group(1)
    citation = re.search(r'^version: "([^"]+)"', (ROOT / "CITATION.cff").read_text(), re.M).group(1)
    assert agora_control.__version__ == pyproject == citation == "1.0.0"
    assert f"## v{pyproject} " in (ROOT / "CHANGELOG.md").read_text()

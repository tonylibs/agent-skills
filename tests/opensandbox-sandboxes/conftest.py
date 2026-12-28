"""Shared setup for the opensandbox-sandboxes script tests."""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

TESTS_DIR = Path(__file__).resolve().parent
# Tests live in tests/<skill>/, outside the skill folder, so installs do not ship them.
# The skill sits in plugins/<plugin>/skills/<skill>/; skill names are unique across plugins.
_matches = sorted((TESTS_DIR.parents[1] / "plugins").glob(f"*/skills/{TESTS_DIR.name}/scripts"))
if len(_matches) != 1:
    raise RuntimeError(f"expected one plugins/*/skills/{TESTS_DIR.name}/scripts folder, found {len(_matches)}")
SCRIPTS_DIR = _matches[0]
sys.path.insert(0, str(SCRIPTS_DIR))


@pytest.fixture(autouse=True)
def default_git_config(monkeypatch, tmp_path_factory):
    """The developer's git config (ignore file, commit signing) must not change results."""
    folder = tmp_path_factory.mktemp("git-config")
    ignore = folder / "ignore"
    ignore.touch()
    (folder / "config").write_text(f"[core]\n\texcludesFile = {ignore.as_posix()}\n", encoding="utf-8")
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(folder / "config"))
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")

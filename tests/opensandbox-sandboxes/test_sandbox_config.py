"""Tests for scripts/_sandbox_config.py: finding, reading and checking the sandbox config file."""
from __future__ import annotations

import json
from pathlib import Path

import pytest

import _sandbox_config as sc


def write_config(path: Path, data) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(data if isinstance(data, str) else json.dumps(data), encoding="utf-8")
    return path


def parse(data: dict) -> sc.SandboxConfig:
    return sc.parse_config(data, Path("sandbox.json"))


# --- find_config ----------------------------------------------------------------------------

@pytest.fixture
def layout(tmp_path):
    """A home folder and a git project inside it, with cwd in a subfolder of the project."""
    home = tmp_path / "home"
    repo = home / "work" / "app"
    (repo / ".git").mkdir(parents=True)
    cwd = repo / "services" / "api"
    cwd.mkdir(parents=True)
    return home, repo, cwd


def test_finds_nothing_without_config_files(layout):
    home, _, cwd = layout

    assert sc.find_config(None, cwd=cwd, environ={}, home=home) is None


def test_explicit_path_wins(layout, tmp_path):
    home, repo, cwd = layout
    write_config(repo / ".opensandbox" / "sandbox.json", {})
    explicit = write_config(tmp_path / "other.json", {})

    assert sc.find_config(str(explicit), cwd=cwd, environ={sc.CONFIG_ENV: "x"}, home=home) == explicit


def test_environment_variable_comes_before_project(layout, tmp_path):
    home, repo, cwd = layout
    write_config(repo / ".opensandbox" / "sandbox.json", {})
    from_env = write_config(tmp_path / "env.json", {})

    assert sc.find_config(None, cwd=cwd, environ={sc.CONFIG_ENV: str(from_env)}, home=home) == from_env


@pytest.mark.parametrize("explicit, environ", [
    ("missing.json", {}),
    ("", {}),
    (None, {sc.CONFIG_ENV: "missing.json"}),
])
def test_named_config_that_does_not_exist_is_an_error(layout, explicit, environ):
    home, _, cwd = layout

    with pytest.raises(sc.ConfigError, match="not found"):
        sc.find_config(explicit, cwd=cwd, environ=environ, home=home)


def test_finds_project_config_in_a_parent_folder_up_to_the_git_root(layout):
    home, repo, cwd = layout
    project = write_config(repo / ".opensandbox" / "sandbox.json", {})
    write_config(home / ".config" / "opensandbox" / "sandbox.json", {})

    assert sc.find_config(None, cwd=cwd, environ={}, home=home) == project


def test_nearest_project_config_wins(layout):
    home, repo, cwd = layout
    write_config(repo / ".opensandbox" / "sandbox.json", {})
    nearer = write_config(cwd / ".opensandbox" / "sandbox.json", {})

    assert sc.find_config(None, cwd=cwd, environ={}, home=home) == nearer


def test_does_not_look_above_the_git_root(layout):
    home, _, cwd = layout
    write_config(home / "work" / ".opensandbox" / "sandbox.json", {})

    assert sc.find_config(None, cwd=cwd, environ={}, home=home) is None


def test_outside_git_looks_only_in_the_current_folder(tmp_path):
    if any((folder / ".git").exists() for folder in tmp_path.parents):
        pytest.skip("the temp folder is inside a git repo")
    home = tmp_path / "home"
    cwd = tmp_path / "loose" / "dir"
    cwd.mkdir(parents=True)
    write_config(tmp_path / "loose" / ".opensandbox" / "sandbox.json", {})

    assert sc.find_config(None, cwd=cwd, environ={}, home=home) is None
    here = write_config(cwd / ".opensandbox" / "sandbox.json", {})
    assert sc.find_config(None, cwd=cwd, environ={}, home=home) == here


def test_falls_back_to_user_config(layout, tmp_path):
    home, _, cwd = layout
    user = write_config(home / ".config" / "opensandbox" / "sandbox.json", {})

    assert sc.find_config(None, cwd=cwd, environ={}, home=home) == user
    xdg = write_config(tmp_path / "xdg" / "opensandbox" / "sandbox.json", {})
    assert sc.find_config(None, cwd=cwd, environ={"XDG_CONFIG_HOME": str(tmp_path / "xdg")}, home=home) == xdg


# --- load_config / parse_config -------------------------------------------------------------

def test_no_config_is_empty():
    config = sc.load_config(None)

    assert config == sc.SandboxConfig(path=None, mounts=(), links=(), env=())


def test_reads_mounts_links_and_env(tmp_path):
    path = write_config(tmp_path / "sandbox.json", {
        "mounts": [
            {"volume": "registry-config", "path": "/mnt/registry"},
            {"host": "/srv/certs", "path": "/mnt/certs", "subPath": "corp", "readOnly": False},
        ],
        "links": [{"source": "/mnt/registry/settings.xml", "target": "~/.m2/settings.xml"}],
        "env": {"GOPRIVATE": "git.corp.example.com/*"},
    })

    config = sc.load_config(path)

    assert config.path == path
    assert config.mounts == (
        sc.Mount(path="/mnt/registry", volume="registry-config", host=None, sub_path=None, read_only=True),
        sc.Mount(path="/mnt/certs", volume=None, host="/srv/certs", sub_path="corp", read_only=False),
    )
    assert config.links == (sc.Link(source="/mnt/registry/settings.xml", target="~/.m2/settings.xml"),)
    assert config.env == (("GOPRIVATE", "git.corp.example.com/*"),)


def test_reads_a_file_with_a_byte_order_mark(tmp_path):
    path = tmp_path / "sandbox.json"
    path.write_bytes(b"\xef\xbb\xbf" + json.dumps({"env": {"A": "1"}}).encode())

    assert sc.load_config(path).env == (("A", "1"),)


def test_invalid_json_names_the_file(tmp_path):
    path = write_config(tmp_path / "sandbox.json", "{not json")

    with pytest.raises(sc.ConfigError, match="sandbox.json"):
        sc.load_config(path)


def test_volumes_for_the_api_are_read_only_and_never_created():
    config = parse({"mounts": [{"volume": "registry-config", "path": "/mnt/registry"},
                               {"host": "C:/certs", "path": "/mnt/certs", "subPath": "corp"}]})

    assert sc.api_volumes(config) == [
        {"name": "config-1", "mountPath": "/mnt/registry", "readOnly": True,
         "pvc": {"claimName": "registry-config", "createIfNotExists": False,
                 "deleteOnSandboxTermination": False}},
        {"name": "config-2", "mountPath": "/mnt/certs", "readOnly": True, "subPath": "corp",
         "host": {"path": "C:/certs"}},
    ]


@pytest.mark.parametrize("data, where", [
    ([], "an object"),
    ({"mount": []}, "mount"),
    ({"mounts": {}}, "mounts"),
    ({"mounts": [{"path": "/m"}]}, r"mounts\[0\]"),
    ({"mounts": [{"volume": "v", "host": "/h", "path": "/m"}]}, r"mounts\[0\]"),
    ({"mounts": [{"volume": "Bad_Name", "path": "/m"}]}, r"mounts\[0\]\.volume"),
    ({"mounts": [{"host": "relative", "path": "/m"}]}, r"mounts\[0\]\.host"),
    ({"mounts": [{"volume": "v", "path": "relative"}]}, r"mounts\[0\]\.path"),
    ({"mounts": [{"volume": "v", "path": "/m", "subPath": "../up"}]}, r"mounts\[0\]\.subPath"),
    ({"mounts": [{"volume": "v", "path": "/m", "readOnly": "yes"}]}, r"mounts\[0\]\.readOnly"),
    ({"mounts": [{"volume": "v", "path": "/m", "password": "x"}]}, "password"),
    ({"mounts": [{"volume": "v", "path": "/m"}, {"volume": "w", "path": "/m"}]}, r"mounts\[1\]\.path"),
    ({"mounts": [{"volume": "v", "path": "/cache"}]}, "/cache"),
    ({"mounts": [{"volume": "v", "path": "/cache/x"}]}, "/cache"),
    ({"links": [{"source": "/m/a", "target": "~/a"}]}, r"links\[0\]\.source"),
    ({"mounts": [{"volume": "v", "path": "/m"}],
      "links": [{"source": "/m/a", "target": "~/a; rm -rf /"}]}, r"links\[0\]\.target"),
    ({"mounts": [{"volume": "v", "path": "/m"}],
      "links": [{"source": "/m/../etc/passwd", "target": "~/a"}]}, r"links\[0\]\.source"),
    ({"mounts": [{"volume": "v", "path": "/m"}],
      "links": [{"source": "/m/a", "target": "relative/a"}]}, r"links\[0\]\.target"),
    ({"mounts": [{"volume": "v", "path": "/m"}],
      "links": [{"source": "/m/a", "target": "$(whoami)/a"}]}, r"links\[0\]\.target"),
    ({"env": {"BAD-NAME": "1"}}, "BAD-NAME"),
    ({"env": {"A": 1}}, r"env\.A"),
])
def test_rejects_bad_config(data, where):
    with pytest.raises(sc.ConfigError, match=where):
        parse(data)


@pytest.mark.parametrize("target", [
    "~/.m2/settings.xml",
    "$GRADLE_USER_HOME/gradle.properties",
    "${HOME}/.config/pip/pip.conf",
    "/etc/pip.conf",
    "~/.nuget/NuGet/NuGet.Config",
])
def test_accepts_link_targets(target):
    config = parse({"mounts": [{"volume": "v", "path": "/m"}],
                    "links": [{"source": "/m/file", "target": target}]})

    assert config.links[0].target == target


def test_check_against_cache_rejects_cache_volume_and_cache_mount_paths():
    config = parse({"mounts": [{"volume": "build-cache", "path": "/mnt/a"}]})
    with pytest.raises(sc.ConfigError, match="build-cache"):
        sc.check_against_cache(config, cache_volume="build-cache", cache_paths=["/cache"])

    for path in ["/usr/local/cargo/registry", "/usr/local/cargo/registry/x", "/usr/local/cargo"]:
        config = parse({"mounts": [{"volume": "v", "path": path}]})
        with pytest.raises(sc.ConfigError, match="overlaps a cache mount"):
            sc.check_against_cache(config, cache_volume="build-cache",
                                   cache_paths=["/cache", "/usr/local/cargo/registry"])

    config = parse({"mounts": [{"volume": "v", "path": "/usr/local/cargo-config"}]})
    sc.check_against_cache(config, cache_volume="build-cache", cache_paths=["/usr/local/cargo"])


# --- link_script ----------------------------------------------------------------------------

def test_link_script_expands_home_and_variables_in_the_sandbox():
    script = sc.link_script((
        sc.Link(source="/mnt/r/settings.xml", target="~/.m2/settings.xml"),
        sc.Link(source="/mnt/r/gradle.properties", target="$GRADLE_USER_HOME/gradle.properties"),
        sc.Link(source="/mnt/r/pip.conf", target="${XDG}/pip/pip.conf"),
        sc.Link(source="/mnt/r/pip.conf", target="/etc/pip.conf"),
    ))

    assert script.startswith("set -e\n")
    assert "link '/mnt/r/settings.xml' \"${HOME:?is not set}\"'/.m2/settings.xml'" in script
    assert ("link '/mnt/r/gradle.properties' \"${GRADLE_USER_HOME:?is not set}\"'/gradle.properties'"
            in script)
    assert "link '/mnt/r/pip.conf' \"${XDG:?is not set}\"'/pip/pip.conf'" in script
    assert "link '/mnt/r/pip.conf' '/etc/pip.conf'" in script
    assert "ln -sfn" in script

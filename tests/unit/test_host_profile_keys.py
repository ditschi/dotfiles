"""Optional host-config keys (disk_space, homelab): round trip and rewrites."""

from __future__ import annotations

import re
import textwrap
from pathlib import Path

import yaml

from host_profile_env import load_cli, machine_env
from package_sets import REPO


DISK_SPACE = [
    {"path": "/mnt/data", "min_free": "100G"},
    {"path": "/mnt/scratch", "ignore": True},
]


def test_disk_space_roundtrip_and_fingerprint(tmp_path: Path):
    cli = load_cli()
    path = tmp_path / "h.yml"
    path.write_text(
        cli.format_profile_yaml("work", "desktop", ["zsh-full"], [], True, DISK_SPACE),
        encoding="utf-8",
    )
    assert cli.parse_profile_file(path)["disk_space"] == DISK_SPACE
    with_key = cli.profile_fingerprint(path)
    path.write_text(
        cli.format_profile_yaml("work", "desktop", ["zsh-full"], []), encoding="utf-8"
    )
    assert "disk_space" not in path.read_text(encoding="utf-8")
    assert cli.parse_profile_file(path)["disk_space"] == []
    assert cli.profile_fingerprint(path) != with_key


def _assert_rewrites_keep(
    machine,
    host_file: Path,
    host: tuple[str, str, str],
    key_value: tuple[str, object],
    marker: str,
) -> None:
    """The applied copy and the repository file keep `key` through setup and host save.

    `host` is (context, device, first feature); `marker` is the key's text in the file.
    """
    context, device, feature = host
    key, value = key_value
    # setup: features change, the applied copy and the repository file keep the key
    machine.write_profile(context, device, [feature, "docker"], [])
    assert machine.applied_host()[key] == value
    machine.persist_host_config(context, device, [feature, "docker"], [], yes=True)
    text = host_file.read_text(encoding="utf-8")
    assert "docker" in text and marker in text
    # host save from the applied copy
    machine.save_host_config_to_repo(context, device, [feature], [])
    assert marker in host_file.read_text(encoding="utf-8")


def test_rewrites_keep_disk_space(tmp_path: Path, monkeypatch):
    _cli_mod, machine, repo = machine_env(tmp_path, monkeypatch)
    host_file = repo / "machine/hosts/testhost.yml"
    host_file.write_text(
        textwrap.dedent(
            """\
            ---
            context: work
            device: desktop
            features:
              - zsh-full
            ssh_allow_from: []
            disk_space:
              - path: /mnt/data
                min_free: 100G
            """
        ),
        encoding="utf-8",
    )
    assert machine.sync_host_config_from_repo() is True
    entry = [{"path": "/mnt/data", "min_free": "100G"}]
    assert machine.applied_host()["disk_space"] == entry
    _assert_rewrites_keep(
        machine,
        host_file,
        ("work", "desktop", "zsh-full"),
        ("disk_space", entry),
        "/mnt/data",
    )


def test_disk_space_change_is_taken_over_with_notice(
    tmp_path: Path, monkeypatch, capsys
):
    _cli_mod, machine, repo = machine_env(tmp_path, monkeypatch)
    host_file = repo / "machine/hosts/testhost.yml"
    base = "---\ncontext: work\ndevice: desktop\nfeatures:\n  - zsh-full\nssh_allow_from: []\n"
    host_file.write_text(base, encoding="utf-8")
    machine.sync_host_config_from_repo()
    host_file.write_text(
        base + "disk_space:\n  - path: /mnt/data\n    min_free_percent: 3\n",
        encoding="utf-8",
    )
    capsys.readouterr()
    assert machine.sync_host_config_from_repo() is True
    assert machine.applied_host()["disk_space"] == [
        {"path": "/mnt/data", "min_free_percent": 3}
    ]
    assert "disk_space changed" in capsys.readouterr().out


HOMELAB = {"host": "oracle", "user": "ditschi", "ci_restrict": True}


def test_homelab_roundtrip_and_fingerprint(tmp_path: Path):
    cli = load_cli()
    path = tmp_path / "h.yml"
    path.write_text(
        cli.format_profile_yaml(
            "private", "server", ["homelab-node"], [], True, None, HOMELAB
        ),
        encoding="utf-8",
    )
    assert cli.parse_profile_file(path)["homelab"] == HOMELAB
    with_key = cli.profile_fingerprint(path)
    path.write_text(
        cli.format_profile_yaml("private", "server", ["homelab-node"], []),
        encoding="utf-8",
    )
    assert "homelab:" not in path.read_text(encoding="utf-8")
    assert cli.parse_profile_file(path)["homelab"] == {}
    assert cli.profile_fingerprint(path) != with_key


def test_rewrites_keep_homelab(tmp_path: Path, monkeypatch, capsys):
    _cli_mod, machine, repo = machine_env(tmp_path, monkeypatch)
    host_file = repo / "machine/hosts/testhost.yml"
    base = "---\ncontext: private\ndevice: server\nfeatures:\n  - homelab-node\nssh_allow_from: []\n"
    host_file.write_text(base + "homelab:\n  user: ditschi\n", encoding="utf-8")
    assert machine.sync_host_config_from_repo() is True
    assert machine.applied_host()["homelab"] == {"user": "ditschi"}
    _assert_rewrites_keep(
        machine,
        host_file,
        ("private", "server", "homelab-node"),
        ("homelab", {"user": "ditschi"}),
        "user: ditschi",
    )
    # a change in the repository is taken over with a notice
    host_file.write_text(base + "homelab:\n  host: oracle\n", encoding="utf-8")
    capsys.readouterr()
    assert machine.sync_host_config_from_repo() is True
    assert machine.applied_host()["homelab"] == {"host": "oracle"}
    assert "homelab changed" in capsys.readouterr().out


def _in_example_block(line: str, block: list[str]) -> bool:
    """The commented example: `#   ` lines, nested `#     ` lines after the first."""
    if not line.startswith("#   "):
        return False
    return not block or line.startswith("#     ")


def test_hosts_readme_disk_space_example_parses():
    lines = (REPO / "machine/hosts/README.md").read_text(encoding="utf-8").splitlines()
    start = next(
        i for i, line in enumerate(lines) if line.startswith("#   disk_space:")
    )
    block = []
    for line in lines[start:]:
        if not _in_example_block(line, block):
            break
        content = line[4:]
        body = content.lstrip()
        # the explanation follows after a run of spaces
        block.append(" " * (len(content) - len(body)) + re.split(r"\s{2,}", body)[0])
    data = yaml.safe_load("\n".join(block))
    assert data["disk_space"] == [
        {"path": "/mnt/data", "min_free": "100G", "min_free_percent": 3},
        {"path": "/mnt/scratch", "ignore": True},
    ]

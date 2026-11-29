"""Shared helpers for the `machine update` tests (test_update_*.py)."""

from __future__ import annotations

import argparse
import json
import subprocess
from pathlib import Path


from machine_loader import load_machine_module
from package_sets import REPO


MACHINE = REPO / "machine_cli/machine"


HOST_YAML = """\
---
context: {context}
device: {device}
features:
  - zsh-full
ssh_allow_from: []
"""


def load_cli():
    return load_machine_module("machine_cli_update", MACHINE)


def git_out(*args: str, cwd: Path) -> str:
    return subprocess.run(
        ["git", *args], cwd=cwd, check=True, capture_output=True, text=True
    ).stdout


def base_env(tmp_path: Path, monkeypatch, repo: Path) -> Path:
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("DOTFILES_REPO", str(repo))
    monkeypatch.setenv(
        "MACHINE_APPLIED_HOST_FILE", str(home / ".config/machine/profile.yml")
    )
    monkeypatch.setenv(
        "MISE_LOCAL_CONFIG", str(home / ".config/mise/config.local.toml")
    )
    monkeypatch.setenv("MACHINE_STATE_DIR", str(home / ".local/share/machine"))
    for var in ("AUTHOR", "COMMITTER"):
        monkeypatch.setenv(f"GIT_{var}_NAME", "Test")
        monkeypatch.setenv(f"GIT_{var}_EMAIL", "test@example.com")
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    return home


def machine_system():
    import machine_cli.system as system_module

    return system_module


def push_change(other: Path, path: str, content: str) -> None:
    target = other / path
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(content)
    git_out("add", "-A", cwd=other)
    git_out("commit", "-q", "-m", f"change {path}", cwd=other)
    git_out("push", "-q", "origin", "HEAD:main", cwd=other)


def run_update(machine, *, force=False, system=False, skip_ansible=False) -> int:
    return machine.cmd_update(
        argparse.Namespace(force=force, system=system, skip_ansible=skip_ansible)
    )


def commit_local(repo: Path, path: str, content: str) -> None:
    (repo / path).write_text(content)
    git_out("add", "-A", cwd=repo)
    git_out("commit", "-q", "-m", f"local {path}", cwd=repo)


def run_auto_update(machine) -> int:
    return machine.cmd_update(argparse.Namespace(auto=True))


def make_conflict(repo: Path, other: Path) -> None:
    push_change(other, "home/dot_placeholder", "remote\n")
    (repo / "home/dot_placeholder").write_text("local\n")


def read_events(machine) -> list[dict]:
    path = machine.state_dir / "events.jsonl"
    if not path.is_file():
        return []
    return [json.loads(line) for line in path.read_text().splitlines()]

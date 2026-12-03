"""Shared helpers for the `machine update` tests (test_update_*.py)."""

from __future__ import annotations

import argparse
import json
import subprocess
from pathlib import Path


from host_profile_env import point_machine_at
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
    point_machine_at(monkeypatch, home, repo)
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


def make_overlapping_change(repo: Path, other: Path) -> None:
    """Remote edits line 1 of home/dot_lines, the checkout edits line 5: they merge cleanly."""
    push_change(other, "home/dot_lines", "a\nb\nc\nd\ne\n")
    git_out("pull", "-q", "--ff-only", cwd=repo)
    push_change(other, "home/dot_lines", "A\nb\nc\nd\ne\n")
    (repo / "home/dot_lines").write_text("a\nb\nc\nd\nE\n")


def read_events(machine) -> list[dict]:
    path = machine.state_dir / "events.jsonl"
    if not path.is_file():
        return []
    return [json.loads(line) for line in path.read_text().splitlines()]

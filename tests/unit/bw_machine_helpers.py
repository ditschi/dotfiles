"""Shared setup for the tests that run a Machine against the fake `bw` (ssh, telegraf, homelab)."""

from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path

from host_profile_env import home_env


def bw_home_env(
    tmp_path: Path, monkeypatch, bw: Path, session: bool = True
) -> tuple[Path, Path]:
    """A checkout and a HOME with machine's paths, and the fake `bw` on PATH.

    Unless `session` is false, BW_SESSION holds an unlock token.
    """
    repo, home = home_env(tmp_path, monkeypatch)
    monkeypatch.setenv("PATH", f"{bw.parent}:{os.environ.get('PATH', '')}")
    if session:
        monkeypatch.setenv("BW_SESSION", "fake-session")
    return repo, home


def add_playbook(repo: Path) -> None:
    """The minimal ansible/workstation.yml that `machine apply` runs."""
    (repo / "ansible").mkdir()
    (repo / "ansible/workstation.yml").write_text("---\n", encoding="utf-8")


def fake_ansible_run(cli, monkeypatch, file_prefix: str, key: str) -> list[dict]:
    """Replace system.run: ansible-playbook is recorded, not run; other commands run for real.

    Each record has the command and, under `key`, the (path, content, mode) of the
    `--extra-vars @file` files whose name starts with `file_prefix`.
    """
    seen: list[dict] = []
    real_run = cli.system.run

    def fake_run(cmd, **kw):
        if cmd and cmd[0] == "ansible-playbook":
            files = [
                Path(cmd[i + 1][1:])
                for i, arg in enumerate(cmd)
                if arg == "--extra-vars" and cmd[i + 1].startswith("@")
            ]
            wanted = [p for p in files if p.name.startswith(file_prefix)]
            seen.append(
                {
                    "cmd": list(cmd),
                    key: [
                        (p, json.loads(p.read_text()), oct(p.stat().st_mode & 0o777))
                        for p in wanted
                    ],
                }
            )
            return subprocess.CompletedProcess(cmd, 0)
        return real_run(cmd, **kw)

    monkeypatch.setattr(cli.system, "run", fake_run)
    return seen

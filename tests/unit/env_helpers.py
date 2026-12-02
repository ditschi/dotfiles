"""Shared helpers for the `machine env pull/push` tests (test_env_*.py)."""

from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path


from update_helpers import base_env, load_cli, machine_system


def env_machine(tmp_path, monkeypatch, fake_bw, profile: str, items: dict):
    bw, store = fake_bw
    # like real items, each carries its name (exact-name lookups rely on it)
    items = {key: {"name": key, **item} for key, item in items.items()}
    store.write_text(json.dumps({"_session": "s", "items": items}))
    repo = tmp_path / "dotfiles"
    (repo / "home").mkdir(parents=True)
    (repo / ".git").mkdir()
    home = base_env(tmp_path, monkeypatch, repo)
    monkeypatch.setenv("PATH", f"{bw.parent}:{os.environ.get('PATH', '')}")
    monkeypatch.setenv("BW_SESSION", "fake-session")
    cli = load_cli()
    monkeypatch.setattr(cli.system, "hostname_short", lambda: "testhost")
    machine = cli.Machine()
    assert machine.repo == repo
    from machine_cli.core import LEGACY_PROFILES

    machine.write_profile(*LEGACY_PROFILES[profile], ["zsh-full"], [])
    return machine, home


def sourced_env(env_file: Path) -> dict:
    """Values as a shell sees them after `source ~/.env` (last assignment wins)."""
    out = subprocess.run(
        ["sh", "-c", f'set -a; . "{env_file}"; env'],
        capture_output=True,
        text=True,
        check=True,
        env={"PATH": os.environ["PATH"]},
    ).stdout
    return dict(line.split("=", 1) for line in out.splitlines() if "=" in line)


def env_pull():
    import machine_cli.env_pull as env_pull_module

    return env_pull_module


def bw_set_item(fake_bw, name: str, item: dict) -> None:
    _bw, store = fake_bw
    data = json.loads(store.read_text())
    data["items"][name] = {"name": name, **item}
    store.write_text(json.dumps(data))


def bw_item(fake_bw, name: str) -> dict:
    _bw, store = fake_bw
    return json.loads(store.read_text())["items"][name]


def env_item(notes: str = "", **fields: str) -> dict:
    return {
        "notes": notes,
        "fields": [{"name": k, "value": v, "type": 1} for k, v in fields.items()],
    }


def answer_env_prompts(monkeypatch, machine, *answers: str) -> list:
    """Answer the env prompts in order by label prefix; return (choices, default)."""
    asked = []
    pending = list(answers)

    def choose(_title, choices, default):
        asked.append((list(choices), default))
        want = pending.pop(0)
        return next(c for c in choices if c.startswith(want))

    monkeypatch.setattr(machine_system(), "is_tty", lambda: True)
    monkeypatch.setattr(machine_system(), "choose", choose)
    monkeypatch.setattr(machine, "offer_saving_bitwarden_session", lambda: None)
    return asked


def assert_skip_preselected(asked: list) -> None:
    """The one edits prompt offers push, discard, skip, and skip is the default."""
    [(choices, default)] = asked
    assert [c.split(" ")[0] for c in choices] == ["push", "discard", "skip"]
    assert default.startswith("skip")


def edit_env_file(home: Path, old: str, new: str, name: str = ".env") -> None:
    path = home / name
    path.write_text(path.read_text().replace(old, new))


def login_item(name: str, password: str, username: str = "me", **fields: str) -> dict:
    return {
        "id": f"id-{name}",
        "name": name,
        "login": {"username": username, "password": password},
        "fields": [{"name": k, "value": v, "type": 1} for k, v in fields.items()],
    }


def answer_yes_no(monkeypatch, *answers):
    """Answer prompt_yes_no in order; None takes the default. Returns the questions."""
    asked = []
    pending = list(answers)

    def prompt(question, default=False):
        asked.append((question, default))
        answer = pending.pop(0) if pending else None
        return default if answer is None else answer

    monkeypatch.setattr(machine_system(), "prompt_yes_no", prompt)
    return asked

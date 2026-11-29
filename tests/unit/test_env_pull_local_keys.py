"""`machine env pull`: keys that exist only locally."""

from __future__ import annotations

import json
import os
import textwrap

import pytest

from env_helpers import (
    answer_env_prompts,
    bw_item,
    env_item,
    env_machine,
    env_pull,
    sourced_env,
)
from update_helpers import (
    load_cli,
    machine_system,
    run_update,
)


def _local_key_machine(tmp_path, monkeypatch, fake_bw, items=None):
    machine, home = env_machine(
        tmp_path,
        monkeypatch,
        fake_bw,
        "work-machine",
        items or {"env/groups/work": {"id": "work-id", **env_item("A=1")}},
    )
    (home / ".env").write_text("A=1\nexport MINE=secret\n")
    return machine, home


def test_env_pull_asks_per_key_with_item_and_skip_preselected(
    tmp_path, monkeypatch, fake_bw
):
    machine, home = _local_key_machine(tmp_path, monkeypatch, fake_bw)
    asked = answer_env_prompts(monkeypatch, machine, "skip")

    assert machine.cmd_env_pull() == 0
    [(choices, default)] = asked
    assert choices == [
        "add to Bitwarden env/groups/work",
        "keep locally (~/.env.local)",
        "remove",
        "skip (decide later)",
    ]
    assert default == "skip (decide later)"
    assert (home / ".env").read_text().endswith("export MINE=secret\n")


def test_env_pull_hints_at_a_key_deleted_in_the_vault(
    tmp_path, monkeypatch, fake_bw, capsys
):
    machine, home = env_machine(
        tmp_path,
        monkeypatch,
        fake_bw,
        "work-machine",
        {"env/groups/work": env_item("A=1")},
    )
    assert machine.cmd_env_pull() == 0
    with (home / ".env").open("a") as env:
        env.write(f"{env_pull().LOCAL_ONLY_HEADER}\n# was in env/groups/work\nGONE=x\n")
    asked = answer_env_prompts(monkeypatch, machine, "skip")

    assert machine.cmd_env_pull() == 0
    assert asked[0][1] == "skip (decide later)"
    assert "(was in env/groups/work; deleted there?)" in capsys.readouterr().out


def test_env_pull_keeps_a_key_locally(tmp_path, monkeypatch, fake_bw):
    machine, home = _local_key_machine(tmp_path, monkeypatch, fake_bw)
    (home / ".env.local").write_text("export BW_SESSION=keep")
    answer_env_prompts(monkeypatch, machine, "keep locally")

    assert machine.cmd_env_pull() == 0
    local = (home / ".env.local").read_text()
    assert local.startswith("export BW_SESSION=keep\n# kept from ~/.env on ")
    assert local.endswith("\nexport MINE=secret\n")
    assert (home / ".env.local").stat().st_mode & 0o777 == 0o600
    assert "MINE" not in (home / ".env").read_text()


def test_env_pull_removes_a_key(tmp_path, monkeypatch, fake_bw):
    machine, home = _local_key_machine(tmp_path, monkeypatch, fake_bw)
    answer_env_prompts(monkeypatch, machine, "remove")

    assert machine.cmd_env_pull() == 0
    assert "MINE" not in (home / ".env").read_text()
    assert not (home / ".env.local").exists()
    backups = (machine.state_dir / "env-backup").iterdir()
    assert any("export MINE=secret" in p.read_text() for p in backups)


def test_env_pull_adds_a_key_to_bitwarden_notes(tmp_path, monkeypatch, fake_bw):
    machine, home = _local_key_machine(tmp_path, monkeypatch, fake_bw)
    answer_env_prompts(monkeypatch, machine, "add to Bitwarden")

    assert machine.cmd_env_pull() == 0
    notes = bw_item(fake_bw, "env/groups/work")["notes"]
    assert notes.startswith("A=1\n\n# added from testhost on ")
    assert notes.endswith("\nexport MINE=secret")
    text = (home / ".env").read_text()
    assert env_pull().LOCAL_ONLY_HEADER not in text
    assert sourced_env(home / ".env")["MINE"] == "secret"


def test_env_pull_creates_a_missing_host_item(tmp_path, monkeypatch, fake_bw):
    machine, home = env_machine(
        tmp_path,
        monkeypatch,
        fake_bw,
        "work-machine",
        {"env/groups/work": env_item("A=1")},
    )
    (home / ".env.host").write_text("HOST_ONLY=1\n")
    answer_env_prompts(monkeypatch, machine, "add to Bitwarden env/hosts/testhost")

    assert machine.cmd_env_pull() == 0
    assert sourced_env(home / ".env.host")["HOST_ONLY"] == "1"


def test_env_pull_keeps_the_key_local_only_when_bitwarden_fails(
    tmp_path, monkeypatch, fake_bw, capsys
):
    machine, home = _local_key_machine(tmp_path, monkeypatch, fake_bw)
    answer_env_prompts(monkeypatch, machine, "add to Bitwarden")
    monkeypatch.setattr(machine, "bw_edit_item", lambda item: False)

    assert machine.cmd_env_pull() == 0
    assert (
        (home / ".env")
        .read_text()
        .endswith(f"{env_pull().LOCAL_ONLY_HEADER}\nexport MINE=secret\n")
    )
    assert "could not write Bitwarden env/groups/work" in capsys.readouterr().out


def test_env_pull_does_not_ask_with_yes(tmp_path, monkeypatch, fake_bw):
    machine, home = _local_key_machine(tmp_path, monkeypatch, fake_bw)
    asked = answer_env_prompts(monkeypatch, machine)
    machine.unattended = True

    assert machine.cmd_env_pull() == 0
    assert asked == []
    assert (home / ".env").read_text().endswith("export MINE=secret\n")
    assert not (home / ".env.local").exists()


def test_env_pull_keeps_shell_code_locally(tmp_path, monkeypatch, fake_bw):
    machine, home = env_machine(
        tmp_path,
        monkeypatch,
        fake_bw,
        "work-machine",
        {"env/hosts/testhost": env_item("B=1")},
    )
    (home / ".env.host").write_text("if true; then\nHOST=old\nfi\n")
    asked = answer_env_prompts(monkeypatch, machine, "keep locally")

    assert machine.cmd_env_pull() == 0
    [(choices, default)] = asked
    assert default.startswith("skip") and not any("Bitwarden" in c for c in choices)
    assert (home / ".env.local").read_text().endswith("\nif true; then\nHOST=old\nfi\n")
    assert sourced_env(home / ".env.host")["B"] == "1"


def _real_env_pull(update_env, monkeypatch, fake_bw, items):
    machine, _repo, _other, home, calls = update_env
    bw, store = fake_bw
    store.write_text(json.dumps({"_session": "s", "items": items}))
    monkeypatch.setenv("PATH", f"{bw.parent}:{os.environ.get('PATH', '')}")
    monkeypatch.setenv("BW_SESSION", "fake-session")
    monkeypatch.setattr(
        machine, "cmd_env_pull", type(machine).cmd_env_pull.__get__(machine)
    )
    monkeypatch.setattr(machine, "check_ssh_key_backup", lambda: calls.append("ssh"))
    return machine, home, calls


def test_update_continues_after_local_only_env_keys(update_env, monkeypatch, fake_bw):
    machine, home, calls = _real_env_pull(
        update_env, monkeypatch, fake_bw, {"env/groups/private": env_item("A=1")}
    )
    (home / ".env").write_text("A=1\nMINE=x\n")

    assert run_update(machine) == 0
    assert "ssh" in calls
    assert machine.read_update_state()["state"] == "updated"
    assert sourced_env(home / ".env")["MINE"] == "x"


def test_attention_lists_and_resolves_local_only_env_keys(
    update_env, monkeypatch, fake_bw, capsys
):
    machine, home, _calls = _real_env_pull(
        update_env,
        monkeypatch,
        fake_bw,
        {"env/groups/private": {"id": "p", **env_item("A=1")}},
    )
    (home / ".env").write_text("A=1\nMINE=x\n")
    assert machine.cmd_env_pull() == 0
    capsys.readouterr()

    monkeypatch.setattr(
        machine_system(), "prompt_yes_no", lambda *a, **k: pytest.fail("prompted")
    )
    assert machine.cmd_attention() == 0
    assert (
        "[env] local-only env content: ~/.env: MINE not in Bitwarden "
        "env/groups/private or ~/.env.local"
    ) in capsys.readouterr().out

    answer_env_prompts(monkeypatch, machine, "remove")
    monkeypatch.setattr(machine_system(), "prompt_yes_no", lambda *a, **k: True)
    monkeypatch.setattr(machine, "cmd_update", lambda args: 0)
    assert machine.cmd_attention() == 0
    assert "MINE" not in (home / ".env").read_text()
    assert not [i for i in machine.attention_items() if i.kind == "env"]


def test_env_pull_skips_container_profile(tmp_path, monkeypatch, fake_bw):
    items = {"env/groups/private": env_item("A=1")}
    machine, home = env_machine(tmp_path, monkeypatch, fake_bw, "container", items)

    assert machine.cmd_env_pull() == 0
    assert not (home / ".env").exists()


def test_item_to_dotenv_skips_empty_fields():
    machine_cls = load_cli().Machine
    body = machine_cls.item_to_dotenv(
        None,
        {
            "notes": "A=1\r\nB=2\r\n",
            "fields": [
                {"name": "C", "value": "3"},
                {"name": "", "value": "x"},
                {"name": "D", "value": ""},
            ],
        },
    )
    assert body == textwrap.dedent(
        """\
        A=1
        B=2
        C=3"""
    )

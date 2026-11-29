"""References, unpushed local edits and `machine env push`."""

from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path

import pytest

from env_helpers import (
    answer_yes_no,
    login_item,
    answer_env_prompts,
    bw_item,
    bw_set_item,
    edit_env_file,
    env_item,
    env_machine,
    env_pull,
    sourced_env,
)
from package_sets import REPO
from update_helpers import (
    machine_system,
)


ENVFILES = REPO / "home/core/.shell/common/envfiles.sh"


def _loaded(home: Path, key: str) -> str:
    """The value the real shell loader sets for `key` from the env files."""
    return subprocess.run(
        ["bash", "-c", f'. "{ENVFILES}"; dotfiles_load_envfiles; printf %s "${key}"'],
        capture_output=True,
        text=True,
        check=True,
        env={"PATH": os.environ["PATH"], "HOME": str(home)},
    ).stdout


def _ref_machine(tmp_path, monkeypatch, fake_bw, notes: str, **extra):
    items = {
        "env/groups/work": {"id": "work-id", **env_item(notes)},
        "Work login": login_item("Work login", "s3cret pass'\"$x"),
        "Work login old": login_item("Work login old", "old"),
        **extra,
    }
    return env_machine(tmp_path, monkeypatch, fake_bw, "work-machine", items)


def test_env_pull_resolves_references_for_the_plain_loader(
    tmp_path, monkeypatch, fake_bw, capsys
):
    machine, home = _ref_machine(
        tmp_path,
        monkeypatch,
        fake_bw,
        "A=1\nPASSWORD={{bw:Work login/password}}\n"
        'LOGIN_USER="{{bw:Work login/username}}"\nTOKEN={{bw:CI/field:api-token}}',
        CI={
            "id": "id-CI",
            "name": "CI",
            "fields": [{"name": "api-token", "value": "t"}],
        },
    )

    assert machine.cmd_env_pull() == 0
    text = (home / ".env").read_text()
    assert '# PASSWORD from Bitwarden "Work login" (password)\n' in text
    assert all("{{bw:" not in line for line in text.splitlines() if line[:1] != "#")
    assert _loaded(home, "PASSWORD") == "s3cret pass'\"$x"
    assert _loaded(home, "LOGIN_USER") == "me"
    assert _loaded(home, "TOKEN") == "t"
    assert "s3cret" not in capsys.readouterr().out


def test_env_pull_quotes_resolved_values_in_a_sourced_file(
    tmp_path, monkeypatch, fake_bw
):
    machine, home = _ref_machine(
        tmp_path,
        monkeypatch,
        fake_bw,
        "export A=1\nexport PASSWORD={{bw:Work login/password}}",
    )

    assert machine.cmd_env_pull() == 0
    assert sourced_env(home / ".env")["PASSWORD"] == "s3cret pass'\"$x"
    assert _loaded(home, "PASSWORD") == "s3cret pass'\"$x"


def test_env_pull_header_shows_the_reference_syntax(tmp_path, monkeypatch, fake_bw):
    machine, home = _ref_machine(tmp_path, monkeypatch, fake_bw, "A=1")

    assert machine.cmd_env_pull() == 0
    header = (home / ".env").read_text().split("# --- ")[0]
    assert "KEY={{bw:<item name>/password}}" in header
    assert "/username" in header and "/field:<NAME>" in header
    assert "machine env push" in header


def test_env_pull_matches_referenced_names_exactly(tmp_path, monkeypatch, fake_bw):
    machine, home = _ref_machine(
        tmp_path, monkeypatch, fake_bw, "A=1\nPASSWORD={{bw:Work/password}}"
    )

    assert machine.cmd_env_pull() == 0
    text = (home / ".env").read_text()
    assert (
        '# unresolved: PASSWORD from Bitwarden "Work" (password): item not found'
        in text
    )
    assert "PASSWORD" not in sourced_env(home / ".env")


def test_env_pull_keeps_the_previous_value_of_an_unresolved_reference(
    tmp_path, monkeypatch, fake_bw, capsys
):
    machine, home = _ref_machine(
        tmp_path, monkeypatch, fake_bw, "A=1\nPASSWORD={{bw:Work login/password}}"
    )
    assert machine.cmd_env_pull() == 0
    _bw, store = fake_bw
    data = json.loads(store.read_text())
    del data["items"]["Work login"]
    store.write_text(json.dumps(data))
    capsys.readouterr()

    assert machine.cmd_env_pull() == 0
    assert _loaded(home, "PASSWORD") == "s3cret pass'\"$x"
    output = capsys.readouterr().out
    assert 'PASSWORD references Bitwarden "Work login"' in output
    assert "s3cret" not in output
    assert machine.env_sync_attention() == [
        '~/.env: PASSWORD references Bitwarden "Work login" (item not found)'
    ]


def test_env_pull_does_not_resolve_an_ambiguous_reference(
    tmp_path, monkeypatch, fake_bw
):
    machine, home = _ref_machine(
        tmp_path,
        monkeypatch,
        fake_bw,
        "A=1\nPASSWORD={{bw:Dup/password}}",
        Dup1=login_item("Dup", "one"),
        Dup2=login_item("Dup", "two"),
    )

    assert machine.cmd_env_pull() == 0
    assert "(password): 2 items with this name" in (home / ".env").read_text()
    assert "PASSWORD" not in sourced_env(home / ".env")


def _pulled(tmp_path, monkeypatch, fake_bw, notes="A=1\nB=2", **extra):
    machine, home = _ref_machine(tmp_path, monkeypatch, fake_bw, notes, **extra)
    bw_set_item(fake_bw, "env/hosts/testhost", {"id": "host-id", **env_item("H=1")})
    assert machine.cmd_env_pull() == 0
    return machine, home


def test_env_pull_keeps_unpushed_edits_without_a_terminal(
    tmp_path, monkeypatch, fake_bw, capsys
):
    machine, home = _pulled(tmp_path, monkeypatch, fake_bw)
    edit_env_file(home, "B=2", "B=local")
    edited = (home / ".env").read_text()
    bw_set_item(fake_bw, "env/hosts/testhost", {"id": "host-id", **env_item("H=new")})

    assert machine.cmd_env_pull() == 0
    assert (home / ".env").read_text() == edited
    assert sourced_env(home / ".env.host")["H"] == "new"
    assert "local edits of B are not in Bitwarden" in capsys.readouterr().out
    assert machine.env_sync_attention() == [
        "~/.env: local edits of B not in Bitwarden (push or discard)"
    ]


def test_env_pull_treats_added_keys_as_local_only_not_as_edits(
    tmp_path, monkeypatch, fake_bw
):
    machine, home = _pulled(tmp_path, monkeypatch, fake_bw)
    (home / ".env").write_text((home / ".env").read_text() + "NEW=1\n")

    assert machine.env_unpushed_edits(home / ".env") == []
    assert machine.cmd_env_pull() == 0
    assert env_pull().LOCAL_ONLY_HEADER in (home / ".env").read_text()


def test_env_pull_ignores_an_edit_bitwarden_already_has(tmp_path, monkeypatch, fake_bw):
    machine, home = _pulled(tmp_path, monkeypatch, fake_bw)
    edit_env_file(home, "B=2", "B=3")
    bw_set_item(fake_bw, "env/groups/work", {"id": "work-id", **env_item("A=1\nB=3")})

    assert machine.cmd_env_pull() == 0
    assert machine.env_unpushed_edits(home / ".env") == []


def test_env_pull_asks_for_edits_with_skip_preselected(tmp_path, monkeypatch, fake_bw):
    machine, home = _pulled(tmp_path, monkeypatch, fake_bw)
    edit_env_file(home, "B=2", "B=local")
    edited = (home / ".env").read_text()
    asked = answer_env_prompts(monkeypatch, machine, "skip")

    assert machine.cmd_env_pull() == 0
    [(choices, default)] = asked
    assert [c.split(" ")[0] for c in choices] == ["push", "discard", "skip"]
    assert default.startswith("skip")
    assert (home / ".env").read_text() == edited


def test_env_pull_discards_edits_after_a_backup(tmp_path, monkeypatch, fake_bw):
    machine, home = _pulled(tmp_path, monkeypatch, fake_bw)
    edit_env_file(home, "B=2", "B=local")
    answer_env_prompts(monkeypatch, machine, "discard")

    assert machine.cmd_env_pull() == 0
    assert sourced_env(home / ".env")["B"] == "2"
    backups = (machine.state_dir / "env-backup").iterdir()
    assert any("B=local" in p.read_text() for p in backups)
    assert machine.env_sync_attention() == []


def test_env_pull_pushes_edits_on_request(tmp_path, monkeypatch, fake_bw):
    machine, home = _pulled(tmp_path, monkeypatch, fake_bw)
    edit_env_file(home, "B=2", "B=local")
    answer_env_prompts(monkeypatch, machine, "push")
    answer_yes_no(monkeypatch)

    assert machine.cmd_env_pull() == 0
    assert bw_item(fake_bw, "env/groups/work")["notes"] == "A=1\nB=local"
    assert sourced_env(home / ".env")["B"] == "local"
    assert machine.env_sync_attention() == []


def _push(machine, monkeypatch, *answers, host=False):
    monkeypatch.setattr(machine_system(), "is_tty", lambda: True)
    # the pull after the push takes the preselected choice for local-only keys
    monkeypatch.setattr(machine_system(), "choose", lambda _t, _c, default: default)
    monkeypatch.setattr(machine, "offer_saving_bitwarden_session", lambda: None)
    asked = answer_yes_no(monkeypatch, *answers)
    return machine.cmd_env_push(host=host), asked


def _set_password_line(home: Path, value: str) -> None:
    """Replace the PASSWORD line of ~/.env with PASSWORD=<value>."""
    path = home / ".env"
    lines = [
        f"PASSWORD={value}" if line.startswith("PASSWORD=") else line
        for line in path.read_text().splitlines()
    ]
    path.write_text("\n".join(lines) + "\n")


def _push_after_vault_change(
    tmp_path, monkeypatch, fake_bw, vault_notes: str, local_edit: tuple[str, str]
):
    """Pull, change the work item in Bitwarden, edit ~/.env (old, new), then push."""
    machine, home = _pulled(tmp_path, monkeypatch, fake_bw)
    bw_set_item(fake_bw, "env/groups/work", {"id": "work-id", **env_item(vault_notes)})
    edit_env_file(home, *local_edit)

    code, asked = _push(machine, monkeypatch)
    return home, code, asked


def test_env_push_adds_a_reference_and_resolves_it(
    tmp_path, monkeypatch, fake_bw, capsys
):
    machine, home = _pulled(
        tmp_path, monkeypatch, fake_bw, Sonar=login_item("Sonar", "sonar-token")
    )
    with (home / ".env").open("a") as env:
        env.write("SONAR_TOKEN={{bw:Sonar/password}}\n")

    code, asked = _push(machine, monkeypatch)
    assert code == 0
    assert asked[-1][0] == "Write 1 change(s) to Bitwarden?"
    notes = bw_item(fake_bw, "env/groups/work")["notes"]
    assert notes.endswith("\nSONAR_TOKEN={{bw:Sonar/password}}")
    assert _loaded(home, "SONAR_TOKEN") == "sonar-token"
    output = capsys.readouterr().out
    assert "add     SONAR_TOKEN = {{bw:Sonar/password}}" in output
    assert "sonar-token" not in output


def test_env_push_replaces_a_changed_reference(tmp_path, monkeypatch, fake_bw):
    machine, home = _pulled(
        tmp_path,
        monkeypatch,
        fake_bw,
        "A=1\nPASSWORD={{bw:Work login/password}}",
        Other=login_item("Other", "other-pass"),
    )
    _set_password_line(home, "{{bw:Other/password}}")

    code, _asked = _push(machine, monkeypatch)
    assert code == 0
    assert bw_item(fake_bw, "env/groups/work")["notes"] == (
        "A=1\nPASSWORD={{bw:Other/password}}"
    )
    assert _loaded(home, "PASSWORD") == "other-pass"


def test_env_push_writes_nothing_when_not_confirmed(tmp_path, monkeypatch, fake_bw):
    machine, home = _pulled(tmp_path, monkeypatch, fake_bw)
    edit_env_file(home, "B=2", "B=local")
    edited = (home / ".env").read_text()

    code, _asked = _push(machine, monkeypatch, False)
    assert code == 0
    assert bw_item(fake_bw, "env/groups/work")["notes"] == "A=1\nB=2"
    assert (home / ".env").read_text() == edited


def test_env_push_refuses_shell_code_and_a_missing_pulled_state(
    tmp_path, monkeypatch, fake_bw, capsys
):
    machine, home = _pulled(tmp_path, monkeypatch, fake_bw)
    (home / ".env").write_text((home / ".env").read_text() + "if true; then\nfi\n")
    assert _push(machine, monkeypatch)[0] == 1
    assert "contains shell code" in capsys.readouterr().out

    machine.env_state_path(home / ".env").unlink()
    assert _push(machine, monkeypatch)[0] == 1
    assert "run: machine env pull" in capsys.readouterr().out


def test_env_push_checks_references_before_writing(
    tmp_path, monkeypatch, fake_bw, capsys
):
    machine, home = _pulled(tmp_path, monkeypatch, fake_bw)
    edit_env_file(home, "B=2", "B=local")
    with (home / ".env").open("a") as env:
        env.write("TYPO={{bw:Sonra/password}}\n")

    code, asked = _push(machine, monkeypatch)
    assert code == 1 and asked == []
    assert bw_item(fake_bw, "env/groups/work")["notes"] == "A=1\nB=2"
    assert (
        'TYPO: Bitwarden "Sonra" (password): item not found' in capsys.readouterr().out
    )


def test_env_push_writes_a_new_value_into_the_referenced_item(
    tmp_path, monkeypatch, fake_bw
):
    machine, home = _pulled(
        tmp_path, monkeypatch, fake_bw, "A=1\nPASSWORD={{bw:Work login/password}}"
    )
    rotated = "rotated"
    _set_password_line(home, rotated)

    code, _asked = _push(machine, monkeypatch)
    assert code == 0
    assert bw_item(fake_bw, "Work login")["login"]["password"] == rotated
    assert bw_item(fake_bw, "env/groups/work")["notes"] == (
        "A=1\nPASSWORD={{bw:Work login/password}}"
    )
    assert _loaded(home, "PASSWORD") == rotated


def test_env_push_updates_a_custom_field(tmp_path, monkeypatch, fake_bw):
    machine, home = env_machine(
        tmp_path,
        monkeypatch,
        fake_bw,
        "work-machine",
        {"env/groups/work": {"id": "work-id", **env_item("A=1", TOKEN="old")}},
    )
    assert machine.cmd_env_pull() == 0
    edit_env_file(home, "TOKEN=old", "TOKEN=new")

    assert _push(machine, monkeypatch)[0] == 0
    item = bw_item(fake_bw, "env/groups/work")
    assert item["fields"][0]["value"] == "new" and item["notes"] == "A=1"


def test_env_push_writes_a_key_back_to_its_device_item(tmp_path, monkeypatch, fake_bw):
    items = {
        "env/groups/private": {"id": "private-id", **env_item("EDITOR=vim")},
        "env/groups/private-desktop": {
            "id": "desktop-id",
            **env_item("GITHUB_TOKEN=old"),
        },
    }
    machine, home = env_machine(tmp_path, monkeypatch, fake_bw, "home-laptop", items)
    assert machine.cmd_env_pull() == 0
    edit_env_file(home, "GITHUB_TOKEN=old", "GITHUB_TOKEN=new")

    assert _push(machine, monkeypatch)[0] == 0
    assert bw_item(fake_bw, "env/groups/private-desktop")["notes"] == "GITHUB_TOKEN=new"
    assert bw_item(fake_bw, "env/groups/private")["notes"] == "EDITOR=vim"


@pytest.mark.parametrize("answer, kept", [(None, True), (True, False)])
def test_env_push_removes_a_key_only_when_confirmed(
    tmp_path, monkeypatch, fake_bw, answer, kept
):
    machine, home = _pulled(tmp_path, monkeypatch, fake_bw)
    edit_env_file(home, "B=2\n", "")

    code, asked = _push(machine, monkeypatch, answer)
    assert code == 0
    assert asked[0] == ("Remove B from Bitwarden env/groups/work?", False)
    assert ("B=2" in bw_item(fake_bw, "env/groups/work")["notes"]) is kept
    assert ("B" in sourced_env(home / ".env")) is kept


def test_env_push_does_not_write_back_what_only_bitwarden_changed(
    tmp_path, monkeypatch, fake_bw
):
    home, code, asked = _push_after_vault_change(
        tmp_path, monkeypatch, fake_bw, "A=vault\nB=2", ("B=2", "B=local")
    )
    assert code == 0 and len(asked) == 1
    assert bw_item(fake_bw, "env/groups/work")["notes"] == "A=vault\nB=local"
    assert sourced_env(home / ".env")["A"] == "vault"


@pytest.mark.parametrize("vault, conflict", [("B=same", False), ("B=vault", True)])
def test_env_push_asks_only_for_real_conflicts(
    tmp_path, monkeypatch, fake_bw, vault, conflict
):
    _home, code, asked = _push_after_vault_change(
        tmp_path, monkeypatch, fake_bw, f"A=1\n{vault}", ("B=2", "B=same")
    )
    assert code == 0
    questions = [question for question, _default in asked]
    assert any("changed in Bitwarden" in q for q in questions) is conflict
    assert bw_item(fake_bw, "env/groups/work")["notes"] == f"A=1\n{vault}"


def _delete_item(fake_bw, name: str) -> None:
    _bw, store = fake_bw
    data = json.loads(store.read_text())
    del data["items"][name]
    store.write_text(json.dumps(data))


def test_env_pull_keeps_an_edit_of_a_referenced_key_while_unresolved(
    tmp_path, monkeypatch, fake_bw, capsys
):
    machine, home = _pulled(
        tmp_path, monkeypatch, fake_bw, "A=1\nPASSWORD={{bw:Work login/password}}"
    )
    path = home / ".env"
    lines = [
        "PASSWORD=typed" if line.startswith("PASSWORD=") else line
        for line in path.read_text().splitlines()
    ]
    path.write_text("\n".join(lines) + "\n")
    login = bw_item(fake_bw, "Work login")
    _delete_item(fake_bw, "Work login")

    assert machine.cmd_env_pull() == 0
    assert _loaded(home, "PASSWORD") == "typed"
    output = capsys.readouterr().out
    assert "local edits of PASSWORD" in output
    assert 'PASSWORD references Bitwarden "Work login"' in output
    assert machine.env_sync_attention() == [
        "~/.env: local edits of PASSWORD not in Bitwarden (push or discard)",
        '~/.env: PASSWORD references Bitwarden "Work login" (item not found)',
    ]

    bw_set_item(fake_bw, "Work login", login)
    assert machine.cmd_env_pull() == 0
    assert _loaded(home, "PASSWORD") == "typed"


def test_env_pull_does_not_resolve_a_value_the_loader_would_expand(
    tmp_path, monkeypatch, fake_bw
):
    machine, home = _ref_machine(
        tmp_path,
        monkeypatch,
        fake_bw,
        "A=1\nPASSWORD={{bw:Odd/password}}",
        Odd=login_item("Odd", "a${HOME}b"),
    )

    assert machine.cmd_env_pull() == 0
    assert "which the env file loader expands" in (home / ".env").read_text()
    assert "PASSWORD" not in sourced_env(home / ".env")


def test_env_push_leaves_local_only_keys_to_the_pull(tmp_path, monkeypatch, fake_bw):
    machine, home = _pulled(tmp_path, monkeypatch, fake_bw)
    with (home / ".env").open("a") as env:
        env.write("LOCALKEY=mine\n")
    assert machine.cmd_env_pull() == 0  # no terminal: carried as local-only
    bw_set_item(fake_bw, "env/groups/work", {"id": "work-id", **env_item("A=1")})
    assert machine.cmd_env_pull() == 0  # B deleted in the vault: removed
    edit_env_file(home, "A=1", "A=local")

    code, _asked = _push(machine, monkeypatch)
    assert code == 0
    assert bw_item(fake_bw, "env/groups/work")["notes"] == "A=local"
    text = (home / ".env").read_text()
    assert "LOCALKEY=mine" in text and "B=2" not in text


def test_env_push_refuses_an_ambiguous_env_item(tmp_path, monkeypatch, fake_bw, capsys):
    machine, home = _pulled(tmp_path, monkeypatch, fake_bw)
    edit_env_file(home, "B=2", "B=local")
    named = machine.bw_items_named
    monkeypatch.setattr(
        machine,
        "bw_items_named",
        lambda name: named(name) * (2 if name == "env/groups/work" else 1),
    )

    code, _asked = _push(machine, monkeypatch)
    assert code == 1
    assert "B: Bitwarden env/groups/work not found or not unique" in (
        capsys.readouterr().out
    )
    assert bw_item(fake_bw, "env/groups/work")["notes"] == "A=1\nB=2"


def test_env_push_asks_a_removal_question_for_a_removal_conflict(
    tmp_path, monkeypatch, fake_bw
):
    _home, code, asked = _push_after_vault_change(
        tmp_path, monkeypatch, fake_bw, "A=1\nB=vault", ("B=2\n", "")
    )
    assert code == 0
    assert asked[0] == (
        "Remove B from Bitwarden env/groups/work? (it was changed there too)",
        False,
    )
    assert bw_item(fake_bw, "env/groups/work")["notes"] == "A=1\nB=vault"

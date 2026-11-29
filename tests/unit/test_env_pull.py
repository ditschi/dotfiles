"""`machine env pull`: items, layering, backups and the env file format."""

from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

import pytest

from env_helpers import (
    bw_set_item,
    edit_env_file,
    env_item,
    env_machine,
    env_pull,
    sourced_env,
)
from package_sets import REPO
from update_helpers import (
    load_cli,
)


def _pull_over(machine, home: Path, files: dict[str, str]) -> None:
    """Write the env files in HOME, then pull successfully over them."""
    for name, text in files.items():
        (home / name).write_text(text)
    assert machine.cmd_env_pull() == 0


def _backups(machine) -> list[Path]:
    return list((machine.state_dir / "env-backup").iterdir())


def _work_machine(
    tmp_path, monkeypatch, fake_bw, work_notes: str, host_notes: str | None = None
):
    """A work machine with the group item and, if given, the host item."""
    items = {"env/groups/work": env_item(work_notes)}
    if host_notes is not None:
        items["env/hosts/testhost"] = env_item(host_notes)
    return env_machine(tmp_path, monkeypatch, fake_bw, "work-machine", items)


def _pulled_value(
    tmp_path, monkeypatch, fake_bw, profile_items: tuple[str, dict], key: str
) -> str:
    """Pull the env for (profile, items) and return `key` as a shell sees it."""
    profile, items = profile_items
    machine, home = env_machine(tmp_path, monkeypatch, fake_bw, profile, items)

    assert machine.cmd_env_pull() == 0
    return sourced_env(home / ".env")[key]


@pytest.mark.parametrize(
    "context, device, expected",
    [
        ("private", "desktop", ["private", "private-desktop"]),
        ("private", "server", ["private", "private-server"]),
        ("private", "container", ["private"]),
        ("work", "desktop", ["work", "work-desktop"]),
        ("work", "server", ["work", "work-server"]),
    ],
)
def test_env_item_names_add_the_device_group(
    tmp_path, monkeypatch, fake_bw, context, device, expected
):
    machine, _home = env_machine(tmp_path, monkeypatch, fake_bw, "home-laptop", {})
    machine.write_profile(context, device, ["zsh-full"], [])

    assert machine.env_item_names() == [
        *(f"env/groups/{group}" for group in expected),
        "env/hosts/testhost",
    ]


def test_env_item_names_without_context(tmp_path, monkeypatch, fake_bw):
    machine, _home = env_machine(tmp_path, monkeypatch, fake_bw, "container", {})

    assert machine.env_item_names() == []


DEVICE_ITEMS = {
    "env/groups/private": env_item("EDITOR=vim"),
    "env/groups/private-desktop": env_item("GITHUB_TOKEN=desktop-token"),
    "env/groups/private-server": env_item("COMPOSE_PROFILES=homelab"),
    "env/groups/work": env_item("GITHUB_TOKEN=work-token"),
    "env/groups/work-desktop": env_item("WORK_DESKTOP=1"),
    "env/groups/work-server": env_item("PROXY_URL=http://proxy"),
}


def _recording_reads(machine, monkeypatch) -> list:
    read = []
    original = machine.bw_get_item_raw

    def recording(name):
        read.append(name)
        return original(name)

    monkeypatch.setattr(machine, "bw_get_item_raw", recording)
    return read


def test_env_pull_private_desktop_reads_the_desktop_item(
    tmp_path, monkeypatch, fake_bw
):
    machine, home = env_machine(
        tmp_path, monkeypatch, fake_bw, "home-laptop", DEVICE_ITEMS
    )

    assert machine.cmd_env_pull() == 0
    values = sourced_env(home / ".env")
    assert values["EDITOR"] == "vim"
    assert values["GITHUB_TOKEN"] == "desktop-token"
    assert "COMPOSE_PROFILES" not in values
    # "add to Bitwarden" from ~/.env still targets the shared group item
    assert machine.env_files()[home / ".env"] == "env/groups/private"


def test_env_pull_private_server_never_reads_the_desktop_item(
    tmp_path, monkeypatch, fake_bw
):
    machine, home = env_machine(
        tmp_path, monkeypatch, fake_bw, "home-server", DEVICE_ITEMS
    )
    read = _recording_reads(machine, monkeypatch)

    assert machine.cmd_env_pull() == 0
    values = sourced_env(home / ".env")
    assert values["EDITOR"] == "vim"
    assert values["COMPOSE_PROFILES"] == "homelab"
    assert "GITHUB_TOKEN" not in values
    assert "env/groups/private-desktop" not in read
    assert machine.env_files()[home / ".env"] == "env/groups/private"


def test_env_pull_work_server_keeps_the_work_token(tmp_path, monkeypatch, fake_bw):
    machine, home = env_machine(
        tmp_path, monkeypatch, fake_bw, "work-machine", DEVICE_ITEMS
    )
    machine.write_profile("work", "server", ["zsh-full"], [])
    read = _recording_reads(machine, monkeypatch)

    assert machine.cmd_env_pull() == 0
    values = sourced_env(home / ".env")
    assert values["GITHUB_TOKEN"] == "work-token"
    assert values["PROXY_URL"] == "http://proxy"
    assert "WORK_DESKTOP" not in values
    assert "env/groups/work-desktop" not in read


def test_env_pull_device_item_wins_over_the_group_item(tmp_path, monkeypatch, fake_bw):
    items = {
        "env/groups/private": env_item("LAYER=group"),
        "env/groups/private-server": env_item("LAYER=server"),
    }
    value = _pulled_value(
        tmp_path, monkeypatch, fake_bw, ("home-server", items), "LAYER"
    )
    assert value == "server"


def test_env_pull_skips_a_missing_device_item(tmp_path, monkeypatch, fake_bw, capsys):
    items = {"env/groups/private": env_item("EDITOR=vim")}
    machine, home = env_machine(tmp_path, monkeypatch, fake_bw, "home-server", items)

    assert machine.cmd_env_pull() == 0
    assert sourced_env(home / ".env")["EDITOR"] == "vim"
    out = capsys.readouterr()
    assert "no Bitwarden item env/groups/private-server (skip)" in out.out + out.err


def test_env_pull_layers_groups_host_and_fields(tmp_path, monkeypatch, fake_bw):
    items = {
        "env/groups/private": env_item("SHARED=1\nLAYER=shared\nFIELD_WINS=from-notes"),
        # groups other than private and work are no longer read
        "env/groups/server": env_item("LAYER=server"),
        "env/hosts/testhost": env_item("LAYER=host", FIELD_WINS="from-field"),
        # must never be read by a home host
        "env/groups/work": env_item("WORK_ONLY=leak"),
    }
    machine, home = env_machine(tmp_path, monkeypatch, fake_bw, "home-server", items)

    assert machine.cmd_env_pull() == 0
    env_file = home / ".env"
    values = sourced_env(env_file)
    assert values["SHARED"] == "1"
    assert values["LAYER"] == "shared"
    assert values["FIELD_WINS"] == "from-notes"
    assert "WORK_ONLY" not in values
    host_values = sourced_env(home / ".env.host")
    assert host_values["LAYER"] == "host"
    assert host_values["FIELD_WINS"] == "from-field"
    assert "SHARED" not in host_values
    assert oct(env_file.stat().st_mode & 0o777) == "0o600"
    assert (home / ".env.host").stat().st_mode & 0o777 == 0o600


@pytest.mark.parametrize("blocker", ["locked", "no-context"])
def test_env_pull_fixes_open_env_files_without_bitwarden(
    tmp_path, monkeypatch, fake_bw, capsys, blocker
):
    machine, home = env_machine(tmp_path, monkeypatch, fake_bw, "home-laptop", {})
    if blocker == "locked":
        monkeypatch.setattr(machine, "unlock_bitwarden", lambda *a, **k: False)
    else:
        monkeypatch.setattr(machine, "current_context", lambda: "")
    local = home / ".env.local"
    local.write_text("A=1\n")
    local.chmod(0o664)
    (home / ".env").write_text("B=1\n")
    (home / ".env").chmod(0o600)

    assert machine.cmd_env_pull() == 0
    assert local.stat().st_mode & 0o777 == 0o600
    assert (home / ".env").stat().st_mode & 0o777 == 0o600
    out = capsys.readouterr()
    assert "~/.env.local (664 -> 600)" in out.out + out.err
    assert "~/.env (" not in out.out + out.err


def test_env_pull_logs_nothing_when_env_files_are_private(
    tmp_path, monkeypatch, fake_bw, capsys
):
    machine, home = env_machine(tmp_path, monkeypatch, fake_bw, "home-laptop", {})
    monkeypatch.setattr(machine, "unlock_bitwarden", lambda *a, **k: False)
    for name in (".env", ".env.host", ".env.local"):
        (home / name).write_text("A=1\n")
        (home / name).chmod(0o600)

    assert machine.cmd_env_pull() == 0
    out = capsys.readouterr()
    assert "permissions" not in out.out + out.err


def test_env_pull_work_laptop_reads_work_items_only(tmp_path, monkeypatch, fake_bw):
    items = {
        "env/groups/work": env_item("CLASS=work"),
        "env/groups/private": env_item("CLASS=home"),
    }
    value = _pulled_value(
        tmp_path, monkeypatch, fake_bw, ("work-machine", items), "CLASS"
    )
    assert value == "work"


def test_env_pull_backs_up_hand_written_env_once(tmp_path, monkeypatch, fake_bw):
    items = {"env/groups/private": env_item("A=1")}
    machine, home = env_machine(tmp_path, monkeypatch, fake_bw, "home-laptop", items)
    (home / ".env").write_text("HANDMADE=1\n")

    assert machine.cmd_env_pull() == 0
    backups = list((machine.state_dir / "env-backup").iterdir())
    assert len(backups) == 1 and backups[0].read_text() == "HANDMADE=1\n"
    assert backups[0].stat().st_mode & 0o777 == 0o600
    assert not (home / ".env.local").exists()
    assert sourced_env(home / ".env")["HANDMADE"] == "1"

    # a generated file is not backed up again
    assert machine.cmd_env_pull() == 0
    assert len(list((machine.state_dir / "env-backup").iterdir())) == 1


def test_env_pull_carries_local_only_keys_over_without_touching_overlay(
    tmp_path, monkeypatch, fake_bw, capsys
):
    machine, home = _work_machine(tmp_path, monkeypatch, fake_bw, "A=updated")
    _pull_over(
        machine,
        home,
        {
            ".env": "A=old\nexport LOCAL_ONLY='secret value'\n",
            ".env.local": "OTHER=unchanged\n",
        },
    )
    text = (home / ".env").read_text()
    assert text.endswith(
        f"{env_pull().LOCAL_ONLY_HEADER}\nexport LOCAL_ONLY='secret value'\n"
    )
    values = sourced_env(home / ".env")
    assert values["A"] == "updated" and values["LOCAL_ONLY"] == "secret value"
    assert (home / ".env.local").read_text() == "OTHER=unchanged\n"
    output = capsys.readouterr().out
    assert "~/.env: LOCAL_ONLY not set by Bitwarden env/groups/work" in output
    assert str(machine.state_dir / "env-backup") in output
    assert "run: machine attention" in output
    assert "secret value" not in output

    # still unresolved: the next sync keeps it in the section, unchanged
    assert machine.cmd_env_pull() == 0
    assert (home / ".env").read_text() == text


def test_env_pull_removes_keys_deleted_in_the_vault(
    tmp_path, monkeypatch, fake_bw, capsys
):
    machine, home = env_machine(
        tmp_path,
        monkeypatch,
        fake_bw,
        "work-machine",
        {"env/groups/work": env_item("A=1\nGONE=secret-value")},
    )
    assert machine.cmd_env_pull() == 0
    bw_set_item(fake_bw, "env/groups/work", env_item("A=1"))

    assert machine.cmd_env_pull() == 0
    text = (home / ".env").read_text()
    assert "GONE" not in text and env_pull().LOCAL_ONLY_HEADER not in text
    assert machine.env_attention() == [] and machine.env_sync_attention() == []
    out = capsys.readouterr()
    assert "removed GONE from ~/.env (no longer in env/groups/work)" in out.out
    assert "secret-value" not in out.out + out.err


def test_env_pull_follows_a_key_moved_to_the_desktop_item(
    tmp_path, monkeypatch, fake_bw
):
    items = {"env/groups/private": env_item("EDITOR=vim\nGITHUB_TOKEN=token")}
    moved = {
        "env/groups/private": env_item("EDITOR=vim"),
        "env/groups/private-desktop": env_item("GITHUB_TOKEN=token"),
    }
    for profile, kept in (("home-laptop", True), ("home-server", False)):
        root = tmp_path / profile
        root.mkdir()
        machine, home = env_machine(root, monkeypatch, fake_bw, profile, items)
        assert machine.cmd_env_pull() == 0
        for name, item in moved.items():
            bw_set_item(fake_bw, name, item)

        assert machine.cmd_env_pull() == 0
        assert ("GITHUB_TOKEN" in sourced_env(home / ".env")) is kept
        assert machine.env_attention() == []


def test_env_pull_keeps_a_carried_key_with_its_origin(tmp_path, monkeypatch, fake_bw):
    machine, home = env_machine(
        tmp_path,
        monkeypatch,
        fake_bw,
        "work-machine",
        {"env/groups/work": env_item("A=1")},
    )
    assert machine.cmd_env_pull() == 0
    carried = f"{env_pull().LOCAL_ONLY_HEADER}\n# was in env/groups/work\nGONE=x\n"
    with (home / ".env").open("a") as env:
        env.write(carried)

    assert machine.cmd_env_pull() == 0
    assert (home / ".env").read_text().endswith(carried)
    [report] = machine.env_local_only(
        {home / ".env": "A=1\n", home / ".env.host": ""}, ""
    )
    assert report.was_in == {"GONE": "env/groups/work"} and report.removed == {}


def test_env_pull_without_a_pulled_state_keeps_keys_local_only(
    tmp_path, monkeypatch, fake_bw
):
    machine, home = env_machine(
        tmp_path,
        monkeypatch,
        fake_bw,
        "work-machine",
        {"env/groups/work": env_item("A=1\nGONE=x")},
    )
    assert machine.cmd_env_pull() == 0
    machine.env_state_path(home / ".env").unlink()
    bw_set_item(fake_bw, "env/groups/work", env_item("A=1"))

    assert machine.cmd_env_pull() == 0
    assert "# was in env/groups/work\nGONE=x\n" in (home / ".env").read_text()


def test_env_pull_backup_leaves_out_keys_deleted_in_the_vault(
    tmp_path, monkeypatch, fake_bw
):
    machine, home = env_machine(
        tmp_path,
        monkeypatch,
        fake_bw,
        "home-server",
        {"env/groups/private": env_item("EDITOR=vim\nGITHUB_TOKEN=token")},
    )
    assert machine.cmd_env_pull() == 0
    bw_set_item(fake_bw, "env/groups/private", env_item("EDITOR=vim"))
    bw_set_item(fake_bw, "env/groups/private-desktop", env_item("GITHUB_TOKEN=token"))

    assert machine.cmd_env_pull() == 0
    backups = list((machine.state_dir / "env-backup").iterdir())
    assert backups and all("GITHUB_TOKEN=" not in p.read_text() for p in backups)
    assert any("EDITOR=vim" in p.read_text() for p in backups)


def test_env_pull_holds_a_local_edit_of_a_key_deleted_in_the_vault(
    tmp_path, monkeypatch, fake_bw
):
    machine, home = env_machine(
        tmp_path,
        monkeypatch,
        fake_bw,
        "work-machine",
        {"env/groups/work": env_item("A=1\nEDITOR=vim")},
    )
    assert machine.cmd_env_pull() == 0
    edit_env_file(home, "EDITOR=vim", "EDITOR=nano")
    before = (home / ".env").read_text()
    bw_set_item(fake_bw, "env/groups/work", env_item("A=1"))

    assert machine.cmd_env_pull() == 0
    assert (home / ".env").read_text() == before
    assert any("EDITOR" in item for item in machine.env_sync_attention())


@pytest.mark.parametrize("shell", ["bash", "zsh"])
def test_env_pull_preserves_local_session_and_load_order(
    tmp_path, monkeypatch, fake_bw, shell
):
    if not shutil.which(shell):
        pytest.skip(f"{shell} is not installed")
    machine, home = env_machine(
        tmp_path,
        monkeypatch,
        fake_bw,
        "work-machine",
        {
            "env/groups/work": env_item("LAYER=shared\nGITHUB_PRIVATE_TOKEN=private"),
            "env/hosts/testhost": env_item("LAYER=host\nHOST_ONLY=yes"),
        },
    )
    local = (
        "export BW_SESSION=local-session\n"
        "export NODE_USE_ENV_PROXY=1\nexport LAYER=local\n"
    )
    (home / ".env.local").write_text(local)
    (home / ".env.backup").write_text("export LAYER=wrong\n")
    assert machine.cmd_env_pull() == 0
    assert (home / ".env.local").read_text() == local
    assert "BW_SESSION" not in (home / ".env").read_text()
    assert "BW_SESSION" not in (home / ".env.host").read_text()
    result = subprocess.run(
        [
            shell,
            "-c",
            '. "$1" >/dev/null; printf "%s\\n" "$LAYER" "$HOST_ONLY" '
            '"$GITHUB_PRIVATE_TOKEN" "$BW_SESSION" "$NODE_USE_ENV_PROXY"',
            "_",
            str(REPO / "home/core/.shell/common/environment.sh"),
        ],
        env={"HOME": str(home), "PATH": os.environ["PATH"]},
        check=True,
        capture_output=True,
        text=True,
    )
    assert result.stdout.splitlines() == [
        "local",
        "yes",
        "private",
        "local-session",
        "1",
    ]


def test_env_pull_backs_up_both_generated_files_on_change(
    tmp_path, monkeypatch, fake_bw
):
    machine, home = _work_machine(tmp_path, monkeypatch, fake_bw, "A=new", "B=new")
    _pull_over(machine, home, {".env": "A=old\n", ".env.host": "B=old\n"})
    backups = _backups(machine)
    assert {p.read_text() for p in backups} == {"A=old\n", "B=old\n"}
    assert all(p.stat().st_mode & 0o777 == 0o600 for p in backups)
    assert machine.cmd_env_pull() == 0
    assert len(_backups(machine)) == 2


@pytest.mark.parametrize("name", ["env/groups/work", "env/hosts/testhost"])
@pytest.mark.parametrize("custom_field", [False, True])
def test_env_pull_rejects_vault_session(
    tmp_path, monkeypatch, fake_bw, name, custom_field
):
    item = (
        env_item(BW_SESSION="vault-session")
        if custom_field
        else env_item("export BW_SESSION=vault-session")
    )
    machine, home = env_machine(
        tmp_path, monkeypatch, fake_bw, "work-machine", {name: item}
    )
    (home / ".env.local").write_text("export BW_SESSION=local-session\n")
    with pytest.raises(SystemExit):
        machine.cmd_env_pull()
    assert not (home / ".env").exists()
    assert not (home / ".env.host").exists()
    assert (home / ".env.local").read_text() == "export BW_SESSION=local-session\n"


def test_env_pull_migrates_host_keys_from_old_combined_env(
    tmp_path, monkeypatch, fake_bw
):
    machine, home = _work_machine(tmp_path, monkeypatch, fake_bw, "A=shared", "B=host")
    _pull_over(
        machine,
        home,
        {".env": "A=shared\nB=host\n", ".env.local": "export BW_SESSION=keep\n"},
    )
    assert "B=host" not in (home / ".env").read_text()
    assert sourced_env(home / ".env.host")["B"] == "host"
    assert (home / ".env.local").read_text() == "export BW_SESSION=keep\n"


def test_env_pull_leaves_env_untouched_without_items(tmp_path, monkeypatch, fake_bw):
    machine, home = env_machine(tmp_path, monkeypatch, fake_bw, "home-laptop", {})
    (home / ".env").write_text("KEEP=1\n")
    (home / ".env.host").write_text("HOST=keep\n")
    (home / ".env.local").write_text("export BW_SESSION=keep\n")

    assert machine.cmd_env_pull() == 0
    assert (home / ".env").read_text() == "KEEP=1\n"
    assert (home / ".env.host").read_text() == "HOST=keep\n"
    assert (home / ".env.local").read_text() == "export BW_SESSION=keep\n"


def test_env_pull_with_host_item_only(tmp_path, monkeypatch, fake_bw):
    machine, home = env_machine(
        tmp_path,
        monkeypatch,
        fake_bw,
        "work-machine",
        {"env/hosts/testhost": env_item("HOST_ONLY=yes")},
    )
    assert machine.cmd_env_pull() == 0
    assert "HOST_ONLY" not in (home / ".env").read_text()
    assert sourced_env(home / ".env.host")["HOST_ONLY"] == "yes"


def test_env_pull_keeps_both_files_on_sync_failure(tmp_path, monkeypatch, fake_bw):
    machine, home = _work_machine(tmp_path, monkeypatch, fake_bw, "A=new")
    (home / ".env").write_text("A=old\n")
    (home / ".env.host").write_text("HOST=old\n")
    monkeypatch.setattr(machine, "unlock_bitwarden", lambda: True)
    cli = load_cli()
    original_run = cli.system.run

    def fail_sync(command, **kwargs):
        if command == ["bw", "sync"]:
            raise subprocess.CalledProcessError(1, command)
        return original_run(command, **kwargs)

    monkeypatch.setattr(cli.system, "run", fail_sync)
    with pytest.raises(subprocess.CalledProcessError):
        machine.cmd_env_pull()
    assert (home / ".env").read_text() == "A=old\n"
    assert (home / ".env.host").read_text() == "HOST=old\n"


def test_env_pull_keeps_only_the_file_with_shell_code(
    tmp_path, monkeypatch, fake_bw, capsys
):
    machine, home = _work_machine(tmp_path, monkeypatch, fake_bw, "A=new")
    _pull_over(
        machine, home, {".env": "A=old\n", ".env.host": "if true; then\nHOST=old\nfi\n"}
    )
    assert sourced_env(home / ".env")["A"] == "new"
    assert (home / ".env.host").read_text() == "if true; then\nHOST=old\nfi\n"
    assert not (home / ".env.local").exists()
    backups = _backups(machine)
    assert "if true; then\nHOST=old\nfi\n" in {p.read_text() for p in backups}
    output = capsys.readouterr().out
    assert "~/.env.host contains shell code" in output
    assert "run: machine attention" in output


def test_parse_env_file_hand_written():
    parsed = env_pull().parse_env_file("# mine\nexport A=1\nB='x y'\n")
    assert not parsed.generated
    assert parsed.assignments == [("A", "export A=1", None), ("B", "B='x y'", None)]
    assert parsed.shell_code == []


def test_parse_env_file_generated_with_local_only_section():
    module = env_pull()
    text = (
        f"{module.GENERATED_HEADER}\n# - env/groups/work\n\n"
        "# --- env/groups/work ---\nA=1\n\n"
        f"{module.LOCAL_ONLY_HEADER}\nMINE=1\n# was in env/groups/work\nGONE=1\n"
    )
    parsed = module.parse_env_file(text)
    assert parsed.generated
    assert parsed.assignments == [
        ("A", "A=1", "env/groups/work"),
        ("MINE", "MINE=1", module.LOCAL_ONLY),
        ("GONE", "GONE=1", "env/groups/work"),
    ]


def test_parse_env_file_shell_code():
    parsed = env_pull().parse_env_file(
        "export A=1\nif true; then\nHOST=old\nfi\nBAD='open\n"
    )
    assert parsed.shell_code == ["if true; then", "fi", "BAD='open"]
    assert parsed.keys() == {"A", "HOST"}


def test_parse_env_file_reads_plain_values_like_the_loader():
    # without export lines the loader takes the text after = literally
    parsed = env_pull().parse_env_file("HOST=old\nPASS=it's a b\nif true; then\n")
    assert parsed.shell_code == ["if true; then"]
    assert parsed.keys() == {"HOST", "PASS"}

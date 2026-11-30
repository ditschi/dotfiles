"""`machine setup`: prompts, persisting the host config, step order."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

from host_profile_env import load_cli, machine_env


def test_pickers_take_numbers_and_defaults(monkeypatch):
    system = load_cli().system
    monkeypatch.setattr(system, "is_tty", lambda: True)
    answers = iter(["2", "rpi", "1,3", "", "-", "9", "2"])
    monkeypatch.setattr(system.click, "prompt", lambda *_a, **_k: next(answers))

    assert system.choose("t", ["a", "b"], "a") == "b"
    assert system.choose("t", ["a", "rpi"], "a") == "rpi"
    choices = {"x": "", "y": "", "z": ""}
    assert system.choose_many("t", choices, ["y"]) == ["x", "y", "z"]  # toggles x, z
    assert system.choose_many("t", choices, ["y"]) == ["y"]
    assert system.choose_many("t", choices, ["y"]) == []
    assert system.choose_many("t", choices, []) == ["y"]  # "9" retried, then "2"

    answers = iter(["2", "0", "1"])
    assert system.choose_many("t", choices, ["x", "y"]) == ["x"]  # untick y only
    assert system.choose_many("t", choices, ["x"]) == []  # "0" retried, untick x

    monkeypatch.setattr(system, "is_tty", lambda: False)
    assert system.choose("t", ["a", "b"], "a") == "a"
    assert system.choose_many("t", choices, ["y"]) == ["y"]


def test_prompts_use_pickers_on_a_terminal(tmp_path: Path, monkeypatch):
    cli_mod, machine, _repo = machine_env(tmp_path, monkeypatch)
    monkeypatch.setattr(cli_mod.system, "is_tty", lambda: True)
    monkeypatch.setattr(cli_mod.system, "choose", lambda _t, choices, _d: choices[1])
    monkeypatch.setattr(
        cli_mod.system,
        "choose_many",
        lambda _t, choices, selected: [*selected, list(choices)[-1]],
    )

    assert machine.prompt_context("private") == "work"
    assert machine.prompt_device("desktop") == "server"
    from machine_cli import features

    offered = list(features.allowed("private", "server"))
    assert machine.prompt_features("private", "server", ["zsh-full", "gnome"]) == [
        "zsh-full",
        offered[-1],
    ]


def test_checklist_uses_arrows_and_space(monkeypatch):
    system = load_cli().system
    monkeypatch.setattr(system, "is_tty", lambda: True)
    monkeypatch.setattr(system.sys.stdout, "isatty", lambda: True, raising=False)
    down, up = "\x1b[B", "\x1b[A"
    keys = iter([down, " ", down, " ", up, " ", "\r"])  # y off, z on, y on again
    monkeypatch.setattr(system.click, "getchar", lambda: next(keys))
    choices = {"x": "", "y": "", "z": ""}

    assert system.choose_many("t", choices, ["x", "y"]) == ["x", "y", "z"]


def test_require_bitwarden_offers_install_then_login(tmp_path: Path, monkeypatch):
    cli_mod, machine, _repo = machine_env(tmp_path, monkeypatch)
    monkeypatch.delenv("BW_SESSION", raising=False)
    present = {"bw": False}
    monkeypatch.setattr(cli_mod.system, "have", lambda name: present.get(name, False))
    monkeypatch.setattr(cli_mod.system, "is_tty", lambda: False)
    assert machine.require_bitwarden() is False

    monkeypatch.setattr(cli_mod.system, "is_tty", lambda: True)
    monkeypatch.setattr(cli_mod.system, "prompt_yes_no", lambda *_a, **_k: True)
    steps: list[str] = []

    def install():
        present["bw"] = True
        steps.append("install")
        return True

    monkeypatch.setattr(machine, "ensure_bitwarden_cli", install)
    monkeypatch.setattr(
        machine, "setup_bitwarden", lambda: steps.append("setup") or True
    )
    assert machine.require_bitwarden() is True
    assert steps == ["install", "setup"]


@pytest.mark.parametrize("yes", [True, False])
def test_setup_writes_the_repo_host_file_without_asking(tmp_path, monkeypatch, yes):
    cli_mod, machine, repo = machine_env(tmp_path, monkeypatch)
    monkeypatch.setattr(cli_mod.system, "in_docker", lambda: False)
    monkeypatch.setattr(cli_mod.system, "is_tty", lambda: True)
    asked = []
    monkeypatch.setattr(
        cli_mod.system, "prompt_yes_no", lambda q, d: asked.append(q) or False
    )
    host_file = machine.host_config_path()
    host_file.write_text(
        cli_mod.format_profile_yaml(
            cli_mod.HostConfig("private", "desktop", ["zsh-full"], [])
        )
    )

    machine.persist_host_config(
        cli_mod.HostConfig("private", "desktop", ["zsh-full", "thunderbird"], []),
        yes=yes,
    )

    assert "thunderbird" in host_file.read_text()
    assert not [q for q in asked if "Update versioned host profile" in q]
    assert [q for q in asked if q.startswith("Commit now")] == (
        [] if yes else [asked[0]]
    )


def test_setup_commit_uses_the_private_identity_of_the_repo(tmp_path, monkeypatch):
    """On a new host ~/.gitconfig is not linked yet, so the commit brings its identity."""
    cli_mod, machine, repo = machine_env(tmp_path, monkeypatch)
    monkeypatch.setattr(cli_mod.system, "in_docker", lambda: False)
    monkeypatch.setattr(cli_mod.system, "is_tty", lambda: True)
    monkeypatch.setattr(cli_mod.system, "prompt_yes_no", lambda q, d: True)
    ran = []
    monkeypatch.setattr(cli_mod.system, "run", lambda cmd, **kw: ran.append(cmd))

    machine.persist_host_config(
        cli_mod.HostConfig("work", "desktop", ["zsh-full"], []), yes=False
    )

    commit = next(cmd for cmd in ran if "commit" in cmd)
    identity = Path(repo) / "home/core/.config/git/private.gitconfig"
    assert commit[commit.index("-c") + 1] == f"include.path={identity}"


def test_setup_writes_no_repo_host_file_in_a_container(tmp_path, monkeypatch):
    cli_mod, machine, _repo = machine_env(tmp_path, monkeypatch)
    machine.persist_host_config(
        cli_mod.HostConfig("", "container", ["zsh-full"], []), yes=True
    )
    assert not machine.host_config_path().exists()


def test_setup_keeps_ansible_false_from_the_host_config(tmp_path, monkeypatch):
    cli_mod, machine, repo = machine_env(tmp_path, monkeypatch)
    monkeypatch.setattr(cli_mod.system, "in_docker", lambda: False)
    (repo / "machine/hosts/testhost.yml").write_text(
        "---\ncontext: work\ndevice: desktop\nansible: false\nfeatures:\n  - zsh-full\n"
    )
    machine.persist_host_config(
        cli_mod.HostConfig("work", "desktop", ["zsh-full", "kerberos"], []), yes=True
    )
    text = (repo / "machine/hosts/testhost.yml").read_text()
    assert "ansible: false" in text and "kerberos" in text


def _fresh_setup(tmp_path, monkeypatch, repo_config: str, **args):
    """Run `machine setup --yes` on a host without an applied host config."""
    import types

    cli_mod, machine, repo = machine_env(tmp_path, monkeypatch)
    monkeypatch.setattr(cli_mod.system, "in_docker", lambda: False)
    monkeypatch.setattr(cli_mod.system, "is_tty", lambda: False)
    (repo / "machine/hosts/testhost.yml").write_text(repo_config)
    written = {}
    for name in (
        "ensure_bootstrap_tools",
        "setup_bitwarden",
        "write_dotfile_groups",
        "switch_origin_to_ssh",
        "maybe_tailscale_login",
    ):
        monkeypatch.setattr(machine, name, lambda *_a, **_k: None)
    monkeypatch.setattr(
        machine,
        "persist_host_config",
        lambda config, yes: written.update(
            device=config.device,
            features=config.features,
            allow_from=config.ssh_allow_from,
        ),
    )
    setup_args = dict(
        yes=True,
        context="",
        device="",
        skip_ansible=True,
        no_become=True,
        features=None,
        skip_dotfiles=True,
        playbook="workstation",
        limit="",
        local=True,
    )
    setup_args.update(args)
    assert machine.cmd_setup(types.SimpleNamespace(**setup_args)) == 0
    return written


SERVER_CONFIG = (
    "---\ncontext: private\ndevice: server\nfeatures:\n  - zsh-full\n  - docker\n"
    "ssh_allow_from:\n  - laptop1\n"
)


def test_first_setup_takes_features_and_allowed_hosts_from_the_repo(
    tmp_path, monkeypatch
):
    written = _fresh_setup(tmp_path, monkeypatch, SERVER_CONFIG)
    assert written == {
        "device": "server",
        "features": ["zsh-full", "docker"],
        "allow_from": ["laptop1"],
    }


def test_first_setup_uses_defaults_when_the_repo_config_is_for_another_device(
    tmp_path, monkeypatch
):
    written = _fresh_setup(tmp_path, monkeypatch, SERVER_CONFIG, device="desktop")
    assert written["device"] == "desktop"
    assert "monitoring" in written["features"]  # private desktop defaults
    assert written["allow_from"] == ["laptop1"]


SSH_KEY_CONFIG = (
    "---\ncontext: private\ndevice: desktop\nfeatures:\n  - zsh-full\n"
    "  - ssh-host-key\n"
)


def _ordered_setup(tmp_path, monkeypatch, fail=(), interrupt=(), calls=None, **args):
    """`machine setup --yes` with every step recorded; steps named in `fail` raise."""
    cli_mod, machine, repo = machine_env(tmp_path, monkeypatch)
    monkeypatch.setattr(cli_mod.system, "in_docker", lambda: False)
    monkeypatch.setattr(cli_mod.system, "is_tty", lambda: False)
    (repo / "machine/hosts/testhost.yml").write_text(SSH_KEY_CONFIG)
    for name in (
        "ensure_bootstrap_tools",
        "setup_bitwarden",
        "write_dotfile_groups",
        "switch_origin_to_ssh",
        "persist_host_config",
    ):
        monkeypatch.setattr(machine, name, lambda *_a, **_k: None)
    calls = [] if calls is None else calls

    def step(name):
        def run(*_a, **_k):
            calls.append(name)
            if name in interrupt:
                raise KeyboardInterrupt
            if name in fail:
                raise subprocess.CalledProcessError(1, [name])
            return 0

        return run

    for attr, name in (
        ("cmd_env_pull", "env"),
        ("run_dotfiles_apply", "dotfiles"),
        ("run_tools_install", "tools"),
        ("run_syncthing_ignores", "syncthing"),
        ("run_ansible_or_hint", "ansible"),
        ("run_niri_config", "niri"),
        ("provision_host_ssh_key", "ssh"),
        ("maybe_tailscale_login", "tailscale"),
        ("ensure_update_timer", "timer"),
    ):
        monkeypatch.setattr(machine, attr, step(name))
    commands = sys.modules["machine_cli.commands"]
    original_log = commands.log

    def log(message):
        if message.startswith("the shell is ready"):
            calls.append("ready")
        original_log(message)

    monkeypatch.setattr(commands, "log", log)
    import types

    setup_args = dict(
        yes=True,
        context="",
        device="",
        skip_ansible=False,
        no_become=True,
        features=None,
        skip_dotfiles=False,
        playbook="workstation",
        limit="",
        local=True,
    )
    setup_args.update(args)
    code = machine.cmd_setup(types.SimpleNamespace(**setup_args))
    return code, calls


def test_setup_applies_the_shell_before_ansible(tmp_path, monkeypatch):
    code, calls = _ordered_setup(tmp_path, monkeypatch)
    assert code == 0
    assert calls == [
        "env",
        "dotfiles",
        "tools",
        "syncthing",
        "ready",
        "ansible",
        "niri",
        "ssh",
        "tailscale",
        "timer",
    ]


def test_setup_env_pull_failure_still_applies_everything(tmp_path, monkeypatch):
    code, calls = _ordered_setup(tmp_path, monkeypatch, fail={"env"})
    assert code == 1
    assert calls == [
        "env",
        "dotfiles",
        "tools",
        "syncthing",
        "ready",
        "ansible",
        "niri",
        "ssh",
        "tailscale",
        "timer",
    ]


def test_setup_dotfile_failure_skips_tools_but_runs_ansible(tmp_path, monkeypatch):
    code, calls = _ordered_setup(tmp_path, monkeypatch, fail={"dotfiles"})
    assert code == 1
    assert calls == [
        "env",
        "dotfiles",
        "syncthing",
        "ansible",
        "niri",
        "ssh",
        "tailscale",
        "timer",
    ]


def test_setup_ansible_failure_still_handles_key_and_timers(tmp_path, monkeypatch):
    code, calls = _ordered_setup(tmp_path, monkeypatch, fail={"ansible"})
    assert code == 1
    assert calls[-5:] == ["ansible", "niri", "ssh", "tailscale", "timer"]


def test_setup_skip_dotfiles_runs_only_ansible_and_later_steps(tmp_path, monkeypatch):
    code, calls = _ordered_setup(tmp_path, monkeypatch, skip_dotfiles=True)
    assert code == 0
    assert calls == ["ansible", "ssh", "tailscale"]


def test_setup_without_ansible_prints_no_ready_line(tmp_path, monkeypatch):
    code, calls = _ordered_setup(tmp_path, monkeypatch, skip_ansible=True)
    assert code == 0
    assert calls == [
        "env",
        "dotfiles",
        "tools",
        "syncthing",
        "niri",
        "ssh",
        "tailscale",
        "timer",
    ]


def test_setup_ctrl_c_stops_at_once(tmp_path, monkeypatch):
    calls: list[str] = []
    with pytest.raises(KeyboardInterrupt):
        _ordered_setup(tmp_path, monkeypatch, interrupt={"dotfiles"}, calls=calls)
    assert calls == ["env", "dotfiles"]


def test_tailscale_login_without_binary_says_not_installed(tmp_path: Path, monkeypatch):
    cli_mod, machine, _repo = machine_env(tmp_path, monkeypatch)
    ssh_keys = sys.modules["machine_cli.ssh_keys"]
    messages = []
    monkeypatch.setattr(ssh_keys, "log", messages.append)
    monkeypatch.setattr(cli_mod.system, "have", lambda _name: False)
    ran = []
    monkeypatch.setattr(cli_mod.system, "run", lambda cmd, **_k: ran.append(cmd))

    machine.maybe_tailscale_login(["tailscale"])

    assert messages == [
        "tailscale not installed (see the Ansible output); later: sudo tailscale up"
    ]
    assert ran == []

    messages.clear()
    machine.maybe_tailscale_login(["zsh-full"])
    assert messages == []

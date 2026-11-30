from __future__ import annotations

import os
import stat
import sys
import textwrap
from pathlib import Path

import pytest

from update_helpers import HOST_YAML, base_env, load_cli, git_out


@pytest.fixture(autouse=True)
def isolate_machine_environment(monkeypatch):
    for name in (
        "DOTFILES_UPDATE_STATE",
        "DOTFILES_UPDATE_LAST_CHECK",
        "MACHINE_PROFILE",
        "MACHINE_PROFILE_NAME",
        "MACHINE_APPLIED_HOST_FILE",
        "MACHINE_STATE_DIR",
        "MACHINE_SSH_KEY",
        "MISE_LOCAL_CONFIG",
        "BW_SESSION",
        "MACHINE_IN_DOCKER",
        "MACHINE_DISK_STATE",
    ):
        monkeypatch.delenv(name, raising=False)
    # no real filesystems: disk items only where a test supplies a mountinfo
    monkeypatch.setenv("MACHINE_MOUNTINFO", os.devnull)
    # no real sshd host key: SSH tests supply their own file
    monkeypatch.setenv(
        "MACHINE_SSH_HOST_KEY_FILE", "/nonexistent/ssh_host_ed25519_key.pub"
    )


@pytest.fixture
def fake_bw(tmp_path: Path):
    """Minimal bw stub: unlock returns session; get/create/edit items in a JSON store."""
    store = tmp_path / "bw-store.json"
    store.write_text("{}", encoding="utf-8")
    script = tmp_path / "bw"
    script.write_text(
        textwrap.dedent(
            f"""\
            #!{sys.executable}
            import json, os, sys
            from pathlib import Path
            STORE = Path({str(store)!r})
            data = json.loads(STORE.read_text() or "{{}}")
            args = sys.argv[1:]
            if not args:
                raise SystemExit(1)
            if args[0] == "status":
                # like bw: an exported BW_SESSION also counts as unlocked
                unlocked = data.get("_session") or os.environ.get("BW_SESSION")
                print(json.dumps({{"status": "unlocked" if unlocked else "unauthenticated"}}))
                raise SystemExit(0)
            if args[0] == "unlock" and "--raw" in args:
                data["_session"] = "fake-session"
                STORE.write_text(json.dumps(data))
                print("fake-session")
                raise SystemExit(0)
            if args[0] == "login":
                data["_session"] = "fake-session"
                STORE.write_text(json.dumps(data))
                raise SystemExit(0)
            if args[0] == "sync":
                raise SystemExit(0)
            if args[0] == "encode":
                print(sys.stdin.read(), end="")
                raise SystemExit(0)
            items = data.setdefault("items", {{}})
            def matching(key):
                return [
                    (k, item) for k, item in items.items()
                    if key in (k, item.get("id"), item.get("name"))
                ]
            if args[0] == "list" and args[1] == "items":
                search = args[args.index("--search") + 1] if "--search" in args else ""
                print(json.dumps([
                    item for k, item in items.items()
                    if search in str(item.get("name", k))
                ]))
                raise SystemExit(0)
            if args[0] == "get" and args[1] == "item":
                name = args[2]
                found = matching(name)
                if len(found) != 1:
                    raise SystemExit(1)
                if "--raw" in args:
                    print(json.dumps(found[0][1]))
                else:
                    print(name)
                raise SystemExit(0)
            if args[0] == "create" and args[1] == "item":
                if os.environ.get("FAKE_BW_CREATE_FAILS"):
                    raise SystemExit(1)
                payload = json.loads(sys.stdin.read())
                payload["id"] = f"id-{{len(items) + len(data.get('trash', {{}})) + 1}}"
                items[payload["id"]] = payload
                STORE.write_text(json.dumps(data))
                print(json.dumps(payload))
                raise SystemExit(0)
            if args[0] == "edit" and args[1] == "item":
                payload = json.loads(sys.stdin.read())
                found = matching(args[2])
                key = found[0][0] if found else payload["name"]
                items[key] = payload
                STORE.write_text(json.dumps(data))
                print(json.dumps(payload))
                raise SystemExit(0)
            if args[0] == "delete" and args[1] == "item":
                found = matching(args[2])
                if len(found) != 1:
                    raise SystemExit(1)
                trash = data.setdefault("trash", {{}})
                trash[found[0][0]] = items.pop(found[0][0])
                if "--permanent" in args:
                    trash.pop(found[0][0])
                STORE.write_text(json.dumps(data))
                raise SystemExit(0)
            raise SystemExit(0)
            """
        ),
        encoding="utf-8",
    )
    script.chmod(script.stat().st_mode | stat.S_IEXEC)
    return script, store


@pytest.fixture
def update_env(tmp_path: Path, monkeypatch):
    """A clone of a bare origin as DOTFILES_REPO, plus a second clone to push from."""
    origin = tmp_path / "origin.git"
    seed = tmp_path / "seed"
    repo = tmp_path / "dotfiles"
    other = tmp_path / "other"
    home = base_env(tmp_path, monkeypatch, repo)

    git_out("init", "-q", "--bare", "-b", "main", str(origin), cwd=tmp_path)
    git_out("clone", "-q", str(origin), str(seed), cwd=tmp_path)
    (seed / "machine/hosts").mkdir(parents=True)
    (seed / "home").mkdir()
    (seed / "home/dot_placeholder").write_text("")
    (seed / "machine/hosts/testhost.yml").write_text(
        HOST_YAML.format(context="private", device="desktop")
    )
    git_out("add", "-A", cwd=seed)
    git_out("commit", "-q", "-m", "seed", cwd=seed)
    git_out("push", "-q", "origin", "HEAD:main", cwd=seed)
    git_out("clone", "-q", str(origin), str(repo), cwd=tmp_path)
    git_out("clone", "-q", str(origin), str(other), cwd=tmp_path)

    cli = load_cli()
    monkeypatch.setattr(cli.system, "hostname_short", lambda: "testhost")
    machine = cli.Machine()
    # never let a broken fixture fall back to the real checkout (it would git pull)
    assert machine.repo == repo
    machine.sync_host_config_from_repo()  # host already in sync before update
    machine.record_ansible_applied()  # a host that has run Ansible

    calls: list[str] = []
    monkeypatch.setattr(machine, "run_dotfiles_apply", lambda: calls.append("dotfiles"))
    monkeypatch.setattr(machine, "run_tools_install", lambda: calls.append("tools"))
    original_have = cli.system.have
    monkeypatch.setattr(
        cli.system, "have", lambda name: name == "mise" or original_have(name)
    )
    monkeypatch.setattr(machine, "cmd_env_pull", lambda: calls.append("env") or 0)
    monkeypatch.setattr(machine, "cmd_apply", lambda _args: calls.append("apply") or 0)
    # never ask the real sudo from a test
    monkeypatch.setattr(machine, "authenticate_sudo_for_ansible", lambda _ask: None)
    return machine, repo, other, home, calls


@pytest.fixture
def work_net_state(tmp_path: Path, monkeypatch):
    """Keep the failure guard of work-net in tmp_path (the work-net test modules use it)."""
    monkeypatch.setenv("WORK_NET_STATE_DIR", str(tmp_path / "state"))


@pytest.fixture
def wn(work_net_state, tmp_path: Path, monkeypatch):
    """The work-net module, loaded fresh, with no session bus and notifications collected."""
    from work_net_helpers import load_work_net

    module = load_work_net()
    monkeypatch.delenv("DBUS_SESSION_BUS_ADDRESS", raising=False)
    notes: list[str] = []
    monkeypatch.setattr(module, "notify", lambda summary, body: notes.append(body))
    module.notes = notes
    return module

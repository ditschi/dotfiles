"""`machine ssh` commands: add, edit and remove hosts, known host keys, login test."""

# aihealth: disable=primitive_obsession -- host names, addresses, ports and ssh config texts are plain strings

from __future__ import annotations

import getpass
import os
import socket
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, List, Optional, Tuple

import click

from . import system
from .core import log, warn, write_private
from .ssh_blocks import (
    Block,
    blobs,
    defined_names,
    free_tunnel_port,
    render_block,
    split_jump,
    without_blocks,
)
from .ssh_keys import key_blob, key_fingerprint


@dataclass
class HostEntry:
    """A host to store: what was asked, where an old definition lives, where it goes."""

    alias: str
    address: str
    user: str
    port: int
    routes: Dict[str, str]
    private: bool
    where: str
    to_list: bool

    def render(self) -> str:
        """The host block as written to the list or config.local."""
        return render_block(
            self.alias,
            address=self.address,
            user=self.user,
            port=self.port,
            host_key_alias=self.alias if self.private else "",
            routes=self.routes or None,
        )


class SshCommandsMixin:
    def ssh_resolve(self, alias: str) -> Dict[str, str]:
        """`ssh -G` values (lower-case keys) for `alias`."""
        result = system.run(["ssh", "-G", alias], capture=True, check=False)
        values: Dict[str, str] = {}
        for line in (result.stdout or "").splitlines():
            key, _sep, value = line.partition(" ")
            values.setdefault(key, value.strip())
        return values

    def scan_host_key(self, address: str, port: int) -> str:
        result = system.run(
            ["ssh-keyscan", "-T", "5", "-t", "ed25519", "-p", str(port), address],
            capture=True,
            check=False,
        )
        for line in (result.stdout or "").splitlines():
            fields = line.split()
            if not line.startswith("#") and len(fields) >= 3:
                return f"{fields[1]} {fields[2]}"
        return ""

    def ssh_target(self, name: str) -> Tuple[str, int, str]:
        """(address, port, host key name) of `name` as ssh resolves it."""
        values = self.ssh_resolve(name)
        address = values.get("hostname", name)
        port = int(values.get("port", "22") or 22)
        return address, port, values.get("hostkeyalias") or name

    def known_host_confirmed(self, path: Path, name: str, key: str) -> bool:
        """True when the key is to be stored: new, or replacing a different one."""
        if not path.is_file():
            return system.prompt_yes_no(f"Trust this host key for {name}?", False)
        stored = path.read_text(encoding="utf-8")
        if blobs(stored) == [key_blob(key)]:
            print(f"{path.relative_to(self.repo)} already holds this key")
            return False
        print(f"stored key: {key_fingerprint(stored.splitlines()[0])}")
        return system.prompt_yes_no(f"Replace the stored key of {name}?", False)

    def add_known_host(self, name: str, address: str = "", port: int = 22) -> int:
        """Fetch, show and (after confirmation) store the host key of `name`."""
        if not self.ssh_private_host():
            log("managed host keys exist only on private hosts")
            return 1
        if not system.is_tty():
            warn("machine ssh known-hosts add needs a terminal to confirm the key")
            return 1
        if not address:
            address, port, name = self.ssh_target(name)
        if address == "localhost":
            warn(f"{name} is reached through a tunnel; add its key on the home network")
            return 1
        key = self.scan_host_key(address, port)
        if not key:
            warn(f"no ed25519 host key from {address}:{port}")
            return 1
        path = self.host_keys_dir() / f"{name}.pub"
        print(f"{name} ({address}:{port}): {key_fingerprint(key)}")
        if not self.known_host_confirmed(path, name, key):
            return 0
        self.write_repo_key_file(path, f"{key} {name}")
        self.write_known_hosts()
        return 0

    def ssh_alias_taken(self, alias: str, notes: str) -> Tuple[str, List[Block]]:
        """('list'|'local'|'', blocks) where `alias` is already defined."""
        _text, removed = without_blocks(notes, alias)
        if removed:
            return "list", removed
        local = self.ssh_dir / "config.local"
        if local.is_file():
            _text, removed = without_blocks(local.read_text(encoding="utf-8"), alias)
            if removed:
                return "local", removed
        return "", []

    def primary_address(self) -> str:
        try:
            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
                probe.connect(("192.0.2.1", 9))
                return probe.getsockname()[0]
        except OSError:
            return ""

    def host_list_notes_if_ready(self) -> str:
        """The current host list note when Bitwarden is ready, else an empty string."""
        if self.ssh_list_item() and self.ssh_list_ready(True):
            return self.current_ssh_list_notes() or ""
        return ""

    def confirm_replace(self, alias: str, where: str, existing: List[Block]) -> bool:
        """Show an existing definition of `alias` and ask to replace it."""
        if not existing:
            return True
        print(
            f"{alias} is already defined ({'host list' if where == 'list' else '~/.ssh/config.local'}):"
        )
        for block in existing:
            print(block.text())
        return system.prompt_yes_no(f"Replace {alias}?", False)

    def known_host_list_text(self, notes: str) -> str:
        """The note, else the written host list, to look for used tunnel ports in."""
        listed = self.ssh_list_path()
        if notes or not listed:
            return notes
        return listed.read_text(encoding="utf-8") if listed.is_file() else notes

    def prompt_routes(self, notes: str, address: str, port: int) -> Dict[str, str]:
        """The lan/ts/jump routes of a home host that is also reached from outside."""
        if not system.prompt_yes_no(
            "Home host that is also reached from outside (lan/Tailscale/jump host)?",
            False,
        ):
            return {}
        jump = click.prompt("Jump host", default="oracle").strip()
        tunnel = click.prompt(
            "Tunnel port on the jump host",
            type=int,
            default=free_tunnel_port(self.known_host_list_text(notes), jump),
        )
        tailscale = click.prompt(
            "Tailscale name (empty: none)", default="", show_default=False
        ).strip()
        return {
            "lan": f"{address}:{port}",
            "ts": f"{tailscale}:{port}" if tailscale else "",
            "jump": f"{jump}:{tunnel}",
        }

    def choose_add_target(self, item: str) -> bool:
        """True to add to the host list, False for this host only."""
        targets = []
        if item:
            targets.append(f"host list {item} (all hosts of this context)")
        targets.append("this host only (~/.ssh/config.local)")
        target = system.choose("Where", targets, targets[0])
        return bool(item) and target == targets[0]

    def add_entry_to_list(self, entry: HostEntry) -> int:
        """Write the block to the Bitwarden note and pull the list."""
        item = self.ssh_list_item()
        current = self.current_ssh_list_notes()
        if current is None:
            warn(f"cannot read Bitwarden {item}; nothing written")
            return 1
        rest, _removed = without_blocks(current, entry.alias)
        block = entry.render()
        text = (rest.strip("\n") + "\n\n" + block).strip("\n") + "\n"
        stamp = f"# added from {system.hostname_short()} on {time.strftime('%Y-%m-%d')}"
        text = text.replace(block, f"{stamp}\n{block}", 1)
        if not self.save_ssh_list_note(text):
            warn(f"could not write Bitwarden {item}; nothing changed")
            return 1
        log(f"wrote {entry.alias} to Bitwarden {item}")
        self.pull_ssh_host_list()
        if entry.routes.get("jump"):
            jump_host = split_jump(entry.routes["jump"])[0]
            log(
                f"jump route: run a manual `machine update` on {jump_host} so it "
                f"allows the tunnel of {entry.alias}; the device needs its key in "
                "machine/ssh_tunnel_keys/ unless it has dotfiles"
            )
        return 0

    def add_entry_to_local(self, entry: HostEntry) -> None:
        """Write the block to ~/.ssh/config.local, replacing an old definition there."""
        local = self.ssh_dir / "config.local"
        if entry.where == "local" and local.is_file():
            rest, _ = without_blocks(local.read_text(encoding="utf-8"), entry.alias)
            write_private(local, rest.encode())
        self.append_ssh_config_local(entry.render().splitlines())

    def prompt_host_details(
        self, alias: str, address: str, user: str
    ) -> Tuple[str, str, int]:
        """(address, user, port) as asked, with the given values as defaults."""
        address = click.prompt("Address", default=address or alias).strip()
        user = click.prompt("User", default=user or getpass.getuser()).strip()
        port = click.prompt("Port", default=22, type=int)
        return address, user, port

    def cmd_ssh_add(
        self,
        alias: str = "",
        *,
        address: str = "",
        user: str = "",
        offer: bool = False,
    ) -> int:
        """Ask for a host, show its block and write it to the list or config.local."""
        item = self.ssh_list_item()
        if not system.is_tty():
            warn("machine ssh add needs a terminal")
            return 1
        notes = self.host_list_notes_if_ready()
        alias = alias or click.prompt("Alias").strip()
        where, existing = self.ssh_alias_taken(alias, notes)
        if not self.confirm_replace(alias, where, existing):
            return 0
        private = self.ssh_private_host()
        address, user, port = self.prompt_host_details(alias, address, user)
        routes = (
            self.prompt_routes(notes, address, port) if private and not offer else {}
        )
        to_list = self.choose_add_target(item)
        entry = HostEntry(alias, address, user, port, routes, private, where, to_list)
        print("\n" + entry.render() + "\n")
        if not system.prompt_yes_no("Write this host block?", True):
            return 0
        if self.store_host_entry(entry):
            return 1
        if not offer:
            self.verify_added_host(entry)
        return 0

    def verify_added_host(self, entry: HostEntry) -> None:
        """Store the host key of a private host, then test the login."""
        if entry.private:
            self.add_known_host(entry.alias, entry.address, entry.port)
        self.ssh_login_test(entry.alias)

    def store_host_entry(self, entry: HostEntry) -> int:
        """Write the entry where it belongs; non-zero when that failed."""
        if entry.to_list:
            return self.add_entry_to_list(entry)
        self.add_entry_to_local(entry)
        return 0

    def ssh_login_test(self, alias: str) -> bool:
        self.ensure_ssh_runtime_dirs()
        result = system.run(
            ["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=8", alias, "true"],
            capture=True,
            check=False,
        )
        if result.returncode == 0:
            log(f"login test for {alias}: ok")
            return True
        reason = (result.stderr or "").strip().splitlines()
        warn(f"login test for {alias} failed: {reason[-1] if reason else 'no answer'}")
        print(
            f"  install your key on the target: ssh-copy-id {alias}\n"
            "  or, for a home host managed by machine, add this host to its "
            "ssh_allow_from (machine/hosts/<host>.yml) and run machine apply there"
        )
        return False

    def run_editor(self, text: str) -> str:
        """The text after the user edited it in $VISUAL, $EDITOR or vi."""
        editor = os.environ.get("VISUAL") or os.environ.get("EDITOR") or "vi"
        with tempfile.NamedTemporaryFile(
            "w", prefix="ssh-config-", suffix=".conf", delete=False
        ) as handle:
            handle.write(text)
            name = handle.name
        os.chmod(name, 0o600)
        system.run([*editor.split(), name], check=False)
        edited = Path(name).read_text(encoding="utf-8")
        os.unlink(name)
        return edited

    def edit_ssh_notes(self, current: str) -> Optional[str]:
        """The edited note text that ssh accepts; None for no changes or discard."""
        text = current
        while True:
            text = self.run_editor(text)
            if text == current:
                log("no changes")
                return None
            problem = self.check_ssh_config(text)
            if not problem:
                return text
            warn(f"ssh rejects the text: {problem}")
            again, discard = "edit again", "discard the changes"
            if system.choose("Choose", [again, discard], again) == discard:
                return None

    def cmd_ssh_edit(self) -> int:
        item = self.ssh_list_item()
        if not item:
            warn("no SSH host list for this host (no context)")
            return 1
        if not self.ssh_list_ready(True):
            return 1
        current = self.current_ssh_list_notes()
        if current is None:
            warn(f"cannot read Bitwarden {item}")
            return 1
        text = self.edit_ssh_notes(current)
        if text is None:
            return 0
        if not self.save_ssh_list_note(text):
            warn(f"could not write Bitwarden {item}; nothing changed")
            return 1
        log(f"saved Bitwarden {item}")
        return self.pull_ssh_host_list()

    def remove_alias_definition(self, alias: str, where: str, notes: str) -> int:
        """Remove `alias` from the host list note or config.local; 1 when that failed."""
        item = self.ssh_list_item()
        if where == "list":
            rest, _ = without_blocks(notes, alias)
            if not self.save_ssh_list_note(rest):
                warn(f"could not write Bitwarden {item}; nothing changed")
                return 1
            log(f"removed {alias} from Bitwarden {item}")
            self.pull_ssh_host_list()
            return 0
        local = self.ssh_dir / "config.local"
        rest, _ = without_blocks(local.read_text(encoding="utf-8"), alias)
        write_private(local, rest.encode())
        log(f"removed {alias} from ~/.ssh/config.local")
        return 0

    def remove_host_key_file(self, alias: str, blocks: List[Block]) -> None:
        """Remove the managed host key of a removed host and rewrite known_hosts."""
        name = next(
            (b.option("HostKeyAlias") for b in blocks if b.option("HostKeyAlias")),
            alias,
        )
        path = self.host_keys_dir() / f"{name}.pub"
        if path.is_file():
            path.unlink()
            log(f"removed {path.relative_to(self.repo)}; commit and push it")
        self.write_known_hosts()

    def cmd_ssh_remove(self, alias: str) -> int:
        item = self.ssh_list_item()
        notes = self.host_list_notes_if_ready()
        where, blocks = self.ssh_alias_taken(alias, notes)
        if not blocks:
            warn(f"{alias} is not in {item or 'the host list'} or ~/.ssh/config.local")
            return 1
        for block in blocks:
            print(block.text())
        if not system.prompt_yes_no(f"Remove {alias}?", False):
            return 0
        if self.remove_alias_definition(alias, where, notes):
            return 1
        if self.ssh_private_host():
            self.remove_host_key_file(alias, blocks)
        return 0

    def offer_self_in_host_list(self, yes: bool) -> None:
        """Setup: offer to add this host to the host list of its context."""
        item = self.ssh_list_item()
        if yes or not item:
            return
        if not system.is_tty() or system.in_docker():
            return
        if not self.bitwarden_session_ready():
            return
        notes = self.current_ssh_list_notes()
        host = system.hostname_short()
        if notes is None or host.lower() in defined_names(notes):
            return
        if not system.prompt_yes_no(
            f"Add this host to the SSH host list {item}?", False
        ):
            return
        self.cmd_ssh_add(
            host, address=self.primary_address(), user=getpass.getuser(), offer=True
        )

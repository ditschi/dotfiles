"""SSH items for `machine attention`: local host blocks, old config, key files, gateways."""

# aihealth: disable=primitive_obsession -- ssh config texts, block lines and cache entries are plain strings and dicts

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Dict, List, Optional, Set, Tuple

from . import system
from .core import log, warn
from .ssh_blocks import Block, blobs, defined_names, parse_blocks
from .ssh_host_list import ADD, LOCAL, LOCAL_ONLY_HEADER, REMOVE, SKIP, choice_for
from .ssh_keys import key_blob

KEY_DIRS = ("machine/ssh_keys", "machine/ssh_host_keys")


class SshAttentionMixin:
    # --- repository key files ------------------------------------------------------

    def write_repo_key_file(self, path: Path, public: str) -> bool:
        line = public.strip()
        if path.is_file() and blobs(path.read_text(encoding="utf-8")) == [
            key_blob(line)
        ]:
            return False
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(line + "\n", encoding="utf-8")
        log(f"wrote {path.relative_to(self.repo)}; commit and push it")
        return True

    def sync_repo_key_files(self) -> None:
        """Home hosts: the selected user key and the sshd host key in the repo."""
        if not self.ssh_private_host():
            return
        host = system.hostname_short()
        private = self.saved_ssh_key()
        public = self.ensure_public_key(private) if private else None
        if public and public.is_file():
            self.write_repo_key_file(
                self.repo / "machine" / "ssh_keys" / f"{host}.pub",
                public.read_text(encoding="utf-8").splitlines()[0],
            )
        host_key = Path(
            os.environ.get(
                "MACHINE_SSH_HOST_KEY_FILE", "/etc/ssh/ssh_host_ed25519_key.pub"
            )
        )
        if host_key.is_file():
            fields = host_key.read_text(encoding="utf-8").split()
            if len(fields) >= 2:
                self.write_repo_key_file(
                    self.host_keys_dir() / f"{host}.pub",
                    f"{fields[0]} {fields[1]} {host}",
                )

    def unpushed_key_files(self) -> List[str]:
        git = ["git", "-C", str(self.repo)]
        status = system.run(
            [*git, "status", "--porcelain", "--untracked-files=all", "--", *KEY_DIRS],
            capture=True,
            check=False,
        )
        files = [
            line[3:] for line in (status.stdout or "").splitlines() if line.strip()
        ]
        ahead = system.run(
            [*git, "log", "@{u}..HEAD", "--name-only", "--format=", "--", *KEY_DIRS],
            capture=True,
            check=False,
        )
        if ahead.returncode == 0:
            files += [line for line in ahead.stdout.splitlines() if line.strip()]
        return sorted(set(files))

    def push_key_files(self) -> int:
        git = ["git", "-C", str(self.repo)]
        system.run([*git, "add", "--", *KEY_DIRS], check=False)
        staged = system.run(
            [*git, "diff", "--cached", "--quiet", "--", *KEY_DIRS], check=False
        )
        if staged.returncode != 0:
            system.run(
                [*git, "commit", "-m", f"ssh: key files of {system.hostname_short()}",
                 "--", *KEY_DIRS]
            )  # fmt: skip
        return system.run([*git, "push"], check=False).returncode

    # --- learned home gateways (ssh-route cache) -----------------------------------

    def ssh_route_networks(self) -> dict:
        try:
            data = json.loads(self.ssh_route_cache.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
        return data if isinstance(data, dict) else {}

    def old_home_gateways(self) -> List[str]:
        """Older home gateways next to the newest one, unless kept by the user."""
        homes = sorted(
            (
                (float(v.get("seen", 0)), mac)
                for mac, v in self.ssh_route_networks().items()
                if isinstance(v, dict) and v.get("state") == "home"
            ),
            reverse=True,
        )
        networks = self.ssh_route_networks()
        return [mac for _seen, mac in homes[1:] if not networks[mac].get("kept")]

    def resolve_home_gateways(self) -> int:
        networks = self.ssh_route_networks()
        old = self.old_home_gateways()
        if not old:
            return 0
        remove, keep = "remove the older entries", "keep both"
        choice = system.choose("ssh-route home gateways", [remove, keep], remove)
        for mac in old:
            if choice == remove:
                networks.pop(mac, None)
            else:
                networks[mac]["kept"] = True
        self.ssh_route_cache.write_text(
            json.dumps(networks, indent=1, sort_keys=True) + "\n"
        )
        log("removed the older home gateway(s)" if choice == remove else "kept both")
        return 0

    # --- attention -------------------------------------------------------------------

    def attention_local_blocks(self) -> List[Tuple[str, str, Optional[str], object]]:
        """The item for local host blocks that are not in the host list note."""
        path = self.ssh_list_path()
        if not path or not path.is_file():
            return []
        text = path.read_text(encoding="utf-8")
        if LOCAL_ONLY_HEADER not in text:
            return []
        names = [
            " ".join(b.names) or b.header
            for b in parse_blocks(text.partition(LOCAL_ONLY_HEADER)[2])[1]
        ]
        return [
            (
                "ssh",
                f"local SSH host blocks not in {self.ssh_list_item()}: "
                + ", ".join(names),
                "Resolve them now (machine ssh pull)?",
                lambda: self.pull_ssh_host_list(interactive=True),
            )
        ]

    def attention_legacy_config(self) -> List[Tuple[str, str, Optional[str], object]]:
        """The item for hosts still taken from the replaced ~/.ssh/config."""
        if not self.ssh_legacy_path.is_file():
            return []
        names = sorted(defined_names(self.ssh_legacy_path.read_text(encoding="utf-8")))
        return [
            (
                "ssh",
                "hosts still taken from the replaced ~/.ssh/config: "
                + (", ".join(names) or "global options only"),
                None,
                self.resolve_legacy_ssh_config,
            )
        ]

    def attention_key_files(self) -> List[Tuple[str, str, Optional[str], object]]:
        """The item for key files that are not pushed yet."""
        unpushed = self.unpushed_key_files()
        if not unpushed:
            return []
        return [
            (
                "ssh",
                "SSH key files not pushed yet: " + ", ".join(unpushed),
                "Commit and push them now?",
                self.push_key_files,
            )
        ]

    def attention_gateways(self) -> List[Tuple[str, str, Optional[str], object]]:
        """The item for an older home gateway next to a newer one."""
        if not self.old_home_gateways():
            return []
        return [
            (
                "ssh",
                "ssh-route learned a new home gateway; an older one is still stored",
                None,
                self.resolve_home_gateways,
            )
        ]

    def ssh_attention(self) -> List[Tuple[str, str, Optional[str], object]]:
        """(kind, text, question, resolve) of the open SSH items (no Bitwarden)."""
        return [
            *self.attention_local_blocks(),
            *self.attention_legacy_config(),
            *self.attention_key_files(),
            *self.attention_gateways(),
        ]

    # --- resolve the hosts of the replaced config ------------------------------------

    def choose_legacy_blocks(
        self, blocks: List[Block], labels: Dict[str, str]
    ) -> Tuple[Set[Tuple[str, ...]], List[Block]]:
        """(resolved sections, sections to add to Bitwarden) after asking per host."""
        done: Set[Tuple[str, ...]] = set()
        to_bitwarden: List[Block] = []
        for block in blocks:
            print(f"\nold ~/.ssh/config: {block.header.strip()}")
            for line in block.lines[1:]:
                print(f"  {line}")
            picked = system.choose("Choose", list(labels.values()), labels[SKIP])
            choice = choice_for(labels, picked)
            if choice == LOCAL:
                self.append_ssh_config_local(block.lines)
            elif choice == ADD:
                to_bitwarden.append(block)
            if choice != SKIP:
                done.add(block.norm)
        return done, to_bitwarden

    def add_legacy_blocks_to_bitwarden(
        self, item: str, to_bitwarden: List[Block], done: Set[Tuple[str, ...]]
    ) -> bool:
        """Add the sections to the note; False when Bitwarden is not ready. Sections
        that could not be written leave `done`."""
        if not self.ssh_list_ready(True):
            return False
        lines = [line for b in to_bitwarden for line in ("", *b.lines)][1:]
        if not self._add_to_bitwarden(item, lines):
            warn(f"could not write Bitwarden {item}; the hosts stay in the old config")
            done -= {b.norm for b in to_bitwarden}
        return True

    def rewrite_legacy_source(
        self, source: Path, done: Set[Tuple[str, ...]], managed: set
    ) -> None:
        """Drop the resolved hosts from an old config file; move it away when empty."""
        preamble, source_blocks = parse_blocks(source.read_text(encoding="utf-8"))
        # hosts that the list or config.local define are resolved as well
        rest = [
            b
            for b in source_blocks
            if b.norm not in done and not (set(b.names) & managed)
        ]
        if not rest:
            backup = self.state_dir / "ssh-backup" / source.name
            backup.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            source.replace(backup)
            log(f"old ~/.ssh/config resolved; kept a copy in {backup}")
            return
        parts = ["\n".join(preamble).strip("\n")] + [b.text() for b in rest]
        source.write_text("\n\n".join(p for p in parts if p) + "\n", encoding="utf-8")

    def resolve_legacy_ssh_config(self) -> int:
        """Each host of the old config: to Bitwarden, to config.local, or drop."""
        if not self.ssh_legacy_path.is_file():
            return 0
        _pre, blocks = parse_blocks(self.ssh_legacy_path.read_text(encoding="utf-8"))
        item = self.ssh_list_item()
        labels = {
            ADD: f"add to Bitwarden {item}" if item else "",
            LOCAL: "move to ~/.ssh/config.local",
            REMOVE: "drop it",
            SKIP: "skip (decide later)",
        }
        labels = {k: v for k, v in labels.items() if v}
        done, to_bitwarden = self.choose_legacy_blocks(blocks, labels)
        if to_bitwarden and not self.add_legacy_blocks_to_bitwarden(
            item, to_bitwarden, done
        ):
            return 1
        managed = self.managed_ssh_names()
        for source in self.legacy_ssh_sources():
            self.rewrite_legacy_source(source, done, managed)
        if to_bitwarden:
            self.pull_ssh_host_list()
        self.write_legacy_ssh_config()
        return 0

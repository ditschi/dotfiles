"""SSH host list: the Bitwarden secure note ssh/<class>/config and its written copy."""

# aihealth: disable=primitive_obsession -- ssh config texts, Bitwarden items and block lines are plain strings and dicts

from __future__ import annotations

import os
import tempfile
import time
from typing import Dict, List, Optional, Tuple

from . import system
from .core import log, warn, write_private
from .ssh_blocks import Block, parse_blocks

SECURE_NOTE = 2
LOCAL_ONLY_HEADER = (
    "# --- local only: not in Bitwarden (resolve with machine attention) ---"
)

ADD = "bitwarden"
LOCAL = "local"
REMOVE = "remove"
SKIP = "skip"


def choice_for(labels: Dict[str, str], picked: str) -> str:
    """The choice (ADD, LOCAL, REMOVE, SKIP) whose label was picked."""
    return next(choice for choice, label in labels.items() if label == picked)


def block_norms(text: str) -> set:
    """Normalised content of every section of `text`."""
    return {b.norm for b in parse_blocks(text)[1]}


def unseen_blocks(candidates: List[Block], current: set) -> List[Block]:
    """The candidates that are neither in `current` nor repeated, in order."""
    result, seen = [], set()
    for block in candidates:
        if block.norm in current or block.norm in seen:
            continue
        seen.add(block.norm)
        result.append(block)
    return result


class SshHostListMixin:
    def check_ssh_config(self, text: str) -> str:
        """Empty when ssh accepts `text`, else ssh's message."""
        with tempfile.NamedTemporaryFile(
            "w", prefix="machine-ssh-", suffix=".conf", delete=False
        ) as handle:
            handle.write(text)
            name = handle.name
        try:
            result = system.run(
                ["ssh", "-G", "-F", name, "machine-config-check"],
                capture=True,
                check=False,
            )
        finally:
            os.unlink(name)
        if result.returncode == 0:
            return ""
        return " ".join((result.stderr or "").replace(name, "<note>").split()) or (
            "ssh rejected the config"
        )

    def ssh_list_note(self) -> Tuple[bool, Optional[dict]]:
        """(listed, secure note of the host list); after `bw sync`."""
        items = self.bw_items_named(self.ssh_list_item())
        if items is None:
            return False, None
        return True, next((i for i in items if i.get("type") == SECURE_NOTE), None)

    def ssh_list_ready(self, interactive: bool) -> bool:
        if not self.ssh_list_item():
            return False
        if interactive:
            return self.require_bitwarden() and self.unlock_bitwarden()
        if not system.have("bw"):
            log("SSH host list not updated: Bitwarden CLI (bw) is not installed")
            return False
        if not self.bitwarden_session_ready():
            warn(
                "SSH host list not updated: Bitwarden is not unlocked. "
                "Log in with `machine env pull` in a terminal"
            )
            return False
        return True

    def local_ssh_blocks(self, notes: str) -> List[Block]:
        """Sections of the generated file that are not in the note (see spec)."""
        path = self.ssh_list_path()
        if not path or not path.is_file():
            return []
        text = path.read_text(encoding="utf-8")
        generated, _sep, local_part = text.partition(LOCAL_ONLY_HEADER)
        snapshot = self.ssh_list_snapshot()
        last = (
            block_norms(snapshot.read_text(encoding="utf-8"))
            if snapshot.is_file()
            else set()
        )
        candidates = [b for b in parse_blocks(generated)[1] if b.norm not in last]
        candidates += parse_blocks(local_part)[1]
        return unseen_blocks(candidates, block_norms(notes))

    def _choose_for_block(self, block: Block) -> str:
        item = self.ssh_list_item()
        labels = {
            ADD: f"add to Bitwarden {item}",
            LOCAL: "move to ~/.ssh/config.local",
            REMOVE: "remove",
            SKIP: "skip (decide later)",
        }
        print(
            f"\n{self.display(self.ssh_list_path())}: local host block not in {item}:"
        )
        for line in block.lines:
            print(f"  {line}")
        picked = system.choose("Choose", list(labels.values()), labels[SKIP])
        return choice_for(labels, picked)

    def append_ssh_config_local(self, lines: List[str]) -> None:
        path = self.ssh_dir / "config.local"
        current = path.read_text(encoding="utf-8") if path.is_file() else ""
        if current and not current.endswith("\n"):
            current += "\n"
        block = "\n".join(
            [f"# moved here by machine on {time.strftime('%Y-%m-%d')}", *lines]
        )
        sep = "\n" if current else ""
        write_private(path, (current + sep + block + "\n").encode())
        log(f"wrote {len(lines)} line(s) to ~/.ssh/config.local")

    def write_ssh_host_list(self, notes: str, carry: List[Block]) -> None:
        path = self.ssh_list_path()
        assert path is not None
        text = (
            f"# generated by machine from Bitwarden {self.ssh_list_item()} — "
            "change it with machine ssh add/edit/remove\n\n" + notes.strip("\n") + "\n"
        )
        if carry:
            text += (
                "\n"
                + LOCAL_ONLY_HEADER
                + "\n"
                + "\n\n".join(b.text() for b in carry)
                + "\n"
            )
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        if not path.is_file() or path.read_text(encoding="utf-8") != text:
            write_private(path, text.encode())
            log(f"wrote {self.display(path)} from {self.ssh_list_item()}")
        self.ensure_dirs()
        write_private(self.ssh_list_snapshot(), (notes.strip("\n") + "\n").encode())

    def fetch_ssh_list_notes(self, interactive: bool) -> Tuple[Optional[int], str]:
        """(exit code, notes): the code when the pull ends here, else None."""
        failed = 1 if interactive else 0
        if not self.ssh_list_ready(interactive):
            return failed, ""
        system.run(["bw", "sync"], capture=True, check=False)
        listed, note = self.ssh_list_note()
        item = self.ssh_list_item()
        if not listed:
            warn(f"cannot list Bitwarden items; {item} not read")
            return failed, ""
        if not note:
            log(f"no Bitwarden note {item}; create it with: machine ssh add")
            return 0, ""
        notes = (note.get("notes") or "").replace("\r\n", "\n")
        problem = self.check_ssh_config(notes)
        if problem:
            warn(f"{item} not written, ssh rejects it: {problem}")
            return failed, ""
        return None, notes

    def sort_local_ssh_blocks(self, notes: str) -> Tuple[List[Block], List[Block]]:
        """(kept local-only, to add to Bitwarden) of the blocks not in the note."""
        ask = self.interactive_session()
        carry: List[Block] = []
        to_bitwarden: List[Block] = []
        for block in self.local_ssh_blocks(notes):
            choice = self._choose_for_block(block) if ask else SKIP
            if choice == SKIP:
                carry.append(block)
            elif choice == LOCAL:
                self.append_ssh_config_local(block.lines)
            elif choice == ADD:
                to_bitwarden.append(block)
        return carry, to_bitwarden

    def add_blocks_to_bitwarden(
        self, notes: str, to_bitwarden: List[Block], carry: List[Block]
    ) -> str:
        """The notes after adding the blocks; blocks that failed join `carry`."""
        item = self.ssh_list_item()
        lines = [line for b in to_bitwarden for line in ("", *b.lines)][1:]
        if not self._add_to_bitwarden(item, lines):
            warn(f"could not write Bitwarden {item}; kept the block(s) local-only")
            carry.extend(to_bitwarden)
            return notes
        log(f"added {len(to_bitwarden)} host block(s) to Bitwarden {item}")
        _listed, note = self.ssh_list_note()
        return (note or {}).get("notes") or notes

    def pull_ssh_host_list(self, interactive: bool = False) -> int:
        if not self.current_context() or system.in_docker():
            return 0
        self.ensure_ssh_runtime_dirs()
        code, notes = self.fetch_ssh_list_notes(interactive)
        if code is not None:
            return code
        carry, to_bitwarden = self.sort_local_ssh_blocks(notes)
        if to_bitwarden:
            notes = self.add_blocks_to_bitwarden(notes, to_bitwarden, carry)
        self.write_ssh_host_list(notes, carry)
        if carry:
            warn(
                f"{self.display(self.ssh_list_path())}: "
                f"{', '.join(' '.join(b.names) or b.header for b in carry)} not in "
                f"Bitwarden {self.ssh_list_item()}; kept in its local-only section; "
                "run: machine attention"
            )
        self.write_legacy_ssh_config()
        return 0

    # --- writing the note --------------------------------------------------------

    def save_ssh_list_note(self, notes: str) -> bool:
        """Replace the note text (after a sync); create the note when missing."""
        item = self.ssh_list_item()
        if system.run(["bw", "sync"], capture=True, check=False).returncode != 0:
            return False
        listed, note = self.ssh_list_note()
        if not listed:
            return False
        if note is None:
            return (
                self.bw_create_item(
                    {
                        "type": SECURE_NOTE,
                        "name": item,
                        "notes": notes,
                        "secureNote": {"type": 0},
                    }
                )
                is not None
            )
        note["notes"] = notes
        return self.bw_edit_item(note)

    def current_ssh_list_notes(self) -> Optional[str]:
        system.run(["bw", "sync"], capture=True, check=False)
        listed, note = self.ssh_list_note()
        if not listed:
            return None
        return ((note or {}).get("notes") or "").replace("\r\n", "\n")

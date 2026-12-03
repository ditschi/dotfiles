"""`machine env pull|push` for ~/.netrc: Bitwarden items -> ~/.netrc (spec netrc-files)."""

# aihealth: disable=primitive_obsession -- hosts, item names, lines and tokens are plain strings and lists

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from . import system
from .bw_push import (
    ADD,
    CHANGE,
    REMOVE,
    BwPushMixin,
    PushSteps,
    edit_kind,
    push_edits,
    push_question,
)
from .core import ENV_GROUPS, log, warn, write_private
from .env_parse import parse_reference, reference_value
from .env_decisions import (
    DISCARD,
    FAILED,
    NOTHING_TO_PUSH,
    PUSH,
    PUSHED,
    SKIP,
)

# A reference is one token although item names contain spaces.
TOKEN = re.compile(r"\{\{bw:.+?\}\}|\S+")
# Not writable unchanged: tools differ in how they read quotes, escapes and blanks.
UNSAFE_VALUE = re.compile(r"[\s'\"\\]")


class Unresolved(Exception):
    """A host block that cannot be written; the message names item and target."""


class ListingFailed(Exception):
    """Bitwarden items could not be listed; ~/.netrc stays unchanged."""


@dataclass
class Block:
    host: str  # machine name, or "default"
    lines: List[str]  # leading comments and code lines, no blank lines
    start: int = 0  # first and last line index in the parsed text
    end: int = 0

    def code(self) -> List[str]:
        return [
            line
            for line in self.lines
            if line.strip() and not line.lstrip().startswith("#")
        ]

    def tokens(self) -> List[str]:
        return TOKEN.findall("\n".join(self.code()))


def _block_host(tokens: List[str]) -> str:
    return tokens[1] if tokens[0] == "machine" and len(tokens) > 1 else "default"


def _comment_lines(pending: List[Tuple[int, str]]) -> List[Tuple[int, str]]:
    return [(i, text_) for i, text_ in pending if text_.strip()]


def parse_netrc(text: str) -> List[Block]:
    """Host blocks; comment lines before a block belong to it."""
    blocks: List[Block] = []
    pending: List[Tuple[int, str]] = []
    for index, line in enumerate(text.replace("\r\n", "\n").split("\n")):
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            pending.append((index, line))
            continue
        tokens = TOKEN.findall(line)
        comments = _comment_lines(pending)
        pending = []
        if tokens[0] in ("machine", "default"):
            start = comments[0][0] if comments else index
            lines = [text_ for _i, text_ in comments] + [line]
            blocks.append(Block(_block_host(tokens), lines, start, index))
        elif blocks:
            blocks[-1].lines.extend(text_ for _i, text_ in comments)
            blocks[-1].lines.append(line)
            blocks[-1].end = index
    return blocks


def replace_tokens(lines: List[str], replacements: Dict[int, str]) -> List[str]:
    """Replace the n-th code token of a block's lines."""
    out: List[str] = []
    count = 0
    for line in lines:
        if not line.strip() or line.lstrip().startswith("#"):
            out.append(line)
            continue

        def swap(match: "re.Match[str]") -> str:
            nonlocal count
            value = replacements.get(count, match.group(0))
            count += 1
            return value

        out.append(TOKEN.sub(swap, line))
    return out


def keyed_blocks(text: str) -> Dict[str, Block]:
    """Blocks by key: the host, and `host#2`, `host#3` for repeated hosts."""
    counts: Dict[str, int] = {}
    keyed: Dict[str, Block] = {}
    for block in parse_netrc(text):
        counts[block.host] = counts.get(block.host, 0) + 1
        n = counts[block.host]
        keyed[block.host if n == 1 else f"{block.host}#{n}"] = block
    return keyed


def host_tokens(text: str) -> Dict[str, Tuple[str, ...]]:
    return {key: tuple(b.tokens()) for key, b in keyed_blocks(text).items()}


def read_text(path: Path) -> str:
    """Read a netrc whatever its encoding; encode() writes it back unchanged."""
    return path.read_text(encoding="utf-8", errors="surrogateescape")


def encode(text: str) -> bytes:
    return text.encode("utf-8", errors="surrogateescape")


@dataclass
class NetrcEntry:
    """A host block of a netrc item, with where it comes from."""

    host: str
    item: str  # the netrc item that holds the block
    nth: int  # n-th block of that host in the item
    block: Block


def item_entries(name: str, item: dict) -> List[NetrcEntry]:
    """The host blocks in the notes of one netrc item."""
    seen: Dict[str, int] = {}
    entries = []
    for block in parse_netrc(item.get("notes") or ""):
        entries.append(NetrcEntry(block.host, name, seen.get(block.host, 0), block))
        seen[block.host] = seen.get(block.host, 0) + 1
    return entries


def _presence_kind(host: str, now: dict, base: dict) -> str:
    if host not in now:
        return REMOVE
    return ADD if host not in base else CHANGE


def _is_unpushed(
    host: str,
    now: Dict[str, Tuple[str, ...]],
    base: Dict[str, Tuple[str, ...]],
    upcoming: Optional[Dict[str, Tuple[str, ...]]],
) -> bool:
    """The block differs from the last pull and from what a pull would write."""
    if now.get(host) == base.get(host):
        return False
    return upcoming is None or now.get(host) != upcoming.get(host)


@dataclass
class NetrcEdit:
    kind: str  # ADD, CHANGE or REMOVE
    host: str
    item: str  # the netrc item that holds the block, or gets it
    local: Optional[Block]  # the block in ~/.netrc; None for a removal
    conflict: bool = False  # Bitwarden changed the block to another value too
    template: Optional[Block] = None  # the block in the item notes
    writes: List[Tuple[str, str, str]] = field(default_factory=list)
    literal: Dict[int, str] = field(default_factory=dict)
    rewrite: bool = False  # the block layout changed: write the local text
    problem: str = ""


@dataclass
class NetrcSides:
    """~/.netrc seen from the last pull, from now and from the next pull."""

    default_item: str  # the item that gets blocks no item holds yet
    state: Dict[str, Block]  # key -> block as the last pull wrote it
    local: Dict[str, Block]  # key -> block in ~/.netrc now
    upcoming: Dict[str, Tuple[str, ...]]  # key -> tokens a pull would write now
    origins: Dict[str, List]  # key -> [item, n-th block of that host in the item]


@dataclass
class NetrcWrites:
    """What pushing the edits changes: items to edit, and notes to add or splice."""

    changed: Dict[str, dict] = field(default_factory=dict)
    spans: Dict[str, List[Tuple[int, int, List[str]]]] = field(default_factory=dict)
    added: Dict[str, List[str]] = field(default_factory=dict)


def _block_tokens(block: Optional[Block]) -> Optional[Tuple[str, ...]]:
    return tuple(block.tokens()) if block else None


def _attach_template(
    edit: NetrcEdit, item: Optional[dict], nth: int, before: Optional[Block]
) -> None:
    """The problem or the block in the item notes that an edit replaces."""
    if edit.kind == ADD:
        return
    if item is None:
        edit.problem = f"Bitwarden {edit.item} not found or not unique"
        return
    notes = (item.get("notes") or "").replace("\r\n", "\n")
    name = (edit.local or before).host
    same = [b for b in parse_netrc(notes) if b.host == name]
    edit.template = same[nth] if nth < len(same) else None


def _goes_to_notes_end(edit: NetrcEdit) -> bool:
    """The block is appended to the item notes instead of replacing a block."""
    if edit.kind == ADD:
        return True
    return edit.template is None and edit.kind == CHANGE


def _replacement_lines(edit: NetrcEdit) -> Optional[List[str]]:
    """The lines that take the place of the block in the item; None: no change."""
    if edit.kind == REMOVE:
        return []
    if edit.literal:
        return replace_tokens(edit.template.lines, edit.literal)
    if edit.rewrite:
        return list(edit.local.lines)
    return None


def _stage_edit(edit: NetrcEdit, item: Optional[dict], writes: NetrcWrites) -> None:
    if _goes_to_notes_end(edit):
        writes.added.setdefault(edit.item, []).extend(edit.local.lines + [""])
        return
    if item is None or edit.template is None:
        return
    new_lines = _replacement_lines(edit)
    if new_lines is None:
        return
    item = writes.changed.get(item["id"], item)
    writes.spans.setdefault(item["id"], []).append(
        (edit.template.start, edit.template.end, new_lines)
    )
    writes.changed[item["id"]] = item


def _splice_notes(item: dict, operations: List[Tuple[int, int, List[str]]]) -> None:
    lines = (item.get("notes") or "").replace("\r\n", "\n").split("\n")
    for start, end, new_lines in sorted(operations, reverse=True):
        lines[start : end + 1] = new_lines
    item["notes"] = "\n".join(lines)


def _edit_references(edit: NetrcEdit) -> List[Optional[Tuple[str, str]]]:
    """The references of the local block and the targets of new values."""
    references = [
        parse_reference(token)
        for token in (edit.local.tokens() if edit.local else [])
        if token.startswith("{{bw:")
    ]
    return references + [(name, target) for name, target, _v in edit.writes]


def _has_unsafe_value(edit: NetrcEdit) -> bool:
    new_values = [value for _n, _t, value in edit.writes]
    new_values += [
        value for value in edit.literal.values() if not value.startswith("{{bw:")
    ]
    return any(UNSAFE_VALUE.search(value) for value in new_values)


def _push_question(edit: NetrcEdit) -> Optional[str]:
    return push_question(edit, edit.host, "block")


class NetrcSyncMixin(BwPushMixin):
    # --- paths and items -------------------------------------------------

    @property
    def netrc_path(self) -> Path:
        return self.home / ".netrc"

    @property
    def netrc_state_path(self) -> Path:
        """The content machine last wrote to ~/.netrc."""
        return self.state_dir / "netrc-generated" / "netrc"

    @property
    def netrc_origins_path(self) -> Path:
        return self.state_dir / "netrc-generated" / "origins.json"

    @property
    def netrc_unresolved_path(self) -> Path:
        """Host blocks the last pull skipped (hosts and reasons, no values)."""
        return self.state_dir / "netrc-generated" / "unresolved.json"

    def netrc_item_names(self) -> List[str]:
        groups = ENV_GROUPS.get(self.current_context(), [])
        if not groups:
            return []
        return [
            *(f"netrc/groups/{group}" for group in groups),
            f"netrc/hosts/{system.hostname_short()}",
        ]

    def _netrc_origins(self) -> Dict[str, List]:
        """Block key -> [item, n-th block of that host in the item]."""
        try:
            return json.loads(self.netrc_origins_path.read_text())
        except (OSError, ValueError):
            return {}

    # --- generation --------------------------------------------------------

    def _netrc_value(self, name: str, target: str) -> str:
        items = self._referenced_items(name)
        if items is None:
            raise ListingFailed()
        where = f'Bitwarden "{name}" ({target})'
        if not items:
            raise Unresolved(f"{where}: item not found")
        if len(items) > 1:
            raise Unresolved(f"{where}: {len(items)} items with this name")
        value = reference_value(items[0], target)
        if value is None:
            raise Unresolved(f"{where}: item has no {target}")
        if UNSAFE_VALUE.search(value):
            raise Unresolved(
                f"{where}: value has whitespace, a quote or a backslash and cannot "
                "be written unchanged into a netrc"
            )
        return value

    def _token_value(self, match: "re.Match[str]") -> str:
        token = match.group(0)
        if not token.startswith("{{bw:"):
            return token
        reference = parse_reference(token)
        if not reference:
            raise Unresolved("malformed reference")
        return self._netrc_value(*reference)

    def _resolved_block(self, block: Block) -> str:
        if block.host.startswith("{{bw:"):
            raise Unresolved("a reference cannot name the machine")
        out = []
        for line in block.lines:
            if line.lstrip().startswith("#"):
                # never write the text of a reference, not even in a comment
                if "{{bw:" not in line:
                    out.append(line)
            else:
                out.append(TOKEN.sub(self._token_value, line))
        return "\n".join(out)

    def _netrc_entries(self) -> Optional[List[NetrcEntry]]:
        """The host blocks of the netrc items; None when they cannot be listed."""
        entries: List[NetrcEntry] = []
        # The host item comes first: tools that take the first matching machine
        # then use it, and the text of both items stays as it is.
        for name in reversed(self.netrc_item_names()):
            items = self.bw_items_named(name)
            if items is None:
                self.netrc_listing_failed = True
                warn(f"cannot list Bitwarden items; left ~/.netrc unchanged ({name})")
                return None
            if len(items) > 1:
                self.netrc_listing_failed = True
                warn(
                    f"{len(items)} Bitwarden items are named {name}; left ~/.netrc unchanged"
                )
                return None
            if items:
                entries.extend(item_entries(name, items[0]))
        return entries

    def _render_entries(self, entries: List[NetrcEntry]) -> Optional[List[str]]:
        """The text of every block that resolves; None when listing fails."""
        rendered: List[str] = []
        counts: Dict[str, int] = {}
        for entry in entries:
            try:
                rendered.append(self._resolved_block(entry.block))
            except ListingFailed:
                self.netrc_listing_failed = True
                warn("cannot list Bitwarden items; left ~/.netrc unchanged")
                return None
            except Unresolved as error:
                self.netrc_unresolved.append((entry.host, entry.item, str(error)))
                continue
            counts[entry.host] = counts.get(entry.host, 0) + 1
            n = counts[entry.host]
            key = entry.host if n == 1 else f"{entry.host}#{n}"
            self.netrc_written_origins[key] = [entry.item, entry.nth]
        return rendered

    def netrc_generated(self) -> Optional[str]:
        """What a pull writes now; None leaves ~/.netrc unchanged."""
        self._env_ref_items = {}
        self.netrc_listing_failed = False
        self.netrc_unresolved: List[Tuple[str, str, str]] = []
        self.netrc_written_origins: Dict[str, List] = {}
        entries = self._netrc_entries()
        if not entries:
            return None
        rendered = self._render_entries(entries)
        if not rendered:
            return None
        return "\n\n".join(rendered) + "\n"

    # --- unpushed edits ----------------------------------------------------

    def netrc_unpushed_edits(self, new: Optional[str] = None) -> List[Tuple[str, str]]:
        """(kind, host) of blocks changed, removed or added since the last pull.

        With `new` (what a pull would write now), a block that already equals it
        is not an edit."""
        if not self.netrc_state_path.is_file() or not self.netrc_path.is_file():
            return []
        base = host_tokens(read_text(self.netrc_state_path))
        now = host_tokens(read_text(self.netrc_path))
        upcoming = host_tokens(new) if new is not None else None
        hosts = [*now, *(host for host in base if host not in now)]
        return [
            (_presence_kind(host, now, base), host)
            for host in hosts
            if _is_unpushed(host, now, base, upcoming)
        ]

    def netrc_attention(self) -> List[str]:
        """Unpushed edits and skipped blocks, read from the state (no Bitwarden)."""
        if not self.current_context() or not self.netrc_item_names():
            return []
        open_items = []
        edits = self.netrc_unpushed_edits()
        if edits:
            hosts = ", ".join(host for _kind, host in edits)
            open_items.append(
                f"~/.netrc: local edits of {hosts} not in Bitwarden (push or discard)"
            )
        try:
            unresolved = json.loads(self.netrc_unresolved_path.read_text())
        except (OSError, ValueError):
            unresolved = []
        for host, item, why in unresolved:
            open_items.append(f"~/.netrc: {host} skipped ({item}): {why}")
        return open_items

    # --- pull --------------------------------------------------------------

    def _choose_for_netrc_edits(self, edits: List[Tuple[str, str]]) -> str:
        labels = {
            PUSH: "push the edits to Bitwarden now (machine env push)",
            DISCARD: "discard the edits (backup kept)",
            SKIP: "skip (leave ~/.netrc unchanged)",
        }
        hosts = ", ".join(host for _kind, host in edits)
        print(f"\n~/.netrc has local edits not in Bitwarden: {hosts}")
        picked = system.choose("Choose", list(labels.values()), labels[SKIP])
        return next(choice for choice, label in labels.items() if label == picked)

    def _write_netrc(self, content: str) -> bool:
        """Write ~/.netrc and the state; True when the file content changed."""
        path = self.netrc_path
        existing = read_text(path) if path.is_file() else None
        write_private(self.netrc_state_path, encode(content))
        write_private(
            self.netrc_origins_path, json.dumps(self.netrc_written_origins).encode()
        )
        if existing is not None and existing != content:
            backup_dir = self.state_dir / "env-backup"
            backup_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
            backup_dir.chmod(0o700)
            digest = hashlib.sha256(encode(existing)).hexdigest()[:16]
            backup = backup_dir / f"netrc.{digest}"
            if not backup.exists():
                write_private(backup, encode(existing))
            log(f"backed up existing {path} to {backup}")
        if existing != content:
            write_private(path, encode(content))
            return True
        if path.stat().st_mode & 0o077:
            path.chmod(0o600)
        return False

    def _report_netrc_unresolved(self) -> None:
        write_private(
            self.netrc_unresolved_path, json.dumps(self.netrc_unresolved).encode()
        )
        for host, item, why in self.netrc_unresolved:
            warn(
                f"~/.netrc: skipped the block for {host} ({item}): {why}; "
                "run: machine attention"
            )

    def _settle_netrc_edits(
        self, generated: str, discard
    ) -> Tuple[Optional[str], List[Tuple[str, str]]]:
        """(content to write, local edits that stay); a push may change the content."""
        ask = system.is_tty() and not getattr(self, "unattended", False)
        edits = (
            [] if self.netrc_path in discard else self.netrc_unpushed_edits(generated)
        )
        if not edits:
            return generated, []
        choice = self._choose_for_netrc_edits(edits) if ask else SKIP
        if choice == DISCARD:
            return generated, []
        if choice != PUSH:
            return generated, edits
        result = self.push_netrc_file(generated, self.netrc_item_names()[0])
        if result in (PUSHED, NOTHING_TO_PUSH):
            return self.netrc_generated(), []
        return generated, edits

    def _write_pulled_netrc(self, generated: str) -> None:
        if self._write_netrc(generated):
            count = len(self.netrc_written_origins)
            log(f"wrote ~/.netrc from {count} Bitwarden host block(s)")
        if any(
            key.split("#")[0].lower() == "github.com"
            for key in self.netrc_written_origins
        ):
            warn(
                "~/.netrc has a block for github.com: curl then sends these "
                "credentials up front, so git credential helpers do not run "
                "for it (see docs/git.md)"
            )

    def sync_netrc(self, interactive: bool = False, discard=()) -> int:
        """The ~/.netrc part of `machine env pull`; Bitwarden is unlocked."""
        if not self.current_context():
            return 0
        generated = self.netrc_generated()
        if generated is None:
            # No item or no block to write leaves the file alone; a failure to list
            # items leaves the last report of skipped blocks alone too.
            if not self.netrc_listing_failed:
                self._report_netrc_unresolved()
            return 0
        generated, held = self._settle_netrc_edits(generated, discard)
        if generated is None:
            return 1
        if held:
            hosts = ", ".join(host for _kind, host in held)
            warn(
                f"~/.netrc: local edits of {hosts} are not in Bitwarden; left "
                "unchanged; run: machine env push (or machine attention)"
            )
        else:
            self._write_pulled_netrc(generated)
        self._report_netrc_unresolved()
        return 0

    # --- push --------------------------------------------------------------

    def _netrc_sides(self, default_item: str, new: str) -> NetrcSides:
        return NetrcSides(
            default_item,
            keyed_blocks(read_text(self.netrc_state_path)),
            keyed_blocks(read_text(self.netrc_path)),
            host_tokens(new),
            self._netrc_origins(),
        )

    def _netrc_edit(
        self, sides: NetrcSides, host: str, items: Dict[str, Optional[dict]]
    ) -> Optional[NetrcEdit]:
        """The edit of one block; None when the block is unchanged or needs none."""
        mine, before = sides.local.get(host), sides.state.get(host)
        mine_t, before_t = _block_tokens(mine), _block_tokens(before)
        now_t = sides.upcoming.get(host)
        if mine_t == before_t:
            return None
        conflict = now_t != before_t
        if conflict and mine_t == now_t:
            return None
        kind = edit_kind(mine, before, now_t)
        edit = NetrcEdit(kind, host, sides.default_item, mine, conflict)
        nth = 0
        origin = sides.origins.get(host)
        if origin:
            edit.item, nth = origin
        _attach_template(edit, self._item_cached(items, edit.item), nth, before)
        if kind == CHANGE:
            self._align_netrc_edit(edit, before)
        return edit

    def _netrc_edits(
        self, new: str, default_item: str
    ) -> Tuple[List[NetrcEdit], Dict[str, Optional[dict]]]:
        sides = self._netrc_sides(default_item, new)
        items: Dict[str, Optional[dict]] = {}
        edits = []
        for host in [*sides.local, *(h for h in sides.state if h not in sides.local)]:
            edit = self._netrc_edit(sides, host, items)
            if edit is not None:
                edits.append(edit)
        return edits, items

    @staticmethod
    def _align_netrc_edit(edit: NetrcEdit, before: Optional[Block]) -> None:
        """Map the changed tokens to the item's literals and references."""
        if not edit.template or not before:
            edit.rewrite = True
            return
        template, last, local = (
            edit.template.tokens(),
            before.tokens(),
            edit.local.tokens(),
        )
        if not len(template) == len(last) == len(local):
            edit.rewrite = True
            return
        for index, value in enumerate(local):
            if value == last[index]:
                continue
            reference = (
                parse_reference(template[index])
                if template[index].startswith("{{bw:")
                else None
            )
            if reference and not value.startswith("{{bw:"):
                edit.writes.append((*reference, value))
            else:
                edit.literal[index] = value

    @staticmethod
    def _netrc_edit_headline(edit: NetrcEdit) -> str:
        if edit.kind == REMOVE:
            return f"remove  {edit.host}"
        if edit.writes:
            targets = ", ".join(f'{t} of "{n}"' for n, t, _v in edit.writes)
            return f"{edit.kind:<7} {edit.host}: new {targets}"
        if edit.rewrite and edit.kind == CHANGE:
            return f"{edit.kind:<7} {edit.host} (block rewritten as written locally)"
        return f"{edit.kind:<7} {edit.host}"

    def _describe_netrc_edit(self, edit: NetrcEdit) -> str:
        text = self._netrc_edit_headline(edit)
        references = [
            token
            for token in (edit.local.tokens() if edit.local else [])
            if token.startswith("{{bw:")
        ]
        if references:
            text += f" = {' '.join(references)}"
        conflict = " (changed in Bitwarden too)" if edit.conflict else ""
        return f"  {text}  [{edit.item}]{conflict}"

    def _reference_problems_of(self, edit: NetrcEdit) -> List[str]:
        problems = []
        for reference in _edit_references(edit):
            if not reference:
                problems.append(f"{edit.host}: malformed reference")
                continue
            try:
                self._netrc_value(*reference)
            except Unresolved as error:
                problems.append(f"{edit.host}: {error}")
            except ListingFailed:
                problems.append(f"{edit.host}: cannot list Bitwarden items")
        return problems

    def _edit_problems(self, edit: NetrcEdit) -> List[str]:
        problems = []
        if edit.problem:
            problems.append(f"{edit.host}: {edit.problem}")
        if _has_unsafe_value(edit):
            problems.append(
                f"{edit.host}: a new value has a quote or a backslash and "
                "cannot be written unchanged into a netrc"
            )
        return problems + self._reference_problems_of(edit)

    def _netrc_problems(self, edits: List[NetrcEdit]) -> List[str]:
        problems = []
        for edit in edits:
            problems += self._edit_problems(edit)
        return problems

    def _apply_netrc_edits(
        self, edits: List[NetrcEdit], items: Dict[str, Optional[dict]]
    ) -> bool:
        writes = NetrcWrites()
        for edit in edits:
            for name, target, value in edit.writes:
                if not self._push_to_referenced(
                    writes.changed, (name, target), value, edit.host
                ):
                    return False
            _stage_edit(edit, items.get(edit.item), writes)
        for item_id, operations in writes.spans.items():
            _splice_notes(writes.changed[item_id], operations)
        ok = all(self.bw_edit_item(item) for item in writes.changed.values())
        for item_name, lines in writes.added.items():
            ok = self._append_notes_block(item_name, lines, strip_end=True) and ok
        return ok

    def push_netrc_file(self, new: str, item_name: str) -> str:
        """Write the local edits of ~/.netrc to Bitwarden after confirmation.

        `new` is what a pull would write now; Bitwarden must be unlocked."""
        if not self.netrc_state_path.is_file():
            warn("~/.netrc has no pulled state yet; run: machine env pull")
            return FAILED
        edits, items = self._netrc_edits(new, item_name)
        if not edits:
            log("~/.netrc: nothing to push")
            return NOTHING_TO_PUSH
        steps = PushSteps(
            "~/.netrc",
            self._describe_netrc_edit,
            _push_question,
            self._netrc_problems,
            lambda kept: self._apply_netrc_edits(kept, items),
        )
        return push_edits(edits, steps)

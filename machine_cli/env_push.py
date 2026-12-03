"""`machine env push`: local edits of ~/.env and ~/.env.host -> Bitwarden items."""

# aihealth: disable=primitive_obsession -- env lines, keys and item names are plain strings and dicts
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Optional, Set, Tuple

from . import system
from .core import log, warn
from .env_parse import (
    ASSIGNMENT,
    assignment_parts,
    is_sourced,
    item_lines,
    line_value,
    parse_env_file,
    parse_reference,
    same_line,
)
from .env_decisions import DECLINED, FAILED, NOTHING_TO_PUSH
from .bw_push import (
    ADD,
    CHANGE,
    REMOVE as REMOVE_KEY,
    BwPushMixin,
    edit_kind,
    PushSteps,
    push_edits,
    push_question,
)


@dataclass
class Edit:
    kind: str  # ADD, CHANGE or REMOVE_KEY
    key: str
    item: str  # the env item that sets the key, or gets it
    line: Optional[str]  # the local line; None for a removal
    conflict: bool = False  # Bitwarden changed the key to another value since the pull
    reference: Optional[Tuple[str, str]] = None  # the line is a new reference
    # the item sets the key from this reference
    target: Optional[Tuple[str, str]] = None
    problem: str = ""  # why the edit cannot be written


@dataclass
class EnvSides:
    """One env file seen from the last pull, from now and from the next pull."""

    item_name: str  # the item that gets keys no item sets yet
    local: Dict[str, str]  # key -> line in the file now
    base: Dict[str, str]  # key -> line as the last pull wrote it
    upcoming: Dict[str, str]  # key -> line a pull would write now
    sections: Dict[str, Optional[str]]  # key -> item that a pull would use
    carried: Set[str]  # keys of the local-only section


def _sets_key(line: str, key: str) -> bool:
    if line.lstrip().startswith("#"):
        return False
    match = ASSIGNMENT.match(line)
    return bool(match) and match.group(1) == key


def key_place(item: dict, key: str) -> Tuple[Optional[int], List[int]]:
    """(custom field index, note line indices) that set `key` in an env item."""
    place = next(
        (
            index
            for index, f in enumerate(item.get("fields") or [])
            if (f.get("name") or "").strip() == key
        ),
        None,
    )
    notes = (item.get("notes") or "").replace("\r\n", "\n").split("\n")
    lines = [index for index, line in enumerate(notes) if _sets_key(line, key)]
    return place, lines


def raw_value(item: dict, key: str) -> Optional[str]:
    """The value an env item sets for `key` before resolving (custom fields win)."""
    place, lines = key_place(item, key)
    if place is not None:
        return str(item["fields"][place].get("value") or "")
    if lines:
        notes = (item.get("notes") or "").replace("\r\n", "\n").split("\n")
        return assignment_parts(notes[lines[-1]])[2]
    return None


@dataclass
class EnvWrites:
    """What pushing the edits changes: items to edit and lines to add to items."""

    sourced: bool  # the file is meant to be sourced by a shell
    changed: Dict[str, dict] = field(default_factory=dict)
    added: Dict[str, List[str]] = field(default_factory=dict)


@dataclass
class PushTargets:
    """The env file and the netrc item of one push, and what can be pushed."""

    path: Path
    item_name: str
    netrc_item: str
    env_ready: bool  # the env file exists and has a pulled state
    netrc_ready: bool  # ~/.netrc exists and has a pulled state


def _owning_item(section: Optional[str], item_name: str) -> str:
    return section if section and section.startswith("env/") else item_name


def _fill_from_item(edit: Edit, raw_item: Optional[dict]) -> None:
    """The problem or the reference target the item gives to an edit."""
    if edit.kind != ADD and raw_item is None:
        edit.problem = f"Bitwarden {edit.item} not found or not unique"
    wants_target = edit.kind == CHANGE and not edit.reference
    if wants_target and raw_item:
        raw = raw_value(raw_item, edit.key)
        edit.target = parse_reference(raw) if raw is not None else None


def _edit_item_notes(item: dict, edit: Edit, sourced: bool) -> None:
    """Set, change or remove the key of an env item in custom fields or notes."""
    place, lines = key_place(item, edit.key)
    notes = (item.get("notes") or "").replace("\r\n", "\n").split("\n")
    if edit.kind == REMOVE_KEY:
        if place is not None:
            del item["fields"][place]
        notes = [line for i, line in enumerate(notes) if i not in lines]
    elif place is not None:
        item["fields"][place]["value"] = line_value(edit.line, sourced)
    elif lines:
        notes[lines[-1]] = edit.line
    else:
        notes.append(edit.line)
    item["notes"] = "\n".join(notes)


def _adds_key(edit: Edit, item: Optional[dict]) -> bool:
    """The key goes into the item as a new line: no item, or a new key in it."""
    if item is None:
        return True
    return edit.kind == ADD and key_place(item, edit.key) == (None, [])


def _apply_to_item(edit: Edit, item: Optional[dict], writes: EnvWrites) -> None:
    if _adds_key(edit, item):
        writes.added.setdefault(edit.item, []).append(edit.line)
        return
    item = writes.changed.get(item["id"], item)
    _edit_item_notes(item, edit, writes.sourced)
    writes.changed[item["id"]] = item


def _push_question(edit: Edit) -> Optional[str]:
    return push_question(edit, edit.key, "value")


def _push_outcome(result: str, path: Path) -> Tuple[bool, Optional[Path]]:
    """(failed, path to pull again) after a push."""
    if result == FAILED:
        return True, None
    return False, None if result == DECLINED else path


class EnvPushMixin(BwPushMixin):
    def _env_sides(self, path: Path, item_name: str, new: str) -> EnvSides:
        state = parse_env_file(self.env_state_path(path).read_text())
        base = item_lines(state)
        current = parse_env_file(path.read_text(encoding="utf-8"))
        upcoming_parsed = parse_env_file(new)
        return EnvSides(
            item_name=item_name,
            local={key: line for key, line, _section in current.assignments},
            base=base,
            upcoming=item_lines(upcoming_parsed),
            sections={key: sect for key, _line, sect in upcoming_parsed.assignments},
            # Keys carried in the local-only section stay with the pull's own choices.
            carried=state.keys() - set(base),
        )

    def _env_edit(
        self, sides: EnvSides, key: str, items: Dict[str, Optional[dict]]
    ) -> Optional[Edit]:
        """The edit of one key; None when the key is unchanged or needs none."""
        mine, before, now = (
            sides.local.get(key),
            sides.base.get(key),
            sides.upcoming.get(key),
        )
        if key in sides.carried or same_line(mine, before):
            return None
        conflict = not same_line(now, before)
        if conflict and same_line(mine, now):
            return None
        section = sides.sections.get(key) if now is not None else None
        item = _owning_item(section, sides.item_name)
        edit = Edit(edit_kind(mine, before, now), key, item, mine, conflict)
        if mine is not None:
            edit.reference = parse_reference(assignment_parts(mine)[2])
        _fill_from_item(edit, self._item_cached(items, item))
        return edit

    def _env_edits(
        self, path: Path, item_name: str, new: str
    ) -> Tuple[List[Edit], Dict[str, Optional[dict]]]:
        """The keys the file adds, changes or removes relative to the last pull."""
        sides = self._env_sides(path, item_name, new)
        items: Dict[str, Optional[dict]] = {}
        edits = []
        for key in [
            *sides.local,
            *(key for key in sides.base if key not in sides.local),
        ]:
            edit = self._env_edit(sides, key, items)
            if edit is not None:
                edits.append(edit)
        return edits, items

    def _describe_edit(self, edit: Edit) -> str:
        if edit.kind == REMOVE_KEY:
            text = f"remove  {edit.key}"
        elif edit.reference:
            name, target = edit.reference
            text = f"{edit.kind:<7} {edit.key} = {{{{bw:{name}/{target}}}}}"
        elif edit.target:
            name, target = edit.target
            text = f'{edit.kind:<7} {edit.key}: new {target} of Bitwarden "{name}"'
        else:
            text = f"{edit.kind:<7} {edit.key}"
        conflict = " (changed in Bitwarden too)" if edit.conflict else ""
        return f"  {text}  [{edit.item}]{conflict}"

    def _reference_problems(self, edits: List[Edit]) -> List[str]:
        problems = []
        for edit in edits:
            if edit.problem:
                problems.append(f"{edit.key}: {edit.problem}")
            reference = edit.reference or edit.target
            if not reference:
                continue
            name, target = reference
            value, why = self.resolve_reference(name, target)
            if value is None:
                problems.append(f'{edit.key}: Bitwarden "{name}" ({target}): {why}')
        return problems

    def _apply_env_edits(
        self, path: Path, edits: List[Edit], items: Dict[str, Optional[dict]]
    ) -> bool:
        writes = EnvWrites(is_sourced(path.read_text(encoding="utf-8")))
        for edit in edits:
            if edit.target:
                value = line_value(edit.line, writes.sourced)
                if not self._push_to_referenced(
                    writes.changed, edit.target, value, edit.key
                ):
                    return False
                continue
            _apply_to_item(edit, items.get(edit.item), writes)
        ok = all(self.bw_edit_item(item) for item in writes.changed.values())
        for item_name, lines in writes.added.items():
            ok = self._add_to_bitwarden(item_name, lines) and ok
        return ok

    def push_env_file(self, path: Path, item_name: str, new: str) -> str:
        """Write the local edits of one env file to Bitwarden after confirmation.

        `new` is the content a pull would write now; Bitwarden must be unlocked."""
        if not self.env_state_path(path).is_file():
            warn(f"{self.display(path)} has no pulled state yet; run: machine env pull")
            return FAILED
        if parse_env_file(path.read_text(encoding="utf-8")).shell_code:
            warn(f"{self.display(path)} contains shell code; machine cannot push it")
            return FAILED
        edits, items = self._env_edits(path, item_name, new)
        if not edits:
            log(f"{self.display(path)}: nothing to push")
            return NOTHING_TO_PUSH
        steps = PushSteps(
            self.display(path),
            self._describe_edit,
            _push_question,
            self._reference_problems,
            lambda kept: self._apply_env_edits(path, kept, items),
        )
        return push_edits(edits, steps)

    def _warn_nothing_ready(self, path: Path) -> None:
        if not path.is_file():
            warn(f"{self.display(path)} does not exist; nothing to push")
        else:
            warn(f"{self.display(path)} has no pulled state yet; run: machine env pull")
        if self.netrc_path.is_file():
            warn("~/.netrc has no pulled state yet; run: machine env pull")

    def _push_env_part(self, path: Path, item_name: str) -> Tuple[bool, Optional[Path]]:
        generated, _got = self._env_generated(self.env_item_names())
        result = self.push_env_file(path, item_name, self.render_env(generated[path]))
        return _push_outcome(result, path)

    def _push_netrc_part(self, netrc_item: str) -> Tuple[bool, Optional[Path]]:
        new = self.netrc_generated()
        if new is None:
            warn("~/.netrc not pushed: Bitwarden netrc items unavailable")
            return True, None
        return _push_outcome(self.push_netrc_file(new, netrc_item), self.netrc_path)

    def _push_targets(self, host: bool) -> PushTargets:
        files = list(self.env_files().items())
        path, item_name = files[-1] if host else files[0]
        netrc_item = self.netrc_item_names()[-1 if host else 0]
        return PushTargets(
            path,
            item_name,
            netrc_item,
            env_ready=path.is_file() and self.env_state_path(path).is_file(),
            netrc_ready=self.netrc_path.is_file() and self.netrc_state_path.is_file(),
        )

    def _ready_to_ask(self) -> bool:
        if not system.is_tty() or getattr(self, "unattended", False):
            warn("machine env push asks before writing; run it in a terminal")
            return False
        return bool(self.require_bitwarden() and self.unlock_bitwarden())

    def _push_outcomes(self, targets: PushTargets) -> List[Tuple[bool, Optional[Path]]]:
        outcomes = []
        if targets.env_ready:
            outcomes.append(self._push_env_part(targets.path, targets.item_name))
        if targets.netrc_ready:
            outcomes.append(self._push_netrc_part(targets.netrc_item))
        return outcomes

    def _pull_after_push(self, outcomes: List[Tuple[bool, Optional[Path]]]) -> int:
        failed = any(failed for failed, _pulled in outcomes)
        discard = {pulled for _failed, pulled in outcomes if pulled}
        if failed or not discard:
            return 1 if failed else 0
        return self.cmd_env_pull(interactive=True, discard=discard)

    def cmd_env_push(self, host: bool = False) -> int:
        if not self.current_context():
            log("no context (container): no env files to push")
            return 0
        targets = self._push_targets(host)
        if not targets.env_ready and not targets.netrc_ready:
            self._warn_nothing_ready(targets.path)
            return 1
        if not self._ready_to_ask():
            return 1
        system.run(["bw", "sync"], capture=True)
        return self._pull_after_push(self._push_outcomes(targets))

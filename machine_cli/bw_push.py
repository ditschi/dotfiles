"""Steps `machine env push` shares for env files and ~/.netrc."""

# aihealth: disable=primitive_obsession -- item names, lines and Bitwarden items are plain strings and dicts
from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Any, Callable, Dict, List, Optional, Tuple

from . import system
from .core import log, warn
from .env_decisions import DECLINED, FAILED, NOTHING_TO_PUSH, PUSHED

ADD = "add"
CHANGE = "change"
REMOVE = "remove"


def edit_kind(mine: Any, before: Any, now: Any) -> str:
    """REMOVE without a local entry, ADD for a new one, else CHANGE."""
    if mine is None:
        return REMOVE
    if before is None and now is None:
        return ADD
    return CHANGE


def push_question(edit: Any, subject: str, noun: str) -> Optional[str]:
    """What to ask before a removal or an overwrite; None when no question is due."""
    if edit.kind == REMOVE:
        too = " (it was changed there too)" if edit.conflict else ""
        return f"Remove {subject} from Bitwarden {edit.item}?{too}"
    if edit.conflict:
        return (
            f"{subject} was changed in Bitwarden {edit.item} too; "
            f"overwrite it with the local {noun}?"
        )
    return None


@dataclass
class PushSteps:
    """What differs between the pushes of env files and ~/.netrc."""

    label: str  # the file as shown to the user
    describe: Callable[[Any], str]
    question: Callable[[Any], Optional[str]]
    problems: Callable[[List[Any]], List[str]]
    apply: Callable[[List[Any]], bool]


def _kept_edits(edits: List[Any], question: Callable[[Any], Optional[str]]) -> List:
    kept = []
    for edit in edits:
        asked = question(edit)
        if asked is None or system.prompt_yes_no(asked, False):
            kept.append(edit)
    return kept


def push_edits(edits: List[Any], steps: PushSteps) -> str:
    """Show, confirm and write the edits of one file; the result of the push."""
    print(f"\n{steps.label} -> Bitwarden:")
    for edit in edits:
        print(steps.describe(edit))
    kept = _kept_edits(edits, steps.question)
    if not kept:
        log("nothing left to push")
        return NOTHING_TO_PUSH
    problems = steps.problems(kept)
    if problems:
        warn("nothing pushed; these changes cannot be written:")
        for problem in problems:
            print(f"  {problem}")
        return FAILED
    if not system.prompt_yes_no(f"Write {len(kept)} change(s) to Bitwarden?", True):
        log("nothing pushed")
        return DECLINED
    if not steps.apply(kept):
        warn("could not write every change to Bitwarden; see the messages above")
        return FAILED
    log(f"pushed {len(kept)} change(s) from {steps.label} to Bitwarden")
    return PUSHED


def store_value(item: dict, target: str, value: str) -> None:
    """Set the login field or custom field a reference points to."""
    if target in ("password", "username"):
        item.setdefault("login", {})[target] = value
        return
    field_name = target.removeprefix("field:")
    for f in item.get("fields") or []:
        if f.get("name") == field_name:
            f["value"] = value


class BwPushMixin:
    def _item_cached(self, cache: Dict[str, Optional[dict]], name: str):
        """The item with exactly this name; None when missing or not unique."""
        if name not in cache:
            found = self.bw_items_named(name) or []
            cache[name] = found[0] if len(found) == 1 else None
            if len(found) > 1:
                warn(f"{len(found)} Bitwarden items are named {name}")
        return cache[name]

    def _push_to_referenced(
        self,
        changed: Dict[str, dict],
        reference: Tuple[str, str],
        value: str,
        subject: str,
    ) -> bool:
        """Set `value` in the item `reference` names; False when it is not unique."""
        name, target = reference
        found = self._referenced_items(name) or []
        if len(found) != 1:
            warn(f'Bitwarden "{name}" is not unique; {subject} not pushed')
            return False
        referenced = changed.get(found[0]["id"], found[0])
        store_value(referenced, target, value)
        changed[referenced["id"]] = referenced
        return True

    def _append_notes_block(
        self, item_name: str, lines: List[str], strip_end: bool = False
    ) -> bool:
        """Append lines as a dated block to the notes of an item (created if new)."""
        if system.run(["bw", "sync"], capture=True, check=False).returncode != 0:
            return False
        block = "\n".join(
            [
                f"# added from {system.hostname_short()} on {time.strftime('%Y-%m-%d')}",
                *lines,
            ]
        )
        if strip_end:
            block = block.rstrip("\n")
        found = self.bw_items_named(item_name)
        if found is None or len(found) > 1:
            return False
        if not found:
            created = self.bw_create_item(
                {
                    "type": 2,
                    "name": item_name,
                    "notes": block,
                    "secureNote": {"type": 0},
                }
            )
            return created is not None
        item = found[0]
        notes = (item.get("notes") or "").rstrip("\n")
        item["notes"] = f"{notes}\n\n{block}" if notes else block
        return self.bw_edit_item(item)

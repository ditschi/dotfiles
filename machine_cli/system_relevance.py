"""Which changed files apply to this host's Ansible run (decided without root)."""

# aihealth: disable=primitive_obsession -- repository paths, feature names and conditions are plain strings and dicts

from __future__ import annotations

import re
from pathlib import Path
from typing import Iterable, Iterator, Sequence

import yaml

from . import features as feature_table

FEATURE_RE = re.compile(r"""^'([\w-]+)' in machine_features$""")
FEATURE_TABLE_PATH = "ansible/group_vars/all/features.yml"
# Keys of the feature table that only the machine CLI reads.
CLI_ONLY_FEATURE_KEYS = ("help", "groups")


def _drop_cli_only_keys(table: object) -> None:
    """Remove the keys only the CLI reads from every row of the feature table."""
    if not isinstance(table, dict):
        return
    for row in (r for r in table.values() if isinstance(r, dict)):
        for key in CLI_ONLY_FEATURE_KEYS:
            row.pop(key, None)


def ansible_view_of_feature_table(text: str) -> object:
    """The feature table as Ansible sees it: without the keys only the CLI reads.

    Unreadable text yields itself, so that it never compares equal to a valid table."""
    try:
        data = yaml.safe_load(text)
    except yaml.YAMLError:
        return text
    _drop_cli_only_keys(data.get("feature_table") if isinstance(data, dict) else None)
    return data


def _condition_holds(condition: object, features: Sequence[str]) -> bool:
    """False only when the condition is understood and false; unknown conditions hold.

    `features` are the host's features the table allows (Ansible's machine_features)."""
    if not isinstance(condition, str):
        return True
    if match := FEATURE_RE.match(condition.strip()):
        return match.group(1) in features
    return True


def _playbook_plays(playbook: Path) -> object:
    """The parsed plays of a playbook; nothing for an unreadable one."""
    try:
        return yaml.safe_load(playbook.read_text(encoding="utf-8")) or []
    except (OSError, yaml.YAMLError):
        return []


def _role_entries(plays: object) -> Iterator[object]:
    """Every entry of every play's `roles` list."""
    for play in plays if isinstance(plays, list) else []:
        roles = play.get("roles", []) if isinstance(play, dict) else []
        yield from roles or []


def _role_use(entry: object) -> tuple[str, list[object]] | None:
    """(role name, its `when` conditions) of one `roles` entry, None if it names no role."""
    if isinstance(entry, str):
        return entry, []
    if not isinstance(entry, dict):
        return None
    name = entry.get("role") or entry.get("name")
    when = entry.get("when", [])
    conditions = when if isinstance(when, list) else [when]
    return (str(name), conditions) if name else None


def role_conditions(ansible_dir: Path) -> dict[str, list[list[object]]]:
    """role name -> one list of `when` conditions per place the role is used."""
    uses: dict[str, list[list[object]]] = {}
    for playbook in sorted(ansible_dir.glob("*.yml")):
        if playbook.name.startswith("dump_"):
            continue
        for entry in _role_entries(_playbook_plays(playbook)):
            if (use := _role_use(entry)) is not None:
                uses.setdefault(use[0], []).append(use[1])
    return uses


def _is_not_run_by_ansible(rel: str) -> bool:
    """Inventory, documentation and dump helpers never change a run."""
    if rel.startswith("inventory/"):
        return True
    name = rel.rsplit("/", 1)[-1]
    return name.endswith(".md") or name.startswith("dump_")


def _role_applies(
    rel: str, uses: dict[str, list[list[object]]], features: Sequence[str]
) -> bool:
    """Whether the role the file `rel` (under roles/) belongs to is used with true conditions."""
    parts = rel.split("/")
    role = parts[1] if len(parts) > 2 else ""
    places = uses.get(role)
    if not places:
        return True  # a role no playbook names cannot be evaluated: count it
    return any(
        all(_condition_holds(c, features) for c in conditions) for conditions in places
    )


def is_relevant_path(
    path: str,
    *,
    uses: dict[str, list[list[object]]],
    features: Sequence[str],
    own_host_config: str,
) -> bool:
    if path == own_host_config:
        return True
    if not path.startswith("ansible/"):
        return False
    rel = path.removeprefix("ansible/")
    if _is_not_run_by_ansible(rel):
        return False
    if rel.startswith("roles/"):
        return _role_applies(rel, uses, features)
    return True  # playbooks, tasks/, group_vars/, requirements, cfg


def relevant_system_paths(
    paths: Iterable[str],
    *,
    ansible_dir: Path,
    features: Sequence[str],
    context: str,
    device: str,
    own_host_config: str,
) -> list[str]:
    uses = role_conditions(ansible_dir)
    allowed, _ = feature_table.split(features, context, device)
    return sorted(
        p
        for p in set(paths)
        if is_relevant_path(
            p, uses=uses, features=allowed, own_host_config=own_host_config
        )
    )

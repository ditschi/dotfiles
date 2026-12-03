"""Pure helper for `machine update`: classify incoming changes into steps."""

from __future__ import annotations

import re
from typing import Iterable

# Tool fragments live in the mise configuration of a group; the lockfile in the core group.
TOOL_PATH = re.compile(r"^home/[^/]+/\.config/mise/")


def classify_paths(changes: Iterable[tuple[str, str]]) -> list[str]:
    """Steps needed for incoming (git status letter, repo-relative path) pairs.

    Files in $HOME are symlinks into the checkout, so changed content of an existing
    home file is live after the pull; the dotfile apply must run for added, removed or
    replaced files and for the group list (the repository `mise.toml`); a changed tool
    fragment or lockfile needs the tool install.
    """
    steps: set[str] = set()
    for status, path in changes:
        steps.update(_steps_for(status, path))
    return sorted(steps)


def _home_steps(status: str, path: str) -> list[str]:
    parts = path.removeprefix("home/").split("/", 1)
    name = parts[1] if len(parts) == 2 else parts[0]
    steps = []
    if status != "M":
        steps.append("dotfiles")
    if not name.startswith(".local/"):
        steps.append("shell")
    return steps


def _steps_for(status: str, path: str) -> list[str]:
    """Steps one changed path needs."""
    if path == "mise.toml":
        return ["dotfiles"]
    if TOOL_PATH.match(path):
        return ["tools"]
    if path.startswith("home/"):
        return _home_steps(status, path)
    if path.startswith("ansible/"):
        return ["system"]
    if path.startswith("machine/hosts/"):
        return ["host-config"]
    return []

"""`machine env pull`: what to do with local-only keys and unpushed edits, and the plan of a pull."""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Tuple

from . import system
from .core import log, write_private
from .env_parse import LocalOnly

TO_BITWARDEN = "bitwarden"
KEEP_LOCALLY = "local"
REMOVE = "remove"
SKIP = "skip"
PUSH = "push"
DISCARD = "discard"
# Results of pushing one env file (machine env push).
PUSHED = "pushed"
NOTHING_TO_PUSH = "nothing"
DECLINED = "declined"
FAILED = "failed"


@dataclass
class PullPlan:
    """One `machine env pull`: what is generated, what stays, and what was decided."""

    generated: Dict[Path, str]
    got: int  # Bitwarden items that gave content
    held: Dict[Path, List[str]]  # files whose unpushed local edits stay
    reports: List[LocalOnly]
    carry: Dict[Path, List[str]] = field(default_factory=dict)  # kept local-only
    unchanged: List[LocalOnly] = field(default_factory=list)  # shell code, left as is
    to_bitwarden: Dict[str, List[Tuple[Path, str, List[str]]]] = field(
        default_factory=dict
    )

    @property
    def skipped(self) -> set:
        """Files that are not written (shell code left unchanged, or edits held)."""
        return {report.path for report in self.unchanged} | set(self.held)

    @property
    def removed(self) -> Dict[Path, Dict[str, str]]:
        """Path -> keys deleted in Bitwarden since the last pull, for written files."""
        skipped = self.skipped
        return {
            report.path: report.removed
            for report in self.reports
            if report.removed and report.path not in skipped
        }


class EnvDecisionsMixin:
    def _choose_for_key(self, report: LocalOnly, key: str) -> str:
        labels = {
            TO_BITWARDEN: f"add to Bitwarden {report.item}",
            KEEP_LOCALLY: "keep locally (~/.env.local)",
            REMOVE: "remove",
            SKIP: "skip (decide later)",
        }
        origin = (
            f" (was in {report.was_in[key]}; deleted there?)"
            if key in report.was_in
            else ""
        )
        print(
            f"\n{self.display(report.path)}: {key} is not set by Bitwarden "
            f"or ~/.env.local{origin}"
        )
        picked = system.choose("Choose", list(labels.values()), labels[SKIP])
        return next(choice for choice, label in labels.items() if label == picked)

    def _choose_for_shell_code(self, report: LocalOnly) -> str:
        labels = {
            KEEP_LOCALLY: "keep locally (append these lines to ~/.env.local)",
            REMOVE: "remove",
            SKIP: f"skip (leave {self.display(report.path)} unchanged)",
        }
        print(
            f"\n{self.display(report.path)} contains shell code that machine cannot sync:"
        )
        for line in report.shell_code:
            print(f"  {line}")
        picked = system.choose("Choose", list(labels.values()), labels[SKIP])
        return next(choice for choice, label in labels.items() if label == picked)

    def _keep_locally(self, path: Path, lines: List[str]) -> None:
        overlay = self.home / ".env.local"
        current = overlay.read_bytes() if overlay.is_file() else b""
        if current and not current.endswith(b"\n"):
            current += b"\n"
        block = "\n".join(
            [f"# kept from {self.display(path)} on {time.strftime('%Y-%m-%d')}", *lines]
        )
        write_private(overlay, current + (block + "\n").encode())
        log(f"kept {len(lines)} line(s) from {self.display(path)} in ~/.env.local")

    def _choose_for_edits(self, path: Path, keys: List[str]) -> str:
        labels = {
            PUSH: "push the edits to Bitwarden now (machine env push)",
            DISCARD: "discard the edits (backup kept)",
            SKIP: f"skip (leave {self.display(path)} unchanged)",
        }
        print(
            f"\n{self.display(path)} has local edits not in Bitwarden: {', '.join(keys)}"
        )
        picked = system.choose("Choose", list(labels.values()), labels[SKIP])
        return next(choice for choice, label in labels.items() if label == picked)

    def _decide_local_only(self, plan: "PullPlan", ask: bool) -> None:
        """Ask (or skip) what to do with each local-only key and shell code."""
        for report in plan.reports:
            if report.shell_code:
                self._decide_shell_code(plan, report, ask)
            else:
                self._decide_keys(plan, report, ask)

    def _decide_shell_code(
        self, plan: "PullPlan", report: LocalOnly, ask: bool
    ) -> None:
        choice = self._choose_for_shell_code(report) if ask else SKIP
        if choice == SKIP:
            plan.unchanged.append(report)
        elif choice == KEEP_LOCALLY:
            self._keep_locally(report.path, report.keep_lines)

    def _decide_keys(self, plan: "PullPlan", report: LocalOnly, ask: bool) -> None:
        for key, lines in report.keys.items():
            choice = self._choose_for_key(report, key) if ask else SKIP
            if choice == SKIP:
                origin = (
                    [f"# was in {report.was_in[key]}"] if key in report.was_in else []
                )
                plan.carry.setdefault(report.path, []).extend([*origin, *lines])
            elif choice == KEEP_LOCALLY:
                self._keep_locally(report.path, lines)
            elif choice == TO_BITWARDEN:
                plan.to_bitwarden.setdefault(report.item, []).append(
                    (report.path, key, lines)
                )

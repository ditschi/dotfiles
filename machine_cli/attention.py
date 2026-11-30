"""`machine attention`: list and guide through everything that needs manual action."""

from __future__ import annotations

import types
from dataclasses import dataclass
from typing import Callable, Optional

from . import system
from .monitoring import NOT_ACTIVE


@dataclass
class AttentionItem:
    kind: str
    text: str
    # None: no yes/no question; `resolve` shows the choices or the commands itself.
    question: Optional[str]
    resolve: Callable[[], object]


def _needs_manual_rebase(plan: dict) -> bool:
    """The local commits diverge and a rebase is blocked without a conflict to show."""
    return (
        plan["state"] == "diverged"
        and bool(plan["rebase_blocker"])
        and not plan["conflicts"]
    )


def _show_rebase_hint() -> None:
    print(
        "\nRebase the local commits by hand, then run machine:\n"
        "  git pull --rebase      # resolve conflicts with git mergetool\n"
        "  machine\n"
    )


class AttentionMixin:
    def _run_update(self) -> int:
        return self.cmd_update(types.SimpleNamespace(force=False, system=False))

    def _show_update_failure(self) -> None:
        if self.update_failure_file.is_file():
            print("Output of the failed check:")
            print(self.update_failure_file.read_text(encoding="utf-8").rstrip())

    def _az_login_and_sync(self) -> int:
        if not system.have("az"):
            self.clear_azure_notice()
            return 0
        if system.run(["az", "login"], check=False).returncode:
            return 1
        return self.sync_techuser_passwords(interactive=True)

    def update_item(self) -> Optional[AttentionItem]:
        """The update item from the live plan (no fetch), or None when nothing waits."""
        state = self.read_update_state()
        attention = state["state"] == "attention"
        plan = self.update_plan(fetch=False)
        blocked = self.plan_blocked(plan)
        if not attention and not blocked:
            return None
        system_note = (
            " (the pending system step runs with the update)"
            if self.pending_system_paths(plan["upstream"])
            else ""
        )
        if _needs_manual_rebase(plan):
            return AttentionItem("update", plan["blockers"][0], None, _show_rebase_hint)
        if plan["conflicts"]:
            # `machine update` shows the diff and asks (resolve manually by default).
            return AttentionItem(
                "update", plan["blockers"][0] + system_note, None, self._run_update
            )
        text = state["reason"] or "the last update needs attention"
        if state["failed_revision"] or self.update_failure_file.is_file():
            return AttentionItem(
                "update", text + system_note, None, self._show_failure_and_update
            )
        return AttentionItem(
            "update",
            text + system_note,
            "Run `machine update` now?",
            self._run_update,
        )

    def _show_failure_and_update(self) -> object:
        self._show_update_failure()
        if system.prompt_yes_no("Run `machine update` now?", True):
            return self._run_update()
        return 0

    def stash_items(self) -> list[AttentionItem]:
        items = []
        for ref, sha, message in self.stash_entries():

            def decide(sha: str = sha, ref: str = ref) -> int:
                system.run(
                    ["git", "-C", str(self.repo), "stash", "show", "--stat", sha]
                )
                restore, drop, keep = "restore it", "drop it", "keep it for later"
                choice = system.choose(
                    f"What to do with {ref}", [restore, drop, keep], keep
                )
                if choice == drop:
                    self.stash_drop(sha)
                    print(f"dropped {ref}")
                    return 0
                if choice != restore:
                    return 0
                if self.stash_apply(sha):
                    print(f"restored {ref}")
                    return 0
                print(
                    f"\n{ref} conflicts with the current files; the conflict markers "
                    "are in the files and the entry is kept. Finish by hand:\n"
                    "  git mergetool            # or edit the conflict markers\n"
                    f"  git stash drop {ref}\n"
                )
                return 1

            items.append(
                AttentionItem(
                    "stash",
                    f"local changes put aside in {ref}: {message.partition(': ')[2]}",
                    None,
                    decide,
                )
            )
        return items

    def _run_apply(self) -> int:
        return self.cmd_apply(
            types.SimpleNamespace(limit="", playbook="workstation", no_become=False)
        )

    def monitoring_item(self) -> Optional[AttentionItem]:
        """Telegraf not installed, without output or not running on a monitoring host."""
        problem = self.telegraf_problem()
        if not problem:
            return None
        text = self.telegraf_problem_text(problem)
        if problem != NOT_ACTIVE:
            return AttentionItem(
                "monitoring", text, "Run `machine apply` now?", self._run_apply
            )

        def show_and_restart() -> object:
            # best effort: without the adm/systemd-journal group the journal is empty
            system.run(
                ["journalctl", "-u", "telegraf", "-n", "20", "--no-pager"],
                check=False,
            )
            if system.prompt_yes_no("Restart telegraf now (sudo)?", True):
                return system.run(
                    ["sudo", "systemctl", "restart", "telegraf"], check=False
                ).returncode
            return 0

        return AttentionItem("monitoring", text, None, show_and_restart)

    def attention_items(self) -> list[AttentionItem]:
        update = self.update_item()
        items: list[AttentionItem] = [update] if update else []
        items.extend(self.stash_items())
        items.extend(self._pending_system_items(update))
        items.extend(self._notice_items())
        items.extend(self._env_items())
        for kind, text, question, resolve in self.ssh_attention():
            items.append(AttentionItem(kind, text, question, resolve))
        monitoring = self.monitoring_item()
        if monitoring:
            items.append(monitoring)
        for text in self.homelab_problems():
            items.append(
                AttentionItem(
                    "homelab", text, "Run `machine apply` now?", self._run_apply
                )
            )
        items.extend(self._disk_items())
        items.extend(self._local_override_items())
        return items

    def _pending_system_items(
        self, update: Optional[AttentionItem]
    ) -> list[AttentionItem]:
        pending = self.pending_system_paths("HEAD")
        if not pending or update:
            return []
        text = (
            "system update pending: "
            + ", ".join(pending[:5])
            + (" …" if len(pending) > 5 else "")
        )
        return [
            AttentionItem("system", text, "Run `machine apply` now?", self._run_apply)
        ]

    def _notice_items(self) -> list[AttentionItem]:
        """Items for the notice files of ssh key sync, Bitwarden and Azure."""
        items = []
        if self.ssh_key_attention.is_file():
            items.append(
                AttentionItem(
                    "ssh-key",
                    self.ssh_key_attention.read_text(encoding="utf-8").strip(),
                    "Choose which SSH key wins now (machine ssh sync)?",
                    self.resolve_ssh_key_difference,
                )
            )
        if self.bitwarden_notice_path.is_file():
            items.append(
                AttentionItem(
                    "bitwarden",
                    "Bitwarden session expired or locked; log in again",
                    "Log in now (machine env pull)?",
                    lambda: self.cmd_env_pull(interactive=True),
                )
            )
        if self.azure_notice_path.is_file():
            items.append(
                AttentionItem(
                    "azure",
                    "az login needed or Key Vault unreachable; technical user passwords not synced",
                    "Log in now (az login)?",
                    self._az_login_and_sync,
                )
            )
        return items

    def _env_pull_item(self, kind: str, text: str) -> AttentionItem:
        return AttentionItem(
            kind,
            text,
            "Resolve it now (machine env pull)?",
            lambda: self.cmd_env_pull(interactive=True),
        )

    def _env_items(self) -> list[AttentionItem]:
        items = []
        env = self.env_attention()
        if env:
            items.append(
                self._env_pull_item("env", "local-only env content: " + "; ".join(env))
            )
        synced = self.env_sync_attention()
        if synced:
            items.append(self._env_pull_item("env", "; ".join(synced)))
        netrc = self.netrc_attention()
        if netrc:
            items.append(self._env_pull_item("netrc", "; ".join(netrc)))
        return items

    def _disk_items(self) -> list[AttentionItem]:
        return [
            AttentionItem(
                "disk", low.text(), None, lambda low=low: self.resolve_low_disk(low)
            )
            for low in self.low_disks()
        ]

    def _local_override_items(self) -> list[AttentionItem]:
        local = set(self.local_changes())
        return [
            AttentionItem(
                "local-overrides",
                f"{name} in {path} (conflicting or new local text)",
                "Resolve it now?",
                lambda run=run: run(True),
            )
            for name, path, run, _pending in self.local_resolvers()
            if path in local
        ]

    def cmd_attention(self) -> int:
        items = self.attention_items()
        if not items:
            print("Nothing needs attention.")
            return 0
        print(f"{len(items)} item(s) need attention:")
        for number, item in enumerate(items, 1):
            print(f"  {number}. [{item.kind}] {item.text}")
        if not system.is_tty():
            return 0
        for item in items:
            print(f"\n[{item.kind}] {item.text}")
            if item.question is None or system.prompt_yes_no(item.question, True):
                try:
                    item.resolve()
                except SystemExit:
                    pass  # the command printed why it stopped; the item stays open
        remaining = len(self.attention_items())
        print(
            "\nNothing needs attention."
            if not remaining
            else f"\n{remaining} item(s) still open."
        )
        return 0

"""`machine env`: Bitwarden items -> ~/.env and ~/.env.host."""

# aihealth: disable=primitive_obsession -- Bitwarden item names, env lines and keys are plain strings and dicts

from __future__ import annotations

import hashlib
import json
import re
import shlex
import stat
import time
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from . import system
from .env_decisions import (
    DISCARD,
    NOTHING_TO_PUSH,
    PUSH,
    PUSHED,
    SKIP,
    EnvDecisionsMixin,
    PullPlan,
)
from .env_parse import (
    ASSIGNMENT,
    GENERATED_HEADER,
    LOCAL_ONLY,  # noqa: F401  (re-exported: tests read it here)
    LOCAL_ONLY_HEADER,
    EnvFile,
    LocalOnly,
    REF_TOKEN,
    assignment_parts,
    deleted_in_bitwarden,
    is_sourced,
    item_lines,
    collect_local_only,
    parse_env_file,
    parse_reference,
    reference_value,
    same_line,
    without_keys,
)
from .core import (
    log,
    die,
    warn,
    write_private,
)

SYNTAX_HINT = [
    "# A value may reference another Bitwarden item instead of a copy:",
    "#   KEY={{bw:<item name>/password}}   (or /username, /field:<NAME>)",
    "# Edit this file and run `machine env push` to write changes to Bitwarden.",
]


def _generated_header(selected: List[str]) -> List[str]:
    return [
        GENERATED_HEADER,
        "# local overrides in ~/.env.local (never overwritten)",
        *SYNTAX_HINT,
        "# Bitwarden items (later files/fields win):",
        *(f"# - {name}" for name in selected),
        "",
    ]


def _is_edit(
    now: Dict[str, str], upcoming: Optional[Dict[str, str]], key: str, line: str
) -> bool:
    """The file's `key` differs from the last pull's `line` and from the new content."""
    if same_line(now.get(key), line):
        return False
    return upcoming is None or not same_line(now.get(key), upcoming.get(key))


def _sets_bw_session(body: str) -> bool:
    return any(
        match.group(1) == "BW_SESSION"
        for line in body.splitlines()
        if (match := ASSIGNMENT.match(line))
    )


class EnvPullMixin(EnvDecisionsMixin):
    def display(self, path: Path) -> str:
        if not path.is_relative_to(self.home):
            return str(path)
        return f"~/{path.relative_to(self.home)}"

    def item_to_dotenv(self, item: dict) -> str:
        chunks: List[str] = []
        notes = (item.get("notes") or "").replace("\r\n", "\n").strip("\n")
        if notes.strip():
            chunks.append(notes.rstrip())
        for field_ in item.get("fields") or []:
            name = (field_.get("name") or "").strip()
            value = field_.get("value")
            if not name or value in (None, ""):
                continue
            chunks.append(f"{name}={value}")
        return "\n".join(chunks)

    def bw_get_item_dotenv(self, name: str) -> Optional[str]:
        item = self.bw_get_item_raw(name)
        if not item:
            return None
        return self.item_to_dotenv(item)

    def cmd_env_status(self) -> int:
        if not self.require_bitwarden() or not self.unlock_bitwarden():
            die("Bitwarden is not ready; see the messages above")
        print(f"context: {self.current_context() or '(none)'}")
        print(f"host: {system.hostname_short()}")
        found = missing = 0
        for name in self.env_item_names():
            result = system.run(["bw", "get", "item", name], capture=True, check=False)
            if result.returncode == 0:
                print(f"found   {name}")
                found += 1
            else:
                print(f"missing {name}")
                missing += 1
        print(
            f"found={found} missing={missing} (missing is ok until you create the item)"
        )
        return 0

    def env_files(self) -> Dict[Path, str]:
        """Each generated env file and the Bitwarden item that belongs to it."""
        names = self.env_item_names()
        if not names:
            return {}
        return {self.home / ".env": names[0], self.home / ".env.host": names[-1]}

    def env_attention(self) -> List[str]:
        """What the last sync left unresolved, read from the files (no Bitwarden)."""
        if not self.current_context():
            return []
        open_items = []
        for path, item in self.env_files().items():
            if not path.is_file():
                continue
            parsed = parse_env_file(path.read_text(encoding="utf-8"))
            if parsed.shell_code and not parsed.generated:
                open_items.append(f"{self.display(path)} contains shell code")
            elif parsed.local_only:
                keys = ", ".join(sorted(set(parsed.local_only)))
                open_items.append(
                    f"{self.display(path)}: {keys} not in Bitwarden {item} "
                    "or ~/.env.local"
                )
        return open_items

    def env_sync_attention(self) -> List[str]:
        """Unpushed local edits and unresolved references (no Bitwarden)."""
        if not self.current_context():
            return []
        open_items = []
        for path in self.env_files():
            if not path.is_file():
                continue
            edits = self.env_unpushed_edits(path)
            if edits:
                open_items.append(
                    f"{self.display(path)}: local edits of {', '.join(edits)} "
                    "not in Bitwarden (push or discard)"
                )
        try:
            unresolved = json.loads(self.env_unresolved_path.read_text())
        except (OSError, ValueError):
            unresolved = []
        for path, key, name, why in unresolved:
            open_items.append(
                f'{self.display(Path(path))}: {key} references Bitwarden "{name}" '
                f"({why})"
            )
        return open_items

    def _env_generated(self, names: List[str]) -> Tuple[Dict[Path, str], int]:
        env_path = self.home / ".env"
        host_path = self.home / ".env.host"
        chunks = {
            path: _generated_header(selected)
            for path, selected in (
                (env_path, names[:-1]),
                (host_path, names[-1:]),
            )
        }
        self._env_refs: Dict[str, str] = {}
        self._env_ref_items: Dict[str, Optional[List[dict]]] = {}
        self.env_unresolved: List[Tuple[Path, str, str, str]] = []
        got = 0
        for name in names:
            body = self.bw_get_item_dotenv(name)
            if not body:
                log(f"no Bitwarden item {name} (skip)")
                continue
            if _sets_bw_session(body):
                die(f"BW_SESSION must remain local; remove it from {name}")
            path = host_path if name == names[-1] else env_path
            body = self._resolve_references(path, body)
            chunks[path].extend(["", f"# --- {name} ---", body.rstrip("\n")])
            got += 1
            log(f"env from {name}")
        generated = {
            path: "\n".join(lines).rstrip("\n") + "\n" for path, lines in chunks.items()
        }
        return generated, got

    def _referenced_items(self, name: str) -> Optional[List[dict]]:
        if name not in self._env_ref_items:
            self._env_ref_items[name] = self.bw_items_named(name)
        return self._env_ref_items[name]

    def resolve_reference(self, name: str, target: str) -> Tuple[Optional[str], str]:
        """(value, "") or (None, why it cannot be resolved)."""
        items = self._referenced_items(name)
        if items is None:
            return None, "cannot list Bitwarden items"
        if not items:
            return None, "item not found"
        if len(items) > 1:
            return None, f"{len(items)} items with this name"
        value = reference_value(items[0], target)
        if value is None:
            return None, f"item has no {target}"
        if "\n" in value:
            return None, "multi-line value"
        if "${" in value:
            return None, "value contains ${, which the env file loader expands"
        return value, ""

    def _previous_lines(self, path: Path) -> Dict[str, str]:
        """Lines of the last pull, so an unpushed local edit never becomes the base."""
        source = self.env_state_path(path)
        if not source.is_file():
            source = path
        if not source.is_file():
            return {}
        parsed = parse_env_file(source.read_text(encoding="utf-8"))
        return {
            key: line
            for key, line, _section in parsed.assignments
            if not parse_reference(assignment_parts(line)[2])
        }

    def _resolve_references(self, path: Path, body: str) -> str:
        """Replace reference lines with a comment and a token for the value."""
        previous: Optional[Dict[str, str]] = None
        lines = []
        for line in body.splitlines():
            if line.lstrip().startswith("#") or not ASSIGNMENT.match(line):
                lines.append(line)
                continue
            prefix, key, raw = assignment_parts(line)
            reference = parse_reference(raw)
            if not reference:
                lines.append(line)
                continue
            name, target = reference
            value, why = self.resolve_reference(name, target)
            if value is not None:
                token = f"@@machine-ref:{len(self._env_refs)}@@"
                self._env_refs[token] = value
                lines.append(f'# {key} from Bitwarden "{name}" ({target})')
                lines.append(prefix + token)
                continue
            self.env_unresolved.append((path, key, name, why))
            lines.append(
                f'# unresolved: {key} from Bitwarden "{name}" ({target}): {why}'
            )
            if previous is None:
                previous = self._previous_lines(path)
            if key in previous:
                lines.append(previous[key])
        return "\n".join(lines)

    def render_env(self, text: str) -> str:
        """Write resolved values in the format the shell loader reads for this file."""
        if not REF_TOKEN.search(text):
            return text
        sourced = is_sourced(text)
        refs = getattr(self, "_env_refs", {})

        def value(match: "re.Match[str]") -> str:
            resolved = refs[match.group(0)]
            return shlex.quote(resolved) if sourced else resolved

        return REF_TOKEN.sub(value, text)

    @property
    def env_unresolved_path(self) -> Path:
        """References the last pull could not resolve (keys and items, no values)."""
        return self.state_dir / "env-generated" / "unresolved.json"

    def env_state_path(self, path: Path) -> Path:
        """The content machine last wrote to a generated env file."""
        return self.state_dir / "env-generated" / path.name.lstrip(".")

    def env_unpushed_edits(self, path: Path, new: Optional[str] = None) -> List[str]:
        """Keys from an item that the file changed or removed since the last pull.

        With `new` (the content a pull would write now), a key that already equals
        the new content is not an edit."""
        state = self.env_state_path(path)
        if not state.is_file() or not path.is_file():
            return []
        current = parse_env_file(path.read_text(encoding="utf-8"))
        if current.shell_code:
            return []
        now = {key: line for key, line, _section in current.assignments}
        upcoming = None
        if new is not None:
            upcoming = item_lines(parse_env_file(new))
        pulled = item_lines(parse_env_file(state.read_text()))
        return sorted(
            key for key, line in pulled.items() if _is_edit(now, upcoming, key, line)
        )

    def env_local_only(
        self, generated: Dict[Path, str], overlay_text: str
    ) -> List[LocalOnly]:
        sourced = {
            match.group(1)
            for text in (*generated.values(), overlay_text)
            for line in text.splitlines()
            if (match := ASSIGNMENT.match(line))
        }
        reports = []
        for path, item in self.env_files().items():
            if not path.is_file():
                continue
            existing = parse_env_file(path.read_text(encoding="utf-8"))
            removed = self._deleted_keys(path, existing, sourced)
            report = LocalOnly(path, item, removed=removed)
            collect_local_only(
                report, existing, generated.get(path, ""), sourced | set(removed)
            )
            if any((report.keys, report.shell_code, report.removed)):
                reports.append(report)
        return reports

    def _deleted_keys(
        self, path: Path, existing: EnvFile, sourced: set
    ) -> Dict[str, str]:
        state = self.env_state_path(path)
        if not state.is_file():
            return {}
        return deleted_in_bitwarden(
            parse_env_file(state.read_text()), existing, sourced
        )

    def fix_env_permissions(self) -> None:
        """Change env files that group or others may access to 0600 (spec env-files)."""
        for path in (
            self.home / ".env",
            self.home / ".env.host",
            self.home / ".env.local",
        ):
            if not path.is_file():
                continue
            mode = stat.S_IMODE(path.stat().st_mode)
            if not mode & 0o077:
                continue
            try:
                path.chmod(0o600)
            except OSError as error:
                warn(
                    f"{self.display(path)} permissions ({mode:o}) are too open "
                    f"and could not be changed ({error}); run: chmod 600 {path}"
                )
                continue
            log(f"fixed permissions of {self.display(path)} ({mode:o} -> 600)")

    def _add_to_bitwarden(self, item_name: str, lines: List[str]) -> bool:
        if system.run(["bw", "sync"], capture=True, check=False).returncode != 0:
            return False
        block = "\n".join(
            [
                f"# added from {system.hostname_short()} on {time.strftime('%Y-%m-%d')}",
                *lines,
            ]
        )
        found = self.bw_items_named(item_name)
        if found is None or len(found) > 1:
            return False
        item = found[0] if found else None
        if item is None:
            created = self.bw_create_item(
                {
                    "type": 2,
                    "name": item_name,
                    "notes": block,
                    "secureNote": {"type": 0},
                }
            )
            return created is not None
        notes = (item.get("notes") or "").rstrip("\n")
        item["notes"] = f"{notes}\n\n{block}" if notes else block
        return self.bw_edit_item(item)

    def _held_edits(
        self, names: List[str], generated: Dict[Path, str], ask: bool, discard
    ) -> Tuple[Dict[Path, List[str]], Dict[Path, str]]:
        """Files whose unpushed local edits stay; pushes the ones the user chose."""
        held: Dict[Path, List[str]] = {}
        pushed = False
        for path, item in self.env_files().items():
            if path in discard:
                continue
            keys = self.env_unpushed_edits(path, self.render_env(generated[path]))
            if not keys:
                continue
            choice = self._choose_for_edits(path, keys) if ask else SKIP
            if choice == PUSH:
                result = self.push_env_file(
                    path, item, self.render_env(generated[path])
                )
                if result in (PUSHED, NOTHING_TO_PUSH):
                    pushed = True
                    continue
            if choice != DISCARD:
                held[path] = keys
        if pushed:
            generated, _got = self._env_generated(names)
        return held, generated

    def _send_to_bitwarden(self, plan: "PullPlan") -> None:
        for item_name, entries in plan.to_bitwarden.items():
            lines = [line for _path, _key, key_lines in entries for line in key_lines]
            if self._add_to_bitwarden(item_name, lines):
                log(f"added {len(entries)} key(s) to Bitwarden {item_name}")
                continue
            warn(f"could not write Bitwarden {item_name}; kept the key(s) local-only")
            for path, _key, key_lines in entries:
                plan.carry.setdefault(path, []).extend(key_lines)

    def cmd_env_pull(self, interactive: bool = False, discard=()) -> int:
        # ~/.netrc follows the env files and runs only once Bitwarden was unlocked.
        self._netrc_ready = False
        code = self._pull_env_files(interactive, discard)
        if not self._netrc_ready:
            return code
        return self.sync_netrc(interactive, discard) or code

    def _pull_precondition(self, interactive: bool) -> Optional[int]:
        """The result of the pull when Bitwarden is not usable here, else None."""
        if not self.current_context():
            log("no context (container): skip ~/.env sync")
            return 0
        if interactive:
            if not self.require_bitwarden():
                return 1
        elif not system.have("bw"):
            log("Bitwarden CLI (bw) not installed; skip ~/.env sync (machine env pull)")
            return 0
        if not self.unlock_bitwarden():
            log("Bitwarden not unlocked; skip ~/.env sync (run machine env pull)")
            return 1 if interactive else 0
        return None

    def _pull_env_files(self, interactive: bool = False, discard=()) -> int:
        # Before any Bitwarden step, so it also runs locked, without bw and in containers.
        self.fix_env_permissions()
        early = self._pull_precondition(interactive)
        if early is not None:
            return early
        self._netrc_ready = True
        self.offer_saving_bitwarden_session()
        system.run(["bw", "sync"], capture=True)
        names = self.env_item_names()
        generated, got = self._env_generated(names)
        if got == 0:
            log("no env items in Bitwarden; left ~/.env and ~/.env.host unchanged")
            return 0
        ask = system.is_tty() and not getattr(self, "unattended", False)
        held, generated = self._held_edits(names, generated, ask, discard)
        plan = self._pull_plan(generated, got, held)
        self._decide_local_only(plan, ask)
        self._send_to_bitwarden(plan)
        if plan.to_bitwarden:
            plan.generated, _got = self._env_generated(names)
        backups = self._write_env_files(plan)
        self._report_pull(plan, backups)
        return 0

    def _pull_plan(
        self, generated: Dict[Path, str], got: int, held: Dict[Path, List[str]]
    ) -> PullPlan:
        overlay = self.home / ".env.local"
        overlay_text = overlay.read_text() if overlay.is_file() else ""
        reports = [
            report
            for report in self.env_local_only(generated, overlay_text)
            if report.path not in held
        ]
        return PullPlan(generated, got, held, reports)

    def _write_env_files(self, plan: "PullPlan") -> Dict[Path, Path]:
        """Write the generated files; the backups made of the files they replace."""
        backup_dir = self.state_dir / "env-backup"
        backup_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
        backup_dir.chmod(0o700)
        backups: Dict[Path, Path] = {}
        for path, content in plan.generated.items():
            if path in plan.held:
                continue
            backup = self._write_env_file(plan, path, content, backup_dir)
            if backup is not None:
                backups[path] = backup
        return backups

    def _write_env_file(
        self, plan: "PullPlan", path: Path, content: str, backup_dir: Path
    ) -> Optional[Path]:
        if plan.carry.get(path):
            content += "\n" + "\n".join([LOCAL_ONLY_HEADER, *plan.carry[path]]) + "\n"
        content = self.render_env(content)
        existing = path.read_text(encoding="utf-8") if path.is_file() else None
        writable = path not in plan.skipped
        if writable:
            write_private(self.env_state_path(path), content.encode())
        backup = None
        if existing is not None and existing != content:
            # Keys deleted in Bitwarden do not survive in the backup either.
            removed = plan.removed.get(path, {})
            backup = self._back_up_env_file(
                path, without_keys(existing, removed), backup_dir
            )
        if writable and existing != content:
            write_private(path, content.encode())
        return backup

    def _back_up_env_file(self, path: Path, backup: str, backup_dir: Path) -> Path:
        digest = hashlib.sha256(backup.encode()).hexdigest()[:16]
        target = backup_dir / f"{path.name.lstrip('.')}.{digest}"
        if not target.exists():
            write_private(target, backup.encode())
        log(f"backed up existing {path} to {target}")
        return target

    def _report_pull(self, plan: "PullPlan", backups: Dict[Path, Path]) -> None:
        skipped = plan.skipped
        log(
            f"wrote {', '.join(self.display(p) for p in plan.generated if p not in skipped)} "
            f"from {plan.got} Bitwarden item(s)"
        )
        for path, keys in plan.removed.items():
            for key, item in sorted(keys.items()):
                log(f"removed {key} from {self.display(path)} (no longer in {item})")
        self._warn_carried(plan, backups)
        for report in plan.unchanged:
            backup = (
                f"; backup: {backups[report.path]}" if report.path in backups else ""
            )
            warn(
                f"{self.display(report.path)} contains shell code that machine cannot sync; "
                f"left unchanged{backup}; run: machine attention"
            )
        for path, keys in plan.held.items():
            warn(
                f"{self.display(path)}: local edits of {', '.join(keys)} are not in "
                "Bitwarden; left unchanged; run: machine env push (or machine attention)"
            )
        self._report_unresolved()

    def _warn_carried(self, plan: "PullPlan", backups: Dict[Path, Path]) -> None:
        items = self.env_files()
        for path, lines in plan.carry.items():
            keys = sorted(
                {m.group(1) for line in lines if (m := ASSIGNMENT.match(line))}
            )
            backup = f"; backup: {backups[path]}" if path in backups else ""
            warn(
                f"{self.display(path)}: {', '.join(keys)} not set by Bitwarden "
                f"{items[path]} or ~/.env.local; kept in its local-only section"
                f"{backup}; run: machine attention"
            )

    def _report_unresolved(self) -> None:
        write_private(
            self.env_unresolved_path,
            json.dumps(
                [
                    [str(path), key, name, why]
                    for path, key, name, why in self.env_unresolved
                ]
            ).encode(),
        )
        for path, key, name, why in self.env_unresolved:
            warn(
                f'{self.display(path)}: {key} references Bitwarden "{name}", which '
                f"cannot be resolved ({why}); kept its previous value, if any; "
                "run: machine attention"
            )

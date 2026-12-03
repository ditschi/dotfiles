"""Technical-user passwords: Azure Key Vault is the source, Bitwarden follows (spec techuser-password-sync)."""

from __future__ import annotations

import os
import re
import shlex
import subprocess
from pathlib import Path
from typing import Dict, NamedTuple, Optional, Tuple

from . import system
from .core import log, warn

TECHUSERS_KEY = "AZKV_TECHUSERS"
ENTRY = re.compile(r"^([A-Za-z0-9_.-]+)=([A-Za-z0-9-]+)/([A-Za-z0-9-]+)$")
ASSIGNMENT = re.compile(rf"^\s*(?:export\s+)?{TECHUSERS_KEY}=(.*)$")
BW_LOGIN = 1
AZ_TIMEOUT = 30
# A vault that refuses this client (firewall, VPN) is out of reach, like a missing login.
OUT_OF_REACH = (
    "ForbiddenByFirewall",
    "ForbiddenByConnection",
    "Public network access",
    "Client address is not authorized",
)
# az messages about one secret, not about the login or the network
SECRET_PROBLEMS = {
    "SecretNotFound": "secret not found",  # pragma: allowlist secret
    "Forbidden": "no access to the secret",
    "AuthorizationFailed": "no access to the secret",
}


class VaultSecret(NamedTuple):
    """Where a technical user's password lives in Azure Key Vault."""

    vault: str
    secret: str

    @property
    def url(self) -> str:
        return f"https://{self.vault}.vault.azure.net/secrets/{self.secret}"


def _value_from_file(path: Path, value: Optional[str]) -> Optional[str]:
    """`value` after the assignments of AZKV_TECHUSERS in the env file `path`."""
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        match = ASSIGNMENT.match(line)
        if not match:
            continue
        try:
            value = " ".join(shlex.split(match.group(1), comments=True))
        except ValueError:
            warn(f"cannot parse {TECHUSERS_KEY} in {path}")
    return value


def _parse_mapping(value: str) -> Dict[str, VaultSecret]:
    mapping: Dict[str, VaultSecret] = {}
    for entry in value.split():
        match = ENTRY.match(entry)
        if match:
            mapping[match.group(1)] = VaultSecret(match.group(2), match.group(3))
        else:
            warn(
                f"{TECHUSERS_KEY}: ignoring '{entry.split('=')[0]}', expected user=vault/secret"
            )
    return mapping


def _failure_reason(stderr: str) -> str:
    """Why `az` gave no secret: a reason about the secret, else "login"."""
    if any(marker in stderr for marker in OUT_OF_REACH):
        return "login"
    for marker, reason in SECRET_PROBLEMS.items():
        if marker in stderr:
            return reason
    return "login"


class TechuserSyncMixin:
    @property
    def azure_notice_path(self) -> Path:
        return self.state_dir / "azure-state"

    def techuser_mapping(self) -> Dict[str, VaultSecret]:
        """user -> Key Vault secret from AZKV_TECHUSERS.

        The env files win, because env pull has just written them; the process
        environment counts only when no file sets the key. Nothing is executed."""
        value: Optional[str] = None
        for name in (".env", ".env.host", ".env.local"):
            path = self.home / name
            if path.is_file():
                value = _value_from_file(path, value)
        if value is None:
            # a plain env file keeps the quotes around the value in the environment
            value = os.environ.get(TECHUSERS_KEY, "").replace('"', "").replace("'", "")
        return _parse_mapping(value)

    def keyvault_secret(self, ref: VaultSecret) -> Tuple[Optional[str], str]:
        """(password, "") or (None, reason); reason "login" means az or the vault is out of reach."""
        try:
            result = subprocess.run(
                [
                    "az",
                    "keyvault",
                    "secret",
                    "show",
                    "--id",
                    ref.url,
                    "--query",
                    "value",
                    "-o",
                    "tsv",
                ],
                capture_output=True,
                text=True,
                timeout=AZ_TIMEOUT,
                check=False,
            )
        except subprocess.TimeoutExpired:
            return None, "login"
        value = (result.stdout or "").rstrip("\n")
        if result.returncode == 0 and value:
            return value, ""
        return None, _failure_reason(result.stderr or "")

    def _techuser_bitwarden_ready(self, login: bool) -> bool:
        if not system.have("bw"):
            log(
                "technical user passwords not synced: Bitwarden CLI (bw) is not installed"
            )
            return False
        if login:
            ready = self.require_bitwarden() and self.unlock_bitwarden()
        else:
            ready = self.bitwarden_session_ready()
        if not ready:
            log(
                "technical user passwords not synced: Bitwarden is not unlocked "
                "(log in with `machine env pull` in a terminal)"
            )
        return ready

    def record_azure_notice(self) -> None:
        try:
            self.state_dir.mkdir(parents=True, exist_ok=True)
            self.azure_notice_path.write_text("az login needed\n", encoding="utf-8")
        except OSError:
            pass

    def clear_azure_notice(self) -> None:
        try:
            self.azure_notice_path.unlink(missing_ok=True)
        except OSError:
            pass

    def sync_techuser_passwords_step(self) -> int:
        """The update step: whatever goes wrong, the update goes on."""
        try:
            return self.sync_techuser_passwords(login=system.is_tty())
        except (SystemExit, OSError, ValueError, subprocess.CalledProcessError) as exc:
            warn(f"technical user passwords not synced: {exc or type(exc).__name__}")
            return 0

    def sync_techuser_passwords(
        self, interactive: bool = False, login: bool = False
    ) -> int:
        """Copy each Key Vault password into the existing Bitwarden login item of the same name.

        Only a differing password is written. Items are never created, and a missing
        az login is an attention item, not a failure."""
        users = self.techuser_mapping()
        stop = self._techuser_preflight(users, interactive, login)
        if stop is not None:
            return stop
        system.run(["bw", "sync"], capture=True, check=False)
        counts = self._sync_techuser_users(users)
        if counts is None:
            return 1 if interactive else 0
        failed = bool(counts["failed"])
        self.clear_azure_notice()
        log(
            "technical user passwords: "
            f"{counts['updated']} updated, {counts['equal']} already equal"
            + (f", {counts['failed']} not synced" if failed else "")
        )
        return 1 if failed and interactive else 0

    def _techuser_preflight(
        self, users: Dict[str, VaultSecret], interactive: bool, login: bool
    ) -> Optional[int]:
        """The exit code when there is nothing to sync or a tool is missing, else None."""
        if not users:
            self.clear_azure_notice()
            if interactive:
                log(f"{TECHUSERS_KEY} is not set; nothing to sync")
            return 0
        if not system.have("az"):
            self.clear_azure_notice()
            log("technical user passwords not synced: Azure CLI (az) is not installed")
            return 1 if interactive else 0
        if not self._techuser_bitwarden_ready(interactive or login):
            return 1 if interactive else 0
        return None

    def _sync_techuser_users(
        self, users: Dict[str, VaultSecret]
    ) -> Optional[Dict[str, int]]:
        """Counts per outcome, or None when az or the vault is out of reach."""
        counts = {"updated": 0, "equal": 0, "failed": 0}
        for user, ref in users.items():
            password, reason = self.keyvault_secret(ref)
            if password is not None:
                counts[self._sync_techuser_item(user, password)] += 1
            elif reason == "login":
                self.record_azure_notice()
                warn(
                    "technical user passwords not synced: az is not logged in or "
                    f"{ref.vault} is not reachable (listed in machine attention)"
                )
                return None
            else:
                warn(f"{user}: Key Vault {ref.vault}: {reason}")
                counts["failed"] += 1
        return counts

    def _sync_techuser_item(self, user: str, password: str) -> str:
        """ "updated", "equal" or "failed"."""
        items = self.bw_items_named(user)
        if items is None:
            warn(f"cannot list Bitwarden items; {user} not synced")
            return "failed"
        logins = [item for item in items if item.get("type") == BW_LOGIN]
        if not logins:
            warn(f"no Bitwarden login item named {user}; nothing created")
            return "failed"
        if len(logins) > 1:
            warn(f"several Bitwarden login items named {user}; left alone")
            return "failed"
        item = logins[0]
        login = item.setdefault("login", {})
        if login.get("password") == password:
            return "equal"
        login["password"] = password
        if not self.bw_edit_item(item):
            warn(f"could not update the Bitwarden item {user}")
            return "failed"
        log(f"{user}: Bitwarden password updated from Key Vault")
        return "updated"

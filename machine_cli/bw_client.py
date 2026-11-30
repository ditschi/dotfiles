"""Thin `bw` client: login/unlock, local settings, item get/upsert."""

# aihealth: disable=primitive_obsession -- bw status, URLs, tokens and env settings are plain strings and dicts

from __future__ import annotations

import json
import os
import re
import shlex
import sys
from pathlib import Path
from typing import Dict, List, Optional
from urllib.parse import urlsplit

from . import system
from .core import (
    log,
    die,
    write_private,
)


DEFAULT_BW_EMAIL = "chris@ditschers.de"
DEFAULT_BW_SERVER = "https://vault.ditscher.me"
# Variables read from the Telegraf item (spec secret-tools, "Influx item layout")
# and the Ansible variables they become (group_vars/all/packages.yml).
INFLUX_KEYS = {
    "INFLUX_URL": "influx_url",
    "INFLUX_TOKEN": "influx_token",
    "INFLUX_ORG": "influx_org",
    "INFLUX_BUCKET": "influx_bucket",
    "INFLUX_TELEGRAF_CONFIG_BASE": "influx_telegraf_config_base",
    "INFLUXDB_USER": "influx_username",
    "INFLUXDB_USER_PASSWORD": "influx_password",  # pragma: allowlist secret
    "INFLUXDB_DB": "influx_database",
}


CERTIFICATE_ERRORS = (
    "unable_to_get_issuer_cert",
    "unable to get local issuer certificate",
    "self_signed_cert",
    "self signed certificate",
)
NETWORK_ERRORS = ("enotfound", "econnrefused", "etimedout", "eai_again")
CA_BUNDLE = Path("/etc/ssl/certs/ca-certificates.crt")


NO_RETRY = ("", "", "")


def _ca_bundle_retry(certificate_error: bool) -> tuple[str, str, str]:
    if not certificate_error or os.environ.get("NODE_EXTRA_CA_CERTS"):
        return NO_RETRY
    if not CA_BUNDLE.is_file():
        return NO_RETRY
    return (
        "NODE_EXTRA_CA_CERTS",
        str(CA_BUNDLE),
        "Bitwarden reported a certificate trust error. "
        "Retry using Ubuntu's CA bundle (TLS verification stays enabled)?",
    )


def _proxy_retry(network_error: bool) -> tuple[str, str, str]:
    if not network_error or os.environ.get("NODE_USE_ENV_PROXY") == "1":
        return NO_RETRY
    if not any(os.environ.get(name) for name in ("HTTPS_PROXY", "https_proxy")):
        return NO_RETRY
    return (
        "NODE_USE_ENV_PROXY",
        "1",
        "Bitwarden reported a DNS/connection error while an HTTPS proxy "
        "is configured. Retry with Node environment-proxy support?",
    )


def _bw_retry_setting(
    certificate_error: bool, network_error: bool
) -> tuple[str, str, str]:
    """(environment key, value, question) of a retry worth offering, else empty strings."""
    retry = _ca_bundle_retry(certificate_error)
    if retry[0]:
        return retry
    return _proxy_retry(network_error)


def _parse_bw_status(output: str) -> dict:
    try:
        status = json.loads(output)
    except json.JSONDecodeError:
        die("cannot read Bitwarden status; local settings were not changed")
    if not isinstance(status, dict) or status.get("status") not in {
        "unauthenticated",
        "locked",
        "unlocked",
    }:
        die("invalid Bitwarden status; local settings were not changed")
    return status


def _with_settings(existing: str, settings: Dict[str, str]) -> str:
    """`existing` without the old assignments of `settings`, then the new ones."""
    assignment = re.compile(
        r"^\s*(?:export\s+)?(BW_SESSION|NODE_EXTRA_CA_CERTS|NODE_USE_ENV_PROXY)="
    )
    lines = []
    for line in existing.splitlines(keepends=True):
        match = assignment.match(line)
        if not match or match.group(1) not in settings:
            lines.append(line)
    content = "".join(lines)
    if content and not content.endswith("\n"):
        content += "\n"
    return content + "".join(
        f"{key}={shlex.quote(value)}\n" for key, value in settings.items()
    )


def _influx_values(item: dict) -> Dict[str, str]:
    values: Dict[str, str] = {}
    login = item.get("login") or {}
    uris = [u.get("uri") for u in login.get("uris") or [] if u.get("uri")]
    if login.get("password"):
        values["INFLUX_TOKEN"] = login["password"]
    if uris:
        values["INFLUX_URL"] = uris[0]
    values.update(_influx_fields(item))
    return values


def _influx_fields(item: dict) -> Dict[str, str]:
    """Custom fields named like the INFLUX_* variables."""
    values: Dict[str, str] = {}
    for field in item.get("fields") or []:
        name = (field.get("name") or "").strip()
        if name in INFLUX_KEYS and field.get("value"):
            values[name] = str(field["value"])
    return values


class BwClientMixin:
    def _local_bitwarden_settings(self) -> Dict[str, str]:
        """Read BW/Node local settings from ~/.env.local without executing it."""
        local = self.home / ".env.local"
        if not local.is_file():
            return {}
        settings: Dict[str, str] = {}
        for line in local.read_text().splitlines():
            match = re.match(
                r"^\s*(?:export\s+)?"
                r"(BW_SESSION|NODE_EXTRA_CA_CERTS|NODE_USE_ENV_PROXY)=(.*)$",
                line,
            )
            if not match:
                continue
            key = match.group(1)
            try:
                value = shlex.split(match.group(2), comments=True)
            except ValueError:
                die(f"cannot parse {key} in {local}; repair it first")
            if len(value) != 1:
                die(f"expected one literal value for {key} in {local}")
            settings[key] = value[0]
        return settings

    def _prefer_saved_session_when_env_is_stale(self) -> bool:
        """When env BW_SESSION is stale, try ~/.env.local before prompting."""
        current = os.environ.get("BW_SESSION")
        if not current:
            return False
        saved = self._local_bitwarden_settings().get("BW_SESSION")
        if not saved or saved == current:
            return False
        os.environ["BW_SESSION"] = saved
        return self.bitwarden_session_valid()

    def unlock_bitwarden(
        self,
        *,
        allow_login: bool = False,
        _fresh: bool = False,
        expected: bool = False,
    ) -> bool:
        if not system.have("bw"):
            return False
        # Reuse a saved session (~/.env.local; the environment wins) so repeated
        # setup/update runs do not ask for the master password again; drop it only
        # when bw no longer accepts it.
        if not _fresh:
            self.load_local_bitwarden_settings()
        expected = expected or (not _fresh and bool(os.environ.get("BW_SESSION")))
        if self._env_session_stale(_fresh):
            if self._prefer_saved_session_when_env_is_stale():
                return self._sync_bitwarden()
            log("saved BW_SESSION is expired or invalid; unlocking again")
            os.environ.pop("BW_SESSION")
        if not os.environ.get("BW_SESSION"):
            return self._ask_for_session(allow_login, expected)
        return self._sync_bitwarden()

    def _env_session_stale(self, fresh: bool) -> bool:
        if fresh or not os.environ.get("BW_SESSION"):
            return False
        return not self.bitwarden_session_valid()

    def _sync_bitwarden(self) -> bool:
        """Session accepted: clear the notice and sync; False when the sync fails."""
        self.clear_bitwarden_notice()
        result = system.run(["bw", "sync"], check=False, capture=True)
        if result.returncode:
            log(
                "WARNING: Bitwarden sync failed; check server, network and unlock session"
            )
            return False
        return True

    def _may_not_ask(self, expected: bool, interactive: bool) -> bool:
        """No terminal, or this run already tried: do not ask again."""
        if not system.is_tty():
            return True
        if not expected:
            return False
        return not interactive or getattr(self, "_bw_renewal_failed", False)

    def _ask_for_session(self, allow_login: bool, expected: bool) -> bool:
        interactive = system.is_tty() and not getattr(self, "unattended", False)
        if self._may_not_ask(expected, interactive):
            return self._notice_if_expected(expected)
        try:
            return self._login_or_unlock(allow_login, expected)
        except (KeyboardInterrupt, EOFError):
            print(file=sys.stderr)
            log("Bitwarden login cancelled; continuing without Bitwarden")
            self._bw_renewal_failed = True
            return self._notice_if_expected(expected)

    def _notice_if_expected(self, expected: bool) -> bool:
        if expected:
            self.record_bitwarden_notice()
        return False

    def _renewed_session(self, session: str) -> None:
        os.environ["BW_SESSION"] = session
        self._bw_new_session = True
        if self.saved_bitwarden_session():
            # Opted in before: the renewed session replaces the saved one.
            self.save_bitwarden_local_settings()
            self._bw_new_session = False

    def _failed_renewal(self, expected: bool) -> bool:
        if expected:
            self._bw_renewal_failed = True
            self.record_bitwarden_notice()
        return False

    def _login_or_unlock(self, allow_login: bool, expected: bool) -> bool:
        """Interactive: log in when needed, then unlock; True after a working sync."""
        status = system.run(["bw", "status"], capture=True, check=False)
        status_text = status.stdout or ""
        if "unauthenticated" in status_text.lower():
            # Expected: Bitwarden was set up, so log in at once with the configured server.
            needs_ask = not (allow_login or expected)
            if needs_ask and not self._offer_login(status_text):
                return False
            outcome = self._bw_login(expected)
            if outcome is not None:
                return outcome
        return self._bw_unlock(expected)

    def _offer_login(self, status_text: str) -> bool:
        """`bw unlock` cannot work without a login; ask instead of failing."""
        if getattr(self, "unattended", False) or not system.prompt_yes_no(
            "Bitwarden is not logged in. Log in now?", True
        ):
            log(
                "WARNING: Bitwarden is not logged in; environment sync "
                "skipped (run machine env pull)"
            )
            return False
        try:
            server = json.loads(status_text).get("serverUrl") or ""
        except json.JSONDecodeError:
            server = ""
        self.ask_bitwarden_server(server)
        return True

    def _bw_login(self, expected: bool) -> Optional[bool]:
        """`bw login`; the result of the run, or None when no session came back."""
        log("Bitwarden login")
        default_email = os.environ.get("BW_EMAIL") or DEFAULT_BW_EMAIL
        email = input(f"Bitwarden account email [{default_email}]: ").strip()
        result = system.run(
            ["bw", "login", email or default_email, "--raw"],
            interactive_stdout=True,
            check=False,
        )
        if result.returncode != 0:
            log("WARNING: Bitwarden login failed; environment sync skipped")
            return self._failed_renewal(expected)
        session = (result.stdout or "").strip()
        if not session:
            return None
        self._renewed_session(session)
        return self.unlock_bitwarden(_fresh=True, expected=expected)

    def _bw_unlock(self, expected: bool) -> bool:
        log("unlocking Bitwarden")
        result = system.run(
            ["bw", "unlock", "--raw"], interactive_stdout=True, check=False
        )
        session = (result.stdout or "").strip()
        if result.returncode != 0 or not session:
            log("WARNING: Bitwarden unlock failed; environment sync skipped")
            return self._failed_renewal(expected)
        self._renewed_session(session)
        return self.unlock_bitwarden(_fresh=True, expected=expected)

    def require_bitwarden(self) -> bool:
        """Explicit commands: report what is missing and offer to set it up."""
        interactive = system.is_tty() and not getattr(self, "unattended", False)
        if not system.have("bw") and not self._install_bw_cli(interactive):
            return False
        self.load_local_bitwarden_settings()
        if self.bitwarden_session_valid():
            return True
        if self._prefer_saved_session_when_env_is_stale():
            return True
        if os.environ.get("BW_SESSION"):
            log("saved BW_SESSION is expired or invalid; log in again")
            os.environ.pop("BW_SESSION")
            if interactive:
                return self.unlock_bitwarden(_fresh=True, expected=True)
            self.record_bitwarden_notice()
        if not interactive:
            log(
                "Bitwarden is installed but not unlocked (no BW_SESSION); "
                "run `machine env pull` in a terminal to log in"
            )
            return False
        log("Bitwarden is installed but not logged in/unlocked yet")
        return self.setup_bitwarden()

    def _install_bw_cli(self, interactive: bool) -> bool:
        """Offer to install a missing `bw`; False (logged) when it stays missing."""
        if not interactive:
            log(
                "Bitwarden CLI (bw) is not installed; run `machine env pull` "
                "in a terminal to install and set it up"
            )
            return False
        if (
            not system.prompt_yes_no(
                "Bitwarden CLI (bw) is not installed. Install it now?", True
            )
            or not self.ensure_bitwarden_cli()
        ):
            log("Bitwarden CLI not installed; nothing done")
            return False
        return True

    def load_local_bitwarden_settings(self) -> None:
        """Export BW_SESSION and CA/proxy settings from ~/.env.local (env wins)."""
        for key, value in self._local_bitwarden_settings().items():
            os.environ.setdefault(key, value)

    def saved_bitwarden_session(self) -> bool:
        """True when ~/.env.local sets BW_SESSION."""
        local = self.home / ".env.local"
        return local.is_file() and bool(
            re.search(r"^\s*(?:export\s+)?BW_SESSION=", local.read_text(), re.MULTILINE)
        )

    def bitwarden_expected(self) -> bool:
        """Bitwarden is set up here: a session in the environment or ~/.env.local."""
        if not system.have("bw"):
            return False
        self.load_local_bitwarden_settings()
        return bool(os.environ.get("BW_SESSION"))

    @property
    def bitwarden_notice_path(self) -> Path:
        return self.state_dir / "bitwarden-state"

    def record_bitwarden_notice(self) -> None:
        """Expected session not accepted: attention item and prompt segment."""
        try:
            self.state_dir.mkdir(parents=True, exist_ok=True)
            self.bitwarden_notice_path.write_text(
                "segment=⚠ bitwarden: log in (machine)\n", encoding="utf-8"
            )
        except OSError:
            pass
        log(
            "Bitwarden session expired or locked; log in with `machine env pull` "
            "in a terminal (listed in machine attention)"
        )

    def clear_bitwarden_notice(self) -> None:
        try:
            self.bitwarden_notice_path.unlink(missing_ok=True)
        except OSError:
            pass

    def check_bitwarden_session_quietly(self) -> None:
        """Background: only `bw status`, and only when Bitwarden is expected."""
        try:
            expected = self.bitwarden_expected()
        except SystemExit:
            return  # ~/.env.local cannot be read; reported by interactive runs
        if not expected:
            return
        if self.bitwarden_session_valid():
            self.clear_bitwarden_notice()
        else:
            self.record_bitwarden_notice()

    def bitwarden_session_valid(self) -> bool:
        if not os.environ.get("BW_SESSION"):
            return False
        result = system.run(["bw", "status"], capture=True, check=False)
        try:
            return json.loads(result.stdout or "{}").get("status") == "unlocked"
        except json.JSONDecodeError:
            return False

    def setup_bitwarden(self) -> bool:
        skipped = self._setup_skipped()
        if skipped is not None:
            return skipped
        self.load_local_bitwarden_settings()
        # Saved before: the save question defaults to yes (spec secret-tools).
        was_saved = self.saved_bitwarden_session()
        status = self.bitwarden_setup_status()
        if status.get("status") != "unlocked":
            os.environ.pop("BW_SESSION", None)
        if status.get("status") == "unauthenticated":
            self.ask_bitwarden_server(status.get("serverUrl") or "")
        else:
            log(f"using configured Bitwarden server: {status.get('serverUrl', '')}")

        if not self.unlock_bitwarden(allow_login=True):
            log("WARNING: Bitwarden setup incomplete; local settings not saved")
            return False
        self._bw_new_session = False  # asked here; env pull must not ask again
        self._ask_saving_after_setup(was_saved)
        return True

    def _setup_skipped(self) -> Optional[bool]:
        """The result when setup needs no questions (done or impossible), else None."""
        if system.have("bw"):
            self.load_local_bitwarden_settings()
            if self.bitwarden_session_valid():
                return True
        if getattr(self, "unattended", False) or not system.is_tty():
            log(
                "Bitwarden setup skipped (non-interactive); run machine setup to log in"
            )
            return False
        if not system.have("bw"):
            log("WARNING: Bitwarden CLI unavailable; login setup skipped")
            return False
        if not system.prompt_yes_no("Configure Bitwarden and log in now?", False):
            log("Bitwarden setup skipped")
            return False
        return None

    def _ask_saving_after_setup(self, was_saved: bool) -> None:
        if system.prompt_yes_no(
            "Save the unlock token and CA/proxy settings in ~/.env.local "
            "(mode 600)? The token grants vault access until invalidated.",
            was_saved,
        ):
            self.save_bitwarden_local_settings()
        elif self.saved_bitwarden_session():
            # The renewal already replaced the saved token; "no" means do not keep it.
            self.forget_saved_bitwarden_session()

    def ask_bitwarden_server(self, current: str) -> None:
        """Ask for the server before a login; Enter keeps `current` or the default."""
        current = current or DEFAULT_BW_SERVER
        server = input(f"Bitwarden server URL [{current}]: ").strip() or current
        parsed = urlsplit(server)
        forbidden = (parsed.username, parsed.password, parsed.query, parsed.fragment)
        unusable = not parsed.hostname or any(forbidden)
        if parsed.scheme != "https" or unusable:
            die("Bitwarden server must be an HTTPS URL without credentials")
        system.run(["bw", "config", "server", server], capture=True)

    def bitwarden_setup_status(self) -> dict:
        attempted: set[str] = set()
        while True:
            result = system.run(["bw", "status"], capture=True, check=False)
            error = (result.stderr or "").lower()
            certificate_error = any(m in error for m in CERTIFICATE_ERRORS)
            network_error = any(m in error for m in NETWORK_ERRORS)
            if self._retry_accepted(attempted, certificate_error, network_error):
                continue
            connection_error = certificate_error or network_error
            if result.returncode or connection_error:
                die(
                    "Bitwarden connection check failed; check server, Kerberos/proxy "
                    "and certificate trust. Local settings were not changed."
                )
            return _parse_bw_status(result.stdout)

    def _retry_accepted(
        self, attempted: set[str], certificate_error: bool, network_error: bool
    ) -> bool:
        """Offer each retry setting once; True when the user took it (now in the environment)."""
        key, value, question = _bw_retry_setting(certificate_error, network_error)
        if not key or key in attempted:
            return False
        attempted.add(key)
        if not system.prompt_yes_no(question, False):
            return False
        os.environ[key] = value
        return True

    def offer_saving_bitwarden_session(self) -> None:
        """After a fresh interactive unlock: offer to keep the token in ~/.env.local, so
        later setup/update runs need no master password (default yes when saved before).
        """
        if not getattr(self, "_bw_new_session", False):
            return
        self._bw_new_session = False
        if getattr(self, "unattended", False) or not system.is_tty():
            return
        if system.prompt_yes_no(
            "Save the Bitwarden unlock token in ~/.env.local (mode 600) so the next "
            "setup/update does not ask again? It grants vault access until locked.",
            self.saved_bitwarden_session(),
        ):
            self.save_bitwarden_local_settings()

    def save_bitwarden_local_settings(self) -> None:
        settings = {
            key: os.environ[key]
            for key in ("BW_SESSION", "NODE_EXTRA_CA_CERTS", "NODE_USE_ENV_PROXY")
            if os.environ.get(key)
        }
        if "BW_SESSION" not in settings:
            die("no Bitwarden unlock session to save")
        path = self.home / ".env.local"
        existing = path.read_text() if path.is_file() else ""
        write_private(path, _with_settings(existing, settings).encode())
        log(f"saved Bitwarden local settings to {path} (mode 600); token not printed")

    def forget_saved_bitwarden_session(self) -> None:
        """Remove BW_SESSION from ~/.env.local; other lines (CA/proxy) stay."""
        path = self.home / ".env.local"
        if not path.is_file():
            return
        assignment = re.compile(r"^\s*(?:export\s+)?BW_SESSION=")
        lines = path.read_text().splitlines(keepends=True)
        kept = "".join(line for line in lines if not assignment.match(line))
        write_private(path, kept.encode())
        log(f"removed the saved Bitwarden unlock token from {path}")

    def bw_get_item_raw(self, name: str) -> Optional[dict]:
        result = system.run(
            ["bw", "get", "item", name, "--raw"], capture=True, check=False
        )
        output = (result.stdout or "").strip()
        if result.returncode != 0 or not output:
            return None
        try:
            return json.loads(result.stdout)
        except json.JSONDecodeError:
            return None

    def influx_credentials(self) -> Dict[str, str]:
        """INFLUX_* values of the Telegraf item; empty when bw is missing or locked.

        Custom fields named like the variables win; a login item's password and
        first URI fill INFLUX_TOKEN and INFLUX_URL. Read once per command."""
        cached = getattr(self, "_influx_credentials", None)
        if cached is not None:
            return cached
        values: Dict[str, str] = {}
        if not self.unlock_bitwarden():
            log(f"Bitwarden not unlocked; Telegraf without item '{self.influx_item}'")
        else:
            item = self.bw_get_item_raw(self.influx_item)
            if not item:
                log(f"Bitwarden item '{self.influx_item}' not found")
            else:
                values = _influx_values(item)
        self._influx_credentials = values
        return values

    def bw_items_named(self, name: str) -> Optional[List[dict]]:
        """Items whose name is exactly `name`; None when bw cannot list them."""
        result = system.run(
            ["bw", "list", "items", "--search", name], capture=True, check=False
        )
        if result.returncode != 0:
            return None
        try:
            items = json.loads(result.stdout or "[]")
        except json.JSONDecodeError:
            return None
        return [item for item in items if item.get("name") == name]

    def _bw_send_item(self, command: List[str], item: dict) -> Optional[dict]:
        encoded = system.run(
            ["bw", "encode"], capture=True, input_text=json.dumps(item), check=False
        )
        if encoded.returncode != 0:
            return None
        result = system.run(
            ["bw", *command], capture=True, input_text=encoded.stdout, check=False
        )
        if result.returncode != 0:
            return None
        try:
            return json.loads(result.stdout or "{}")
        except json.JSONDecodeError:
            return {}

    def bw_create_item(self, item: dict) -> Optional[dict]:
        return self._bw_send_item(["create", "item"], item)

    def bw_edit_item(self, item: dict) -> bool:
        return self._bw_send_item(["edit", "item", item["id"]], item) is not None

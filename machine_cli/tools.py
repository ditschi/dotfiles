"""Bootstrap tools and the git / ansible runners."""

# aihealth: disable=primitive_obsession -- package names, command lines and run flags are plain strings and bools

from __future__ import annotations

import atexit
import getpass
import json
import os
import re
import signal
import subprocess
import tempfile
from pathlib import Path
from typing import Dict, List, Optional, Tuple


from . import system
from .bw_client import INFLUX_KEYS
from .core import (
    debug_enabled,
    log,
    logger,
    die,
    parse_profile_file,
)


# The zsh check reports the first stderr line; this one only means a tool is not installed.
MISE_MISSING = re.compile(r"^zsh printed errors on startup: mise WARN\s+missing: ")


class ToolsMixin:
    def health_check_after_apply(self) -> bool:
        ok = True
        zsh = self.zsh_health_failure()
        if MISE_MISSING.match(zsh):
            log("zsh reports missing mise tools; running mise install once")
            system.run(
                ["mise", "install"], env=self.dotfiles_env(), cwd=self.repo, check=False
            )
            zsh = self.zsh_health_failure()
        # Still missing after the install (unchanged when nothing was missing).
        if MISE_MISSING.match(zsh):
            zsh += " (run: mise install)"
        for reason in (zsh, self.dotfiles_health_failure()):
            if reason:
                log(f"health check failed: {reason}")
                ok = False
        # sshd config is validated as root inside the playbook (role sshd_home,
        # "Validate sshd configuration"). Here as a normal user `sshd -t` always
        # fails (host keys unreadable) and `sudo -n` fails without cached
        # credentials, which rolled back every successful apply.
        # Telegraf is reported, never reverted (spec system-provisioning).
        problem = self.telegraf_problem()
        if problem:
            log(f"health check: {self.telegraf_problem_text(problem)} (warn)")
        return ok

    def passwordless_sudo(self) -> bool:
        if os.geteuid() == 0:
            return True
        if not system.have("sudo"):
            return False
        result = system.run(["sudo", "-n", "true"], check=False, capture=True)
        return result.returncode == 0

    def install_pkg_if_missing(self, package: str) -> bool:
        check = system.run(["dpkg", "-s", package], check=False, capture=True)
        if check.returncode == 0:
            return True
        root = os.geteuid() == 0
        can_sudo = root or self.passwordless_sudo()
        if not can_sudo and not system.is_tty():
            log(f"missing {package} (no TTY for sudo); skip apt")
            return False
        apt = ["apt-get", "update", "-qq"]
        install = ["apt-get", "install", "-y", "--no-install-recommends", package]
        if not root:
            if not system.have("sudo"):
                log(f"missing {package} and no sudo; skip")
                return False
            prefix = ["sudo"]
            if can_sudo:
                prefix.append("-n")
            apt = [*prefix, *apt]
            install = [*prefix, *install]
        try:
            system.run(apt)
            system.run(install)
        except subprocess.CalledProcessError:
            return False
        return True

    def ensure_bitwarden_cli(self) -> bool:
        """Install the `bw` pinned in the core mise config (spec secret-tools).

        Reads the repository's config directly, so it also works in `machine setup`
        before ~/.config/mise is linked."""
        if system.have("bw"):
            return True
        if not system.have("mise"):
            log("mise is not installed; cannot install the Bitwarden CLI")
            return False
        env = dict(os.environ)
        env["MISE_CONFIG_DIR"] = str(self.repo / "home/core/.config/mise")
        log("installing the Bitwarden CLI (bw) with mise")
        bin_dir = _mise_install_bitwarden(env)
        if not bin_dir:
            log("could not install the Bitwarden CLI with mise")
            return False
        os.environ["PATH"] = f"{bin_dir}:{os.environ.get('PATH', '')}"
        if not system.have("bw"):
            log(f"mise installed bitwarden, but {bin_dir} has no bw")
            return False
        log(f"installed bw to {bin_dir}")
        return True

    def remove_old_local_bw(self, env: dict) -> None:
        """Remove the bw that older versions downloaded to ~/.local/bin once mise has one.

        ~/.local/bin comes first on PATH, so the old binary would win over the pinned one.
        """
        old = self.home / ".local/bin/bw"
        if not (old.is_file() or old.is_symlink()):
            return
        result = system.run(
            ["mise", "which", "bw"], env=env, cwd=self.repo, check=False, capture=True
        )
        if result.returncode or not result.stdout.strip():
            return
        old.unlink()
        log(f"removed old {old}; bw now comes from mise ({result.stdout.strip()})")

    def ensure_uv(self) -> bool:
        if system.have("uv"):
            return True
        local_bin = self.home / ".local/bin"
        local_bin.mkdir(parents=True, exist_ok=True)
        log("installing uv to ~/.local/bin")
        os.environ["UV_INSTALL_DIR"] = str(local_bin)
        try:
            script = system.run(
                ["curl", "-LsSf", "https://astral.sh/uv/install.sh"], capture=True
            ).stdout
            system.run(["sh"], input_text=script)
        except subprocess.CalledProcessError:
            log("could not install uv")
            return False
        os.environ["PATH"] = f"{local_bin}:{os.environ.get('PATH', '')}"
        return system.have("uv")

    def ensure_bootstrap_tools(
        self, need_mise: bool, need_ansible: bool, need_bw: bool
    ) -> None:
        self._ensure_base_packages()
        local_bin = self.home / ".local/bin"
        local_bin.mkdir(parents=True, exist_ok=True)
        os.environ["PATH"] = f"{local_bin}:{os.environ.get('PATH', '')}"
        if need_mise and not system.have("mise"):
            die("mise is not installed (run: ./bootstrap)")
        if need_ansible and not system.ansible_works():
            self._install_ansible()
        if need_ansible and system.have("ansible-galaxy"):
            self._install_ansible_collections()
        if need_bw:
            self.ensure_bitwarden_cli()

    def _ensure_base_packages(self) -> None:
        """git and python3 (required) and curl from apt when missing."""
        if not system.have("git") and not self.install_pkg_if_missing("git"):
            die("git is required")
        if not system.have("python3") and not self.install_pkg_if_missing("python3"):
            die("python3 is required")
        if not system.have("curl"):
            self.install_pkg_if_missing("curl")

    def _install_ansible(self) -> None:
        """ansible-core with uv, else from apt; dies when both fail."""
        if self.ensure_uv():
            log("installing ansible-core via uv tool install")
            # --force replaces a shim whose venv broke (e.g. pipx venv
            # after a system Python upgrade).
            system.run(
                ["uv", "tool", "install", "--force", "ansible-core"], check=False
            )
        if system.ansible_works():
            return
        if not (
            self.install_pkg_if_missing("ansible-core")
            or self.install_pkg_if_missing("ansible")
        ):
            die("could not install ansible-core (uv and apt both failed)")

    def _install_ansible_collections(self) -> None:
        req = self.ansible_dir / "requirements.yml"
        if req.is_file():
            system.run(
                [
                    "ansible-galaxy",
                    "collection",
                    "install",
                    "-r",
                    str(req),
                ],
                check=False,
                capture=True,
            )

    def load_vault_password(self) -> None:
        if os.environ.get("ANSIBLE_VAULT_PASSWORD"):
            return
        pw_file = os.environ.get("ANSIBLE_VAULT_PASSWORD_FILE")
        if pw_file and Path(pw_file).is_file():
            return
        password = self._vault_password_from_bitwarden()
        if not password and system.is_tty():
            password = getpass.getpass("Ansible vault password (empty to skip): ")
        if password:
            _export_vault_password_file(password)

    def _vault_password_from_bitwarden(self) -> str:
        if not self.unlock_bitwarden():
            return ""
        result = system.run(
            ["bw", "get", "password", self.vault_item],
            capture=True,
            check=False,
        )
        if result.returncode == 0:
            return (result.stdout or "").strip()
        log(f"Bitwarden item '{self.vault_item}' not found")
        return ""

    def ansible_inventory_args(self) -> List[str]:
        args = ["-i", str(self.ansible_dir / "inventory/local.yml")]
        hosts = self.ansible_dir / "inventory/hosts.yml"
        if hosts.is_file():
            args.extend(["-i", str(hosts)])
            self.load_vault_password()
        return args

    def run_ansible(
        self,
        playbook_name: str,
        limit: str = "",
        *,
        force_local: bool = False,
        ask_become: bool = True,
        extra_vars_file: Optional[Path] = None,
    ) -> None:
        playbook = self.ansible_dir / f"{playbook_name}.yml"
        if not playbook.is_file():
            die(f"playbook not found: {playbook}")
        cmd = ["ansible-playbook", str(playbook), *self.ansible_inventory_args()]
        vars_file = extra_vars_file or self.applied_host_path
        local = force_local or not limit
        # Secrets are read before sudo asks (as before) but written to their private
        # files only in _run_playbook, so no failure can leave one behind.
        extra, secrets = self._ansible_host_vars(vars_file, limit, local)
        if local:
            cmd.extend(["--connection", "local", "--limit", "localhost"])
            extra.extend(_local_run_vars(playbook_name))
        else:
            cmd.extend(["--limit", limit])
        cmd = self._with_become(cmd, playbook_name, local, ask_become)
        if debug_enabled():
            cmd.append("-v")
        cmd.extend(extra)
        log(f"ansible-playbook {playbook_name}.yml")
        self._run_playbook(cmd, secrets)
        if local:
            self.record_ansible_applied()

    def _ansible_host_vars(
        self, vars_file: Path, limit: str, local: bool
    ) -> Tuple[List[str], List[tuple]]:
        """(--extra-vars of the host config, the secrets its features need)."""
        if not vars_file.is_file():
            return [], []
        host = parse_profile_file(vars_file)
        return ["--extra-vars", f"@{vars_file}"], self._ansible_secrets(
            host, limit, local
        )

    def _ansible_secrets(
        self, host: Dict[str, object], limit: str, local: bool
    ) -> List[tuple]:
        """(file prefix, values) for each secret vars file of the host's features."""
        secrets: List[tuple] = []
        if "homelab-node" in host["features"]:
            # The age key reaches only Ansible, like the Influx token. A remote
            # run resolves the target host's block; the role finds its user.
            values = self.homelab_ansible_vars(
                dict(host["homelab"]),
                _target_host(local, limit),
                _login_user() if local else "",
            )
            secrets.append(("machine-homelab-", values))
        if "jump-host" in host["features"]:
            # Tunnels from the host list file already written here (never
            # Bitwarden); for a remote run, the target's tunnels in this list.
            secrets.append(
                ("machine-jump-host-", self.jump_host_vars(_target_host(local, limit)))
            )
        if "monitoring" in host["features"]:
            values = self._influx_ansible_vars()
            if values:
                secrets.append(("machine-influx-", values))
        return secrets

    def _influx_ansible_vars(self) -> Dict[str, str]:
        """The Influx credentials as Ansible variables; empty when there are none."""
        # Only Ansible gets the token; it never goes to ~/.env*.
        values = dict(self.influx_credentials() or {})
        # The run as root gets a fresh environment; values from the
        # environment go into the same private file, never on a command line.
        for key in INFLUX_KEYS:
            if key not in values and os.environ.get(key):
                values[key] = os.environ[key]
        return {INFLUX_KEYS[k]: v for k, v in values.items()}

    def _with_become(
        self, cmd: List[str], playbook_name: str, local: bool, ask_become: bool
    ) -> List[str]:
        """How the playbook becomes root; the homelab playbook does not."""
        if playbook_name == "homelab":
            return cmd
        if local:
            # One authentication in this terminal, then ansible-playbook as root:
            # no sudo per task, so a fingerprint prompt cannot time Ansible out.
            return [
                *self.local_ansible_prefix(ask_become and system.is_tty()),
                *cmd[1:],
            ]
        if ask_become and system.is_tty():
            return [*cmd, "--ask-become-pass"]
        return cmd

    def _run_playbook(self, cmd: List[str], secrets: List[tuple]) -> None:
        """Run ansible-playbook with each secret in a private vars file, deleted after."""
        secret_files: List[Path] = []
        try:
            for prefix, values in secrets:
                secret_files.append(_private_file(json.dumps(values), prefix=prefix))
                cmd.extend(["--extra-vars", f"@{secret_files[-1]}"])
            system.run(cmd, cwd=self.ansible_dir)
        finally:
            for secret_file in secret_files:
                secret_file.unlink(missing_ok=True)

    def local_ansible_prefix(self, interactive: bool) -> List[str]:
        """Command prefix that runs ansible-playbook as root for a local run.

        Root needs none. Otherwise sudo authenticates once in this terminal (PAM
        offers fingerprint or password) unless its ticket is still valid; without a
        terminal (or with --no-become) only an existing ticket or passwordless sudo
        works. Ansible's own sudo per task would run in a new pseudo-terminal each
        time and wait for the fingerprint again, which times out Ansible's become
        prompt.

        A failed check raises CalledProcessError for the sudo command, like a failed
        Ansible run, so callers restore the host config and report the step."""
        if system.is_root():
            return ["ansible-playbook"]
        sudo, playbook_cmd = self.ensure_sudo_for_ansible(interactive)
        env = [
            f"{key}={os.environ[key]}" for key in ROOT_RUN_ENV if os.environ.get(key)
        ]
        # Ansible's default search path, with the user's directory instead of root's.
        collections = os.environ.get("ANSIBLE_COLLECTIONS_PATH") or (
            f"{Path.home() / '.ansible/collections'}:/usr/share/ansible/collections"
        )
        env.append(f"ANSIBLE_COLLECTIONS_PATH={collections}")
        # Root must not leave root-owned __pycache__ in the user's uv tools or
        # collections, which would break a later `uv tool upgrade` as the user.
        env.append("PYTHONDONTWRITEBYTECODE=1")
        return [sudo, "-n", "--", "env", *env, playbook_cmd]

    def authenticate_sudo_for_ansible(self, ask_become: bool) -> None:
        """Authenticate sudo and check that it allows ansible-playbook as root.

        Called before the slow steps of update and apply, so that the prompt comes
        first; nothing to do as root. Raises CalledProcessError, with the reason as
        its output, when sudo gives up or refuses."""
        if not system.is_root():
            self.ensure_sudo_for_ansible(ask_become and system.is_tty())

    def ensure_sudo_for_ansible(self, interactive: bool) -> tuple[str, str]:
        """The sudo checks for a local run as non-root: (sudo, ansible-playbook path).

        Authenticates once in this terminal (PAM offers fingerprint or password)
        unless the ticket is still valid; without a terminal only an existing ticket
        works. Sudo itself asks again after a typo; a failure means it gave up."""
        playbook_cmd = system.which("ansible-playbook") or "ansible-playbook"
        # The ticket belongs to one sudo implementation; use the same one as become.
        sudo = "sudo.ws" if system.have("sudo.ws") else "sudo"
        if not system.have(sudo):
            _sudo_check_failed(
                [sudo],
                "sudo is not installed; system changes need root "
                "(or set `ansible: false` in the host config)",
            )
        _authenticate_sudo(sudo, interactive)
        _check_sudo_allows(sudo, playbook_cmd)
        return sudo, playbook_cmd


def _sudo_check_failed(cmd: List[str], message: str, code: int = 1) -> None:
    logger.error(message)
    raise subprocess.CalledProcessError(code, cmd, output=message)


def _authenticate_sudo(sudo: str, interactive: bool) -> None:
    """Nothing while the ticket is valid; else `sudo -v` on a terminal."""
    check = [sudo, "-n", "true"]
    if not system.run(check, check=False, capture=True).returncode:
        return
    if not interactive:
        _sudo_check_failed(
            check,
            "system changes need root and sudo needs authentication; "
            + (
                "run without `--no-become`"
                if system.is_tty()
                else "run an interactive `machine update` (or `machine apply`) "
                "in a terminal"
            ),
        )
    log("sudo for Ansible")
    validate = [sudo, "-v"]
    result = _validate_sudo(validate)
    _notify_sudo_result(not result.returncode)
    if result.returncode:
        _sudo_check_failed(validate, _sudo_failure(result.stderr or ""))


def _notify_sudo_result(ok: bool) -> None:
    """Best-effort desktop notification: a fingerprint prompt otherwise gives no
    sign that it succeeded or failed once the terminal has scrolled past it."""
    if not system.have("notify-send"):
        return
    body = "Authenticated." if ok else "Authentication failed."
    system.run(
        ["notify-send", "--app-name=machine", "sudo for Ansible", body], check=False
    )


def _validate_sudo(validate: List[str]) -> subprocess.CompletedProcess:
    # Ctrl+C at the fingerprint prompt makes PAM skip to the password; it
    # must reach sudo only, not abort machine.
    previous = signal.signal(signal.SIGINT, signal.SIG_IGN)
    try:
        # C locale and stderr read, to tell a wrong password from missing
        # permission; sudo's messages still reach the terminal.
        return system.run(
            validate,
            check=False,
            tee_stderr=True,
            env={**os.environ, "LC_ALL": "C"},
        )
    finally:
        signal.signal(signal.SIGINT, previous)


def _check_sudo_allows(sudo: str, playbook_cmd: str) -> None:
    """Fail unless sudo lets this user run ansible-playbook as root."""
    listing = [sudo, "-n", "-l", playbook_cmd]
    allowed = system.run(listing, check=False, capture=True)
    if not allowed.returncode:
        return
    if re.search(
        r"authentication is required|password is required",
        allowed.stderr or "",
    ):
        _sudo_check_failed(
            listing,
            "the sudo ticket expired right after authentication "
            "(timestamp_timeout=0?); system changes not applied",
        )
    _sudo_check_failed(
        listing,
        f"sudo refuses `{playbook_cmd}` as root, which system changes need. "
        "Ask the administrator to allow it, or set `ansible: false` in the "
        "host config to skip system changes on this host.",
    )


# Environment that the playbook reads on the controller and that sudo would drop.
ROOT_RUN_ENV = ("MACHINE_HARDWARE", "ANSIBLE_VAULT_PASSWORD_FILE")


def _mise_install_bitwarden(env: Dict[str, str]) -> str:
    """Install bitwarden with mise; its directory, or an empty string on failure."""
    install = system.run(["mise", "install", "bitwarden"], env=env, check=False)
    if install.returncode != 0:
        return ""
    where = system.run(
        ["mise", "where", "bitwarden"], env=env, check=False, capture=True
    )
    if where.returncode:
        return ""
    return where.stdout.strip()


def _export_vault_password_file(password: str) -> None:
    """Write the password to a private temporary file for Ansible, removed at exit."""
    handle = tempfile.NamedTemporaryFile("w", delete=False)
    handle.write(password)
    handle.close()
    os.chmod(handle.name, 0o600)
    os.environ["ANSIBLE_VAULT_PASSWORD_FILE"] = handle.name
    atexit.register(lambda: Path(handle.name).unlink(missing_ok=True))


def _target_host(local: bool, limit: str) -> str:
    """This host for a local run, else the --limit host."""
    return system.hostname_short() if local else limit


def _local_run_vars(playbook_name: str) -> List[str]:
    """Extra variables of a local run."""
    extra = ["-e", "target_hosts=localhost"]
    extra.extend(
        [
            "-e",
            json.dumps(
                {
                    "machine_user_path": os.environ.get("PATH", ""),
                    "machine_login_user": _login_user(),
                    # Local runs start ansible-playbook as root (below); the
                    # login-user tasks then switch to machine_login_user.
                    "machine_runs_as_root": playbook_name != "homelab",
                }
            ),
        ]
    )
    # sudo-rs (Ubuntu 25.10+) wraps the prompt as "[sudo: …]", which
    # Ansible's become plugin does not recognise; use classic sudo.
    if system.have("sudo.ws"):
        extra.extend(["-e", "ansible_become_exe=sudo.ws"])
    return extra


def _login_user() -> str:
    """The user who started machine, also when machine itself runs as root."""
    if system.is_root() and os.environ.get("SUDO_USER"):
        return os.environ["SUDO_USER"]
    return getpass.getuser()


def _private_file(content: str, prefix: str = "machine-become-") -> Path:
    """Write `content` to a new file only the user can read; the caller deletes it."""
    directory = os.environ.get("XDG_RUNTIME_DIR") or None
    fd, name = tempfile.mkstemp(prefix=prefix, dir=directory)
    with os.fdopen(fd, "w", encoding="utf-8") as handle:
        handle.write(content)
    return Path(name)


# Texts of `sudo -v` in the C locale when it gives up (checked with classic sudo and
# sudo-rs 0.2.13, see the change early-sudo-authentication).
SUDO_WRONG_PASSWORD = re.compile(
    r"incorrect (password|authentication) attempt", re.IGNORECASE
)
SUDO_NO_PERMISSION = re.compile(
    r"may not run sudo|not in the sudoers file|afraid I can't do that", re.IGNORECASE
)


def _sudo_failure(stderr: str) -> str:
    """The message for a failed `sudo -v`, naming the cause when sudo says it."""
    if SUDO_NO_PERMISSION.search(stderr):
        return (
            "sudo authentication failed: this user has no sudo permission; system "
            "changes not applied. Ask the administrator, or set `ansible: false` in "
            "the host config to skip system changes on this host."
        )
    if SUDO_WRONG_PASSWORD.search(stderr):
        return (
            "sudo authentication failed: wrong password; system changes not "
            "applied (run the command again)"
        )
    return "sudo authentication failed; system changes not applied"

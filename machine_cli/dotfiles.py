"""Dotfile groups: choose the groups for a host and apply them with `mise dot`."""

# aihealth: disable=primitive_obsession -- context, device and group names are plain strings across the CLI

from __future__ import annotations

import errno
import filecmp
import os
import re
import stat
from pathlib import Path
from typing import Sequence

from . import system
from . import features
from .core import die, log, parse_profile_file

# Groups are directories `home/<group>/` declared in the repository's `mise.toml`;
# which ones a host gets comes from its context, device and the feature table.
dotfile_groups = features.dotfile_groups


def render_local_config(groups: Sequence[str]) -> str:
    names = ", ".join(f'"{g}"' for g in groups)
    return f"[bootstrap]\ndotfile_groups = [{names}]\n"


GITCONFIG_LOCAL_HEADER = """\
# Host-local git config, included near the end of ~/.gitconfig; only the owner rules
# (remote URL -> work/private identity) come after it.
# Created once by `machine setup` from the host config and never overwritten — edit freely.
# Put host-only settings here: signingkey/gpg, safe.directory, credential helpers, proxy.
# Per-repo exceptions: `git user-work` / `git user-private`.
"""

CA_INFO_BLOCK = """\
# The user-space Git (mise) ignores /etc/gitconfig and the system CA bundle.
[http]
    sslCAInfo = /etc/ssl/certs/ca-certificates.crt
"""


def render_gitconfig_local(context: str, device: str) -> str:
    """Defaults for ~/.gitconfig.local (identity, CA bundle, safe.directory)."""
    if context == "work":
        name, email = (
            "Ditscher Christian (XC-AS/ESE1)",
            "christian.ditscher@de.bosch.com",
        )
    else:
        name, email = "Christian Ditscher", "chris@ditscher.me"
    text = f"{GITCONFIG_LOCAL_HEADER}\n[user]\n    name = {name}\n    email = {email}\n"
    text += "\n[credential]\n    helper = store\n"
    if context == "work":
        text += f"\n{CA_INFO_BLOCK}"
        text += "\n[safe]\n    directory = /opt/osd/ansible/osd-ansible-custom\n"
    if device == "container":
        text += "\n[safe]\n    directory = /workspace\n"
    return text


GITHUB_TOKEN_CONFIG = ".config/git/github-token.gitconfig"


def github_token_variable(context: str) -> str:
    """On work hosts GITHUB_TOKEN is the work token, so private GitHub uses its own."""
    return "GITHUB_PRIVATE_TOKEN" if context == "work" else "GITHUB_TOKEN"


def render_github_token_config(context: str, proactive_auth: bool = True) -> str:
    text = (
        "# Written by `machine` from the host config on every dotfile apply; do not edit.\n"
        "# Included by ~/.config/git/private.gitconfig after its credential reset.\n"
        '[credential "https://github.com"]\n'
        "    helper = !$HOME/.local/bin/git-credential-env "
        f"{github_token_variable(context)}\n"
    )
    if proactive_auth:
        # Run the helper before the first request, so a github.com entry in ~/.netrc
        # does not replace the token (Git 2.46+). Only with a token: without one, Git
        # would ask for a password even for public repositories.
        text += '\n[http "https://github.com/"]\n    proactiveAuth = basic\n'
    return text


def github_token_available(variable: str, repo: Path, home: Path) -> bool:
    """Resolve the token like git-credential-env: environment, else the shell
    environment loader (~/.env*). The checkout's loader, because the first apply runs
    before $HOME is linked."""
    if os.environ.get(variable):
        return True
    loader = Path(repo) / "home/core/.shell/common/environment.sh"
    if not loader.is_file() or not system.have("bash"):
        return False
    result = system.run(
        ["bash", "-c", '. "$1" >/dev/null 2>&1; printenv "$2"', "_", str(loader), variable],
        env={**os.environ, "HOME": str(home)},
        check=False,
        capture=True,
    )  # fmt: skip
    return result.returncode == 0 and bool((result.stdout or "").strip())


def github_ssh_url(url: str) -> str:
    """`https://github.com/<owner>/<repo>[.git]` as SSH URL, else an empty string."""
    match = re.fullmatch(
        r"https://github\.com/([^/]+)/([^/]+?)(?:\.git)?/?", url.strip()
    )
    return f"git@github.com:{match.group(1)}/{match.group(2)}.git" if match else ""


SWEEP_SKIP_DIRS = {
    ".cache",
    ".git",
    ".nvm",
    ".npm",
    ".docker-cache",
    "node_modules",
    "share",
    ".pyenv",
    ".rustup",
    ".cargo",
}
SWEEP_MAX_DEPTH = 5


def _link_target(link: Path) -> Path:
    return (link.parent / os.readlink(link)).resolve(strict=False)


def _inside(path: Path, repo: Path) -> bool:
    """True for the checkout itself or a path inside it."""
    return path == repo or repo in path.parents


def sweep_dangling_links(home: Path, repo: Path) -> list[Path]:
    """Remove dangling symlinks in `home` whose target lay inside the checkout."""
    repo = repo.resolve()
    removed: list[Path] = []
    base_depth = len(home.parts)
    for current, dirs, files in os.walk(home):
        depth = len(Path(current).parts) - base_depth
        dirs[:] = _sweep_dirs(current, dirs) if depth < SWEEP_MAX_DEPTH else []
        for name in files:
            link = Path(current) / name
            if _is_dangling_into(link, repo):
                link.unlink()
                removed.append(link)
    return removed


def _sweep_dirs(current: str, dirs: list[str]) -> list[str]:
    """The subdirectories to descend into: no skipped name, no symlink."""
    return [
        d
        for d in dirs
        if d not in SWEEP_SKIP_DIRS and not os.path.islink(os.path.join(current, d))
    ]


def _is_dangling_into(link: Path, repo: Path) -> bool:
    if not link.is_symlink() or link.exists():
        return False
    return _inside(_link_target(link), repo)


def group_targets(
    repo: Path, home: Path, groups: Sequence[str]
) -> list[tuple[Path, Path]]:
    """(source in the checkout, target in `home`) for every file of the given groups."""
    pairs = []
    for group in groups:
        root = repo / "home" / group
        for current, _dirs, files in os.walk(root):
            for name in files:
                source = Path(current) / name
                pairs.append((source, home / source.relative_to(root)))
    return pairs


def clear_conflicting_targets(
    repo: Path, home: Path, groups: Sequence[str]
) -> list[tuple[Path, str]]:
    """Make room for `mise dot apply`, which refuses to overwrite existing files.

    A link pointing elsewhere into the checkout (an old layout) is removed, also when
    it stands for a parent directory such as `~/.zsh -> dotfiles/.zsh`; a regular
    file is deleted when its content equals the repository file, else moved aside to
    `<name>.pre-dotfiles`. Anything else that is
    already the right link, or a link outside the checkout, is left for mise to report.
    """
    repo = repo.resolve()
    changed: list[tuple[Path, str]] = []
    for source, target in group_targets(repo, home, groups):
        changed.extend(_clear_stale_parent_link(repo, home, target))
        if target.is_symlink():
            changed.extend(_clear_stale_link(repo, source, target))
        elif target.is_file():
            changed.append(_clear_file(source, target))
    return changed


def _clear_stale_parent_link(
    repo: Path, home: Path, target: Path
) -> list[tuple[Path, str]]:
    """Remove the outermost linked parent directory of `target` if it points into
    the checkout."""
    for parent in reversed(target.relative_to(home).parents[:-1]):
        link = home / parent
        if not link.is_symlink():
            continue
        if _inside(_link_target(link), repo):
            link.unlink()
            return [(link, "removed stale link")]
        return []
    return []


def _clear_stale_link(repo: Path, source: Path, target: Path) -> list[tuple[Path, str]]:
    current = _link_target(target)
    # Compare resolved paths: a group file may itself be a link to another
    # group file (one source, two targets).
    right = source.resolve(strict=False)
    if current != right and _inside(current, repo):
        target.unlink()
        return [(target, "removed stale link")]
    return []


def _clear_file(source: Path, target: Path) -> tuple[Path, str]:
    if filecmp.cmp(source, target, shallow=False):
        target.unlink()
        return (target, "removed identical file")
    backup = _free_backup_path(target)
    target.rename(backup)
    return (target, f"moved aside to {backup.name}")


def _free_backup_path(target: Path) -> Path:
    """`<name>.pre-dotfiles`, else `<name>.pre-dotfiles.<n>` with n from 2."""
    backup = target.with_name(target.name + ".pre-dotfiles")
    n = 1
    while backup.exists() or backup.is_symlink():
        n += 1
        backup = target.with_name(f"{target.name}.pre-dotfiles.{n}")
    return backup


class DotfilesMixin:
    def ensure_gitconfig_local(self, context: str, device: str) -> None:
        """Create ~/.gitconfig.local once; an existing file is only extended on work hosts
        that lack the CA bundle key (the user-space Git ignores the system store)."""
        path = self.home / ".gitconfig.local"
        if not path.exists():
            path.write_text(render_gitconfig_local(context, device), encoding="utf-8")
            return
        if context != "work":
            return
        text = path.read_text(encoding="utf-8")
        if "sslcainfo" not in text.lower():
            path.write_text(
                text.rstrip("\n") + f"\n\n{CA_INFO_BLOCK}", encoding="utf-8"
            )
            log("added http.sslCAInfo to ~/.gitconfig.local")

    def host_dotfile_groups(self) -> list[str]:
        data = parse_profile_file(self.applied_host_path)
        return dotfile_groups(
            self.current_context(), self.current_device(), data["features"]
        )

    def write_dotfile_groups(self) -> bool:
        """Write the host's group list into the local mise configuration.

        Returns True when the list changed, for example because the feature table
        gave a feature a new group without any change to the host config."""
        self.ensure_dirs()
        self.mise_local_config.parent.mkdir(parents=True, exist_ok=True)
        text = render_local_config(self.host_dotfile_groups())
        if (
            self.mise_local_config.is_file()
            and self.mise_local_config.read_text(encoding="utf-8") == text
        ):
            return False
        self.mise_local_config.write_text(text, encoding="utf-8")
        return True

    def dotfiles_env(self) -> dict:
        env = dict(os.environ)
        # mise keys its deploy records by this literal path; another spelling of the same
        # checkout (e.g. /home -> /mnt/data/home) makes it remove the other spelling's links.
        env["MISE_DOTFILES_ROOT"] = str(Path(self.repo).resolve())
        return env

    def run_dotfiles_apply(self) -> None:
        if not system.have("mise"):
            die("mise is not installed (run: ./bootstrap)")
        if not self.mise_local_config.is_file():
            die(f"missing {self.mise_local_config} (run: machine setup)")
        if self.applied_host_path.is_file() and self.write_dotfile_groups():
            log("dotfile groups: " + " ".join(self.host_dotfile_groups()))
        context, device = self.current_context(), self.current_device()
        self.ensure_gitconfig_local(context, device)
        self.write_github_token_config(context)
        for target, what in clear_conflicting_targets(
            Path(self.repo), self.home, self.host_dotfile_groups()
        ):
            log(f"{target}: {what}")
        self._mise_dot_apply()
        self._restrict_linked_ssh_config()
        for link in sweep_dangling_links(self.home, Path(self.repo)):
            log(f"removed dangling link {link}")
        self.apply_ssh_client()
        self.ensure_machine_link()

    def _mise_dot_apply(self) -> None:
        env = self.dotfiles_env()
        root = Path(env["MISE_DOTFILES_ROOT"])
        system.run(
            ["mise", "trust", str(root / "mise.toml")],
            env=env,
            check=False,
            capture=True,
        )
        # --yes: on a terminal mise asks before replacing live targets, even under
        # `machine setup --yes`; conflicting files were already moved aside above.
        system.run(["mise", "dot", "apply", "--prune", "--yes"], env=env, cwd=root)
        status = system.run(
            ["mise", "dot", "status", "--missing"],
            env=env,
            cwd=root,
            check=False,
            capture=True,
        )
        if status.returncode == 1:
            die(
                "dotfiles are still not in place after the apply "
                "(see: mise dot status):\n" + (status.stdout or "").strip()
            )

    def _restrict_linked_ssh_config(self) -> None:
        """Mode 0600 for ~/.ssh/config when it links to a group file of the checkout."""
        ssh_config = self.home / ".ssh/config"
        if not (ssh_config.is_symlink() and ssh_config.is_file()):
            return
        resolved_config = ssh_config.resolve()
        repo = Path(self.repo).resolve()
        for group in self.host_dotfile_groups():
            source = repo / "home" / group / ".ssh/config"
            if source.resolve() == resolved_config and repo in resolved_config.parents:
                _chmod_0600(resolved_config)
                break

    def write_github_token_config(self, context: str) -> None:
        path = self.home / GITHUB_TOKEN_CONFIG
        variable = github_token_variable(context)
        proactive = github_token_available(variable, Path(self.repo), self.home)
        text = render_github_token_config(context, proactive)
        if path.is_file() and path.read_text(encoding="utf-8") == text:
            return
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        state = "set, helper first" if proactive else "not set, anonymous until asked"
        log(f"GitHub token for github.com: {variable} ({state}; {path})")

    def switch_origin_to_ssh(self, context: str, device: str) -> None:
        """Private hosts push with their SSH key: move an https github.com origin to SSH,
        but only when SSH to GitHub authenticates. Work hosts and containers keep HTTPS.
        """
        if context != "private" or device == "container":
            return
        ssh_url = self._origin_ssh_url()
        if not ssh_url or not system.have("ssh"):
            return
        if not _ssh_to_github_authenticates():
            log("SSH to GitHub does not authenticate; origin stays on HTTPS")
            return
        system.run(
            ["git", "-C", str(self.repo), "remote", "set-url", "origin", ssh_url]
        )
        log(f"origin now uses SSH: {ssh_url}")

    def _origin_ssh_url(self) -> str:
        """The SSH URL for an https github.com origin, else an empty string."""
        current = system.run(
            ["git", "-C", str(self.repo), "remote", "get-url", "origin"],
            check=False,
            capture=True,
        )
        return github_ssh_url(current.stdout or "") if current.returncode == 0 else ""

    def ensure_machine_link(self) -> None:
        """~/.local/bin/machine -> the CLI of this checkout (like bootstrap).

        Replaces the copied entry point of the earlier layout, which breaks as
        soon as the checkout no longer has the modules it imports."""
        link = self.home / ".local" / "bin" / "machine"
        target = Path(self.repo) / "machine_cli" / "machine"
        if link.is_symlink() and link.resolve() == target.resolve():
            return
        link.parent.mkdir(parents=True, exist_ok=True)
        tmp = link.with_name(".machine.tmp")
        if tmp.is_symlink() or tmp.exists():
            tmp.unlink()
        tmp.symlink_to(target)
        os.replace(tmp, link)
        log(f"linked {link} to {target}")

    def dotfiles_health_failure(self) -> str:
        """Reason why the group configuration is unusable, or an empty string."""
        if not (system.have("mise") and self.mise_local_config.exists()):
            return ""
        try:
            self.mise_local_config.read_bytes()
        except OSError as exc:
            return f"mise group configuration unreadable: {exc}"
        return ""


def _ssh_to_github_authenticates() -> bool:
    probe = system.run(
        [
            "ssh", "-T", "-o", "BatchMode=yes", "-o", "ConnectTimeout=10",
            "-o", "StrictHostKeyChecking=accept-new", "git@github.com",
        ],
        check=False,
        capture=True,
    )  # fmt: skip
    return "successfully authenticated" in (probe.stderr or "") + (probe.stdout or "")


def _chmod_0600(path: Path) -> None:
    """Set mode 0600 unless it is set; a read-only checkout only gets a notice."""
    mode = stat.S_IMODE(path.stat().st_mode)
    if mode == 0o600:
        return
    try:
        path.chmod(0o600)
    except OSError as exc:
        if exc.errno != errno.EROFS:
            raise
        log(f"{path}: read-only checkout, cannot set mode 0600 (is {mode:04o})")

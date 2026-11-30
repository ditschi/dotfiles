"""Shared setup for the zsh handoff tests: a fake HOME with a stub zsh."""

from __future__ import annotations

import os
import shutil
import subprocess
import time
from pathlib import Path

from package_sets import REPO

HELPER = REPO / "home/core/.shell/bash/zsh-health.bash"
BASHRC = REPO / "home/core/.bashrc"
TOOLS = (
    "mktemp",
    "head",
    "rm",
    "mkdir",
    "timeout",
    "ps",
    "tr",
    "cat",
    "sleep",
    "grep",
    "setsid",
)

STUB = """\
#!/bin/bash
# Stub zsh: MODE selects the behaviour; a trial start gets "-c", a handoff does not.
echo "$@" >> "$HOME/zsh-calls"
if [ "$1 $2 $3" != "-l -i -c" ]; then
    echo STUB-ZSH-HANDOFF
    exit 0
fi
case "$(cat "$HOME/mode")" in
    ok) echo "DOTFILES_ZSH_LOADED=1 DOTFILES_ZSH_DEFERRED_LOADED=1" ;;
    plain) echo "DOTFILES_ZSH_LOADED=0 DOTFILES_ZSH_DEFERRED_LOADED=0" ;;
    nodefer) echo "DOTFILES_ZSH_LOADED=1 DOTFILES_ZSH_DEFERRED_LOADED=0" ;;
    noisy) echo "some error" >&2; echo "DOTFILES_ZSH_LOADED=1 DOTFILES_ZSH_DEFERRED_LOADED=1" ;;
    crash) exit 3 ;;
    hang) sleep 30 ;;
    ttyhang)
        /bin/sh -c 'echo $$ > "$HOME/reader.pid"; read -r line </dev/tty && echo "$line" >> "$HOME/stolen"' &
        sleep 30 ;;
    orphan) sleep 300 & echo $! > "$HOME/orphan.pid"; sleep 30 ;;
    needterm)
        case "${TERM:-}" in
            "") echo "tput: No value for TERM and no -T specified" >&2 ;;
            dumb) echo "[ERROR] - (starship::print): Under a 'dumb' terminal (TERM=dumb)." >&2 ;;
        esac
        echo "DOTFILES_ZSH_LOADED=1 DOTFILES_ZSH_DEFERRED_LOADED=1" ;;
esac
"""


def _make_config_tree(home: Path) -> None:
    (home / ".shell/zsh").mkdir(parents=True)
    (home / ".shell/zsh/init.zsh").write_text("")
    (home / ".zshrc").write_text("")
    (home / "mode").write_text("ok")
    (home / ".shell/zsh/plugins.txt").write_text("")
    (home / ".shell/common").mkdir()
    (home / ".shell/work/common").mkdir(parents=True)
    (home / ".shell/work/zsh").mkdir(parents=True)
    (home / ".shell/bash").mkdir()
    shutil.copy(HELPER, home / ".shell/bash/zsh-health.bash")
    for path in (
        home / ".shell/common/environment.sh",
        home / ".shell/work/common/environment.sh",
        home / ".shell/work/zsh/ldap-helpers.zsh",
    ):
        path.write_text("")


def _link_shell_modules(home: Path) -> None:
    for name in (
        "aliases.sh",
        "machine-profile.sh",
        "cache-eval.sh",
        "update-state.sh",
        "command-prefix.sh",
    ):
        (home / ".shell/common" / name).symlink_to(
            REPO / "home/core/.shell/common" / name
        )
    for name in (
        "init.bash",
        "options.bash",
        "history.bash",
        "tools.bash",
        "prompt.bash",
        "handoff.bash",
    ):
        (home / ".shell/bash" / name).symlink_to(REPO / "home/core/.shell/bash" / name)
    shutil.copy(
        REPO / "home/core/.shell/bash/readline.bash",
        home / ".shell/bash/readline.bash",
    )
    (home / ".local/share/antidote/mattmc3/antidote").mkdir(parents=True)
    (home / ".cache/zsh").mkdir(parents=True)
    (home / ".cache/zsh/plugins.zsh").write_text("# generated")


def _make_stub_bin(tmp_path: Path) -> Path:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    for tool in TOOLS:
        found = shutil.which(tool)
        if found:
            (bin_dir / tool).symlink_to(found)
    zsh = bin_dir / "zsh"
    zsh.write_text(STUB)
    zsh.chmod(0o755)
    return bin_dir


def make_env(tmp_path: Path):
    """Return (home, bin_dir, environ) of a healthy fake setup with a stub zsh."""
    home = tmp_path / "home"
    _make_config_tree(home)
    _link_shell_modules(home)
    bin_dir = _make_stub_bin(tmp_path)
    old = time.time() - 100
    for path in (
        home / ".zshrc",
        home / ".shell/zsh/init.zsh",
        home / ".shell/zsh/plugins.txt",
        bin_dir / "zsh",
    ):
        os.utime(path, (old, old))
    environ = {
        "HOME": str(home),
        "PATH": str(bin_dir),
        "SHLVL": "0",
        "TERM": "dumb",
    }
    return home, bin_dir, environ


def check(environ: dict, snippet: str = "dotfiles_zsh_handoff_ok"):
    script = f'. "$HOME/.shell/bash/zsh-health.bash"; {snippet}; echo "rc=$?"'
    return subprocess.run(
        [shutil.which("bash"), "-c", script],
        env=environ,
        capture_output=True,
        text=True,
        timeout=60,
    )


def touch_later(path: Path):
    time.sleep(0.05)  # coarse filesystem timestamps
    path.touch()


def trial_calls(home: Path) -> int:
    calls = home / "zsh-calls"
    return len(calls.read_text().splitlines()) if calls.exists() else 0


def run_bashrc(environ: dict) -> subprocess.CompletedProcess:
    return subprocess.run(
        [shutil.which("bash"), "--rcfile", str(BASHRC), "-i"],
        input="echo SHELL-STAYED-IN-BASH\n",
        env=environ,
        capture_output=True,
        text=True,
        timeout=60,
    )


def install_helper(home: Path):
    shutil.copy(HELPER, home / ".shell/bash/zsh-health.bash")

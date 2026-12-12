from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

import pytest

from package_sets import REPO
from zsh_handoff_helpers import touch_later


def install_zsh_config(home: Path) -> Path:
    """Copy the shell modules and zsh startup files into a fake HOME."""
    shell_root = home / ".shell"
    (shell_root / "common").mkdir(parents=True)
    shutil.copytree(
        REPO / "home/core/.shell/common", shell_root / "common", dirs_exist_ok=True
    )
    shutil.copytree(REPO / "home/core/.shell/zsh", shell_root / "zsh")
    shutil.copy(REPO / "home/core/.zshrc", home / ".zshrc")
    shutil.copy(REPO / "home/core/.zshenv", home / ".zshenv")
    return shell_root


def write_executable(path: Path, text: str) -> Path:
    path.write_text(text)
    path.chmod(0o755)
    return path


def run_zsh(zsh: str, command: str, env: dict, timeout: int = 15):
    return subprocess.run(
        [zsh, "-i", "-c", command],
        env=env,
        capture_output=True,
        text=True,
        timeout=timeout,
    )


def write_fake_antidote(home: Path) -> None:
    antidote = home / ".local/share/antidote/mattmc3/antidote"
    antidote.mkdir(parents=True)
    (antidote / "antidote.zsh").write_text(
        "antidote() {\n"
        "  [[ $1 == bundle ]] || return 0\n"
        "  cat >/dev/null\n"
        "  print -r -- 'dotfiles_check_mode_defer\n"
        'run-compinit() { autoload -Uz compinit && compinit -u -d "$HOME/.cache/zcompdump"; }\n'
        "dotfiles_defer_init\n"
        "zsh-defer -dmpr dotfiles_deferred_done'\n"
        "}\n"
    )


def unregistered_module_env(home: Path) -> dict:
    return {
        **{k: v for k, v in os.environ.items() if k not in ("ZSH", "DOTFILES_SHELL")},
        "HOME": str(home),
        "ZDOTDIR": str(home),
        "XDG_DATA_HOME": str(home / ".local/share"),
        "XDG_CACHE_HOME": str(home / ".cache"),
        "PATH": f"{home / 'bin'}:/usr/bin:/bin",
        "TERM": "xterm",
        "DOTFILES_ZSH_CHECK": "1",
    }


def test_zsh_loader_ignores_unregistered_module(tmp_path: Path):
    zsh = shutil.which("zsh")
    if not zsh:
        pytest.skip("zsh is not installed")

    home = tmp_path / "zsh-home"
    plugin_module = REPO / "home/core/.shell/zsh/plugins.zsh"
    plugin_source = plugin_module.read_text()
    shell_root = install_zsh_config(home)
    (home / ".zshrc-local").write_text(
        '[[ $DOTFILES_ZSH_LOADED == 1 ]] && print -r -- local > "$HOME/local-order"\n'
    )
    (shell_root / "zsh/unregistered.zsh").write_text(
        'print -r -- ran > "$HOME/unregistered-module"\n'
    )
    write_fake_antidote(home)
    generated = home / ".cache/zsh/plugins.zsh"
    generated.parent.mkdir(parents=True)
    generated.write_text('source "$HOME/.zsh/config/old.zsh"\n')
    os.utime(generated, (1, 1))
    bin_dir = home / "bin"
    bin_dir.mkdir()
    write_executable(
        bin_dir / "machine",
        '#!/bin/sh\nprintf called >> "$HOME/machine-completion-calls"\n'
        "printf '# machine completion test\\n'\n",
    )
    result = run_zsh(
        zsh,
        'print -r -- "LOADED:$DOTFILES_ZSH_LOADED DEFERRED:$DOTFILES_ZSH_DEFERRED_LOADED"',
        unregistered_module_env(home),
    )
    assert result.returncode == 0, result.stderr
    assert result.stderr == ""
    assert "LOADED:1 DEFERRED:1" in result.stdout
    assert not (home / "unregistered-module").exists()
    assert (home / "local-order").read_text() == "local\n"
    assert (home / "machine-completion-calls").read_text() == "called"
    assert ".zsh/config" not in generated.read_text()
    assert "compinit" in generated.read_text()
    assert plugin_module.read_text() == plugin_source


def test_zsh_loader_starts_offline_and_registers_completion(tmp_path: Path):
    zsh = shutil.which("zsh")
    if not zsh:
        pytest.skip("zsh is not installed")

    home = tmp_path / "zsh-home"
    install_zsh_config(home)
    cache = home / ".cache"
    cache.mkdir()
    bin_dir = home / "bin"
    bin_dir.mkdir()
    write_executable(
        bin_dir / "git",
        '#!/bin/sh\n[ "$1" = clone ] && exit 1\nexec /usr/bin/git "$@"\n',
    )
    write_executable(
        bin_dir / "machine",
        '#!/bin/sh\nprintf "%s\\n" "$*" >> "$HOME/machine-calls"\n'
        "printf '# machine completion test\\n'\n",
    )
    copilot = write_executable(
        bin_dir / "copilot",
        '#!/bin/sh\nprintf "%s\\n" "$*" >> "$HOME/copilot-calls"\n'
        'if [ "$1" = completion ] && [ "$2" = zsh ]; then\n'
        "  printf '%s\\n' '_copilot() { compadd -- generated; }' 'compdef _copilot copilot'\n"
        "fi\n",
    )
    shell_env = {
        **os.environ,
        "HOME": str(home),
        "ZDOTDIR": str(home),
        "XDG_CACHE_HOME": str(cache),
        "PATH": f"{bin_dir}:/usr/bin:/bin",
        "TERM": "xterm",
    }

    def start_zsh():
        return run_zsh(
            zsh,
            'print -r -- "LOADED:$DOTFILES_ZSH_LOADED COPILOT:${_comps[copilot]-none}"',
            shell_env,
        )

    result = start_zsh()
    assert result.returncode == 0, result.stderr
    assert result.stderr == ""
    assert "LOADED:1 COPILOT:_copilot" in result.stdout
    assert (home / "machine-calls").read_text().splitlines() == ["completion zsh"]
    assert (home / "copilot-calls").read_text().splitlines() == ["completion zsh"]
    assert (cache / "zsh/copilot.zsh").read_text().splitlines() == [
        "_copilot() { compadd -- generated; }",
        "compdef _copilot copilot",
    ]
    assert start_zsh().returncode == 0
    assert (home / "copilot-calls").read_text().splitlines() == ["completion zsh"]
    touch_later(copilot)
    assert start_zsh().returncode == 0
    assert (home / "copilot-calls").read_text().splitlines() == [
        "completion zsh",
        "completion zsh",
    ]


@pytest.mark.parametrize(
    ("term", "expected"), [("xterm-ghostty", "function"), ("tmux-256color", "command")]
)
def test_zsh_resources_ghostty_integration_after_exec(
    tmp_path: Path, term: str, expected: str
):
    """A zsh started with `exec zsh` in Ghostty gets the `ssh` wrapper back."""
    zsh = shutil.which("zsh")
    if not zsh:
        pytest.skip("zsh is not installed")

    home = tmp_path / "zsh-home"
    install_zsh_config(home)
    write_fake_antidote(home)
    resources = tmp_path / "ghostty"
    integration = resources / "shell-integration/zsh"
    integration.mkdir(parents=True)
    (integration / "ghostty-integration").write_text("ssh() { :; }\n")
    # As after `exec zsh -l`: Ghostty's variables are inherited, ZDOTDIR no longer
    # points at Ghostty's injection directory.
    shell_env = {
        **unregistered_module_env(home),
        "TERM": term,
        "GHOSTTY_RESOURCES_DIR": str(resources),
        "GHOSTTY_SHELL_FEATURES": "sudo,title,ssh-env",
    }

    result = run_zsh(zsh, "whence -w ssh", shell_env)

    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == f"ssh: {expected}"

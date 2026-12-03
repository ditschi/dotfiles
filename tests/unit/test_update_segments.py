from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

import pytest

from package_sets import REPO


STATE_SH = REPO / "home/core/.shell/common/update-state.sh"


def write_state(home: Path, state: str, reason: str = "", revision: str = "r1") -> None:
    (home / ".dotfiles-update-state").write_text(
        f"state={state}\nreason={reason}\nrevision={revision}\n"
    )


def run_shell_script(shell: str, home: Path, script: str):
    """Run `script` in `shell` with a fake HOME and expect exit status 0."""
    result = subprocess.run(
        [shutil.which(shell), "-c", script],
        env={"HOME": str(home), "PATH": os.environ["PATH"]},
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert result.returncode == 0, result.stderr
    return result


def indicator(shell: str, home: Path, steps: str = "") -> str:
    """Start a shell (reads the state), apply `steps`, then evaluate the prompt segment."""
    script = (
        f'. "{STATE_SH}"; dotfiles_update_startup; {steps}\n'
        'dotfiles_update_prompt; echo "SEG=$DOTFILES_UPDATE_SEGMENT_KIND"'
    )
    result = run_shell_script(shell, home, script)
    return result.stdout


def write_state_cmd(home: Path, state: str, revision: str) -> str:
    return (
        f"printf 'state={state}\\nreason=\\nrevision={revision}\\n' "
        f'> "{home}/.dotfiles-update-state"'
    )


SHELLS = [s for s in ("bash", "zsh") if shutil.which(s)]


@pytest.mark.parametrize("shell", SHELLS)
def test_indicator_states(shell, tmp_path):
    assert indicator(shell, tmp_path).strip() == "SEG="
    write_state(tmp_path, "none")
    assert indicator(shell, tmp_path).strip() == "SEG="
    write_state(tmp_path, "available")
    out = indicator(shell, tmp_path)
    assert "SEG=available" in out and "Dotfiles update" not in out
    write_state(tmp_path, "attention", "history has diverged")
    out = indicator(shell, tmp_path)
    assert "needs attention: history has diverged" in out
    assert "SEG=attention" in out


@pytest.mark.parametrize("shell", SHELLS)
def test_indicator_follows_state_in_open_shell(shell, tmp_path):
    write_state(tmp_path, "available", revision="r1")
    update = write_state_cmd(tmp_path, "updated", "r2")
    assert "SEG=reload" in indicator(shell, tmp_path, update)
    # a shell started after the update shows nothing
    write_state(tmp_path, "updated", revision="r2")
    assert indicator(shell, tmp_path).strip() == "SEG="
    back = write_state_cmd(tmp_path, "none", "r1")
    write_state(tmp_path, "attention", "x")
    assert "SEG=" in indicator(shell, tmp_path, back)


def run_machine_function(
    shell: str, tmp_path: Path, exit_code: int, *args: str, tty: bool
):
    """Run the `machine` shell function with a fake CLI; `reload` is replaced by an echo."""
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir(exist_ok=True)
    fake = bin_dir / "machine"
    fake.write_text(f"#!/bin/sh\nexit {exit_code}\n")
    fake.chmod(0o755)
    script = (
        f'. "{STATE_SH}"; reload() {{ echo RELOADED; }}; machine {" ".join(args)}; '
        'echo "RC=$?"'
    )
    env = {"HOME": str(tmp_path), "PATH": f"{bin_dir}:{os.environ['PATH']}"}
    argv = [shutil.which(shell), "-c", script]
    if not tty:
        out = subprocess.run(argv, env=env, capture_output=True, text=True, timeout=30)
        return out.stdout
    import pty

    master, slave = pty.openpty()
    proc = subprocess.Popen(argv, env=env, stdin=slave, stdout=slave, stderr=slave)
    os.close(slave)
    proc.wait(timeout=30)
    data = b""
    try:
        while chunk := os.read(master, 4096):
            data += chunk
    except OSError:
        pass
    os.close(master)
    return data.decode()


@pytest.mark.parametrize("shell", SHELLS)
def test_machine_update_reloads_the_interactive_shell_only_on_success(shell, tmp_path):
    assert "RELOADED" in run_machine_function(shell, tmp_path, 0, "update", tty=True)
    assert "RELOADED" not in run_machine_function(
        shell, tmp_path, 1, "update", tty=True
    )
    assert "RELOADED" not in run_machine_function(
        shell, tmp_path, 0, "update", "--check", tty=True
    )
    assert "RELOADED" not in run_machine_function(
        shell, tmp_path, 0, "status", tty=True
    )
    out = run_machine_function(shell, tmp_path, 0, "update", tty=False)
    assert "RELOADED" not in out and "RC=0" in out


def disk_segment(shell: str, home: Path, steps: str = "") -> str:
    """Evaluate both segments with no PATH, so an external command would fail."""
    script = (
        f'. "{STATE_SH}"; dotfiles_update_startup; {steps}\n'
        "PATH=/nonexistent; dotfiles_update_prompt\n"
        'echo "UPD=$DOTFILES_UPDATE_SEGMENT_KIND"; echo "DISK=$DOTFILES_DISK_SEGMENT"'
    )
    result = run_shell_script(shell, home, script)
    assert "not found" not in result.stderr
    return result.stdout


def write_disk_state(home: Path, segment: str) -> Path:
    path = home / ".local/share/machine/disk-state"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(f"segment={segment}\nmounts=\n", encoding="utf-8")
    return path


@pytest.mark.parametrize("shell", SHELLS)
def test_disk_segment(shell, tmp_path):
    # missing file: nothing
    assert "DISK=\n" in disk_segment(shell, tmp_path)
    write_disk_state(tmp_path, "⚠ disk /mnt/data 97%")
    out = disk_segment(shell, tmp_path)
    assert "DISK=⚠ disk /mnt/data 97%" in out and "UPD=\n" in out
    # nothing printed at shell start for a low disk
    assert out.splitlines()[0].startswith("UPD=")
    # both segments together
    write_state(tmp_path, "available")
    out = disk_segment(shell, tmp_path)
    assert "UPD=available" in out and "DISK=⚠ disk /mnt/data 97%" in out
    # empty state: nothing
    write_disk_state(tmp_path, "")
    assert "DISK=\n" in disk_segment(shell, tmp_path)


@pytest.mark.parametrize("shell", SHELLS)
def test_disk_segment_follows_state_in_open_shell(shell, tmp_path):
    path = write_disk_state(tmp_path, "⚠ disk / 98%")
    freed = f"printf 'segment=\\nmounts=\\n' > \"{path}\""
    assert "DISK=\n" in disk_segment(shell, tmp_path, freed)


def test_prompts_show_the_disk_segment():
    starship = (REPO / "home/prompt/.config/starship.toml").read_text(encoding="utf-8")
    assert "${env_var.DOTFILES_DISK_SEGMENT}" in starship
    assert "[env_var.DOTFILES_DISK_SEGMENT]" in starship
    zsh_prompt = (REPO / "home/core/.shell/zsh/prompt.zsh").read_text(encoding="utf-8")
    assert "DOTFILES_DISK_SEGMENT" in zsh_prompt
    bash_prompt = (REPO / "home/core/.shell/bash/prompt.bash").read_text(
        encoding="utf-8"
    )
    assert "${DOTFILES_DISK_SEGMENT:+$DOTFILES_DISK_SEGMENT }" in bash_prompt


@pytest.mark.parametrize("shell", SHELLS)
def test_bitwarden_segment(shell, tmp_path):
    script = (
        f'. "{STATE_SH}"; dotfiles_update_startup\n'
        "PATH=/nonexistent; dotfiles_update_prompt\n"
        'echo "BW=$DOTFILES_BW_SEGMENT"'
    )

    def run() -> str:
        result = run_shell_script(shell, tmp_path, script)
        assert "not found" not in result.stderr
        return result.stdout

    assert "BW=\n" in run()
    path = tmp_path / ".local/share/machine/bitwarden-state"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("segment=⚠ bitwarden: log in (machine)\n", encoding="utf-8")
    assert "BW=⚠ bitwarden: log in (machine)" in run()

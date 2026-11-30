from __future__ import annotations

import os
import pty
import select
import shutil
import subprocess
import time
from pathlib import Path

import pytest

from package_sets import REPO
from zsh_handoff_helpers import (
    check,
    install_helper,
    make_env,
    run_bashrc,
    touch_later,
    trial_calls,
)


@pytest.fixture
def env(tmp_path: Path):
    return make_env(tmp_path)


def test_healthy_zsh_passes(env):
    _, _, environ = env
    result = check(environ)
    assert "rc=0" in result.stdout
    assert result.stderr == ""


@pytest.mark.parametrize("term", [None, "dumb"])
def test_check_without_terminal_behaves_like_a_login(env, term):
    """The background update and ssh without -t have no TERM or TERM=dumb."""
    home, _, environ = env
    (home / "mode").write_text("needterm")
    environ = {k: v for k, v in environ.items() if k != "TERM"}
    if term:
        environ["TERM"] = term
    script = (
        '. "$HOME/.shell/bash/zsh-health.bash"; '
        '_zhc_run_checks "$(command -v zsh)"; echo "rc=$?"'
    )
    result = subprocess.run(
        [shutil.which("bash"), "-c", script],
        env=environ,
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert "rc=0" in result.stdout, result.stdout + result.stderr


@pytest.mark.parametrize("unit", ["dotfiles-update-check", "machine-disk-check"])
def test_background_services_find_machine_without_a_desktop_session(unit):
    service = (REPO / f"home/systemd/.config/systemd/user/{unit}.service").read_text()
    path = next(
        line for line in service.splitlines() if line.startswith("Environment=PATH=")
    )
    assert path.split("=", 2)[2].split(":")[:2] == [
        "%h/.local/bin",
        "%h/.local/share/mise/shims",
    ]


def test_work_update_job_uses_the_shell_proxy():
    dropin = (
        REPO
        / "home/work/.config/systemd/user/dotfiles-update-check.service.d/proxy.conf"
    )
    shell = (REPO / "home/work/.shell/work/common/environment.sh").read_text()
    proxy = shell.split("export http_proxy=", 1)[1].split()[0]
    text = dropin.read_text()
    assert f"https_proxy={proxy}" in text and f"HTTPS_PROXY={proxy}" in text


@pytest.mark.parametrize(
    ("mode", "expected"),
    [
        ("plain", "config did not load completely"),
        ("nodefer", "plugins did not load completely"),
        ("noisy", "printed errors on startup: some error"),
        ("crash", "failed to start (exit 3)"),
    ],
)
def test_startup_failures_are_reported(env, mode, expected):
    home, _, environ = env
    (home / "mode").write_text(mode)
    result = check(environ)
    assert "rc=1" in result.stdout
    assert expected in result.stderr


def test_missing_loader_and_missing_zsh(env):
    home, bin_dir, environ = env
    (home / ".shell/zsh/init.zsh").unlink()
    assert ".shell/zsh/init.zsh is missing" in check(environ).stderr
    (bin_dir / "zsh").unlink()
    assert "zsh is not installed" in check(environ).stderr


def test_hanging_zsh_times_out(env):
    home, _, environ = env
    (home / "mode").write_text("hang")
    result = check({**environ, "DOTFILES_ZSH_CHECK_TIMEOUT": "1"})
    assert "zsh startup timed out" in result.stderr
    assert "rc=1" in result.stdout
    assert not (home / ".local/state/dotfiles/zsh-handoff").exists()
    (home / "mode").write_text("ok")
    assert "rc=0" in check(environ).stdout


def _gone(pid_file: Path, limit: float = 3) -> bool:
    if not pid_file.exists():
        return True
    pid = int(pid_file.read_text())
    end = time.time() + limit
    while time.time() < end:
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return True
        time.sleep(0.1)
    os.kill(pid, 9)
    return False


def test_timed_out_trial_leaves_no_process_behind(env):
    home, _, environ = env
    (home / "mode").write_text("orphan")
    result = check({**environ, "DOTFILES_ZSH_CHECK_TIMEOUT": "1"})
    assert "zsh startup timed out" in result.stderr
    assert _gone(home / "orphan.pid")


def _pty_read(fd: int, until: bytes, limit: float) -> bytes:
    out = b""
    end = time.time() + limit
    while time.time() < end and until not in out:
        if select.select([fd], [], [], 0.1)[0]:
            try:
                chunk = os.read(fd, 4096)
            except OSError:
                break
            if not chunk:
                break
            out += chunk
    return out


def _start_login_bash(home: Path, environ: dict) -> tuple[int, int]:
    """Interactive bash in a PTY that runs the handoff, like an SSH login."""
    (home / ".bashrc").write_text('. "$HOME/.shell/bash/handoff.bash"\nPS1="READY> "\n')
    bash = shutil.which("bash")
    pid, fd = pty.fork()
    if pid == 0:
        os.chdir(home)
        os.execve(bash, ["bash", "-i"], environ)
    return pid, fd


def _runs_typed_commands(fd: int) -> list[int]:
    ran = []
    for n in range(3):
        os.write(fd, f"echo R$(({n}+40))\n".encode())
        if b"R%d\r\n" % (n + 40) in _pty_read(fd, b"R%d\r\n" % (n + 40), 5):
            ran.append(n)
    return ran


def test_trial_cannot_take_terminal_input(env):
    home, _, environ = env
    (home / "mode").write_text("ttyhang")
    pid, fd = _start_login_bash(home, {**environ, "DOTFILES_ZSH_CHECK_TIMEOUT": "2"})
    try:
        out = _pty_read(fd, b"READY> ", 20)
        assert b"zsh startup timed out" in out
        assert _runs_typed_commands(fd) == [0, 1, 2]
        assert not (home / "stolen").exists()
        assert _gone(home / "reader.pid")
    finally:
        os.kill(pid, 9)
        os.waitpid(pid, 0)
        os.close(fd)


def test_ctrl_c_skips_the_check_and_stays_in_bash(env):
    home, _, environ = env
    (home / "mode").write_text("orphan")
    pid, fd = _start_login_bash(home, {**environ, "DOTFILES_ZSH_CHECK_TIMEOUT": "30"})
    try:
        end = time.time() + 10
        while not (home / "orphan.pid").exists() and time.time() < end:
            time.sleep(0.05)
        start = time.time()
        os.write(fd, b"\x03")
        out = _pty_read(fd, b"READY> ", 10)
        assert time.time() - start < 5
        assert b"zsh check interrupted" in out
        assert _runs_typed_commands(fd) == [0, 1, 2]
        assert _gone(home / "orphan.pid")
        assert not (home / ".local/state/dotfiles/zsh-handoff").exists()
    finally:
        os.kill(pid, 9)
        os.waitpid(pid, 0)
        os.close(fd)


@pytest.mark.parametrize("missing", ["antidote", "generated"])
def test_fresh_machine_without_antidote_hands_off_unchecked(env, missing):
    home, _, environ = env
    if missing == "antidote":
        shutil.rmtree(home / ".local/share/antidote")
    else:
        (home / ".cache/zsh/plugins.zsh").unlink()
    (home / "mode").write_text("crash")
    result = check(environ)
    assert "rc=0" in result.stdout
    assert trial_calls(home) == 0


def test_only_old_zinit_data_counts_as_fresh(env):
    home, _, environ = env
    shutil.rmtree(home / ".local/share/antidote")
    (home / ".local/share/zinit/zinit.git").mkdir(parents=True)
    (home / "mode").write_text("crash")
    assert "rc=0" in check(environ).stdout
    assert trial_calls(home) == 0


def test_failed_deferred_plugins_are_cached(env):
    home, _, environ = env
    (home / "mode").write_text("nodefer")
    first = check(environ)
    assert "rc=1" in first.stdout and "plugins did not load completely" in first.stderr
    again = check(environ)
    assert "rc=1" in again.stdout and "plugins did not load completely" in again.stderr
    assert trial_calls(home) == 1


def test_cached_pass_and_failure_skip_trial_start(env):
    home, _, environ = env
    check(environ)
    check(environ)
    assert trial_calls(home) == 1

    (home / "mode").write_text("crash")
    touch_later(home / ".zshrc")
    assert "rc=1" in check(environ).stdout
    assert trial_calls(home) == 2
    again = check(environ)
    assert "rc=1" in again.stdout and "failed to start" in again.stderr
    assert trial_calls(home) == 2


@pytest.mark.parametrize(
    "watched",
    [
        ".zshrc",
        ".shell/zsh/init.zsh",
        ".shell/zsh/plugins.txt",
        ".shell/bash/zsh-health.bash",
        ".shell/common/environment.sh",
        ".shell/work/common/environment.sh",
        ".shell/work/zsh/ldap-helpers.zsh",
        ".zshrc-local",
        ".preferred-shell",
        "bin/zsh",
    ],
)
def test_watched_file_change_triggers_recheck(env, watched):
    home, bin_dir, environ = env
    check(environ)
    target = bin_dir / "zsh" if watched == "bin/zsh" else home / watched
    touch_later(target)
    check(environ)
    assert trial_calls(home) == 2


def test_removed_config_file_triggers_recheck(env):
    home, _, environ = env
    extra = home / ".shell/zsh/extra.zsh"
    extra.write_text("")
    check(environ)
    time.sleep(0.05)
    extra.unlink()
    check(environ)
    assert trial_calls(home) == 2


def test_renamed_config_file_triggers_recheck(env):
    home, _, environ = env
    original = home / ".shell/zsh/extra.zsh"
    original.write_text("")
    check(environ)
    touch_later(original)
    original.rename(home / ".shell/zsh/renamed.zsh")
    check(environ)
    assert trial_calls(home) == 2


def test_bash_only_edit_does_not_invalidate_zsh_health(env):
    home, _, environ = env
    bash_only = home / ".shell/bash/readline.bash"
    bash_only.write_text("# bash-only editor configuration\n")
    check(environ)
    touch_later(bash_only)
    check(environ)
    assert trial_calls(home) == 1


def test_pending_update_flag_and_reset(env):
    home, _, environ = env
    check(environ)
    (home / ".dotfiles-update-state").write_text("state=available\npending=1\n")
    check(environ)
    assert trial_calls(home) == 2
    result = check(environ, "zsh-recheck")
    assert "check passed" in result.stdout
    assert trial_calls(home) == 3


def test_bashrc_hands_off_when_healthy(env):
    home, _, environ = env
    install_helper(home)
    result = run_bashrc(environ)
    assert "STUB-ZSH-HANDOFF" in result.stdout
    assert "SHELL-STAYED-IN-BASH" not in result.stdout


def test_bashrc_stays_in_bash_when_unhealthy(env):
    home, _, environ = env
    install_helper(home)
    (home / "mode").write_text("plain")
    result = run_bashrc(environ)
    assert "STUB-ZSH-HANDOFF" not in result.stdout
    assert "SHELL-STAYED-IN-BASH" in result.stdout
    assert "zsh handoff skipped" in result.stderr


def test_bashrc_without_helper_still_hands_off(env):
    _, _, environ = env
    result = run_bashrc(environ)
    assert "STUB-ZSH-HANDOFF" in result.stdout


def test_bashrc_skips_check_for_nested_shell(env):
    home, _, environ = env
    install_helper(home)
    (home / "mode").write_text("plain")
    result = run_bashrc({**environ, "SHLVL": "1"})
    assert "zsh handoff skipped" not in result.stderr
    assert trial_calls(home) == 0


def test_bash_has_no_generic_update_hint(env):
    home, _, environ = env
    install_helper(home)
    (home / "mode").write_text("plain")
    (home / ".dotfiles-update-state").write_text("state=available\npending=1\n")
    assert "Hint: Dotfiles update available" not in run_bashrc(environ).stdout


def test_bash_loader_ignores_unregistered_modules_and_loads_local_last(env):
    home, _, environ = env
    (home / "mode").write_text("plain")
    modules = [
        (".shell/bash/handoff.bash", "handoff", "prefix"),
        (".shell/bash/init.bash", "init", "prefix"),
        (".shell/common/machine-profile.sh", "machine-profile", "suffix"),
        (".shell/common/cache-eval.sh", "cache-eval", "suffix"),
        (".shell/common/update-state.sh", "update-state", "suffix"),
        (".shell/bash/options.bash", "options", "suffix"),
        (".shell/bash/tools.bash", "tools", "suffix"),
        (".shell/common/environment.sh", "environment", "suffix"),
        (".shell/common/aliases.sh", "aliases", "suffix"),
        (".shell/bash/history.bash", "history", "suffix"),
        (".shell/bash/readline.bash", "readline", "suffix"),
        (".shell/bash/prompt.bash", "prompt", "suffix"),
    ]
    expected_order = []
    for relative, label, position in modules:
        target = home / relative
        if target.is_symlink():
            target.unlink()
        source = REPO / "home/core" / relative
        shutil.copy(source, target)
        marker = f'printf "{label}\\n" >> "$HOME/load-order"\n'
        target.write_text(
            marker + target.read_text()
            if position == "prefix"
            else target.read_text() + marker
        )
        expected_order.append(label)
    extra = home / ".shell/bash/unregistered.bash"
    extra.write_text('printf ran > "$HOME/unregistered-ran"\n')
    (home / ".bashrc-local").write_text('printf "local\\n" >> "$HOME/load-order"\n')
    result = run_bashrc(environ)
    assert result.returncode == 0
    assert not (home / "unregistered-ran").exists()
    expected_order.append("local")
    assert (home / "load-order").read_text().splitlines() == expected_order

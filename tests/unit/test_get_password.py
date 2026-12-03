"""get-password, the shared env-file loader and the keyring sync of work-net."""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

import pytest

from package_sets import REPO
from work_net_helpers import WORK_NET, load_work_net, stub

pytestmark = pytest.mark.usefixtures("work_net_state")

GET_PASSWORD = REPO / "home/core/.local/bin/get-password"
ENVIRONMENT = REPO / "home/core/.shell/common/environment.sh"


def _keyring(tmp_path: Path, locked: bool | None, secret: str = "") -> Path:
    """Stub busctl and secret-tool; locked=None means no session bus."""
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir(exist_ok=True)
    calls = tmp_path / "secret-tool.calls"
    if locked is None:
        stub(bin_dir, "busctl", "exit 1\n")
    else:
        stub(bin_dir, "busctl", f"echo 'b {str(locked).lower()}'\n")
    stub(
        bin_dir,
        "secret-tool",
        f'echo "$@" >>"{calls}"\n[ "$1" = lookup ] && printf %s "{secret}"\nexit 0\n',
    )
    return calls


def _home(tmp_path: Path, **files: str) -> Path:
    home = tmp_path / "home"
    home.mkdir()
    for name, content in files.items():
        path = home / f".{name.replace('_', '.')}"
        path.write_text(content)
        path.chmod(0o600)
    return home


def _get_password(tmp_path: Path, home: Path, **extra: str):
    env = {
        "HOME": str(home),
        "PATH": f"{tmp_path / 'bin'}:/usr/bin:/bin",
        **extra,
    }
    return subprocess.run(
        ["bash", str(GET_PASSWORD), "tester"],
        env=env,
        capture_output=True,
        text=True,
        timeout=30,
    )


def test_env_file_wins_over_a_differing_keyring_entry(tmp_path):
    calls = _keyring(tmp_path, locked=False, secret="old-secret")
    home = _home(tmp_path, env="PASSWORD=new-secret\n")
    result = _get_password(tmp_path, home)
    assert result.returncode == 0
    assert result.stdout == "new-secret\n"
    assert not calls.exists()


def test_later_env_file_wins(tmp_path):
    _keyring(tmp_path, locked=False)
    home = _home(tmp_path, env="PASSWORD=group\n", env_local="PASSWORD=local\n")
    assert _get_password(tmp_path, home).stdout == "local\n"


def test_environment_variable_wins_over_env_files(tmp_path):
    _keyring(tmp_path, locked=False)
    home = _home(tmp_path, env="PASSWORD=from-file\n")
    result = _get_password(tmp_path, home, PASSWORD="from-environment")
    assert result.stdout == "from-environment\n"


@pytest.mark.parametrize(
    "line, expected",
    [
        ('PASSWORD=a$b "c" #d e', 'a$b "c" #d e'),
        ("PASSWORD=x'y\\z", "x'y\\z"),
        ("PASSWORD=-n", "-n"),
    ],
)
def test_plain_env_values_come_out_unchanged(tmp_path, line, expected):
    _keyring(tmp_path, locked=False)
    home = _home(tmp_path, env=f"# comment\n\n{line}\n")
    assert _get_password(tmp_path, home).stdout == f"{expected}\n"


def test_export_env_file_is_sourced(tmp_path):
    _keyring(tmp_path, locked=False)
    home = _home(tmp_path, env="export PASSWORD='p w'\nexport OTHER=$UNSET_VAR\n")
    assert _get_password(tmp_path, home).stdout == "p w\n"


def test_keyring_used_when_no_env_password(tmp_path):
    calls = _keyring(tmp_path, locked=False, secret="from-keyring")
    home = _home(tmp_path, env="OTHER=1\n")
    result = _get_password(tmp_path, home)
    assert result.stdout == "from-keyring\n"
    assert calls.read_text() == "lookup password tester\n"


def test_locked_keyring_is_not_read(tmp_path):
    calls = _keyring(tmp_path, locked=True, secret="from-keyring")
    home = _home(tmp_path)
    result = _get_password(tmp_path, home)
    assert result.returncode == 1
    assert result.stdout == ""
    assert not calls.exists()


def test_no_session_bus_skips_the_keyring(tmp_path):
    calls = _keyring(tmp_path, locked=None, secret="from-keyring")
    result = _get_password(tmp_path, _home(tmp_path))
    assert result.returncode == 1
    assert not calls.exists()


def test_hanging_keyring_lookup_is_stopped(tmp_path):
    _keyring(tmp_path, locked=False)
    stub(tmp_path / "bin", "secret-tool", "sleep 30\n")
    result = _get_password(tmp_path, _home(tmp_path), GET_PASSWORD_KEYRING_TIMEOUT="1")
    assert result.returncode == 1


def test_open_permissions_are_fixed_and_reported_on_stderr(tmp_path):
    _keyring(tmp_path, locked=False)
    home = _home(tmp_path, env="PASSWORD=secret\n")
    (home / ".env").chmod(0o644)
    result = _get_password(tmp_path, home)
    assert result.stdout == "secret\n"
    assert (home / ".env").stat().st_mode & 0o777 == 0o600
    assert ".env" in result.stderr and "644" in result.stderr


@pytest.mark.parametrize("mode", [0o044, 0o604, 0o060])
def test_group_or_other_bits_alone_are_fixed(tmp_path, mode):
    _keyring(tmp_path, locked=False)
    home = _home(tmp_path, env="PASSWORD=secret\n")
    (home / ".env").chmod(mode)
    result = _get_password(tmp_path, home)
    assert result.stdout == "secret\n"
    assert (home / ".env").stat().st_mode & 0o777 == 0o600


def test_stricter_mode_is_left_alone(tmp_path):
    _keyring(tmp_path, locked=False)
    home = _home(tmp_path, env="PASSWORD=secret\n")
    (home / ".env").chmod(0o400)
    result = _get_password(tmp_path, home)
    assert result.stdout == "secret\n"
    assert result.stderr == ""
    assert (home / ".env").stat().st_mode & 0o777 == 0o400


def test_failing_chmod_warns_with_hint_and_still_loads(tmp_path):
    _keyring(tmp_path, locked=False)
    stub(tmp_path / "bin", "chmod", "exit 1\n")
    home = _home(tmp_path, env="PASSWORD=secret\n")
    (home / ".env").chmod(0o644)
    result = _get_password(tmp_path, home)
    assert result.stdout == "secret\n"
    assert "chmod 600" in result.stderr
    assert (home / ".env").stat().st_mode & 0o777 == 0o644


def test_health_check_run_leaves_permissions_alone(tmp_path):
    _keyring(tmp_path, locked=False)
    home = _home(tmp_path, env="PASSWORD=secret\n")
    (home / ".env").chmod(0o644)
    result = _get_password(tmp_path, home, DOTFILES_ZSH_CHECK="1")
    assert result.stdout == "secret\n"
    assert result.stderr == ""
    assert (home / ".env").stat().st_mode & 0o777 == 0o644


@pytest.mark.parametrize("shell", ["bash", "zsh"])
def test_shell_loader_still_exports_env_files(tmp_path, shell):
    if not shutil.which(shell):
        pytest.skip(f"{shell} is not installed")
    home = _home(
        tmp_path,
        env="A=plain ${HOME}\n",
        env_host="export B='exported'\n",
        env_local="A=local\n",
    )
    result = subprocess.run(
        [
            shell,
            "-c",
            '. "$1" >/dev/null; printf "%s\\n" "$A" "$B"; '
            "typeset -f dotfiles_load_envfiles >/dev/null && echo leaked || true",
            "_",
            str(ENVIRONMENT),
        ],
        env={"HOME": str(home), "PATH": os.environ["PATH"]},
        capture_output=True,
        text=True,
        check=True,
    )
    assert result.stdout.splitlines() == ["local", "exported"]


@pytest.mark.parametrize("shell", ["bash", "zsh"])
def test_shell_loader_fixes_open_env_file(tmp_path, shell):
    if not shutil.which(shell):
        pytest.skip(f"{shell} is not installed")
    home = _home(tmp_path, env_local="A=local\n")
    (home / ".env.local").chmod(0o664)
    result = subprocess.run(
        [shell, "-c", '. "$1" >/dev/null; printf "%s\\n" "$A"', "_", str(ENVIRONMENT)],
        env={"HOME": str(home), "PATH": os.environ["PATH"]},
        capture_output=True,
        text=True,
        check=True,
    )
    assert result.stdout == "local\n"
    assert "664 -> 600" in result.stderr
    assert (home / ".env.local").stat().st_mode & 0o777 == 0o600


def test_zsh_check_run_of_shell_loader_prints_nothing(tmp_path):
    if not shutil.which("zsh"):
        pytest.skip("zsh is not installed")
    home = _home(tmp_path, env="A=x\n")
    (home / ".env").chmod(0o644)
    result = subprocess.run(
        ["zsh", "-c", '. "$1" >/dev/null', "_", str(ENVIRONMENT)],
        env={"HOME": str(home), "PATH": os.environ["PATH"], "DOTFILES_ZSH_CHECK": "1"},
        capture_output=True,
        text=True,
        check=True,
    )
    assert result.stderr == ""
    assert (home / ".env").stat().st_mode & 0o777 == 0o644


def _sync_env(tmp_path: Path, *, locked: bool, env_pw: str, stored: str) -> Path:
    """Stubs for keyring sync; returns the file that records secret-tool calls."""
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    calls = tmp_path / "calls"
    stub(bin_dir, "busctl", f"echo 'b {str(locked).lower()}'\n")
    stub(bin_dir, "get-password", f"printf '%s\\n' '{env_pw}'\n")
    stub(
        bin_dir,
        "secret-tool",
        f'echo "args: $*" >>"{calls}"\n'
        f"[ \"$1\" = lookup ] && printf %s '{stored}'\n"
        f'[ "$1" = store ] && {{ printf "stdin: "; cat; echo; }} >>"{calls}"\n'
        "exit 0\n",
    )
    return calls


def _work_net(tmp_path: Path, *args: str):
    return subprocess.run(
        [sys.executable, str(WORK_NET), *args],
        env={"HOME": str(tmp_path), "PATH": f"{tmp_path / 'bin'}:/usr/bin:/bin"},
        capture_output=True,
        text=True,
        timeout=30,
    )


def test_keyring_sync_replaces_a_stale_entry(tmp_path):
    calls = _sync_env(tmp_path, locked=False, env_pw="new pw", stored="old pw")
    result = _work_net(tmp_path, "-v", "keyring", "sync")
    assert result.returncode == 0
    lines = calls.read_text().splitlines()
    assert lines[0].startswith("args: lookup password ")
    assert lines[1].startswith("args: store --label=get-password (")
    assert lines[2] == "stdin: new pw"
    assert "new pw" not in lines[1] and "new pw" not in result.stdout + result.stderr


def test_keyring_sync_leaves_an_equal_entry(tmp_path):
    calls = _sync_env(tmp_path, locked=False, env_pw="same", stored="same")
    assert _work_net(tmp_path, "keyring", "sync").returncode == 0
    assert "store" not in calls.read_text()


def test_keyring_sync_skips_a_locked_keyring(tmp_path):
    calls = _sync_env(tmp_path, locked=True, env_pw="new", stored="old")
    assert _work_net(tmp_path, "keyring", "sync").returncode == 0
    assert not calls.exists()


def test_run_stops_a_hanging_command():
    work_net = load_work_net()
    started = time.monotonic()
    result = work_net.run(["sleep", "30"], timeout=0.5)
    assert result.timed_out and not result.ok
    assert time.monotonic() - started < 5


def test_run_passes_input_not_arguments():
    work_net = load_work_net()
    result = work_net.run(["cat"], timeout=5, input="secret")
    assert result.ok and result.stdout == "secret"

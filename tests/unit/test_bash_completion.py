from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

from package_sets import REPO


def write_completion_tool(home: Path, name: str, function: str, body: str) -> None:
    """A fake CLI that logs its arguments and prints a bash completion script."""
    bin_dir = home / "bin"
    bin_dir.mkdir(parents=True)
    tool = bin_dir / name
    tool.write_text(
        f'#!/bin/sh\nprintf "%s\\n" "$*" >> "$HOME/{name}-calls"\n'
        f"printf '%s\\n' '{function}() {{ {body} }}' 'complete -F {function} {name}'\n"
    )
    tool.chmod(0o755)


def completion_env(home: Path) -> dict:
    return {
        "HOME": str(home),
        "PATH": f"{home / 'bin'}:/usr/bin:/bin",
        "XDG_CACHE_HOME": str(home / ".cache"),
    }


def tool_modules(name: str) -> str:
    return (
        f'source "{REPO}/home/core/.shell/common/cache-eval.sh"; '
        f'source "{REPO}/home/core/.shell/bash/tools.bash"; complete -p {name}'
    )


def run_bash(bash: str, script: str, env: dict):
    return subprocess.run(
        [bash, "-c", script], env=env, capture_output=True, text=True, timeout=15
    )


def assert_requires_completion_helper(
    tmp_path: Path, name: str, function: str, completion_call: str
) -> None:
    bash = shutil.which("bash")
    if not bash:
        pytest.skip("bash is not installed")

    home = tmp_path / "bash-home"
    write_completion_tool(home, name, function, "COMPREPLY=();")
    modules = tool_modules(name)
    env = completion_env(home)
    missing_framework = run_bash(bash, modules, env)
    assert missing_framework.returncode != 0
    assert not (home / f"{name}-calls").exists()

    with_framework = run_bash(
        bash, "function _get_comp_words_by_ref() { :; }; " + modules, env
    )
    assert with_framework.returncode == 0, with_framework.stderr
    assert f"complete -F {function} {name}" in with_framework.stdout
    assert (home / f"{name}-calls").read_text().splitlines() == [completion_call]


def test_bash_native_completion_loads_without_system_framework(tmp_path: Path):
    bash = shutil.which("bash")
    if not bash:
        pytest.skip("bash is not installed")

    home = tmp_path / "bash-home"
    write_completion_tool(home, "copilot", "_copilot", "COMPREPLY=(generated);")
    result = run_bash(bash, tool_modules("copilot"), completion_env(home))
    assert result.returncode == 0, result.stderr
    assert "complete -F _copilot copilot" in result.stdout
    assert (home / "copilot-calls").read_text().splitlines() == ["completion bash"]


def test_git_lfs_bash_completion_requires_completion_helper(tmp_path: Path):
    assert_requires_completion_helper(
        tmp_path, "git-lfs", "_git_lfs", "completion bash"
    )


def test_gh_bash_completion_requires_completion_helper(tmp_path: Path):
    assert_requires_completion_helper(tmp_path, "gh", "_gh", "completion -s bash")

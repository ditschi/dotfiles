"""Assertions shared by the container tests that start interactive shells."""

from __future__ import annotations

# bash -i without a TTY always prints these; they are not from our config
BASH_TTY_NOISE = (
    "cannot set terminal process group",
    "no job control in this shell",
)


def bash_startup_errors(result) -> list[str]:
    """The stderr lines of `bash -i` that do not come from the missing TTY."""
    return [
        line
        for line in result.stderr.splitlines()
        if not any(noise in line for noise in BASH_TTY_NOISE)
    ]


def assert_zsh_startup_clean(zsh) -> None:
    assert zsh.rc == 0, zsh.stderr
    assert zsh.stderr == "", f"zsh startup wrote to stderr:\n{zsh.stderr}"


def assert_bash_startup_clean(bash) -> None:
    assert bash.rc == 0, bash.stderr
    errors = bash_startup_errors(bash)
    assert errors == [], "bash startup wrote to stderr:\n" + "\n".join(errors)

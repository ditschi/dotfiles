"""Read the pinned apt signing keys of the Ansible roles with gpg."""

from __future__ import annotations

import os
import subprocess
from pathlib import Path


def show_keys(key: Path, gnupghome: Path) -> list[str]:
    """The `gpg --show-keys --with-colons` lines of `key`, with a throw-away GNUPGHOME."""
    result = subprocess.run(
        ["gpg", "--show-keys", "--with-colons", str(key)],
        env={**os.environ, "GNUPGHOME": str(gnupghome)},
        capture_output=True,
        text=True,
        check=True,
    )
    return result.stdout.splitlines()


def fingerprints(key: Path, gnupghome: Path) -> list[str]:
    """Every fingerprint (`fpr:` line) in `key`, primary and subkeys, in file order."""
    return [
        line.split(":")[9]
        for line in show_keys(key, gnupghome)
        if line.startswith("fpr:")
    ]

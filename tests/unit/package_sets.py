"""Resolve apt package sets the same way as ansible/tasks/resolve_packages.yml."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Iterable, List, Set

import yaml

REPO = Path(__file__).resolve().parents[2]
ANSIBLE = REPO / "ansible"
sys.path.insert(0, str(REPO))


def run_play_on_localhost(tmp_path: Path, play: dict) -> subprocess.CompletedProcess:
    """Run `play` (vars and roles or tasks) on localhost as tmp_path/play.yml."""
    header = {"hosts": "localhost", "connection": "local", "gather_facts": False}
    playbook = tmp_path / "play.yml"
    playbook.write_text(json.dumps([{**header, **play}]), encoding="utf-8")
    command = ["ansible-playbook", "-i", "localhost,", str(playbook)]
    environment = {**os.environ, "ANSIBLE_NOCOLOR": "1"}
    return subprocess.run(command, env=environment, capture_output=True, text=True)


def load_group_vars() -> dict:
    variables: dict = {}
    for path in sorted((ANSIBLE / "group_vars" / "all").glob("*.yml")):
        variables.update(yaml.safe_load(path.read_text()) or {})
    return variables


# Test hosts: chosen context and device plus the hardware Ansible would detect.
HOSTS = {
    "private-laptop": {"context": "private", "device": "desktop", "hw_laptop": True},
    "private-desktop": {"context": "private", "device": "desktop"},
    "work-desktop": {"context": "work", "device": "desktop"},
    "private-server": {"context": "private", "device": "server"},
    "private-vm-server": {"context": "private", "device": "server", "hw_virtual": True},
    "pi": {"context": "private", "device": "server", "hw_pi": True},
    "pi-zero": {
        "context": "private",
        "device": "server",
        "hw_pi": True,
        "hw_pi_zero": True,
    },
    "container": {"context": "", "device": "container"},
}


def host_vars(name: str, features: Iterable[str] | None = None) -> dict:
    """Extra vars for Ansible: context, device, hardware facts and features."""
    from machine_cli import features as feature_table

    host = {
        "hw_laptop": False,
        "hw_pi": False,
        "hw_pi_zero": False,
        "hw_virtual": False,
        **HOSTS[name],
    }
    host["features"] = (
        list(features)
        if features is not None
        else feature_table.defaults(host["context"], host["device"])
    )
    return host


def _allowed(host: dict) -> Set[str]:
    from machine_cli import features as feature_table

    kept, _ = feature_table.split(host["features"], host["context"], host["device"])
    return set(kept)


LAPTOP_FEATURES = {"lid-switch", "power-profile-switch", "battery-charge-limit"}


def _base_packages(host: dict, variables: dict) -> List[str]:
    if host["hw_pi_zero"]:
        return list(variables["packages_rpi_zero"])
    packages = list(variables["packages_base"])
    if host["device"] != "container":
        packages.extend(variables["packages_host"])
    return packages


def _features_with_hardware(host: dict) -> Set[str]:
    """The allowed features the host's hardware can use."""
    features_set = _allowed(host)
    if not host["hw_laptop"]:
        features_set -= LAPTOP_FEATURES
    if host["hw_pi"]:
        features_set -= {"zram-swap"}
    return features_set


def resolve_packages(host: dict, variables: dict | None = None) -> List[str]:
    variables = variables or load_group_vars()
    packages = _base_packages(host, variables)
    if host["context"] == "work":
        packages.extend(variables["packages_work"])
    features_set = _features_with_hardware(host)
    for feature, feature_packages in variables["packages_by_feature"].items():
        if feature in features_set:
            packages.extend(feature_packages)
    return sorted(set(packages))


def _has_smart_disks(host: dict) -> bool:
    bare_metal = not (host["hw_virtual"] or host["hw_pi"])
    return bare_metal and not host.get("influx_telegraf_config_base")


def resolve_monitoring(host: dict) -> List[str]:
    """Mirror ansible/tasks/resolve_monitoring.yml."""
    features_set = _allowed(host)
    if "monitoring" not in features_set:
        return []
    parts = [
        (True, "machine/base"),
        (host["hw_laptop"], "machine/laptop"),
        (host["hw_pi"], "machine/pi"),
        (host["device"] == "server" and not host["hw_pi"], "machine/server"),
        (_has_smart_disks(host), "machine/smart"),
        ("docker" in features_set, "machine/docker"),
    ]
    return [name for wanted, name in parts if wanted]

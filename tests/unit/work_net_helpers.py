"""Shared stubs and loaders for the get-password and work-net tests."""

from __future__ import annotations

import importlib.machinery
import sys
import types
from pathlib import Path

from package_sets import REPO

WORK_NET = REPO / "home/work/.local/bin/work-net"


def stub(bin_dir: Path, name: str, body: str) -> None:
    path = bin_dir / name
    path.write_text("#!/bin/sh\n" + body)
    path.chmod(0o755)


def load_work_net():
    loader = importlib.machinery.SourceFileLoader("work_net", str(WORK_NET))
    module = types.ModuleType(loader.name)
    sys.modules[loader.name] = module
    loader.exec_module(module)
    return module

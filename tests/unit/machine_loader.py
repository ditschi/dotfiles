import sys
from importlib.machinery import SourceFileLoader
from importlib.util import module_from_spec, spec_from_loader
from pathlib import Path
from types import ModuleType


def load_machine_module(name: str, path: Path) -> ModuleType:
    loader = SourceFileLoader(name, str(path))
    spec = spec_from_loader(name, loader)
    if spec is None:
        raise ImportError(f"Cannot load machine module {name!r} from {path}")

    module = module_from_spec(spec)
    sys.modules[name] = module
    try:
        loader.exec_module(module)
    except BaseException:
        sys.modules.pop(name, None)
        raise
    return module


def offline_machine(monkeypatch, name: str, path: Path, hostname: str):
    """Load the CLI as `name` and build a Machine that is no tty, not in Docker, on `hostname`."""
    cli = load_machine_module(name, path)
    monkeypatch.setattr(cli.system, "in_docker", lambda: False)
    monkeypatch.setattr(cli.system, "is_tty", lambda: False)
    monkeypatch.setattr(cli.system, "hostname_short", lambda: hostname)
    return cli, cli.Machine()


def fake_checkout(path: Path) -> Path:
    """A minimal dotfiles checkout that `machine repo` accepts."""
    (path / ".git").mkdir(parents=True)
    (path / "home").mkdir()
    (path / "machine_cli").mkdir()
    (path / "machine_cli/machine").write_text("#!/bin/sh\n")
    return path


def load_script(name: str, path: Path) -> ModuleType:
    """Import a Python script without extension as module `name` (not put in sys.modules)."""
    loader = SourceFileLoader(name, str(path))
    spec = spec_from_loader(name, loader)
    module = module_from_spec(spec)
    loader.exec_module(module)
    return module

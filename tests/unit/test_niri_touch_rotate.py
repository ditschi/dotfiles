"""niri-touch-rotate and niri-touch-gestures: orientation mapping, panel choice, stop path, device lookup."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from machine_loader import load_machine_module
from package_sets import REPO

BIN = REPO / "home/niri-touch/.local/bin"
rotate = load_machine_module("niri_touch_rotate", BIN / "niri-touch-rotate")
gestures = load_machine_module("niri_touch_gestures", BIN / "niri-touch-gestures")


class FakeRun:
    """Records commands; answers `niri msg --json outputs` with the given outputs."""

    def __init__(
        self, outputs: str = '{"HDMI-A-1": {}, "eDP-1": {}}', returncode: int = 0
    ):
        self.outputs = outputs
        self.returncode = returncode
        self.calls: list[list[str]] = []

    def __call__(self, command, **_kwargs):
        self.calls.append(command)
        if command[:3] == ["niri", "msg", "--json"]:
            return subprocess.CompletedProcess(
                command, self.returncode, self.outputs, ""
            )
        return subprocess.CompletedProcess(command, 0, "", "")

    def transforms(self) -> list[str]:
        return [c[-1] for c in self.calls if c[:3] == ["niri", "msg", "output"]]

    def restarts(self) -> int:
        return sum(
            c
            == [
                "systemctl",
                "--user",
                "--no-block",
                "try-restart",
                rotate.GESTURES_UNIT,
            ]
            for c in self.calls
        )


@pytest.fixture
def fake_run(monkeypatch, tmp_path: Path) -> FakeRun:
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(tmp_path))
    run = FakeRun()
    monkeypatch.setattr(rotate.subprocess, "run", run)
    return run


@pytest.mark.parametrize(
    ("line", "expected"),
    [
        ("=== Has accelerometer (orientation: left-up, tilt: tilted-down)", "left-up"),
        ("    Accelerometer orientation changed: bottom-up", "bottom-up"),
        ("    Tilt changed: vertical", None),
        ("    Accelerometer orientation changed: undefined", None),
    ],
)
def test_orientation_of_monitor_sensor_lines(line, expected):
    assert rotate.orientation_of(line) == expected


def test_panel_is_the_edp_output():
    assert rotate.panel({"HDMI-A-1": {}, "eDP-1": {}}) == "eDP-1"
    assert rotate.panel({"HDMI-A-1": {}}) is None


def test_apply_sets_transform_file_and_restarts_gestures(fake_run, tmp_path):
    rotate.apply("left-up")
    assert ["niri", "msg", "output", "eDP-1", "transform", "90"] in fake_run.calls
    assert (tmp_path / "niri-touch-orientation").read_text() == "1\n"
    assert fake_run.restarts() == 1


def test_apply_without_panel_keeps_external_outputs(monkeypatch, tmp_path):
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(tmp_path))
    run = FakeRun(outputs='{"HDMI-A-1": {}}')
    monkeypatch.setattr(rotate.subprocess, "run", run)
    rotate.apply("right-up")
    assert run.transforms() == []
    assert (tmp_path / "niri-touch-orientation").read_text() == "3\n"


def test_follow_applies_changes_once_and_resets_at_the_end(fake_run, tmp_path):
    lines = [
        "=== Has accelerometer (orientation: normal, tilt: vertical)",
        "    Accelerometer orientation changed: left-up",
        "    Tilt changed: tilted-down",
        "    Accelerometer orientation changed: left-up",
    ]
    assert rotate.follow(lines) == "left-up"
    assert fake_run.transforms() == ["normal", "90", "normal"]
    assert (tmp_path / "niri-touch-orientation").read_text() == "0\n"


def test_follow_resets_when_stopped(fake_run):
    def lines():
        yield "    Accelerometer orientation changed: bottom-up"
        raise SystemExit(0)

    with pytest.raises(SystemExit):
        rotate.follow(lines())
    assert fake_run.transforms() == ["180", "normal"]
    assert fake_run.restarts() == 2


def test_follow_in_normal_does_not_reset_again(fake_run):
    rotate.follow(["=== Has accelerometer (orientation: normal, tilt: vertical)"])
    assert fake_run.transforms() == ["normal"]


def test_gestures_command_turns_by_orientation():
    command = gestures.lisgd_command(Path("/dev/input/event7"), "1")
    assert command[:5] == ["lisgd", "-d", "/dev/input/event7", "-o", "1"]
    assert "3,RL,*,*,R,niri msg action focus-column-right" in command
    assert "4,DU,*,*,R,niri msg action toggle-overview" in command
    assert command.count("-g") == 5


@pytest.mark.parametrize(
    ("content", "expected"), [("2\n", "2"), ("7\n", "0"), (None, "0")]
)
def test_gestures_orientation_defaults_to_zero(
    monkeypatch, tmp_path, content, expected
):
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(tmp_path))
    monkeypatch.setattr(gestures, "rotating", lambda: True)
    if content is not None:
        (tmp_path / "niri-touch-orientation").write_text(content)
    assert gestures.orientation() == expected


def test_gestures_ignore_a_file_left_without_rotation(monkeypatch, tmp_path):
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(tmp_path))
    monkeypatch.setattr(gestures, "rotating", lambda: False)
    (tmp_path / "niri-touch-orientation").write_text("1\n")
    assert gestures.orientation() == "0"


def _udev(touch: set[str]):
    def run(command, **_kwargs):
        name = command[-1].removeprefix("--name=")
        props = (
            "ID_INPUT=1\nID_INPUT_TOUCHSCREEN=1\n"
            if Path(name).name in touch
            else "ID_INPUT=1\n"
        )
        return subprocess.CompletedProcess(command, 0, props, "")

    return run


def test_touchscreen_found_through_udev(monkeypatch, tmp_path):
    for name in ("event3", "event7", "mouse3"):
        (tmp_path / name).touch()
    monkeypatch.setattr(gestures.subprocess, "run", _udev({"event7", "mouse3"}))
    assert gestures.touchscreen(tmp_path) == tmp_path / "event7"


def test_no_touchscreen_exits_successfully(monkeypatch, tmp_path):
    (tmp_path / "event3").touch()
    monkeypatch.setattr(gestures.subprocess, "run", _udev(set()))
    assert gestures.touchscreen(tmp_path) is None
    monkeypatch.setattr(gestures, "touchscreen", lambda: None)
    monkeypatch.setattr(gestures.os, "execvp", lambda *_: pytest.fail("lisgd started"))
    assert gestures.main() == 0

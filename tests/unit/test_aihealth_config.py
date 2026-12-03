"""The ai-health profile "strict" and its overrides for tests (docs/code-health.md)."""

import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def profile() -> dict:
    return tomllib.loads((ROOT / ".aihealth.toml").read_text())


def test_strict_profile_values():
    strict = profile()
    assert strict["score"] == {"decay": 8, "symbol_cap": 4, "density_loc": 100000}
    assert strict["delta"] == {"tolerance": 0.0}
    assert strict["thresholds"] == {"large_file": 600, "primitive_obsession": 0.3}


def test_tests_switch_off_fixture_and_class_smells_only():
    assert profile()["overrides"] == [
        {
            "paths": ["tests/*"],
            "weights": {
                "excess_arguments": 0,
                "primitive_obsession": 0,
                "low_cohesion": 0,
            },
        }
    ]


def test_tests_are_scored():
    assert "tests/*" not in profile()["scan"]["exclude"]

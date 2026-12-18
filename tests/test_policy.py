"""Unit tests for .stepdiff.toml policy loading, validation and dual thresholds."""

from __future__ import annotations

import pytest

from stepdiff.models import PolicyError
from stepdiff.policy import Policy


def test_default_policy_values():
    policy = Policy.load(None)
    assert policy.source == "defaults"
    assert policy.gate.volume is True
    assert policy.gate.surface_area is False
    assert policy.gate.topology is True
    assert policy.gate.hausdorff is True
    assert policy.gate.added is True and policy.gate.removed is True
    assert policy.gate.placement is False and policy.gate.renamed is False
    assert policy.tolerances["volume"].abs == pytest.approx(0.05)
    assert policy.tolerances["volume"].rel == pytest.approx(0.001)
    assert policy.surface.max_hausdorff == pytest.approx(0.05)
    assert policy.surface.sample_points == 2500
    assert policy.placement.translation_mm == pytest.approx(0.01)
    assert policy.matching.iou_min == pytest.approx(0.20)


def test_default_toml_round_trips(policy_file):
    loaded = Policy.load(policy_file(Policy.default_toml()))
    data = loaded.to_dict()
    data["source"] = "defaults"
    assert data == Policy.load(None).to_dict()


def test_dual_tolerance_uses_the_larger_branch():
    volume = Policy.load(None).tolerances["volume"]
    # Small reference: absolute branch wins (0.05 mm^3 vs 0.001 * 1 mm^3).
    assert volume.allowed(1.0) == pytest.approx(0.05)
    # Large reference: relative branch wins (0.001 * 100 = 0.1 mm^3).
    assert volume.allowed(100.0) == pytest.approx(0.1)

    surface = Policy.load(None).surface
    assert surface.allowed(10.0) == pytest.approx(0.05)  # abs 0.05 > rel 0.01
    assert surface.allowed(500.0) == pytest.approx(0.5)  # rel 0.5 > abs 0.05


def test_overrides_and_matching_helpers(policy_file):
    policy = Policy.load(
        policy_file(
            """
[general]
ignore_patterns = ["^REF_", "^jig/"]

[gate]
volume = false
added = false
allow_added = ["^Fastener_"]
allow_removed = ["^Legacy_"]

[tolerances.volume]
abs = 0.5
rel = 0.01

[surface]
max_hausdorff = 0.2
rel = 0.005
sample_points = 512
heatmap_vertices = 1000

[placement]
translation_mm = 1.0
rotation_deg = 0.5

[matching]
iou_min = 0.5
"""
        )
    )
    assert policy.gate.volume is False
    assert policy.gate.added is False
    assert policy.gate.hausdorff is True  # untouched keys keep defaults
    assert policy.gate.allow_added == ["^Fastener_"]
    assert policy.tolerances["volume"].abs == pytest.approx(0.5)
    assert policy.tolerances["volume"].allowed(1000.0) == pytest.approx(10.0)
    assert policy.surface.allowed(100.0) == pytest.approx(0.5)
    assert policy.surface.sample_points == 512
    assert policy.placement.rotation_deg == pytest.approx(0.5)
    assert policy.matching.iou_min == pytest.approx(0.5)

    assert policy.is_ignored("REF_001", "Bracket") is True
    assert policy.is_ignored("TopAsm", "jig/Bracket") is True
    assert policy.is_ignored("TopAsm", "Bracket") is False
    assert policy.is_allowed("added", "TopAsm", "Fastener_M3") is True
    assert policy.is_allowed("removed", "Fastener_M3") is False
    assert policy.is_allowed("removed", "Legacy_Spacer") is True


@pytest.mark.parametrize(
    "body, needle",
    [
        ("[bogus]\nx = 1\n", "unknown top-level"),
        ('[gate]\nvolume = "yes"\n', "boolean"),
        ("[tolerances]\nbogus = { abs = 1.0 }\n", "unknown tolerance metric"),
        ("[tolerances.volume]\nabs = -1.0\n", ">= 0"),
        ("[tolerances.volume]\nrel = 0.1\nweight = 2\n", "unknown key"),
        ('[general]\nignore_patterns = ["("]\n', "invalid regex"),
        ("[surface]\ndeflection = 0\n", "> 0"),
        ("[surface]\nsample_points = 0\n", "positive integer"),
        ("[surface]\nsample_points = true\n", "positive integer"),
        ("[matching]\niou_min = 1.5\n", "<= 1.0"),
        ("[gate\nvolume = true\n", "invalid TOML"),
        ("[gate]\nadded = 1\n", "boolean"),
        ("[gate]\nallow_added = [1]\n", "array of strings"),
    ],
)
def test_invalid_policy_raises_policy_error(policy_file, body, needle):
    with pytest.raises(PolicyError) as excinfo:
        Policy.load(policy_file(body))
    assert needle.lower() in str(excinfo.value).lower()


def test_missing_policy_file_raises(tmp_path):
    with pytest.raises(PolicyError, match="not found"):
        Policy.load(tmp_path / "does-not-exist.toml")

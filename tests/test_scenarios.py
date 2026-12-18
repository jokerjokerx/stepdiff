"""Synthetic ground-truth scenarios (12 classes) for the STEP-Diff engine.

Every case builds real STEP files with OpenCascade primitives via
``stepgen``; no binary fixtures are checked in.  The truth for each case is
known by construction:

01 identical models                      -> pass, zero false positives
02 whole-part translation                -> moved only, geometry unchanged
03 whole-part rotation                   -> moved only, geometry unchanged
04 fillet radius tweak                   -> volume/area/topology/Hausdorff fail
05 hole position offset                  -> same volume/topology, surface fails
06 hole radius change                    -> volume + Hausdorff fail
07 thickness micro-drift within tolerance-> pass (dual-threshold guard)
08 added part (gated, then allow-listed) -> fail -> pass
09 removed part (gated, then allow-listed)-> fail -> pass
10 rename + move of a rigid part         -> L2 fingerprint match, pass
11 re-export in INCH units (roundtrip)   -> pass, zero false positives
12 rename + geometry change beyond L2    -> L3 OBB IoU fallback match, fail
"""

from __future__ import annotations

import math
from pathlib import Path

import pytest

from stepdiff.diff import compare_models
from stepdiff.ingest import ingest_step
from stepdiff.policy import Policy
from stepgen import (
    Node,
    emit_step,
    loc_rotate,
    loc_translate,
    make_box,
    make_filleted_plate_with_hole,
    make_plate_with_hole,
    roundtrip_step,
)


def _standard_nodes(*, dz: float = 8.0, hole_radius: float = 5.0, hole_x: float = 20.0, hole_y: float = 15.0) -> list[Node]:
    return [
        Node("Plate", make_box(dz=dz)),
        Node("Bracket", make_plate_with_hole(hole_radius=hole_radius, hole_x=hole_x, hole_y=hole_y)),
    ]


def _standard(tmp_path: Path, name: str, **kwargs) -> Path:
    return emit_step(tmp_path / f"{name}.step", _standard_nodes(**kwargs))


def _run(base: Path, head: Path, policy_path: Path | None = None):
    policy = Policy.load(policy_path)
    return compare_models(ingest_step(base), ingest_step(head), policy)


def _part(report: dict, name: str) -> dict:
    return next(p for p in report["parts"] if p["name"] == name)


def _plain_policy(body: str, policy_file) -> Path:
    return policy_file(body)


# ---------------------------------------------------------------------------
# 01 identical
# ---------------------------------------------------------------------------
def test_01_identical_reimport_has_zero_false_positives(tmp_path):
    base = _standard(tmp_path, "base")
    head = _standard(tmp_path, "head")
    result = _run(base, head)
    report = result.report

    assert result.failed is False and result.exit_code == 0
    assert report["summary"]["status"] == "pass"
    assert report["summary"]["gate"]["reasons"] == []
    counts = report["summary"]["counts"]
    assert (counts["matched"], counts["l1_matches"], counts["unchanged"], counts["changed"]) == (2, 2, 2, 0)
    for part in report["parts"]:
        assert part["match_method"] == "L1"
        assert part["status"] == "unchanged"
        assert part["exceeded_metrics"] == []
        assert part["surface"]["computed"] is False
        assert part["surface"]["identical"] is True
        assert part["metrics"]["volume"]["exceeded"] is False
        assert part["metrics"]["volume"]["channels"][0]["delta"] == pytest.approx(0.0, abs=1e-6)


# ---------------------------------------------------------------------------
# 02 translation
# ---------------------------------------------------------------------------
def test_02_translation_only_is_not_a_geometry_change(tmp_path, policy_file):
    base = _standard(tmp_path, "base")
    head = emit_step(
        tmp_path / "head.step",
        [
            Node("Plate", make_box(), loc=loc_translate(25.0, -12.0, 7.0)),
            Node("Bracket", make_plate_with_hole(), loc=loc_translate(-18.0, 6.0, 3.0)),
        ],
    )
    result = _run(base, head)
    report = result.report
    counts = report["summary"]["counts"]

    assert result.failed is False and result.exit_code == 0
    assert counts["matched"] == 2
    assert counts["l1_matches"] == 2
    assert counts["changed"] == 0
    assert counts["moved"] == 2

    bracket = _part(report, "Bracket")
    assert bracket["changed"] is False
    assert bracket["moved"] is True and bracket["status"] == "moved"
    assert bracket["surface"]["computed"] is False and bracket["surface"]["identical"] is True
    assert bracket["placement"]["translation_mm"] == pytest.approx(math.sqrt(18**2 + 6**2 + 3**2), abs=1e-3)
    assert bracket["placement"]["rotation_deg"] == pytest.approx(0.0, abs=1e-6)
    assert bracket["metrics"]["volume"]["channels"][0]["delta"] == pytest.approx(0.0, abs=1e-6)

    # Enabling the optional placement gate turns the same diff into a failure.
    placement_policy = _plain_policy("[gate]\nplacement = true\n", policy_file)
    gated = _run(base, head, placement_policy)
    assert gated.failed is True and gated.exit_code == 2
    assert any("placement change on Bracket" in r for r in gated.report["summary"]["gate"]["reasons"])


# ---------------------------------------------------------------------------
# 03 rotation
# ---------------------------------------------------------------------------
def test_03_rotation_only_is_rigid_invariant(tmp_path):
    base = _standard(tmp_path, "base")
    axis = (1.0, 2.0, 3.0)
    # Rotate each part about its own volume centroid so the world centroid is
    # unchanged: the box centroid is (40, 25, 4); the 5 mm through-hole at
    # (20, 15) shifts the plate's centroid to the analytic value below.
    box_vol = 80.0 * 50.0 * 8.0
    hole_vol = math.pi * 5.0**2 * 8.0
    bracket_cx = (box_vol * 40.0 - hole_vol * 20.0) / (box_vol - hole_vol)
    bracket_cy = (box_vol * 25.0 - hole_vol * 15.0) / (box_vol - hole_vol)
    head = emit_step(
        tmp_path / "head.step",
        [
            Node("Plate", make_box(), loc=loc_rotate(axis, 73.0, origin=(40.0, 25.0, 4.0))),
            Node(
                "Bracket",
                make_plate_with_hole(),
                loc=loc_rotate(axis, 73.0, origin=(bracket_cx, bracket_cy, 4.0)),
            ),
        ],
    )
    result = _run(base, head)
    report = result.report
    counts = report["summary"]["counts"]

    assert result.failed is False and result.exit_code == 0
    assert counts["matched"] == 2 and counts["l1_matches"] == 2
    assert counts["changed"] == 0 and counts["moved"] == 2
    for part in report["parts"]:
        assert part["status"] == "moved" and part["moved"] and not part["changed"]
        assert part["surface"]["computed"] is False and part["surface"]["identical"] is True
        assert part["placement"]["rotation_deg"] == pytest.approx(73.0, abs=1e-2)
        assert part["placement"]["translation_mm"] == pytest.approx(0.0, abs=1e-3)
        for channel in part["metrics"]["volume"]["channels"]:
            assert channel["delta"] == pytest.approx(0.0, abs=1e-6)


# ---------------------------------------------------------------------------
# 04 fillet tweak
# ---------------------------------------------------------------------------
def test_04_fillet_radius_tweak_fails_volume_and_surface(tmp_path):
    base = emit_step(
        tmp_path / "base.step",
        [Node("Plate", make_box()), Node("Bracket", make_filleted_plate_with_hole(2.0))],
    )
    head = emit_step(
        tmp_path / "head.step",
        [Node("Plate", make_box()), Node("Bracket", make_filleted_plate_with_hole(2.5))],
    )
    result = _run(base, head)
    report = result.report

    assert result.failed is True and result.exit_code == 2
    part = _part(report, "Bracket")
    assert part["status"] == "changed" and part["changed"] is True
    assert part["match_method"] == "L1"
    assert part["metrics"]["volume"]["exceeded"] is True
    assert part["metrics"]["surface_area"]["exceeded"] is True
    assert "volume" in part["exceeded_metrics"] and "hausdorff" in part["exceeded_metrics"]
    assert part["surface"]["computed"] is True and part["surface"]["identical"] is False
    # Fillets r2 -> r2.5: the corner blend patch differs by ~0.4 mm diagonally
    # (sphere-octant centre moves sqrt(3)*0.5), tessellation included.
    assert part["surface"]["hausdorff_mm"] == pytest.approx(0.45, abs=0.08)
    assert part["surface"]["hausdorff_mm"] > part["surface"]["tolerance_mm"]
    assert part["metrics"]["volume"]["channels"][0]["rel"] < 0.0  # fillet grew -> volume shrank
    reasons = report["summary"]["gate"]["reasons"]
    assert any("volume drift on Bracket" in r for r in reasons)
    assert any("surface distance on Bracket" in r for r in reasons)


# ---------------------------------------------------------------------------
# 05 hole offset
# ---------------------------------------------------------------------------
def test_05_hole_position_offset_keeps_volume_but_fails_surface(tmp_path):
    base = _standard(tmp_path, "base", hole_x=20.0)
    head = _standard(tmp_path, "head", hole_x=28.0)
    result = _run(base, head)
    report = result.report

    assert result.failed is True and result.exit_code == 2
    part = _part(report, "Bracket")
    assert part["changed"] is True
    assert part["metrics"]["volume"]["exceeded"] is False
    assert part["metrics"]["volume"]["channels"][0]["delta"] == pytest.approx(0.0, abs=1e-4)
    assert part["topology"]["changed"] is False
    assert part["surface"]["computed"] is True and part["surface"]["exceeded"] is True
    # A 5 mm radius hole moving 8 mm: max surface deviation stays below 2*r=10 mm.
    assert 3.5 < part["surface"]["hausdorff_mm"] < 10.0
    assert part["surface"]["hausdorff_base_to_head_mm"] > 0.0
    assert part["surface"]["hausdorff_head_to_base_mm"] > 0.0
    assert "hausdorff" in part["exceeded_metrics"]
    assert any("surface distance on Bracket" in r for r in report["summary"]["gate"]["reasons"])
    # Other part untouched.
    assert _part(report, "Plate")["status"] == "unchanged"


# ---------------------------------------------------------------------------
# 06 hole radius
# ---------------------------------------------------------------------------
def test_06_hole_radius_change_fails_volume_and_hausdorff(tmp_path):
    base = _standard(tmp_path, "base", hole_radius=5.0)
    head = _standard(tmp_path, "head", hole_radius=6.0)
    result = _run(base, head)
    report = result.report

    assert result.failed is True and result.exit_code == 2
    part = _part(report, "Bracket")
    expected_delta = math.pi * (6.0**2 - 5.0**2) * 8.0
    assert part["metrics"]["volume"]["channels"][0]["delta"] == pytest.approx(-expected_delta, rel=1e-3)
    assert part["metrics"]["volume"]["exceeded"] is True
    assert part["metrics"]["surface_area"]["exceeded"] is True
    assert part["surface"]["hausdorff_mm"] == pytest.approx(1.0, abs=0.05)
    assert part["surface"]["exceeded"] is True
    assert part["topology"]["changed"] is False  # same face/edge counts, only radii moved
    assert part["topology"]["base"]["faces"] == part["topology"]["head"]["faces"]
    assert "volume" in part["exceeded_metrics"] and "hausdorff" in part["exceeded_metrics"]


# ---------------------------------------------------------------------------
# 07 micro thickness drift within tolerance
# ---------------------------------------------------------------------------
def test_07_thickness_micro_drift_within_tolerance_passes(tmp_path):
    base = _standard(tmp_path, "base")
    head = _standard(tmp_path, "head", dz=8.0001)
    result = _run(base, head)
    report = result.report

    assert result.failed is False and result.exit_code == 0
    plate = _part(report, "Plate")
    volume = plate["metrics"]["volume"]
    assert volume["exceeded"] is False
    # 80 * 50 * 0.0001 = 0.4 mm^3, far below both the absolute allowance and
    # 0.1 % (32 mm^3) of the base volume.
    assert volume["channels"][0]["delta"] == pytest.approx(0.4, abs=0.02)
    assert volume["channels"][0]["tolerance"] == pytest.approx(32.0, rel=1e-6)
    assert plate["metrics"]["obb_dims"]["exceeded"] is False
    assert plate["metrics"]["principal_moments"]["exceeded"] is False
    assert plate["changed"] is False
    assert plate["surface"]["exceeded"] is False
    assert plate["surface"]["computed"] is True
    assert 0.0 < plate["surface"]["hausdorff_mm"] < 0.001
    assert report["summary"]["gate"]["reasons"] == []
    assert report["summary"]["counts"]["changed"] == 0


# ---------------------------------------------------------------------------
# 08 added part
# ---------------------------------------------------------------------------
def test_08_added_part_fails_then_allow_rule_passes(tmp_path, policy_file):
    base = _standard(tmp_path, "base")
    head = emit_step(
        tmp_path / "head.step",
        [*_standard_nodes(), Node("NewBracket", make_box(10.0, 10.0, 10.0, origin=(100.0, 0.0, 0.0)))],
    )
    result = _run(base, head)
    report = result.report

    assert result.failed is True and result.exit_code == 2
    assert report["summary"]["counts"]["added"] == 1
    assert len(report["added"]) == 1
    added = report["added"][0]
    assert added["path"] == "TopAsm/NewBracket"
    assert added["gated"] is True and added["allowed"] is False
    assert any("part added: TopAsm/NewBracket" in r for r in report["summary"]["gate"]["reasons"])

    allow_policy = _plain_policy('[gate]\nallow_added = ["NewBracket"]\n', policy_file)
    allowed = _run(base, head, allow_policy)
    assert allowed.failed is False and allowed.exit_code == 0
    item = allowed.report["added"][0]
    assert item["allowed"] is True and item["gated"] is False
    assert allowed.report["summary"]["counts"]["added"] == 1


# ---------------------------------------------------------------------------
# 09 removed part
# ---------------------------------------------------------------------------
def test_09_removed_part_fails_then_allow_rule_passes(tmp_path, policy_file):
    base = _standard(tmp_path, "base")
    head = emit_step(tmp_path / "head.step", [Node("Plate", make_box())])
    result = _run(base, head)
    report = result.report

    assert result.failed is True and result.exit_code == 2
    assert report["summary"]["counts"]["removed"] == 1
    removed = report["removed"][0]
    assert removed["path"] == "TopAsm/Bracket"
    assert removed["gated"] is True
    assert any("part removed: TopAsm/Bracket" in r for r in report["summary"]["gate"]["reasons"])

    allow_policy = _plain_policy('[gate]\nallow_removed = ["^TopAsm/Bracket$"]\n', policy_file)
    allowed = _run(base, head, allow_policy)
    assert allowed.failed is False and allowed.exit_code == 0
    assert allowed.report["removed"][0]["allowed"] is True
    assert allowed.report["removed"][0]["gated"] is False


# ---------------------------------------------------------------------------
# 10 rename + move, L2 rigid-invariant fingerprint
# ---------------------------------------------------------------------------
def test_10_renamed_and_moved_part_matches_by_l2_fingerprint(tmp_path, policy_file):
    base = _standard(tmp_path, "base")
    head = emit_step(
        tmp_path / "head.step",
        [
            Node("Plate", make_box()),
            Node("Bracket_v2", make_plate_with_hole(), loc=loc_translate(12.0, -8.0, 4.0)),
        ],
    )
    result = _run(base, head)
    report = result.report
    counts = report["summary"]["counts"]

    assert result.failed is False and result.exit_code == 0
    assert counts["l1_matches"] == 1 and counts["l2_matches"] == 1 and counts["l3_matches"] == 0
    assert counts["renamed"] == 1 and counts["moved"] == 1 and counts["changed"] == 0
    assert counts["added"] == 0 and counts["removed"] == 0

    part = _part(report, "Bracket_v2")
    assert part["base_name"] == "Bracket"
    assert part["base_path"] == "TopAsm/Bracket"
    assert part["head_path"] == "TopAsm/Bracket_v2"
    assert part["match_method"] == "L2"
    assert part["match_confidence"] == pytest.approx(1.0, abs=1e-6)
    assert part["renamed"] is True and part["moved"] is True and part["changed"] is False
    assert part["surface"]["computed"] is False and part["surface"]["identical"] is True
    assert part["metrics"]["volume"]["channels"][0]["delta"] == pytest.approx(0.0, abs=1e-6)

    # Rename + placement gates are opt-in: fail only when explicitly enabled.
    strict_policy = _plain_policy("[gate]\nrenamed = true\nplacement = true\n", policy_file)
    strict = _run(base, head, strict_policy)
    assert strict.failed is True and strict.exit_code == 2
    reasons = strict.report["summary"]["gate"]["reasons"]
    assert any("renamed: TopAsm/Bracket" in r for r in reasons)
    assert any("placement change on Bracket_v2" in r for r in reasons)


# ---------------------------------------------------------------------------
# 11 re-export equivalence (INCH units + full XCAF roundtrip)
# ---------------------------------------------------------------------------
def test_11_reexport_in_inch_units_has_zero_false_positives(tmp_path):
    base = _standard(tmp_path, "base")
    # A different writer round: re-import through XCAF and export in inches.
    head = roundtrip_step(base, tmp_path / "head_inch.step", unit="INCH")
    head_text = Path(head).read_text(encoding="utf-8", errors="ignore")
    assert "CONVERSION_BASED_UNIT" in head_text and "INCH" in head_text

    head_model = ingest_step(head)
    assert head_model.source.length_unit == "INCH"
    assert head_model.source.length_unit_scale_mm == pytest.approx(25.4)  # mm per inch
    assert [i.path for i in head_model.instances] == ["TopAsm/Plate", "TopAsm/Bracket"]
    assert head_model.source.schema.startswith("AUTOMOTIVE_DESIGN")

    result = compare_models(ingest_step(base), head_model, Policy.load(None))
    report = result.report
    assert result.failed is False and result.exit_code == 0
    counts = report["summary"]["counts"]
    assert counts["matched"] == 2 and counts["l1_matches"] == 2
    assert counts["unchanged"] == 2 and counts["changed"] == 0 and counts["moved"] == 0
    for part in report["parts"]:
        assert part["exceeded_metrics"] == []
        assert part["surface"]["computed"] is False and part["surface"]["identical"] is True
        for name in ("volume", "surface_area", "obb_dims", "principal_moments"):
            assert part["metrics"][name]["exceeded"] is False
            for channel in part["metrics"][name]["channels"]:
                assert channel["delta"] == pytest.approx(0.0, abs=1e-4)
    assert report["base"]["length_unit"] == "MM"
    assert report["head"]["length_unit"] == "INCH"


# ---------------------------------------------------------------------------
# 12 L3 OBB IoU fallback (rename + geometry change beyond L2 fingerprint)
# ---------------------------------------------------------------------------
def test_12_rename_with_large_geometry_change_matches_by_l3_obb_iou(tmp_path):
    base = _standard(tmp_path, "base", hole_radius=5.0)
    head = emit_step(
        tmp_path / "head.step",
        [Node("Plate", make_box()), Node("BracketX", make_plate_with_hole(hole_radius=7.0))],
    )
    result = _run(base, head)
    report = result.report
    counts = report["summary"]["counts"]

    assert result.failed is True and result.exit_code == 2
    assert counts["l1_matches"] == 1
    assert counts["l2_matches"] == 0  # hole radius 5 -> 7 changes the fingerprint by ~1.9 %
    assert counts["l3_matches"] == 1
    assert counts["added"] == 0 and counts["removed"] == 0

    part = _part(report, "BracketX")
    assert part["base_name"] == "Bracket"
    assert part["match_method"] == "L3"
    assert 0.9 < part["l3_iou"] <= 1.0  # identical outer OBB, only the hole changed
    assert 0.0 < part["match_confidence"] <= 1.0
    assert part["renamed"] is True
    assert part["changed"] is True
    assert part["metrics"]["volume"]["exceeded"] is True
    assert part["surface"]["computed"] is True and part["surface"]["exceeded"] is True
    # Cylindrical hole wall radius 5 -> 7: radial deviation is 2.0 mm.
    assert part["surface"]["hausdorff_mm"] == pytest.approx(2.0, abs=0.1)
    assert "hausdorff" in part["exceeded_metrics"]

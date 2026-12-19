"""Adversarial hardening regressions for the diff engine.

Each test builds tiny STEP models with the Opencascade primitives in
``tests/stepgen.py`` so every case runs in well under two seconds.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from stepdiff.diff import compare_models
from stepdiff.diff import engine as engine_module
from stepdiff.ingest import ingest_step
from stepdiff.ingest.metrics import compute_shape_metrics
from stepdiff.models import StepDiffError
from stepdiff.policy import Policy
from stepgen import (
    Node,
    emit_step,
    loc_translate,
    make_box,
    make_plate_with_hole,
)


def _run(base: Path, head: Path, policy_path: Path | None = None):
    return compare_models(ingest_step(base), ingest_step(head), Policy.load(policy_path))


# ---------------------------------------------------------------------------
# Duplicate sibling names: the ingest-assigned "#k" suffix is not identity
# ---------------------------------------------------------------------------
def test_duplicate_auto_suffix_swap_matches_by_fingerprint_and_is_order_stable(tmp_path):
    small = make_box(dx=20.0, dy=10.0, dz=5.0)
    big = make_box(dx=30.0, dy=10.0, dz=5.0)
    base_nodes = [
        Node("Part", small, loc=loc_translate(0.0, 0.0, 0.0)),
        Node("Part", big, loc=loc_translate(100.0, 0.0, 0.0)),
    ]
    # Moving the small sibling past the big one swaps the centroid-ordered
    # suffixes assigned by ingest.
    head_nodes = [
        Node("Part", small, loc=loc_translate(300.0, 0.0, 0.0)),
        Node("Part", big, loc=loc_translate(100.0, 0.0, 0.0)),
    ]
    head_nodes_rev = [
        Node("Part", big, loc=loc_translate(100.0, 0.0, 0.0)),
        Node("Part", small, loc=loc_translate(300.0, 0.0, 0.0)),
    ]
    base_path = emit_step(tmp_path / "base.step", base_nodes)
    head_path = emit_step(tmp_path / "head.step", head_nodes)
    head_rev_path = emit_step(tmp_path / "head_rev.step", head_nodes_rev)

    result = _run(base_path, head_path)
    report = result.report
    counts = report["summary"]["counts"]
    assert (counts["matched"], counts["l1_matches"], counts["l2_matches"]) == (2, 0, 2)
    assert (counts["changed"], counts["moved"], counts["renamed"]) == (0, 1, 0)
    assert counts["added"] == 0 and counts["removed"] == 0
    assert report["summary"]["status"] == "pass"
    assert report["summary"]["gate"]["failed"] is False
    assert result.exit_code == 0

    parts = {p["head_path"]: p for p in report["parts"]}
    # head #1 is the big box at x=100 and must pair with base #2, not base #1.
    big_part = parts["TopAsm/Part#1"]
    assert big_part["base_path"] == "TopAsm/Part#2"
    assert big_part["match_method"] == "L2"
    assert big_part["status"] == "unchanged" and big_part["moved"] is False
    assert big_part["renamed"] is False
    assert big_part["changed"] is False
    small_part = parts["TopAsm/Part#2"]
    assert small_part["base_path"] == "TopAsm/Part#1"
    assert small_part["match_method"] == "L2"
    assert small_part["status"] == "moved" and small_part["moved"] is True
    assert small_part["changed"] is False and small_part["renamed"] is False
    assert small_part["placement"]["translation_mm"] == pytest.approx(300.0, abs=1e-3)

    def _signature(rep: dict):
        return [
            (
                p["head_path"],
                p["base_path"],
                p["match_method"],
                p["status"],
                p["renamed"],
                p["moved"],
                p["changed"],
            )
            for p in rep["parts"]
        ]

    # Reversing the assembly child order changes neither pairing nor report.
    result_rev = _run(base_path, head_rev_path)
    assert result_rev.exit_code == 0
    assert _signature(result_rev.report) == _signature(report)
    assert result_rev.report["summary"]["counts"] == counts
    assert result_rev.report["summary"]["gate"]["reasons"] == report["summary"]["gate"]["reasons"]


def test_literal_hash_suffix_in_user_name_still_counts_as_renamed(tmp_path):
    base = emit_step(tmp_path / "b.step", [Node("Part#1", make_box())])
    head = emit_step(tmp_path / "h.step", [Node("Part#2", make_box())])
    report = _run(base, head).report
    part = report["parts"][0]
    assert part["match_method"] == "L2"
    assert part["base_path"] == "TopAsm/Part#1"
    assert part["head_path"] == "TopAsm/Part#2"
    assert part["renamed"] is True


def test_same_shape_lifecycle_cannot_be_determined_by_geometry(tmp_path, policy_file):
    # These snapshots are equally consistent with "rename and move" or
    # "replace with an identical part". No identity metadata is available.
    base = emit_step(tmp_path / "base.step", [Node("Old", make_box(20.0, 10.0, 5.0))])
    head = emit_step(
        tmp_path / "head.step",
        [Node("New", make_box(20.0, 10.0, 5.0), loc=loc_translate(250.0, 0.0, 0.0))],
    )
    strict = policy_file("[gate]\nrenamed = true\nplacement = true\n")
    for policy, expected_code in ((None, 0), (strict, 2)):
        result = _run(base, head, policy)
        assert result.exit_code == expected_code
        report = result.report
        counts = report["summary"]["counts"]
        assert (counts["matched"], counts["l2_matches"], counts["renamed"], counts["moved"]) == (1, 1, 1, 1)
        assert not any(counts[k] for k in ("changed", "added", "removed"))
        part = report["parts"][0]
        assert (part["base_path"], part["head_path"]) == ("TopAsm/Old", "TopAsm/New")
        assert part["placement"]["translation_mm"] == pytest.approx(250.0, abs=1e-3)
        reasons = report["summary"]["gate"]["reasons"]
        if policy is None:
            assert not reasons
        else:
            assert any("placement change on New" in reason for reason in reasons)
            assert any("renamed: TopAsm/Old" in reason for reason in reasons)


# ---------------------------------------------------------------------------
# Chirality: mirror images share every rigid invariant, so the fast path must
# not skip the surface comparison for them.
# ---------------------------------------------------------------------------
def _blind_pocket_plate():
    from OCP.BRepAlgoAPI import BRepAlgoAPI_Cut
    from OCP.BRepPrimAPI import BRepPrimAPI_MakeBox, BRepPrimAPI_MakeCylinder
    from OCP.gp import gp_Ax2, gp_Dir, gp_Pnt

    box = BRepPrimAPI_MakeBox(gp_Pnt(0.0, 0.0, 0.0), 80.0, 50.0, 8.0).Shape()
    pocket = BRepPrimAPI_MakeCylinder(
        gp_Ax2(gp_Pnt(20.0, 15.0, 4.0), gp_Dir(0.0, 0.0, 1.0)), 6.0, 10.0
    ).Shape()
    return BRepAlgoAPI_Cut(box, pocket).Shape()


def _mirror_about_centroid(shape):
    from OCP.BRepBuilderAPI import BRepBuilderAPI_Transform
    from OCP.gp import gp_Ax2, gp_Dir, gp_Pnt, gp_Trsf

    centroid = compute_shape_metrics(shape).centroid
    trsf = gp_Trsf()
    trsf.SetMirror(gp_Ax2(gp_Pnt(float(centroid[0]), float(centroid[1]), float(centroid[2])), gp_Dir(0.0, 0.0, 1.0)))
    return BRepBuilderAPI_Transform(shape, trsf, True).Shape()


def test_mirrored_chiral_part_is_not_waved_through_by_fast_path(tmp_path):
    shape = _blind_pocket_plate()
    mirrored = _mirror_about_centroid(shape)
    base = emit_step(tmp_path / "base.step", [Node("Plate", shape)])
    head = emit_step(tmp_path / "head.step", [Node("Plate", mirrored)])
    result = _run(base, head)
    report = result.report
    part = report["parts"][0]
    assert part["match_method"] == "L1"
    assert part["surface"]["computed"] is True
    assert part["surface"]["identical"] is False
    assert part["changed"] is True
    assert "hausdorff" in part["exceeded_metrics"]
    assert result.exit_code == 2
    assert report["summary"]["gate"]["failed"] is True
    assert any("surface distance on Plate" in reason for reason in report["summary"]["gate"]["reasons"])


# ---------------------------------------------------------------------------
# Surface check failure must fail closed when the hausdorff gate is enabled.
# ---------------------------------------------------------------------------
def test_surface_comparison_exception_fails_gate_when_hausdorff_enabled(tmp_path, monkeypatch):
    base = emit_step(
        tmp_path / "base.step",
        [
            Node("Plate", make_box()),
            Node("Bracket", make_plate_with_hole(hole_x=20.0)),
        ],
    )
    head = emit_step(
        tmp_path / "head.step",
        [
            Node("Plate", make_box()),
            Node("Bracket", make_plate_with_hole(hole_x=28.0)),
        ],
    )

    def _raise(*_args, **_kwargs):
        raise StepDiffError("synthetic surface failure")

    monkeypatch.setattr(engine_module, "compare_surfaces", _raise)
    result = _run(base, head)
    report = result.report
    bracket = next(p for p in report["parts"] if p["name"] == "Bracket")
    assert bracket["surface"]["computed"] is False
    assert bracket["surface"]["identical"] is False
    assert "synthetic surface failure" in bracket["surface"]["skipped_reason"]
    assert result.exit_code == 2
    gate = report["summary"]["gate"]
    assert gate["failed"] is True
    assert gate["failed_count"] == len(gate["reasons"]) == len(set(gate["reasons"]))
    assert any("could not be completed" in reason for reason in gate["reasons"])


# ---------------------------------------------------------------------------
# Non-gated metric drift marks a part changed but must not fail the gate.
# ---------------------------------------------------------------------------
def test_nongated_metric_drift_is_changed_but_does_not_fail_when_hausdorff_off(tmp_path, policy_file):
    base = emit_step(
        tmp_path / "base.step",
        [
            Node("Plate", make_box()),
            Node("Bracket", make_plate_with_hole(hole_x=20.0)),
        ],
    )
    head = emit_step(
        tmp_path / "head.step",
        [
            Node("Plate", make_box()),
            Node("Bracket", make_plate_with_hole(hole_x=28.0)),
        ],
    )
    policy_path = policy_file("[gate]\nhausdorff = false\n")
    result = _run(base, head, policy_path)
    report = result.report
    bracket = next(p for p in report["parts"] if p["name"] == "Bracket")
    assert bracket["changed"] is True
    assert "principal_moments" in bracket["exceeded_metrics"]
    assert bracket["metrics"]["principal_moments"]["exceeded"] is True
    assert bracket["metrics"]["principal_moments"]["gated"] is False
    assert bracket["metrics"]["volume"]["exceeded"] is False
    assert report["summary"]["counts"]["changed"] == 1
    assert report["summary"]["status"] == "pass"
    assert report["summary"]["gate"]["failed"] is False
    assert report["summary"]["gate"]["reasons"] == []
    assert result.exit_code == 0

"""Fast regressions for the independent audit-core findings (lead fixes).

These lock the F2 placement-delta correction and the F4 chirality
fail-close behaviour found during the three-way audit.  F5 (SI unit scale:
mm == 1.0, inch == 25.4) is covered by the updated assertions in
``test_part21.py``, ``test_ingest_xcaf.py`` and ``test_scenarios.py``.

Every case builds tiny STEP models via :mod:`stepgen` and runs the real
ingest + compare pipeline; no browser is required (the end-to-end badge
behaviour is additionally covered by ``test_viewer_browser.py``).
"""

from __future__ import annotations

from types import SimpleNamespace

import numpy as np
import pytest

from stepdiff.diff import compare_models
from stepdiff.diff import engine as engine_module
from stepdiff.ingest import ingest_step
from stepdiff.policy import Policy
from stepgen import Node, emit_step, loc_translate, make_box, make_plate_with_hole


def _run(base, head):
    return compare_models(ingest_step(base), ingest_step(head), Policy.load(None))


def _part(result, name: str) -> dict:
    return next(p for p in result.report["parts"] if p["name"] == name)


# ---------------------------------------------------------------------------
# F2: in-place geometry edit must not be reported as a rigid placement move.
#
# The old _placement_delta compared the two *world volume centroids*. A feature
# edit that moves material inside a part (hole_x 20 -> 28) shifts the volume
# centroid even though the instance world matrix is byte-for-byte identical,
# producing a false moved/translation. Placement must instead track a fixed
# material reference (the base local centroid) through both instance poses.
# ---------------------------------------------------------------------------
def test_inplace_feature_edit_is_not_a_rigid_move(tmp_path):
    base = emit_step(
        tmp_path / "base.step",
        [Node("Plate", make_box()), Node("Bracket", make_plate_with_hole(hole_x=20.0))],
    )
    head = emit_step(
        tmp_path / "head.step",
        [Node("Plate", make_box()), Node("Bracket", make_plate_with_hole(hole_x=28.0))],
    )

    result = _run(base, head)
    bracket = _part(result, "Bracket")

    # The geometry genuinely changed (Hausdorff gate still fails)...
    assert bracket["changed"] is True
    assert bracket["status"] == "changed"
    assert "hausdorff" in bracket["exceeded_metrics"]
    # ...but the assembly placement did not move: identical instance poses.
    assert bracket["moved"] is False
    assert bracket["placement"]["moved"] is False
    assert bracket["placement"]["translation_mm"] == pytest.approx(0.0, abs=1e-6)
    # The false centroid drift must not inflate the moved counter either.
    assert result.report["summary"]["counts"]["moved"] == 0


def test_genuine_rigid_translation_still_reports_moved(tmp_path):
    # Same geometry, only the instance location changes: a real +20 mm shift.
    base = emit_step(
        tmp_path / "base.step",
        [Node("M", make_box(20.0, 15.0, 10.0), loc=loc_translate(10.0, 0.0, 0.0))],
    )
    head = emit_step(
        tmp_path / "head.step",
        [Node("M", make_box(20.0, 15.0, 10.0), loc=loc_translate(30.0, 0.0, 0.0))],
    )

    result = _run(base, head)
    moved_part = _part(result, "M")

    assert moved_part["changed"] is False
    assert moved_part["moved"] is True
    assert moved_part["status"] == "moved"
    assert moved_part["placement"]["moved"] is True
    assert moved_part["placement"]["translation_mm"] == pytest.approx(20.0, abs=1e-3)
    assert result.report["summary"]["counts"]["moved"] == 1


# ---------------------------------------------------------------------------
# F4: chirality signature must fail CLOSED when no vertices are available.
#
# A vertex-less shape used to return the finite signature 0.0, which the
# identical fast path could trust as "achiral / same". Returning None forces
# the full L3 surface comparison instead.
# ---------------------------------------------------------------------------
def test_chirality_signature_none_for_vertexless_shape():
    from OCP.BRep import BRep_Builder
    from OCP.TopoDS import TopoDS_Compound

    empty_compound = TopoDS_Compound()
    BRep_Builder().MakeCompound(empty_compound)  # valid shape, zero sub-shapes

    proto = SimpleNamespace(
        shape=empty_compound,
        metrics=SimpleNamespace(
            principal_axes=np.eye(3),
            centroid=np.zeros(3),
            char_size=1.0,
        ),
    )

    assert engine_module._vertex_chirality_signature(proto) is None

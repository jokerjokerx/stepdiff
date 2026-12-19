"""Check rendered world geometry at the offline report interface."""
import json
import re

import numpy as np
import pytest

from stepdiff.diff import compare_models
from stepdiff.diff.meshing import mesh_for_prototype
from stepdiff.ingest import ingest_step
from stepdiff.policy import Policy
from stepdiff.reporters import render_html, render_json
from stepgen import Node, emit_step, loc_translate, make_box, make_plate_with_hole


def _embedded(html):
    match = re.search(r'<script id="stepdiff-data" type="application/json">(.*?)</script>', html, re.S)
    assert match is not None
    return json.loads(match.group(1))


def _world(view, entry, role):
    points = np.asarray(view["meshes"][entry[f"geo_{role}"]]["positions"]).reshape(-1, 3)
    matrix = np.asarray(entry[f"world_{role}"]).reshape(4, 4)
    return points @ matrix[:3, :3].T + matrix[:3, 3]


def test_changed_mesh_is_aligned_once_without_changing_report_or_pure_move(tmp_path):
    base = emit_step(tmp_path / "base.step", [
        Node("Edited", make_plate_with_hole(hole_x=20.0), loc=loc_translate(12, 5, 0)),
        Node("MoveOnly", make_box(dx=40), loc=loc_translate(0, 0, 30)),
    ])
    head = emit_step(tmp_path / "head.step", [
        Node("Edited", make_plate_with_hole(hole_x=28.0), loc=loc_translate(25, 5, 0)),
        Node("MoveOnly", make_box(dx=40), loc=loc_translate(0, 0, 70)),
    ])
    policy = Policy.load(None)
    diff = compare_models(ingest_step(base), ingest_step(head), policy)
    report_before = render_json(diff)
    payload = _embedded(render_html(diff))
    view = payload["view"]
    edited, moved = (next(e for e in view["parts"] if e["name"] == name) for name in ("Edited", "MoveOnly"))
    outcome = next(p for p in diff.part_reports if p.pair.head.name == "Edited")
    surface = outcome.surface
    assert outcome.changed and outcome.moved and surface.computed
    assert surface.rotation is not None and surface.translation is not None
    assert not np.allclose(surface.rotation, np.eye(3)) or not np.allclose(surface.translation, 0.0)

    # Independently project the unsampled raw mesh once into the aligned
    # Head frame, then place it at the real Head occurrence.
    raw = mesh_for_prototype(outcome.pair.base.proto, policy.surface).vertices
    aligned = (surface.rotation @ raw.T).T + surface.translation
    head_world = outcome.pair.head.world
    expected = (head_world[:3, :3] @ aligned.T).T + head_world[:3, 3]
    np.testing.assert_allclose(_world(view, edited, "base"), expected, rtol=0, atol=1e-4)

    assert moved["status"] == "moved"
    assert np.min(_world(view, moved, "base")[:, 2]) == pytest.approx(30)
    assert np.min(_world(view, moved, "head")[:, 2]) == pytest.approx(70)
    assert outcome.placement["translation_mm"] == pytest.approx(13)
    assert diff.exit_code == 2
    assert payload["report"] == json.loads(report_before)
    assert render_json(diff) == report_before


def test_recorded_demo_projects_bracket_once_without_changing_historical_measurements(project_root):
    demo = project_root / "examples/demo"
    payload = _embedded((demo / "diff_3d.html").read_text(encoding="utf-8"))
    view = payload["view"]
    bracket = next(e for e in view["parts"] if e["name"] == "Bracket")
    # Historical Base vertices already include the recorded alignment. With
    # one projection their maximum X is 61.5988 mm, not the doubled 63.1541.
    assert np.max(_world(view, bracket, "base")[:, 0]) == pytest.approx(61.5988, abs=1e-4)
    assert payload["report"] == json.loads((demo / "report.json").read_text(encoding="utf-8"))

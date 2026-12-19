"""XCAF ingestion tests: assembly transforms, shared prototypes, units, errors."""

from __future__ import annotations

import math

import numpy as np
import pytest

from stepdiff.diff import compare_models
from stepdiff.ingest import ingest_step
from stepdiff.models import IngestError
from stepdiff.policy import Policy
from stepgen import Node, emit_step, loc_rotate, loc_translate, make_box, roundtrip_step


@pytest.fixture
def nested_shared_prototype_step(tmp_path):
    block = make_box(10.0, 20.0, 30.0)  # local centroid (5, 10, 15)
    plate = make_box(80.0, 50.0, 8.0)  # local centroid (40, 25, 4)
    children = [
        Node(
            "SubAsm",
            loc=loc_rotate((0.0, 0.0, 1.0), 90.0),
            children=[
                Node("Block", shape=block, reuse="block"),
                Node("Block", shape=block, reuse="block", loc=loc_translate(10.0, 0.0, 0.0)),
            ],
        ),
        Node("Block", shape=block, reuse="block", loc=loc_translate(100.0, 0.0, 0.0)),
        Node("Plate", shape=plate),
    ]
    return emit_step(tmp_path / "nested.step", children, root="TopAsm")


def test_nested_assembly_world_transforms_and_shared_prototypes(nested_shared_prototype_step):
    model = ingest_step(nested_shared_prototype_step)

    assert model.source.root_names == ["TopAsm"]
    assert model.source.length_unit == "MM"
    assert model.source.schema.upper().startswith("AUTOMOTIVE_DESIGN")
    file_name = model.source.header.get("file_name", {})
    assert isinstance(file_name.get("name"), str) and file_name["name"]
    assert isinstance(file_name.get("time_stamp"), str)
    assert model.source.header.get("file_schema")

    # Shared XCAF prototype label -> a single measured prototype with two entries.
    assert len(model.prototypes) == 2
    by_path = {inst.path: inst for inst in model.instances}
    assert set(by_path) == {
        "TopAsm/Block",
        "TopAsm/Plate",
        "TopAsm/SubAsm/Block#1",
        "TopAsm/SubAsm/Block#2",
    }
    assert len(model.instances) == 4

    # Duplicate-named siblings are ranked by world centroid (y: 5 then 15 here).
    sub1, sub2 = by_path["TopAsm/SubAsm/Block#1"], by_path["TopAsm/SubAsm/Block#2"]
    assert sub1.proto is sub2.proto
    assert sub1.proto is by_path["TopAsm/Block"].proto
    assert sub1.proto.proto_id == sub2.proto.proto_id == by_path["TopAsm/Block"].proto.proto_id

    # 90 deg rotation about +Z maps (x, y, z) -> (-y, x, z).
    rz90 = np.array([[0.0, -1.0, 0.0], [1.0, 0.0, 0.0], [0.0, 0.0, 1.0]])
    assert np.allclose(sub1.world_rotation, rz90, atol=1e-9)
    assert np.allclose(sub2.world_rotation, rz90, atol=1e-9)
    assert np.allclose(sub1.world_centroid, [-10.0, 5.0, 15.0], atol=1e-6)
    assert np.allclose(sub2.world_centroid, [-10.0, 15.0, 15.0], atol=1e-6)

    direct = by_path["TopAsm/Block"]
    assert np.allclose(direct.world_rotation, np.eye(3), atol=1e-9)
    assert np.allclose(direct.world_centroid, [105.0, 10.0, 15.0], atol=1e-6)

    plate_inst = by_path["TopAsm/Plate"]
    assert np.allclose(plate_inst.world_centroid, [40.0, 25.0, 4.0], atol=1e-6)
    assert plate_inst.proto is not direct.proto

    # Metrics are measured in each prototype's local frame.
    block_proto = direct.proto
    assert block_proto.metrics.volume == pytest.approx(6000.0, rel=1e-9)
    assert sorted(block_proto.metrics.obb_dims.round(6).tolist()) == [10.0, 20.0, 30.0]
    assert np.allclose(block_proto.metrics.centroid, [5.0, 10.0, 15.0], atol=1e-6)
    assert plate_inst.proto.metrics.volume == pytest.approx(32000.0, rel=1e-9)
    assert sorted(plate_inst.proto.metrics.obb_dims.round(6).tolist()) == [8.0, 50.0, 80.0]

    # Topology of a plain box: 6 faces, 12 edges, 1 shell, 1 solid, 8 vertices.
    topo = block_proto.metrics.topology
    assert topo == {"faces": 6, "edges": 12, "shells": 1, "solids": 1, "vertices": 8}


def test_nested_shared_prototype_roundtrip_preserves_all_occurrences(nested_shared_prototype_step, tmp_path):
    base = ingest_step(nested_shared_prototype_step)
    head = ingest_step(roundtrip_step(nested_shared_prototype_step, tmp_path / "roundtrip.step", unit="MM"))

    for model in (base, head):
        assert len(model.instances) == 4
        assert len(model.prototypes) == 2
        blocks = [part for part in model.instances if part.name == "Block"]
        assert len(blocks) == 3 and all(part.proto is blocks[0].proto for part in blocks)

    diff = compare_models(base, head, Policy.load(None))
    counts = diff.report["summary"]["counts"]
    assert diff.exit_code == 0
    assert (counts["matched"], counts["unchanged"], counts["l1_matches"]) == (4, 4, 4)
    assert not any(counts[k] for k in ("changed", "moved", "renamed", "added", "removed"))
    assert all(part["base_path"] == part["head_path"] for part in diff.report["parts"])


def test_identical_named_siblings_get_centroid_ordered_suffixes(tmp_path):
    children = [
        Node("Cube", shape=make_box(10.0, 10.0, 10.0), loc=loc_translate(30.0, 0.0, 0.0)),
        Node("Cube", shape=make_box(10.0, 10.0, 10.0), loc=loc_translate(10.0, 0.0, 0.0)),
        Node("Cube", shape=make_box(10.0, 10.0, 10.0), loc=loc_translate(20.0, 0.0, 0.0)),
    ]
    model = ingest_step(emit_step(tmp_path / "cubes.step", children))

    by_path = {inst.path: inst for inst in model.instances}
    assert set(by_path) == {"TopAsm/Cube#1", "TopAsm/Cube#2", "TopAsm/Cube#3"}
    xs = [by_path[f"TopAsm/Cube#{i}"].world_centroid[0] for i in (1, 2, 3)]
    assert np.allclose(xs, [15.0, 25.0, 35.0], atol=1e-6)
    for inst in model.instances:
        assert inst.name == "Cube"
        assert inst.path_parts[-1] == inst.path.rsplit("/", 1)[-1]


def test_inch_step_is_scaled_to_millimetres(tmp_path):
    children = [Node("Plate", shape=make_box(80.0, 50.0, 8.0))]
    model = ingest_step(emit_step(tmp_path / "inch.step", children, unit="INCH"))

    assert model.source.length_unit == "INCH"
    # mm per source inch (was the metres-per-inch SI leak 0.0254).
    assert model.source.length_unit_scale_mm == pytest.approx(25.4)
    plate = model.instances[0]
    assert plate.proto.metrics.volume == pytest.approx(32000.0, rel=1e-7)
    assert sorted(plate.proto.metrics.obb_dims.tolist()) == pytest.approx([8.0, 50.0, 80.0], abs=1e-6)
    assert np.allclose(plate.proto.metrics.centroid, [40.0, 25.0, 4.0], atol=1e-6)


def test_ingest_errors_for_missing_empty_and_garbage_files(tmp_path):
    with pytest.raises(IngestError, match="not found"):
        ingest_step(tmp_path / "missing.step")

    empty = tmp_path / "empty.step"
    empty.write_bytes(b"")
    with pytest.raises(IngestError, match="empty"):
        ingest_step(empty)

    garbage = tmp_path / "garbage.step"
    garbage.write_text("this is definitely not a STEP file\n", encoding="utf-8")
    with pytest.raises(IngestError):
        ingest_step(garbage)


def test_flat_single_part_step_and_toplevel_components(tmp_path):
    # A single free shape (no assembly wrapper) is a legal STEP configuration.
    path = emit_step(tmp_path / "flat.step", [Node("Plate", shape=make_box(80.0, 50.0, 8.0))])
    model = ingest_step(path)
    assert len(model.prototypes) == 1 and len(model.instances) == 1
    inst = model.instances[0]
    assert inst.path == "TopAsm/Plate" and inst.name == "Plate"
    assert np.allclose(inst.world_rotation, np.eye(3))
    assert np.allclose(inst.world[:3, 3], 0.0)

    # Nested transform math double-check: rotate(90) then translate along parent x.
    children = [
        Node(
            "Arm",
            loc=loc_rotate((0.0, 0.0, 1.0), 90.0),
            children=[Node("Tip", shape=make_box(2.0, 2.0, 2.0), loc=loc_translate(10.0, 0.0, 0.0))],
        )
    ]
    arm = ingest_step(emit_step(tmp_path / "arm.step", children))
    tip = arm.instances[0]
    assert tip.path == "TopAsm/Arm/Tip"
    # world centroid: R90*(10+1, 1, 1) = (-1, 11, 1)
    assert np.allclose(tip.world_centroid, [-1.0, 11.0, 1.0], atol=1e-6)
    assert math.isclose(float(np.linalg.det(tip.world_rotation)), 1.0, abs_tol=1e-9)

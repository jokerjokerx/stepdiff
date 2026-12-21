"""The review spreadsheet is generated from a saved CI artifact, not CAD files."""

import codecs
import csv
import json

import pytest
from typer.testing import CliRunner

from stepdiff.cli import app


@pytest.fixture
def sample(project_root):
    return json.loads((project_root / "examples/demo/report.json").read_text(encoding="utf-8"))


def run(tmp_path, report, *options):
    source = tmp_path / "existing report.json"
    source.write_text(json.dumps(report, ensure_ascii=False), encoding="utf-8")
    destination = tmp_path / "exports" / "changes.csv"
    result = CliRunner().invoke(app, ["export-csv", str(source), "-o", str(destination), *options])
    return result, destination


def rows(path):
    with path.open(encoding="utf-8-sig", newline="") as stream:
        return list(csv.DictReader(stream))


def test_demo_export_without_models(tmp_path, sample):
    sample["base"]["path"] = sample["head"]["path"] = "/no-such-file.step"
    result, path = run(tmp_path, sample)
    assert result.exit_code == 0, result.output
    assert path.read_bytes().startswith(codecs.BOM_UTF8)
    result_rows = rows(path)
    assert len(result_rows) == 4  # unchanged Housing not included
    assert list(result_rows[0]) == [
        "change_types", "base_name", "head_name", "base_path", "head_path",
        "gate_failed", "exceeded_metrics", "gate_reason",
    ]
    by_kind = {r["change_types"]: r for r in result_rows}
    assert set(by_kind) == {"changed", "moved", "renamed", "added"}
    assert by_kind["renamed"]["base_name"] == "Bolt"
    assert by_kind["renamed"]["head_name"] == "Pin"
    assert by_kind["added"]["base_path"] == "" and by_kind["added"]["head_path"] == "Gearbox/Sensor"
    assert by_kind["added"]["gate_failed"] == "false"
    assert by_kind["changed"]["gate_failed"] == "true"
    assert "Hausdorff" in by_kind["changed"]["gate_reason"]


def test_gate_filter_and_multi_flag_and_unmeasurable_parts(tmp_path, sample):
    assert sample["parts"][0]["status"] == "unchanged"
    sample["parts"][0]["gate_reasons"] = ["surface check could not be completed"]
    sample["parts"][2].update(moved=True, renamed=True)
    sample["removed"] = [{**sample["added"][0], "name": "Legacy", "path": "A/Legacy", "gated": True, "allowed": False}]
    result, path = run(tmp_path, sample, "--only-gated")
    assert result.exit_code == 0, result.output
    r = {row["change_types"]: row for row in rows(path)}
    assert set(r) == {"gate_only", "changed|moved|renamed", "removed"}
    assert r["gate_only"]["gate_reason"] == "surface check could not be completed"
    assert r["removed"]["base_path"] == "A/Legacy" and r["removed"]["head_path"] == ""


def test_csv_round_trip_and_text_cell_guard(tmp_path, sample):
    sample["added"][0].update(name='齿轮,"左"\nA', path="  =1+2")
    sample["parts"][2].update(name="\t@SUM(1)", base_name="＋1")
    result, path = run(tmp_path, sample)
    assert result.exit_code == 0, result.output
    r = {row["change_types"]: row for row in rows(path)}
    assert r["added"]["head_name"] == '齿轮,"左"\nA'
    assert r["added"]["head_path"] == "'  =1+2"
    assert r["changed"]["head_name"] == "'\t@SUM(1)"
    assert r["changed"]["base_name"] == "'＋1"


def test_no_changes_writes_headers_only(tmp_path, sample):
    sample.update(parts=[sample["parts"][0]], added=[], removed=[])
    result, path = run(tmp_path, sample)
    assert result.exit_code == 0
    assert rows(path) == [] and "gate_failed" in path.read_text(encoding="utf-8-sig")


@pytest.mark.parametrize("update", [{"schema_version": "99"}, {"parts": {}}, {"added": [{"gated": "false"}]}])
def test_bad_artifact_does_not_create_output(tmp_path, sample, update):
    sample.update(update)
    result, path = run(tmp_path, sample)
    assert result.exit_code == 3
    assert not path.parent.exists()


def test_existing_destination_including_source_never_overwritten(tmp_path, sample):
    result, path = run(tmp_path, sample)
    assert result.exit_code == 0
    source = tmp_path / "existing report.json"
    for target in (path, source):
        initial = target.read_bytes()
        again = CliRunner().invoke(app, ["export-csv", str(source), "--out", str(target)])
        assert again.exit_code == 3
        assert target.read_bytes() == initial

def test_surface_evidence_keeps_topology_gate_and_measurement_separate(tmp_path, sample):
    # A topology blocker can be within the surface tolerance; an over-tolerance
    # measurement by itself is not a blocker when the corresponding gate is off.
    blocker, measured = sample["parts"][2], sample["parts"][3]
    blocker["surface"].update(computed=True, identical=False, exceeded=False,
                              hausdorff_mm=0.0125, tolerance_mm=0.18)
    blocker["topology"]["changed"] = True
    blocker["gate_reasons"] = ["topology change"]
    measured["surface"].update(computed=True, identical=False, exceeded=True,
                               hausdorff_mm=0.05, tolerance_mm=0.05)
    measured["topology"]["changed"] = False
    measured["gate_reasons"] = []
    result, path = run(tmp_path, sample, "--surface-evidence")
    assert result.exit_code == 0, result.output
    report_rows = {r["head_name"]: r for r in rows(path)}
    r = report_rows[blocker["name"]]
    assert list(r)[-4:] == ["topology_changed", "surface_status", "hausdorff_mm", "surface_tolerance_mm"]
    assert [r[k] for k in list(r)[-4:]] == ["true", "within_tolerance", "0.0125", "0.18"]
    assert r["gate_failed"] == "true" and r["gate_reason"] == "topology change"
    r = report_rows[measured["name"]]
    # Above-tolerance was recorded before rounding in JSON; export must not recalculate.
    assert [r[k] for k in list(r)[-4:]] == ["false", "over_tolerance", "0.05", "0.05"]
    assert r["gate_failed"] == "false"


def test_surface_evidence_does_not_treat_unmeasured_as_zero(tmp_path, sample):
    sample["parts"][0]["gate_reasons"] = ["surface check could not be completed"]
    sample["parts"][0]["surface"].update(computed=False, identical=False)
    del sample["parts"][2]["surface"]
    del sample["parts"][2]["topology"]
    result, path = run(tmp_path, sample, "--surface-evidence")
    assert result.exit_code == 0, result.output
    r = {row["change_types"]: row for row in rows(path)}
    for k, state in [("gate_only", "not_computed"), ("renamed", "fast_path"),
                     ("changed", "not_recorded"), ("added", "not_applicable")]:
        assert r[k]["surface_status"] == state
        assert [r[k]["hausdorff_mm"], r[k]["surface_tolerance_mm"]] == ["", ""]
    assert r["changed"]["topology_changed"] == r["added"]["topology_changed"] == ""


@pytest.mark.parametrize("update", [
    {"computed": "true"},
    {"hausdorff_mm": float("nan")},
    {"hausdorff_mm": float("inf")},
    {"hausdorff_mm": 10**400},
    {"hausdorff_mm": True},
    {"tolerance_mm": -0.01},
    {"tolerance_mm": "=1+2"},
])
def test_surface_evidence_rejects_malformed_measurements_before_writing(tmp_path, sample, update):
    sample["parts"][2]["surface"].update(update)
    result, path = run(tmp_path, sample, "--surface-evidence", "--only-gated")
    assert result.exit_code == 3, result.output
    assert "parts[2].surface" in result.output
    assert not path.parent.exists()

def test_actual_split_coplanar_faces_report_export(tmp_path):
    from OCP.BRepAlgoAPI import BRepAlgoAPI_Fuse
    from stepgen import Node, emit_step, make_box

    # The union is the same rectangle, with coplanar faces split in two.
    split = BRepAlgoAPI_Fuse(make_box(35, 50, 8), make_box(45, 50, 8, (35, 0, 0))).Shape()
    base = emit_step(tmp_path / "base.step", [Node("Panel", make_box())])
    head = emit_step(tmp_path / "head.step", [Node("Panel", split)])
    report = tmp_path / "review.json"
    cli = CliRunner()
    result = cli.invoke(app, ["compare", str(base), str(head), "--json", str(report)])
    assert result.exit_code == 2, result.output
    path = tmp_path / "topology-check.csv"
    result = cli.invoke(app, ["export-csv", str(report), "-o", str(path), "--only-gated", "--surface-evidence"])
    assert result.exit_code == 0, result.output
    [r] = rows(path)
    assert r["topology_changed"] == "true"
    assert r["surface_status"] == "within_tolerance"
    assert float(r["hausdorff_mm"]) < float(r["surface_tolerance_mm"])
    assert r["gate_failed"] == "true" and r["gate_reason"].startswith("topology change")
    assert "\n" not in r["gate_reason"]  # No other blocker was emitted.

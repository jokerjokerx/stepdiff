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

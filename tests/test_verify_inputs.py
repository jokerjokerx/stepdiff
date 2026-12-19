"""Verify the exact bytes supplied by a reviewer, independently of CAD and gate status."""
import hashlib
import json
import shutil

import pytest
from typer.testing import CliRunner

from stepdiff.cli import app


@pytest.fixture
def demo(project_root):
    return project_root / "examples/demo"


def run(report, *args):
    return CliRunner().invoke(app, ["verify-inputs", str(report), *map(str, args)])


def save(tmp_path, doc):
    out = tmp_path / "archived.json"
    out.write_text(json.dumps(doc), encoding="utf-8-sig")
    return out


def test_real_pair_verifies_under_new_names_even_though_gate_failed(demo, tmp_path):
    report = demo / "report.json"
    assert json.loads(report.read_text(encoding="utf-8"))["summary"]["status"] == "fail"
    base, head = tmp_path / "旧版.任意", tmp_path / "新版.任意"
    shutil.copyfile(demo / "base.step", base)
    shutil.copyfile(demo / "head.step", head)
    result = run(report, "--base", base, "--head", head)
    assert result.exit_code == 0, result.output
    assert "base: MATCH" in result.output and "head: MATCH" in result.output


def test_same_size_single_byte_change_fails_without_modifying_files(demo, tmp_path):
    original = (demo / "head.step").read_bytes()
    different = bytearray(original)
    different[-1] ^= 1
    copy = tmp_path / "head.step"
    copy.write_bytes(different)
    result = run(demo / "report.json", "--head", copy)
    assert result.exit_code == 1
    assert "head: MISMATCH" in result.output
    assert hashlib.sha256(original).hexdigest() in result.output
    assert hashlib.sha256(different).hexdigest() in result.output
    assert copy.read_bytes() == different


def test_swapped_inputs_label_both_mismatches(demo):
    result = run(demo / "report.json", "--base", demo / "head.step", "--head", demo / "base.step")
    assert result.exit_code == 1
    assert "base: MISMATCH" in result.output and "head: MISMATCH" in result.output
    assert "matches report.head" in result.output and "matches report.base" in result.output


def test_single_side_does_not_follow_recorded_paths_or_require_synthetic_hash(demo, tmp_path):
    report = json.loads((demo / "report.json").read_text(encoding="utf-8"))
    report["head"]["path"] = "/use/the/explicit/path/not/this.step"
    report["head"]["sha256"] = report["head"]["sha256"].upper()
    report["base"] = {"path": "(empty baseline)", "sha256": ""}
    path = save(tmp_path, report)
    result = run(path, "--head", demo / "head.step")
    assert result.exit_code == 0 and "head: MATCH" in result.output
    assert "base: NOT CHECKED" in result.output
    bad = run(path, "--base", demo / "head.step")
    assert bad.exit_code == 3 and "base.sha256" in bad.output


@pytest.mark.parametrize("key,value", [
    ("schema_version", "99"), ("tool", {"name": "other"}),
    ("head", {"canonical_hash": "a" * 64}), ("head", {"sha256": "z" * 64}),
])
def test_invalid_or_missing_recorded_byte_hash_is_not_a_verification(demo, tmp_path, key, value):
    doc = json.loads((demo / "report.json").read_text(encoding="utf-8"))
    doc[key] = value
    result = run(save(tmp_path, doc), "--head", demo / "head.step")
    assert result.exit_code == 3 and "head: MATCH" not in result.output


def test_explicit_input_is_required_and_unreadable_is_not_a_mismatch(demo, tmp_path):
    report = demo / "report.json"
    assert run(report).exit_code == 3
    assert run(report, "--head", tmp_path / "missing.step").exit_code == 3
    assert run(report, "--head", tmp_path).exit_code == 3

"""A report destination must never clobber a CAD input, policy, or another report."""

from __future__ import annotations

import json
import shutil

import pytest
from typer.testing import CliRunner

from stepdiff.cli import app
from stepdiff.reporters import empty_baseline


@pytest.mark.parametrize("mode", ["compare", "removed"])
@pytest.mark.parametrize("collision", ["step", "policy", "other_report", "symlink", "hardlink"])
def test_output_collision_writes_nothing(mode, collision, tmp_path, project_root, capsys):
    model = tmp_path / "assembly.step"
    shutil.copyfile(project_root / "examples/demo/base.step", model)
    other = tmp_path / "head.step"
    shutil.copyfile(model, other)
    policy = tmp_path / "policy.toml"
    policy.write_text("[gate]\nremoved = false\n", encoding="utf-8")
    original_model = model.read_bytes()
    original_policy = policy.read_bytes()
    report = tmp_path / "reports" / "first.json"
    target = {"step": model, "policy": policy, "other_report": report}.get(collision)
    if collision in ("hardlink", "symlink"):
        target = tmp_path / "alias.md"
        try:
            if collision == "hardlink":
                target.hardlink_to(model)
            else:
                target.symlink_to(model)
        except (OSError, NotImplementedError) as exc:
            pytest.skip(f"filesystem cannot create {collision}: {exc}")

    options = ["--policy", str(policy), "--json", str(report), "--md", str(target), "--quiet"]
    if mode == "compare":
        # Verify protection applies to head as well as base; identical CAD files
        # at different paths are valid, and may ordinarily be compared.
        res = CliRunner().invoke(app, ["compare", str(other), str(model), *options])
        status, message = res.exit_code, res.output
    else:
        status = empty_baseline.main([mode, str(model), *options])
        message = capsys.readouterr().err
    assert status == 3
    assert "--md" in message
    assert model.read_bytes() == original_model
    assert policy.read_bytes() == original_policy
    assert not report.parent.exists()  # even the earlier, valid output is untouched


def test_same_input_and_distinct_existing_report_are_valid(tmp_path, project_root):
    model = project_root / "examples/demo/base.step"
    report = tmp_path / "base.step"  # same basename, not the same file
    report.write_text("previous report", encoding="utf-8")

    result = CliRunner().invoke(app, ["compare", str(model), str(model), "--json", str(report), "--quiet"])

    assert result.exit_code == 0
    assert json.loads(report.read_text(encoding="utf-8"))["summary"]["status"] == "pass"

"""Source-only review must run without site-packages or an installed stepdiff."""

import csv
import subprocess
import sys

import pytest
from typer.testing import CliRunner

from stepdiff.cli import app


def standalone(root, cwd, *args):
    # -I ignores PYTHONPATH and user packages; -S excludes site-packages (and
    # editable-install hooks). The cwd deliberately differs from the source.
    return subprocess.run(
        [sys.executable, "-I", "-S", "-B", "-X", "utf8", str(root / "review.py"), *map(str, args)],
        cwd=cwd, capture_output=True, encoding="utf-8", timeout=20,
    )


def test_offline_help_exposes_only_saved_report_commands(project_root, tmp_path):
    got = standalone(project_root, tmp_path, "--help")
    assert got.returncode == 0, got.stderr
    assert "export-csv" in got.stdout and "verify-inputs" in got.stdout
    assert "compare" not in got.stdout
    assert standalone(project_root, tmp_path, "compare").returncode != 0


@pytest.mark.parametrize("gated,expected_rows", [(False, 4), (True, 1)])
@pytest.mark.parametrize("surface_evidence", [False, True])
def test_light_and_installed_csv_match_byte_for_byte(project_root, tmp_path, gated, expected_rows, surface_evidence):
    source = project_root / "examples/demo/report.json"
    output = tmp_path / "审阅结果.csv"
    args = ["export-csv", str(source), "-o", str(output)] + (["--only-gated"] if gated else [])
    if surface_evidence:
        args.append("--surface-evidence")
    regular = CliRunner().invoke(app, args)
    assert regular.exit_code == 0, regular.output
    expected_bytes = output.read_bytes()
    output.unlink()  # only the new test output, so compare both CLIs at exactly the same path
    clean = standalone(project_root, tmp_path, *args)
    assert clean.returncode == 0, clean.stderr
    assert output.read_bytes() == expected_bytes
    with output.open(encoding="utf-8-sig", newline="") as stream:
        review_rows = list(csv.DictReader(stream))
    assert len(review_rows) == expected_rows
    if surface_evidence:
        blocker = next(row for row in review_rows if row["gate_failed"] == "true")
        assert blocker["surface_status"] == "over_tolerance"
        assert float(blocker["hausdorff_mm"]) > float(blocker["surface_tolerance_mm"])
    assert clean.stdout == regular.stdout
    assert standalone(project_root, tmp_path, *args).returncode == 3
    assert output.read_bytes() == expected_bytes


@pytest.mark.parametrize("filename,expected", [("head.step", 0), ("base.step", 1), ("not-present.step", 3)])
def test_light_and_installed_verification_agree(project_root, tmp_path, filename, expected):
    demo = project_root / "examples/demo"
    args = ["verify-inputs", str(demo / "report.json"), "--head", str(demo / filename)]
    regular = CliRunner().invoke(app, args)
    clean = standalone(project_root, tmp_path, *args)
    assert clean.returncode == regular.exit_code == expected, clean.stderr
    assert clean.stdout == regular.stdout
    assert clean.stderr == regular.stderr


def test_review_can_read_a_local_artifact_with_network_blocked(project_root, tmp_path):
    # Standard-library network APIs are present even without site-packages;
    # reject socket creation and lookup during a real export.
    guard = """
import runpy, sys
def offline(event, args):
    if event.startswith("socket."):
        raise AssertionError("unexpected network access during offline export")
sys.addaudithook(offline)
sys.argv = sys.argv[1:]
runpy.run_path(sys.argv[0], run_name="__main__")
"""
    out = tmp_path / "blocked-network.csv"
    result = subprocess.run(
        [sys.executable, "-I", "-S", "-B", "-X", "utf8", "-c", guard,
         str(project_root / "review.py"), "export-csv", str(project_root / "examples/demo/report.json"),
         "--only-gated", "--surface-evidence", "-o", str(out)],
        cwd=tmp_path, capture_output=True, encoding="utf-8", timeout=20,
    )
    assert result.returncode == 0, result.stderr
    with out.open(encoding="utf-8-sig", newline="") as f:
        [row] = csv.DictReader(f)
        assert (row["head_path"], row["surface_status"]) == ("Gearbox/SubAsm/Bracket", "over_tolerance")


def test_light_default_windows_pipe_can_print_non_ascii_csv_confirmation(project_root, tmp_path):
    # Exercise the real launcher with an English Windows-style pipe; the
    # shared stdlib stream helper is also covered directly in its own tests.
    setup = """
import os, pathlib, runpy, sys, types
sys.path.insert(0, str(pathlib.Path(sys.argv[1]).parent / "src"))
from stepdiff import console_streams
os.environ.pop('PYTHONIOENCODING', None)
sys.stdout.reconfigure(encoding='cp1252', errors='strict')
console_streams.sys = types.SimpleNamespace(platform='win32', stdout=sys.stdout, stderr=sys.stderr)
sys.argv = sys.argv[1:]
runpy.run_path(sys.argv[0], run_name='__main__')
"""
    out = tmp_path / "审阅.csv"
    result = subprocess.run(
        [sys.executable, "-I", "-S", "-B", "-c", setup, str(project_root / "review.py"),
         "export-csv", str(project_root / "examples/demo/report.json"), "-o", str(out)],
        cwd=tmp_path, capture_output=True, timeout=20,
    )
    assert result.returncode == 0, result.stderr
    assert "已导出 4 行" in result.stdout.decode("utf-8")

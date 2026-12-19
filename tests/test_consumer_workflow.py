"""Exercise the emitted analysis step in a plain CAD repo with no remote or package."""
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
import yaml
from typer.testing import CliRunner

from stepdiff.cli import app

RELEASE = "934e09ecf1edbbacb0bc58828ae1e1c4e52f6c03"


def generated_steps(directory):
    result = CliRunner().invoke(app, ["init", str(directory)])
    assert result.exit_code == 0, result.output
    assert not (directory / "pyproject.toml").exists()
    wf = directory / ".github/workflows/stepdiff.yml"
    return yaml.safe_load(wf.read_text(encoding="utf-8"))["jobs"]["stepdiff"]["steps"]


def test_init_is_not_a_python_package_and_does_not_install_the_consumer(tmp_path):
    steps = generated_steps(tmp_path)
    setup = next(s for s in steps if "actions/setup-python" in s.get("uses", ""))
    assert "cache" not in setup["with"]
    install = next(s for s in steps if s["name"] == "Install STEP-Diff")
    assert install["run"].strip() == f'python -I -m pip install "stepdiff @ git+https://github.com/jokerjokerx/stepdiff.git@{RELEASE}"'


@pytest.mark.skipif(sys.platform != "linux", reason="generated Actions analysis job runs on Ubuntu with GNU tools")
@pytest.mark.parametrize("case,expected,compared", [("same", 0, 1), ("bom", 2, 3), ("invalid", 3, 1)])
def test_generated_step_in_package_free_repo(tmp_path, project_root, case, expected, compared):
    cad = tmp_path / "CAD workspace"
    cad.mkdir()
    steps = generated_steps(cad)
    script = next(s["run"] for s in steps if s.get("id") == "compare")
    demo = project_root / "examples/demo"
    model = cad / "part.step"

    def git(*args):
        return subprocess.check_output(["git", *args], cwd=cad, text=True).strip()

    git("init", "-q", "-b", "base")
    git("config", "user.name", "Local test")
    git("config", "user.email", "test@localhost")
    shutil.copyfile(demo / "base.step", model)
    if case == "bom":
        shutil.copyfile(demo / "base.step", cad / "retired.stp")
    git("add", ".")
    git("commit", "-qm", "original")
    git("switch", "-qc", "proposal")
    if case == "same":
        # Byte-different STEP, identical geometry; the base advances separately.
        model.write_bytes(model.read_bytes() + b"\n")
    elif case == "bom":
        shutil.copyfile(demo / "head.step", model)
        shutil.copyfile(demo / "head.step", cad / "new.step")
        (cad / "retired.stp").unlink()
    else:
        model.write_bytes(b"not a STEP file\n")
    git("add", "-A")
    git("commit", "-qm", "proposal")
    head = git("rev-parse", "HEAD")
    git("switch", "-q", "base")
    shutil.copyfile(demo / "head.step", model)
    git("commit", "-qam", "base advanced")
    base = git("rev-parse", "HEAD")
    git("switch", "-q", "proposal")
    output = tmp_path / "outputs"
    env = dict(os.environ, BASE_SHA=base, HEAD_SHA=head, GITHUB_OUTPUT=str(output),
               GITHUB_STEP_SUMMARY=str(tmp_path / "summary"),
               PATH=str(Path(sys.executable).parent) + os.pathsep + os.environ["PATH"])
    # No origin exists. The generated script must need only local event commits.
    got = subprocess.run(["bash", "-eo", "pipefail", "-c", script], cwd=cad, env=env,
                         capture_output=True, text=True, timeout=90)
    assert got.returncode == (3 if expected == 3 else 0), got.stdout + got.stderr
    values = dict(line.split("=", 1) for line in output.read_text().splitlines())
    assert values["status"] == str(expected)
    assert values["compared"] == str(compared)
    assert values["errors"] == ("1" if expected == 3 else "0")
    if case == "bom":
        summary = (cad / "stepdiff-out/pr_comment.md").read_text(encoding="utf-8")
        assert "added=1 removed=1" in summary


@pytest.mark.skipif(sys.platform != "linux", reason="generated Actions analysis job runs on Ubuntu with GNU tools")
def test_missing_event_base_fails_closed(tmp_path):
    steps = generated_steps(tmp_path)
    checkout = next(s for s in steps if "actions/checkout" in s.get("uses", ""))
    assert checkout["with"]["fetch-depth"] == 0 and checkout["with"]["persist-credentials"] is False
    subprocess.run(["git", "init", "-q"], check=True, cwd=tmp_path)
    subprocess.run(["git", "-c", "user.name=Test", "-c", "user.email=test@localhost",
                    "commit", "--allow-empty", "-qm", "head"], check=True, cwd=tmp_path)
    head = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=tmp_path, text=True).strip()
    output = tmp_path / "outputs"
    script = next(s["run"] for s in steps if s.get("id") == "compare")
    got = subprocess.run(["bash", "-eo", "pipefail", "-c", script], cwd=tmp_path,
                         env=dict(os.environ, HEAD_SHA=head, BASE_SHA="a" * 40,
                                  GITHUB_OUTPUT=str(output), GITHUB_STEP_SUMMARY=str(tmp_path / "summary")),
                         capture_output=True, text=True, timeout=20)
    assert got.returncode == 3
    values = dict(line.split("=", 1) for line in output.read_text().splitlines())
    assert (values["status"], values["compared"], values["errors"]) == ("3", "0", "1")

"""Exercise the emitted analysis step in a plain CAD repo with no remote or package."""
import hashlib
import json
import os
import re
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
    # A consumer may legitimately keep tracked CAD files under this name.
    model = cad / "stepdiff-out" / "part.step"
    model.parent.mkdir()

    def git(*args):
        return subprocess.check_output(["git", *args], cwd=cad, text=True).strip()

    git("init", "-q", "-b", "base")
    git("config", "user.name", "Local test")
    git("config", "user.email", "test@localhost")
    shutil.copyfile(demo / "base.step", model)
    if case == "bom":
        shutil.copyfile(demo / "base.step", cad / "旧零件.step")
    git("add", ".")
    git("commit", "-qm", "original")
    git("switch", "-qc", "proposal")
    if case == "same":
        # Byte-different STEP, identical geometry; the base advances separately.
        model.write_bytes(model.read_bytes() + b"\n")
    elif case == "bom":
        shutil.copyfile(demo / "head.step", model)
        (cad / "新零件.step").write_bytes((demo / "head.step").read_bytes() + b"\n")
        (cad / "旧零件.step").unlink()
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
    runner = tmp_path / "runner scratch"
    runner.mkdir()
    before = model.read_bytes()
    env = dict(os.environ, BASE_SHA=base, HEAD_SHA=head, GITHUB_OUTPUT=str(output), RUNNER_TEMP=str(runner),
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
    out = Path(values["report_dir"])
    assert out.parent == runner and out.name.startswith("stepdiff-reports.")
    assert (out / "pr_comment.md").is_file()
    assert model.read_bytes() == before and git("status", "--porcelain") == ""
    assert not (out / "base").exists() and not (out / "head").exists()
    summary = (out / "pr_comment.md").read_text(encoding="utf-8")
    assert "stepdiff-out/part.step" in summary
    for suffix in ("json", "html"):
        assert len(list(out.glob(f"*.{suffix}"))) == (compared if expected != 3 else 0)
    # Read the reports the generated workflow really emitted, not a copy of
    # the workflow's filename algorithm.
    assert "diff_3d.html" not in summary
    by_path = {}
    for heading, names in re.findall(r"^### ([^\n]+)\n\n> 工件中的报告：([^\n]+)", summary, re.M):
        base_name = heading.split(" （", 1)[0]
        files = re.findall(r"`([^`]+)`", names)
        assert len(files) == 3 and all((out / name).is_file() for name in files)
        artifact_paths = {Path(name).suffix: out / name for name in files}
        assert set(artifact_paths) == {".md", ".json", ".html"}
        by_path[base_name] = artifact_paths
    assert len(by_path) == (compared if expected != 3 else 0)
    if case == "bom":
        assert "added=1 removed=1" in summary
        assert set(by_path) == {"stepdiff-out/part.step", "新零件.step", "旧零件.step"}
        for path in ("新零件.step", "旧零件.step"):
            assert by_path[path][".html"].name.startswith("step_")
        assert by_path["新零件.step"][".html"] != by_path["旧零件.step"][".html"]
        for path, side, raw in [
            ("新零件.step", "head", (cad / "新零件.step").read_bytes()),
            ("旧零件.step", "base", (demo / "base.step").read_bytes()),
            ("stepdiff-out/part.step", "head", before),
        ]:
            report = json.loads(by_path[path][".json"].read_text(encoding="utf-8"))
            assert report[side]["sha256"] == hashlib.sha256(raw).hexdigest()
    if case == "invalid":
        assert "处理出错" in summary
        assert "工件中的报告：" not in summary

    gate = next(s for s in steps if s["name"].startswith("Enforce gate"))
    if expected != 0:
        enforced = subprocess.run(["bash", "-c", gate["run"]], cwd=cad,
                                  env=dict(env, COMPARE_STATUS=str(expected)), capture_output=True, text=True)
        assert enforced.returncode == 2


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
    runner = tmp_path / "runner scratch"
    runner.mkdir()
    script = next(s["run"] for s in steps if s.get("id") == "compare")
    got = subprocess.run(["bash", "-eo", "pipefail", "-c", script], cwd=tmp_path,
                         env=dict(os.environ, HEAD_SHA=head, BASE_SHA="a" * 40, RUNNER_TEMP=str(runner),
                                  GITHUB_OUTPUT=str(output), GITHUB_STEP_SUMMARY=str(tmp_path / "summary")),
                         capture_output=True, text=True, timeout=20)
    assert got.returncode == 3
    values = dict(line.split("=", 1) for line in output.read_text().splitlines())
    assert (values["status"], values["compared"], values["errors"]) == ("3", "0", "1")
    out = Path(values["report_dir"])
    assert out.parent == runner
    assert (out / "pr_comment.md").is_file()


@pytest.mark.skipif(sys.platform != "linux", reason="generated Actions analysis job runs on Ubuntu with GNU tools")
def test_missing_runner_temp_fails_before_touching_checkout(tmp_path):
    steps = generated_steps(tmp_path)
    script = next(s["run"] for s in steps if s.get("id") == "compare")
    keep = tmp_path / "stepdiff-out" / "prior-review.md"
    keep.parent.mkdir()
    keep.write_bytes(b"previously saved evidence")
    output = tmp_path / "outputs"
    got = subprocess.run(["bash", "-eo", "pipefail", "-c", script], cwd=tmp_path,
                         env=dict(os.environ, HEAD_SHA="a", BASE_SHA="b",
                                  RUNNER_TEMP=str(tmp_path / "absent"), GITHUB_OUTPUT=str(output),
                                  GITHUB_STEP_SUMMARY=str(tmp_path / "summary")),
                         capture_output=True, text=True, timeout=20)
    assert got.returncode == 3 and "isolated report directory" in got.stdout
    assert keep.read_bytes() == b"previously saved evidence"
    assert not output.exists()

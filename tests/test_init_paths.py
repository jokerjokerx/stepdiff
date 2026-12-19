"""Initialization checks all requested destinations before writing configuration."""

import pytest
from typer.testing import CliRunner

from stepdiff.cli import app

runner = CliRunner()


@pytest.mark.parametrize(
    "occupied,make_directory,force,existing_policy",
    [
        (".stepdiff.toml", True, False, False),
        (".github/workflows/stepdiff.yml", True, False, False),
        (".github/workflows/stepdiff.yml", True, True, True),
        (".github", False, False, False),
        (".github/workflows", False, True, True),
    ],
)
def test_init_invalid_destination_preserves_project(tmp_path, occupied, make_directory, force, existing_policy):
    blocked = tmp_path / occupied
    if make_directory:
        blocked.mkdir(parents=True)
    else:
        blocked.parent.mkdir(parents=True, exist_ok=True)
        blocked.write_bytes(b"existing directory blocker")

    policy = tmp_path / ".stepdiff.toml"
    workflow = tmp_path / ".github/workflows/stepdiff.yml"
    if existing_policy:
        policy.write_bytes(b"# existing project policy\n")

    args = ["init", str(tmp_path)] + (["--force"] if force else [])
    result = runner.invoke(app, args)

    assert result.exit_code == 3, result.output
    assert blocked.name in result.output
    assert not workflow.is_file()
    if make_directory:
        assert blocked.is_dir()
    else:
        assert blocked.read_bytes() == b"existing directory blocker"
    if existing_policy:
        assert policy.read_bytes() == b"# existing project policy\n"
    else:
        assert not policy.is_file()


def test_init_no_workflow_does_not_inspect_github_path(tmp_path):
    github = tmp_path / ".github"
    github.write_bytes(b"ordinary file outside the requested policy path")
    result = runner.invoke(app, ["init", str(tmp_path), "--no-workflow"])
    assert result.exit_code == 0, result.output
    assert (tmp_path / ".stepdiff.toml").is_file()
    assert github.read_bytes() == b"ordinary file outside the requested policy path"


def test_init_force_can_still_replace_both_requested_regular_files(tmp_path):
    policy = tmp_path / ".stepdiff.toml"
    policy.write_bytes(b"# ordinary prior policy\n")
    workflow = tmp_path / ".github/workflows/stepdiff.yml"
    workflow.parent.mkdir(parents=True)
    workflow.write_bytes(b"# ordinary prior workflow\n")
    result = runner.invoke(app, ["init", str(tmp_path), "--force"])
    assert result.exit_code == 0, result.output
    assert b"[gate]" in policy.read_bytes()
    assert b"pull_request:" in workflow.read_bytes()


def test_init_keeps_existing_workflow_when_requested_policy_is_invalid(tmp_path):
    (tmp_path / ".stepdiff.toml").mkdir()
    workflow = tmp_path / ".github/workflows/stepdiff.yml"
    workflow.parent.mkdir(parents=True)
    workflow.write_bytes(b"# existing project workflow\n")
    result = runner.invoke(app, ["init", str(tmp_path), "--force"])
    assert result.exit_code == 3, result.output
    assert workflow.read_bytes() == b"# existing project workflow\n"

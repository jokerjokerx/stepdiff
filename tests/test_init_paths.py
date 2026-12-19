"""Initialization checks all requested destinations before writing configuration."""

import os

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

def _make_link(link, target, *, directory=False):
    try:
        link.symlink_to(target, target_is_directory=directory)
    except OSError as exc:
        if os.name == "nt" and getattr(exc, "winerror", None) in (5, 1314):
            pytest.skip(f"this Windows account cannot create a symlink: {exc}")
        raise


@pytest.mark.parametrize("workflow_parent", [False, True])
def test_init_rejects_dangling_config_link_before_writing(tmp_path, workflow_parent):
    repo = tmp_path / "project"
    repo.mkdir()
    other = tmp_path / "separate"
    other.mkdir()
    policy = repo / ".stepdiff.toml"
    if workflow_parent:
        (repo / ".github").mkdir()
        link, target = (repo / ".github" / "workflows"), (other / "missing-directory")
        args = []
    else:
        link, target = policy, (other / "unintended-policy.toml")
        args = ["--no-workflow"]
    _make_link(link, target, directory=workflow_parent)

    result = runner.invoke(app, ["init", str(repo), *args])
    assert result.exit_code == 3, result.output
    assert "断开的链接" in result.output
    assert not target.exists() and not policy.is_file()
    assert link.is_symlink()


def test_init_keeps_ordinary_existing_config_link_semantics(tmp_path):
    real = tmp_path / "real-policy.toml"
    real.write_bytes(b"# custom data\n")
    link = tmp_path / ".stepdiff.toml"
    _make_link(link, real)
    args = ["init", str(tmp_path), "--no-workflow"]
    assert runner.invoke(app, args).exit_code == 0
    assert real.read_bytes() == b"# custom data\n"
    assert runner.invoke(app, [*args, "--force"]).exit_code == 0
    assert b"[gate]" in real.read_bytes()
    assert link.is_symlink()

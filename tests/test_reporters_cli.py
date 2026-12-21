"""Tests for reporters (JSON / Markdown / offline HTML) and the Typer CLI."""

from __future__ import annotations

import copy
import json
import re
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest
import yaml
from typer.testing import CliRunner

from stepdiff.cli import app
from stepdiff.diff import compare_models
from stepdiff.ingest import ingest_step
from stepdiff.policy import Policy
from stepdiff.reporters import (
    MARKER,
    render_html,
    render_json,
    render_markdown,
    write_html_report,
    write_json_report,
    write_markdown_report,
)
from stepgen import Node, emit_step, make_box, make_plate_with_hole

runner = CliRunner()


@pytest.fixture(scope="module")
def built(tmp_path_factory):
    root = tmp_path_factory.mktemp("reporters")
    base = emit_step(root / "base.step", [Node("Plate", make_box()), Node("Bracket", make_plate_with_hole(hole_x=20.0))])
    same = emit_step(root / "same.step", [Node("Plate", make_box()), Node("Bracket", make_plate_with_hole(hole_x=20.0))])
    moved = emit_step(root / "moved.step", [Node("Plate", make_box()), Node("Bracket", make_plate_with_hole(hole_x=28.0))])
    policy = Policy.load(None)
    ok = compare_models(ingest_step(base), ingest_step(same), policy)
    bad = compare_models(ingest_step(base), ingest_step(moved), policy)
    return {"base": base, "same": same, "moved": moved, "ok": ok, "bad": bad}


# ---------------------------------------------------------------------------
# JSON
# ---------------------------------------------------------------------------
def test_json_report_contract(built, tmp_path):
    result = built["bad"]
    data = json.loads(render_json(result))
    assert data == result.report
    assert data["schema_version"] == "1.0"
    assert data["tool"]["name"] == "stepdiff"
    assert data["summary"]["status"] == "fail"
    assert data["summary"]["has_changes"] is True
    counts = data["summary"]["counts"]
    assert counts["matched"] == 2 and counts["changed"] == 1 and counts["unchanged"] == 1
    gate = data["summary"]["gate"]
    assert gate["failed"] is True and gate["failed_count"] == len(gate["reasons"])
    assert any("surface distance on Bracket" in r for r in gate["reasons"])

    bracket = next(p for p in data["parts"] if p["name"] == "Bracket")
    assert bracket["status"] == "changed"
    assert "hausdorff" in bracket["exceeded_metrics"]
    assert bracket["surface"]["computed"] is True
    assert bracket["surface"]["hausdorff_mm"] > bracket["surface"]["tolerance_mm"]
    assert set(bracket["metrics"]) >= {"volume", "surface_area", "obb_dims", "principal_moments"}

    # Deterministic JSON round-trip and parent-directory creation.
    out = write_json_report(result, tmp_path / "nested" / "report.json")
    assert out.is_file() and json.loads(out.read_text(encoding="utf-8")) == data


def test_json_pass_report_has_no_gate_reasons(built):
    data = json.loads(render_json(built["ok"]))
    assert data["summary"]["status"] == "pass"
    assert data["summary"]["gate"]["failed"] is False
    assert data["summary"]["gate"]["reasons"] == []
    assert all(p["status"] == "unchanged" for p in data["parts"])


# ---------------------------------------------------------------------------
# Markdown
# ---------------------------------------------------------------------------
def test_markdown_report_structure_fail(built, tmp_path):
    result = built["bad"]
    md = render_markdown(result)
    assert md.startswith(MARKER + "\n")
    assert "❌ FAIL" in md
    assert "门禁未通过原因" in md
    assert "surface distance on Bracket" in md
    assert "| 匹配 | 未变化 | 几何变更 | 位移 | 重命名 | 新增 | 删除 | 忽略 |" in md
    assert "Bracket" in md and "TopAsm/Bracket" in md
    assert "Hausdorff" in md and "容差内" not in md
    assert "变更明细" in md and "<details>" in md
    assert "report.json 与 diff_3d.html" in md

    out = write_markdown_report(result, tmp_path / "md" / "pr_comment.md")
    assert out.read_text(encoding="utf-8") == md


def test_markdown_report_pass_shows_no_changes(built):
    md = render_markdown(built["ok"])
    assert md.startswith(MARKER + "\n")
    assert "✅ PASS" in md
    assert "未检测到几何 / BOM 变化" in md
    assert "无零件级几何 / 位置 / 名称变化" in md
    assert "门禁未通过原因" not in md
    assert "变更明细" not in md


def test_markdown_keeps_empty_step_self_compare_blocker(tmp_path):
    from OCP.BRep import BRep_Builder
    from OCP.TopoDS import TopoDS_Compound

    empty = TopoDS_Compound()
    BRep_Builder().MakeCompound(empty)
    model = emit_step(tmp_path / "assembly.step", [Node("Panel", make_box()), Node("EmptyImport", empty)])
    md_path = tmp_path / "review.md"
    json_path = tmp_path / "report.json"
    outcome = runner.invoke(app, ["compare", str(model), str(model), "--md", str(md_path), "--json", str(json_path)])
    assert outcome.exit_code == 2, outcome.output
    report = json.loads(json_path.read_text(encoding="utf-8"))
    assert report["summary"]["counts"]["unchanged"] == 2
    assert report["summary"]["gate"]["failed_count"] == 1
    empty_part = next(p for p in report["parts"] if p["name"] == "EmptyImport")
    assert empty_part["status"] == "unchanged"
    assert all(v == 0 for v in empty_part["topology"]["base"].values())
    assert not empty_part["surface"]["computed"] and not empty_part["surface"]["identical"]

    md = md_path.read_text(encoding="utf-8")
    assert "未确认几何 / BOM 变化（有表面检查未完成）" in md
    rows = [line for line in md.splitlines() if line.startswith("| EmptyImport |")]
    [row] = rows
    assert "门禁阻断（未确认变更）" in row
    assert "表面检查未完成（两侧导入拓扑为空）" in row
    assert "0.0000 mm" not in row and "| Panel |" not in md

    policy = tmp_path / "no-surface-gate.toml"
    policy.write_text("[gate]\nhausdorff = false\n", encoding="utf-8")
    ungated = tmp_path / "ungated.md"
    outcome = runner.invoke(app, ["compare", str(model), str(model), "--policy", str(policy), "--md", str(ungated)])
    assert outcome.exit_code == 0, outcome.output
    assert "| EmptyImport |" not in ungated.read_text(encoding="utf-8")


@pytest.mark.parametrize("topology,label", [
    (None, "表面检查未完成（无可用测值）"),  # Old report has no topology section.
    ({"base": {"faces": 0, "edges": 1}, "head": {"faces": 6}}, "表面检查未完成（基线导入拓扑无面）"),
    ({"base": {"faces": False}, "head": {}}, "表面检查未完成（无可用测值）"),
    ({"base": {"faces": 6}, "head": {"faces": 7}}, "表面检查未完成（无可用测值）"),
])
def test_markdown_only_reports_recorded_surface_limits(built, topology, label):
    source = built["bad"]
    report = copy.deepcopy(source.report)
    p = next(p for p in report["parts"] if p["name"] == "Bracket")
    p["surface"].update(computed=False, identical=False, exceeded=False, skipped_reason="synthetic failure")
    if topology is None:
        del p["topology"]
    else:
        p["topology"] = topology
    md = render_markdown(SimpleNamespace(report=report, policy=source.policy))
    [row] = [line for line in md.splitlines() if line.startswith("| Bracket |")]
    assert label in row
    assert "数值错误" not in row and "0.0000 mm" not in row


def test_markdown_legacy_missing_surface_status_does_not_infer_no_geometry(built):
    source = built["bad"]
    report = copy.deepcopy(source.report)
    p = next(p for p in report["parts"] if p["name"] == "Bracket")
    p["surface"] = {}
    p["topology"]["base"] = {"faces": 0}
    md = render_markdown(SimpleNamespace(report=report, policy=source.policy))
    [row] = [line for line in md.splitlines() if line.startswith("| Bracket |")]
    assert "表面检查未完成" not in row and "导入拓扑" not in row


# ---------------------------------------------------------------------------
# HTML (single-file offline Three.js viewer)
# ---------------------------------------------------------------------------
_DATA_RE = re.compile(
    r'<script id="stepdiff-data" type="application/json">(?P<body>.*?)</script>', re.S
)


def test_html_report_is_single_file_with_embedded_three_and_payload(built, tmp_path):
    result = built["bad"]
    text = render_html(result)

    assert "__THREE_JS__" not in text and "__STEPDIFF_DATA__" not in text and "/*__THREE_JS__*/" not in text
    assert "<title>STEP-Diff" in text
    assert len(text) > 600_000  # three.min.js is embedded inline
    assert "THREE.WebGLRenderer" in text or "WebGLRenderer" in text

    match = _DATA_RE.search(text)
    assert match is not None, "payload script tag missing"
    payload_body = match.group("body")
    assert "</script" not in payload_body  # safely escaped
    payload = json.loads(payload_body)

    assert payload["report"]["summary"]["status"] == "fail"
    view = payload["view"]
    assert isinstance(view["meshes"], dict) and view["meshes"]
    parts = {p["name"]: p for p in view["parts"]}
    bracket = parts["Bracket"]
    assert bracket["status"] == "changed"
    assert "changed" in bracket["flags"]
    assert bracket["geo_base"] and bracket["geo_head"]
    assert bracket["world_base"] is not None and bracket["world_head"] is not None
    assert bracket["surface"]["exceeded"] is True
    assert bracket["maxd"] > bracket["tol"]
    for key in ("geo_base", "geo_head"):
        mesh = view["meshes"][bracket[key]]
        assert len(mesh["positions"]) % 3 == 0 and mesh["positions"]
        assert len(mesh["indices"]) % 3 == 0 and mesh["indices"]
    assert len(view["meshes"][bracket["geo_base"]]["distances"]) == len(view["meshes"][bracket["geo_base"]]["positions"]) // 3
    assert len(view["meshes"][bracket["geo_head"]]["distances"]) == len(view["meshes"][bracket["geo_head"]]["positions"]) // 3

    plate = parts["Plate"]
    assert plate["status"] == "unchanged" and plate["geo_head"]

    out = write_html_report(result, tmp_path / "web" / "diff_3d.html")
    assert out.is_file() and out.stat().st_size > 600_000
    assert out.read_text(encoding="utf-8").lower().startswith("<!doctype html>")


def test_html_pass_report_embeds_unchanged_payload(built):
    text = render_html(built["ok"])
    payload = json.loads(_DATA_RE.search(text).group("body"))
    assert payload["report"]["summary"]["status"] == "pass"
    assert all(p["status"] == "unchanged" for p in payload["view"]["parts"])


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------
def test_cli_version_matches_project_metadata(project_root):
    import tomllib

    with (project_root / "pyproject.toml").open("rb") as source:
        version = tomllib.load(source)["project"]["version"]
    for flag in ("--version", "version"):
        result = runner.invoke(app, [flag])
        assert result.exit_code == 0
        assert result.output.strip() == f"stepdiff {version}"


def test_cli_compare_exit_codes_and_outputs(built, tmp_path):
    out_json = tmp_path / "report.json"
    out_md = tmp_path / "pr_comment.md"
    out_html = tmp_path / "diff_3d.html"

    ok = runner.invoke(
        app,
        ["compare", str(built["base"]), str(built["same"]), "--quiet", "--json", str(out_json)],
    )
    assert ok.exit_code == 0
    assert json.loads(out_json.read_text(encoding="utf-8"))["summary"]["status"] == "pass"

    failed = runner.invoke(
        app,
        [
            "compare",
            str(built["base"]),
            str(built["moved"]),
            "--quiet",
            "--json",
            str(out_json),
            "--md",
            str(out_md),
            "--html",
            str(out_html),
        ],
    )
    assert failed.exit_code == 2
    assert json.loads(out_json.read_text(encoding="utf-8"))["summary"]["status"] == "fail"
    assert out_md.read_text(encoding="utf-8").startswith(MARKER)
    assert out_html.stat().st_size > 600_000

    allowed = runner.invoke(
        app, ["compare", str(built["base"]), str(built["moved"]), "--quiet", "--allow-fail"]
    )
    assert allowed.exit_code == 0


def test_cli_compare_verbose_summary(built):
    res = runner.invoke(app, ["compare", str(built["base"]), str(built["moved"])])
    assert res.exit_code == 2
    assert "门禁未通过" in res.output
    assert "Bracket" in res.output


def test_cli_errors_return_exit_code_3(built, tmp_path):
    missing = runner.invoke(app, ["compare", str(tmp_path / "nope.step"), str(built["same"])])
    assert missing.exit_code == 3

    bad_policy = tmp_path / "bad.toml"
    bad_policy.write_text("[bogus]\nx = 1\n", encoding="utf-8")
    bad = runner.invoke(
        app, ["compare", str(built["base"]), str(built["same"]), "--policy", str(bad_policy)]
    )
    assert bad.exit_code == 3

    no_policy = runner.invoke(
        app, ["compare", str(built["base"]), str(built["same"]), "--policy", str(tmp_path / "x.toml")]
    )
    assert no_policy.exit_code == 3

    unwritable = runner.invoke(
        app,
        ["compare", str(built["base"]), str(built["same"]), "--quiet", "--json", str(tmp_path)],
    )
    assert unwritable.exit_code == 3



@pytest.mark.parametrize("local_only", [False, True])
def test_cli_init_next_steps_match_requested_mode(tmp_path, local_only):
    directory = tmp_path / "CAD project"
    directory.mkdir()
    options = ["--no-workflow"] if local_only else []
    result = runner.invoke(app, ["init", str(directory), *options])
    assert result.exit_code == 0
    assert (directory / ".stepdiff.toml").is_file()
    assert (directory / ".github/workflows/stepdiff.yml").exists() is (not local_only)
    assert "在目标目录" in result.output
    assert "CAD project" in result.output
    assert "替换为你的 STEP 文件路径" in result.output
    assert "\nstepdiff compare base.step head.step --policy .stepdiff.toml --json report.json --md " in result.output
    if local_only:
        assert "只处理本地策略" in result.output
        assert "提交" not in result.output and "fork PR" not in result.output
    else:
        assert ".github/workflows/stepdiff.yml" in result.output and "fork PR" in result.output


def test_cli_init_and_validate(built, tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    res = runner.invoke(app, ["init", str(repo)])
    assert res.exit_code == 0
    policy_path = repo / ".stepdiff.toml"
    workflow_path = repo / ".github" / "workflows" / "stepdiff.yml"
    assert policy_path.is_file() and workflow_path.is_file()
    assert Policy.load(policy_path).gate.volume is True
    wf_text = workflow_path.read_text(encoding="utf-8")
    assert "stepdiff compare" in wf_text and "pull_request" in wf_text

    # Without --force an existing file is skipped, not overwritten.
    policy_path.write_text("# custom\n", encoding="utf-8")
    res2 = runner.invoke(app, ["init", str(repo)])
    assert res2.exit_code == 0 and policy_path.read_text(encoding="utf-8") == "# custom\n"

    res3 = runner.invoke(app, ["init", str(repo), "--force", "--no-workflow"])
    assert res3.exit_code == 0
    assert Policy.load(policy_path).gate.added is True

    val = runner.invoke(app, ["validate"])
    assert val.exit_code == 0 and "策略有效" in val.output
    val2 = runner.invoke(app, ["validate", str(policy_path)])
    assert val2.exit_code == 0 and "策略有效" in val2.output

    policy_path.write_text("[gate]\nvolume = 7\n", encoding="utf-8")
    val_bad = runner.invoke(app, ["validate", str(policy_path)])
    assert val_bad.exit_code == 3

    res_missing_dir = runner.invoke(app, ["init", str(tmp_path / "no-such-dir")])
    assert res_missing_dir.exit_code == 3


PROJECT_ROOT = Path(__file__).resolve().parents[1]


def _run_empty_baseline(side: str, step: Path, out: Path) -> subprocess.CompletedProcess:
    return subprocess.run(
        [
            sys.executable,
            "-m",
            "stepdiff.reporters.empty_baseline",
            side,
            str(step),
            "--json",
            str(out / f"{side}.json"),
            "--md",
            str(out / f"{side}.md"),
            "--html",
            str(out / f"{side}.html"),
            "--quiet",
        ],
        cwd=PROJECT_ROOT,
        capture_output=True,
        text=True,
        timeout=180,
    )


@pytest.mark.parametrize("side,status_key", [("added", "added"), ("removed", "removed")])
def test_empty_baseline_single_sided_cli(tmp_path, side, status_key):
    """A brand-new / deleted STEP file is compared with an empty model; the
    exit code mirrors the report verdict (0 pass, 2 gate failed), never 3."""
    f = emit_step(tmp_path / "single part.step", [Node("Plate", make_box()), Node("Bracket", make_plate_with_hole(hole_x=20.0))])
    res = _run_empty_baseline(side, f, tmp_path)
    assert res.returncode in (0, 2), res.stderr
    report = json.loads((tmp_path / f"{side}.json").read_text(encoding="utf-8"))
    counts = report["summary"]["counts"]
    assert counts[status_key] >= 1, counts
    other = "removed" if side == "added" else "added"
    assert counts[other] == 0, counts
    assert (res.returncode == 2) == (report["summary"]["status"] != "pass"), report["summary"]["status"]
    html = (tmp_path / f"{side}.html").read_text(encoding="utf-8")
    assert "stepdiffViewer" in html and "/*__THREE_JS__*/" not in html
    md = (tmp_path / f"{side}.md").read_text(encoding="utf-8")
    assert "<!-- stepdiff-report -->" in md

    # Missing input is a tool error (3), which is distinct from a gate failure (2).
    missing = subprocess.run(
        [sys.executable, "-m", "stepdiff.reporters.empty_baseline", side, str(tmp_path / "nope.step"), "--quiet"],
        cwd=PROJECT_ROOT,
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert missing.returncode == 3, (missing.returncode, missing.stderr)


def _workflow_texts() -> tuple[str, str]:
    gh = PROJECT_ROOT / ".github" / "workflows" / "stepdiff.yml"
    asset = PROJECT_ROOT / "src" / "stepdiff" / "assets" / "stepdiff.yml"
    return gh.read_text(encoding="utf-8"), asset.read_text(encoding="utf-8")


def test_workflow_yaml_valid_and_assets_synced():
    gh_text, asset_text = _workflow_texts()
    # The engine install is intentionally different; analysis, credentials,
    # gate handling and the separate comment publisher must never drift.
    local_install = "python -I -m pip install ."
    pattern = r'python -I -m pip install "stepdiff @ git\+https://github\.com/jokerjokerx/stepdiff\.git@[0-9a-f]{40}"'
    canonical, replacements = re.subn(pattern, local_install, asset_text)
    assert replacements == 1 and gh_text.count(local_install) == 1
    assert canonical == gh_text
    doc = yaml.safe_load(gh_text)
    assert isinstance(doc, dict)
    # PyYAML implements YAML 1.1, where the unquoted key ``on`` parses as True.
    triggers = doc.get("on", doc.get(True))
    assert isinstance(triggers, dict)
    pr = triggers["pull_request"]["types"]
    assert {"opened", "synchronize", "reopened", "ready_for_review"} <= set(pr)
    assert "paths" in triggers["pull_request"]
    perms = doc["permissions"]
    assert perms == {"contents": "read"}
    assert "permissions" not in doc["jobs"]["stepdiff"]  # inherits read-only access
    assert "concurrency" in doc
    steps = doc["jobs"]["stepdiff"]["steps"]
    uses = [s.get("uses", "") for s in steps]
    assert "actions/checkout@v5" in uses
    assert "actions/setup-python@v6" in uses
    assert "actions/upload-artifact@v4" in uses
    assert not any("github-script" in u for u in uses)
    assert all(not u.startswith("actions/") or re.search(r"@v\d+$", u) for u in uses if u)


def test_workflow_compare_script_hardening():
    gh_text, _ = _workflow_texts()
    doc = yaml.safe_load(gh_text)
    steps = doc["jobs"]["stepdiff"]["steps"]
    compare = next(s for s in steps if s.get("id") == "compare")
    assert compare["shell"] == "bash"
    assert compare["env"]["BASE_SHA"] == "${{ github.event.pull_request.base.sha }}"
    assert compare["env"]["HEAD_SHA"] == "${{ github.event.pull_request.head.sha }}"
    run = compare["run"]

    # - new/removed files: single-sided comparison against an empty model
    assert "-m stepdiff.reporters.empty_baseline added" in run
    assert "-m stepdiff.reporters.empty_baseline removed" in run
    # - renames and deletions: -M100% forces byte-identical rename detection,
    #   -z / core.quotePath=false keep spaces and Chinese names intact.
    assert "core.quotePath=false" in run
    assert "--name-status -z -M100%" in run
    assert "--diff-filter=ACMRD" in run
    assert "R*|C*" in run and "A*) mode=\"added\"" in run and "D*) mode=\"removed\"" in run
    # - no credential-dependent second fetch; use the exact event commits.
    assert not any("git fetch" in step.get("run", "") for step in steps)
    assert 'git merge-base "$BASE_SHA" "$HEAD_SHA"' in run
    assert '"${merge_base}:${old}"' in run
    assert "git cat-file -e" in run
    assert "cannot read base revision" in run
    # - paths with backticks / newlines are neutralised before Markdown
    assert "mdcode()" in run and "${s//$bt/$qt}" in run
    # - exit-code capture must survive `bash -eo pipefail` (explicit shell: bash
    #   forces errexit): the python invocation is guarded, not left bare.
    assert "set -uo pipefail" in run
    assert re.search(r'rc=0\s*\n\s*python -I "\$\{args\[@\]\}" \|\| rc=\$\?', run), "python exit code must be captured under errexit"
    assert not re.search(r'^\s*python -I "\$\{args\[@\]\}"\s*$', run, re.M), "bare python call aborts the step under errexit"
    assert 'if [ "$rc" -eq 2 ]; then' in run and "gate_failed=1" in run
    assert 'error_code="$rc"' in run
    assert "status=$status" in run and "compared=$compared" in run and "errors=$errors" in run
    assert "GITHUB_OUTPUT" in run and "GITHUB_STEP_SUMMARY" in run
    assert "stepdiff-report" in run and "stepdiff-summary" in run
    assert "exit \"$error_code\"" in run
    # - non-STEP changes are counted and skipped, not silently dropped
    assert "skipped=$((skipped + 1))" in run


def test_workflow_comment_upsert_and_gate():
    gh_text, _ = _workflow_texts()
    doc = yaml.safe_load(gh_text)
    steps = doc["jobs"]["stepdiff"]["steps"]
    publisher = doc["jobs"]["publish_comment"]
    assert publisher["needs"] == "stepdiff" and publisher["permissions"] == {"pull-requests": "write"}
    condition = publisher["if"]
    assert "!cancelled()" in condition and "github.event.pull_request.head.repo.full_name == github.repository" in condition
    assert "github.event.pull_request.user.login != 'dependabot[bot]'" in condition
    assert "needs.stepdiff.outputs.report_artifact_id != ''" in condition
    download, comment = publisher["steps"]
    assert re.fullmatch(r"actions/download-artifact@[0-9a-f]{40}", download["uses"])
    assert download["with"] == {"name": "stepdiff-reports", "path": "stepdiff-out"}
    assert re.fullmatch(r"actions/github-script@[0-9a-f]{40}", comment["uses"])
    script = comment["with"]["script"]
    assert "const marker = '<!-- stepdiff-report -->'" in script
    assert comment["env"]["PR_COMMENT_PATH"] == "stepdiff-out/pr_comment.md"
    assert "MAX_LEN = 65000" in script and "body.length > MAX_LEN" in script
    assert "lastIndexOf('\\n'" in script and "已截断" in script
    assert "github.paginate(github.rest.issues.listComments" in script
    assert "github.rest.issues.updateComment" in script and "github.rest.issues.createComment" in script
    assert "missing the upsert marker" in script
    assert "core.warning(`Could not post" in script  # publishing never changes the analysis result
    assert "c.user?.login === 'github-actions[bot]'" in script and "c.user?.type === 'Bot'" in script
    assert "c.body?.startsWith(marker" in script

    gate = next(s for s in steps if s.get("name", "").startswith("Enforce gate"))
    assert gate["if"].startswith("always()")
    assert "steps.compare.outputs.status != ''" in gate["if"]
    assert "steps.compare.outputs.status != '0'" in gate["if"]
    assert "exit 2" in gate["run"]
    # Preserve reports even after a failed comparison, but require a real directory.
    upload = next(s for s in steps if "actions/upload-artifact@v4" in s.get("uses", ""))
    assert upload["if"] == "always() && steps.compare.outputs.report_dir != ''"
    assert upload["id"] == "reports" and upload["with"]["name"] == download["with"]["name"]
    assert doc["jobs"]["stepdiff"]["outputs"]["report_artifact_id"] == "${{ steps.reports.outputs.artifact-id }}"
    report_dir = "${{ steps.compare.outputs.report_dir }}"
    assert set(upload["with"]["path"].splitlines()) == {f"{report_dir}/*.{ext}" for ext in ("md", "json", "html")}
    assert upload["with"]["retention-days"] == 14
    assert upload["with"]["if-no-files-found"] == "warn"

    # Identifier names from the viewer payload must not be interpolated into run scripts.
    for s in steps:
        body = s.get("run", "") + s.get("with", {}).get("script", "")
        assert "${{ github.event.pull_request.title }}" not in body
        assert "${{ github.head_ref }}" not in body

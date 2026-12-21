"""Command line interface for STEP-Diff.

Exit codes:
    0  gate passed (changes within policy, or no changes)
    1  verify-inputs found a byte mismatch
    2  gate failed (at least one policy violation)
    3  input / policy / I/O error
"""

from __future__ import annotations

import stat
import time
from pathlib import Path
from typing import TYPE_CHECKING, Optional

import typer
from rich.console import Console
from rich.markup import escape
from rich.table import Table

from . import __version__
from .report_paths import check_report_paths
from .review_commands import EXIT_INPUT_MISMATCH, run_export_csv, run_verify_inputs

if TYPE_CHECKING:
    from .diff.engine import DiffResult

EXIT_OK = 0
EXIT_GATE_FAILED = 2
EXIT_ERROR = 3

app = typer.Typer(
    name="stepdiff",
    help="STEP-Diff / CAD-CI：无头 STEP 装配体语义与几何 Diff 引擎（L1/L2/L3）。",
    no_args_is_help=True,
    add_completion=False,
    pretty_exceptions_enable=False,
)
_console = Console()
_err_console = Console(stderr=True)


def _abort(message: str, code: int = EXIT_ERROR) -> "typer.Exit":
    _err_console.print(f"[bold red]错误：[/bold red]{escape(message)}", soft_wrap=True)
    return typer.Exit(code=code)


def _version_callback(value: bool) -> None:
    if value:
        _console.print(f"stepdiff {__version__}")
        raise typer.Exit(code=EXIT_OK)


@app.callback()
def _root(
    version: bool = typer.Option(
        False,
        "--version",
        "-V",
        callback=_version_callback,
        is_eager=True,
        help="显示版本并退出。",
    ),
) -> None:
    """STEP-Diff / CAD-CI 命令行工具。"""


@app.command()
def version() -> None:
    """显示 stepdiff 版本。"""
    _console.print(f"stepdiff {__version__}")


@app.command()
def compare(
    base: Path = typer.Argument(..., help="基线 STEP 文件（例如 origin/main 版本）。"),
    head: Path = typer.Argument(..., help="当前 STEP 文件（例如 PR 版本）。"),
    policy: Optional[Path] = typer.Option(
        None, "--policy", "-p", help=".stepdiff.toml 策略文件；省略时使用内置默认策略。"
    ),
    json_out: Optional[Path] = typer.Option(None, "--json", help="写出机器可读 report.json。"),
    md_out: Optional[Path] = typer.Option(None, "--md", help="写出 GitHub PR Markdown 摘要。"),
    html_out: Optional[Path] = typer.Option(
        None, "--html", help="写出单文件离线 Three.js 3D 热力图 HTML。"
    ),
    allow_fail: bool = typer.Option(
        False, "--allow-fail", help="门禁未通过时仍以退出码 0 结束（仅生成报告时使用）。"
    ),
    quiet: bool = typer.Option(False, "--quiet", "-q", help="不向终端打印摘要（文件仍会写入）。"),
) -> None:
    """比较两个 STEP 装配体并按策略门禁返回退出码。"""
    # Imports are function-local: diff.engine pulls in OCP + scipy (~1.4 s),
    # which commands like ``version`` and ``validate`` should not pay for.
    from .diff.engine import compare_models
    from .ingest import ingest_step, quiet_ocp_success
    from .models import IngestError, PolicyError
    from .policy.config import Policy
    from .reporters import write_report_set

    try:
        check_report_paths({"BASE": base, "HEAD": head, "--policy": policy}, json_out, md_out, html_out)
    except (OSError, RuntimeError, ValueError) as exc:
        raise _abort(f"报告路径无效：{exc}") from exc

    started = time.perf_counter()
    try:
        resolved_policy = Policy.load(policy)
    except PolicyError as exc:
        raise _abort(str(exc)) from exc

    # OCP prints STEP read/transfer chatter straight to fd 1; hide success
    # messages (errors still surface) and restore the previous level afterwards.
    try:
        with quiet_ocp_success():
            base_model = ingest_step(base)
            head_model = ingest_step(head)
            result: DiffResult = compare_models(base_model, head_model, resolved_policy)
    except IngestError as exc:
        raise _abort(str(exc)) from exc
    except PolicyError as exc:
        raise _abort(str(exc)) from exc

    try:
        written = write_report_set(result, json_out, md_out, html_out)
    except (OSError, RuntimeError, ValueError) as exc:
        raise _abort(f"写入报告失败：{exc}") from exc

    if not quiet:
        _print_summary(result, written, time.perf_counter() - started)

    failed = result.failed and not allow_fail
    raise typer.Exit(code=EXIT_GATE_FAILED if failed else EXIT_OK)


@app.command("verify-inputs")
def verify_inputs(
    report: Path = typer.Argument(..., help="已保存的 STEP-Diff report.json。"),
    base: Optional[Path] = typer.Option(None, "--base", help="要核对的本地基线文件。"),
    head: Optional[Path] = typer.Option(None, "--head", help="要核对的本地新版文件。"),
) -> None:
    """核对本地文件字节是否与报告记录相同（至少指定一侧，不重新比较几何）。"""
    raise typer.Exit(code=run_verify_inputs(report, base, head))


@app.command("export-csv")
def export_csv(
    report: Path = typer.Argument(..., help="已有的 STEP-Diff report.json；无需原始 STEP 文件。"),
    out: Path = typer.Option(..., "--out", "-o", help="新 CSV 文件（不会覆盖已有文件）。"),
    only_gated: bool = typer.Option(False, "--only-gated", help="只导出触发门禁的实例。"),
    surface_evidence: bool = typer.Option(
        False, "--surface-evidence", help="附加拓扑变化和已记录的采样表面证据列，不重新计算。"
    ),
) -> None:
    """将离线 JSON 报告导出为可在 Excel 筛选的变更清单，不重新比较。"""
    raise typer.Exit(code=run_export_csv(report, out, only_gated, surface_evidence=surface_evidence))


@app.command()
def init(
    directory: Path = typer.Argument(Path("."), help="写入策略与工作流的仓库根目录。"),
    force: bool = typer.Option(False, "--force", "-f", help="覆盖已存在的文件。"),
    workflow: bool = typer.Option(
        True,
        "--workflow/--no-workflow",
        help="同时写入 .github/workflows/stepdiff.yml GitHub Actions 工作流。",
    ),
) -> None:
    """在仓库中生成 .stepdiff.toml 策略模板（以及 GitHub Actions 工作流）。"""
    from .policy.config import DEFAULT_POLICY_TOML

    root = directory
    if not root.exists():
        raise _abort(f"目录不存在：{str(root)!r}")
    if not root.is_dir():
        raise _abort(f"不是目录：{str(root)!r}")

    targets: list[tuple[Path, str]] = [
        (root / ".stepdiff.toml", DEFAULT_POLICY_TOML.rstrip("\n") + "\n")
    ]
    if workflow:
        template = Path(__file__).resolve().parent / "assets" / "stepdiff.yml"
        if not template.is_file():
            raise _abort(f"内置工作流模板缺失：{str(template)!r}")
        targets.append((root / ".github" / "workflows" / "stepdiff.yml", template.read_text(encoding="utf-8")))

    def path_mode(path: Path) -> int | None:
        try:
            return path.stat().st_mode
        except FileNotFoundError:
            # A dangling link still occupies the path. Treating it as absent may
            # follow it during writing or leave a partly initialized project.
            try:
                path.lstat()
            except FileNotFoundError:
                return None
            raise _abort(f"配置路径存在断开的链接：{str(path)!r}") from None

    # Check only the requested destinations before creating either template.
    for path, _ in targets:
        try:
            for relative in reversed(path.relative_to(root).parents):
                parent = root / relative
                mode = path_mode(parent)
                if mode is None:
                    break  # Missing parent directories can be created below.
                if not stat.S_ISDIR(mode):
                    raise _abort(f"配置文件的父路径不是目录：{str(parent)!r}")
            else:
                mode = path_mode(path)
                if mode is not None and not stat.S_ISREG(mode):
                    raise _abort(f"配置目标不是普通文件：{str(path)!r}")
        except OSError as exc:
            raise _abort(f"无法检查配置路径 {str(path)!r}：{exc}") from exc

    for path, content in targets:
        if path.exists() and not force:
            _console.print(f"[yellow]跳过[/yellow] {path}（已存在，使用 --force 覆盖）")
            continue
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(content, encoding="utf-8")
        except OSError as exc:
            raise _abort(f"写入 {path} 失败：{exc}") from exc
        _console.print(f"[green]已写入[/green] {path}")

    _console.print()
    _console.print(
        f"[dim]在目标目录 {escape(str(root))} 中查看 .stepdiff.toml，并按需调整策略。[/dim]",
        soft_wrap=True,
    )
    if workflow:
        _console.print("[dim]要启用 GitHub Actions，请提交 .stepdiff.toml 与 .github/workflows/stepdiff.yml。[/dim]")
    else:
        _console.print("[dim]只处理本地策略，不写入 GitHub Actions 工作流。[/dim]")
    _console.print("[dim]在该目录本地验证，将示例里的两个文件名替换为你的 STEP 文件路径：[/dim]")
    _console.print(
        "[dim]stepdiff compare base.step head.step --policy .stepdiff.toml "
        "--json report.json --md pr_comment.md --html diff_3d.html[/dim]",
        soft_wrap=True,
    )
    if workflow:
        _console.print("[dim]提示：同仓库 PR 可由独立任务发布评论；fork PR 请在 Actions 查看门禁和报告，无需开放写权限。[/dim]")


@app.command()
def validate(
    policy_path: Optional[Path] = typer.Argument(
        None, help="要校验的 .stepdiff.toml；省略时校验内置默认策略。"
    ),
) -> None:
    """校验 .stepdiff.toml 策略（未知键、非法数值、无效正则等）。"""
    from .models import PolicyError
    from .policy.config import Policy

    try:
        loaded = Policy.load(policy_path)
    except PolicyError as exc:
        raise _abort(str(exc)) from exc

    _console.print(f"[bold green]✓ 策略有效[/bold green] [dim]·[/dim] {escape(loaded.source)}")
    table = Table(show_header=True, header_style="bold", box=None, pad_edge=False)
    table.add_column("项目")
    table.add_column("当前取值")
    gate = loaded.gate
    table.add_row("门禁开关", " · ".join(
        f"{name}={'on' if value else 'off'}"
        for name, value in (
            ("volume", gate.volume),
            ("surface_area", gate.surface_area),
            ("topology", gate.topology),
            ("hausdorff", gate.hausdorff),
            ("added", gate.added),
            ("removed", gate.removed),
            ("placement", gate.placement),
            ("renamed", gate.renamed),
        )
    ))
    table.add_row("体积门限", f"abs {loaded.tolerances['volume'].abs:g} mm³ / rel {loaded.tolerances['volume'].rel * 100:g}%")
    table.add_row("表面积门限", f"abs {loaded.tolerances['surface_area'].abs:g} mm² / rel {loaded.tolerances['surface_area'].rel * 100:g}%")
    table.add_row("Hausdorff", f"abs {loaded.surface.max_hausdorff:g} mm / rel {loaded.surface.rel * 100:g}% · 采样 {loaded.surface.sample_points}")
    table.add_row("位置容差", f"平移 {loaded.placement.translation_mm:g} mm · 旋转 {loaded.placement.rotation_deg:g}°")
    table.add_row("BOM 允许新增", ", ".join(gate.allow_added) or "—")
    table.add_row("BOM 允许删除", ", ".join(gate.allow_removed) or "—")
    table.add_row("忽略正则", ", ".join(loaded.ignore_patterns) or "—")
    _console.print(table)
    raise typer.Exit(code=EXIT_OK)


def _print_summary(result: "DiffResult", written: list[tuple[str, Path]], elapsed_s: float) -> None:
    report = result.report
    summary = report["summary"]
    counts = summary["counts"]
    gate = summary["gate"]
    ok = not gate["failed"]
    base_name = Path(report["base"].get("path", "")).name or "base"
    head_name = Path(report["head"].get("path", "")).name or "head"

    _console.print()
    if ok:
        _console.print(f"[bold green]✓ STEP-Diff 门禁通过 · PASS[/bold green]  {escape(base_name)} → {escape(head_name)}")
    else:
        _console.print(f"[bold red]✗ STEP-Diff 门禁未通过 · FAIL[/bold red]  {escape(base_name)} → {escape(head_name)}")
    _console.print(
        "  匹配 [bold]{matched}[/bold] · 未变化 {unchanged} · 变更 [bold]{changed}[/bold] · 位移 {moved} · 重命名 {renamed}"
        " · 新增 {added} · 删除 {removed} · 忽略 {ignored}".format(
            matched=counts.get("matched", 0),
            unchanged=counts.get("unchanged", 0),
            changed=counts.get("changed", 0),
            moved=counts.get("moved", 0),
            renamed=counts.get("renamed", 0),
            added=counts.get("added", 0),
            removed=counts.get("removed", 0),
            ignored=len(summary.get("ignored", {}).get("base", []))
            + len(summary.get("ignored", {}).get("head", [])),
        )
    )
    timing = summary.get("timing_ms", {})
    _console.print(
        f"  [dim]耗时 {timing.get('total', 0):.1f} ms（对齐 {timing.get('alignment', 0):.1f} ms / 零件 {timing.get('parts', 0):.1f} ms）[/dim]"
    )

    rows = [p for p in report.get("parts", []) if p.get("status") != "unchanged"]
    if rows:
        table = Table(show_header=True, header_style="bold", box=None, pad_edge=False)
        table.add_column("零件")
        table.add_column("路径", style="dim")
        table.add_column("变化")
        table.add_column("匹配", style="dim")
        table.add_column("超标指标")
        palette = {"changed": "yellow", "moved": "cyan", "renamed": "magenta"}
        for part in rows[:20]:
            flags = []
            if part.get("changed"):
                flags.append("几何")
            if part.get("moved"):
                flags.append("位移")
            if part.get("renamed"):
                flags.append("重命名")
            exceeded = ", ".join(part.get("exceeded_metrics", [])) or "—"
            table.add_row(
                escape(part.get("name", "")),
                escape(part.get("head_path", "")),
                f"[{palette.get(part.get('status', ''), 'white')}]{' + '.join(flags) or '无'}[/{palette.get(part.get('status', ''), 'white')}]",
                escape(part.get("match_method", "")),
                escape(exceeded),
            )
        _console.print(table)
        if len(rows) > 20:
            _console.print(f"  [dim]… 其余 {len(rows) - 20} 项见 report.json[/dim]")
    else:
        _console.print("  [dim]未检测到零件级几何 / 位置 / 名称变化[/dim]")

    for kind, label in (("added", "新增"), ("removed", "删除")):
        for item in report.get(kind, []):
            gate_txt = "⛔ 阻断" if item.get("gated") else ("允许" if item.get("allowed") else "自动通过")
            _console.print(f"  {label}：{escape(item.get('path', ''))}  [{gate_txt}]")

    if gate["failed"]:
        _console.print()
        _console.print(f"[bold red]门禁未通过原因（{gate.get('failed_count', len(gate['reasons']))} 项）：[/bold red]")
        for reason in gate["reasons"]:
            _console.print(f"  [red]✗[/red] {escape(reason)}", soft_wrap=True)

    if written:
        _console.print()
        for label, path in written:
            try:
                size = path.stat().st_size
            except OSError:
                size = 0
            _console.print(f"  [green]✓[/green] {label}: {escape(str(path))} [dim]({size:,} bytes)[/dim]")
    _console.print(f"  [dim]总耗时 {elapsed_s:.3f} s[/dim]")


def main() -> None:
    from .console_streams import configure_windows_pipes

    configure_windows_pipes()
    app()


if __name__ == "__main__":
    main()

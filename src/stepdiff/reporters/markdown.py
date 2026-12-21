"""GitHub PR Markdown summary for a STEP-Diff comparison."""

from __future__ import annotations

from pathlib import Path

from ..diff.engine import DiffResult

MARKER = "<!-- stepdiff-report -->"

_STATUS_ICON = {"pass": "✅ PASS", "fail": "❌ FAIL"}
_FLAG_LABELS = (("changed", "几何"), ("moved", "位移"), ("renamed", "重命名"))
_TOPOLOGY_COUNTERS = ("faces", "edges", "shells", "solids", "vertices")
_METRIC_LABELS = {
    "volume": "体积",
    "surface_area": "表面积",
    "obb_dims": "OBB 尺寸",
    "principal_moments": "主惯性矩",
}
_METRIC_UNITS = {
    "volume": "mm³",
    "surface_area": "mm²",
    "obb_dims": "mm",
    "principal_moments": "mm⁵",
}


def _md(text: object) -> str:
    """Escape a value for use inside a Markdown table cell / inline code span."""
    return str(text).replace("|", "\\|").replace("`", "'").replace("\r", " ").replace("\n", " ").strip()


def _code(text: object) -> str:
    value = _md(text)
    return f"`{value}`" if value else "—"


def _num(value: float, digits: int = 4, sign: bool = False) -> str:
    if value is None:
        return "—"
    fmt = f"{{:+.{digits}f}}" if sign else f"{{:.{digits}f}}"
    return fmt.format(float(value))


def _pct(rel: float | None) -> str:
    if rel is None:
        return "—"
    return f"{rel * 100:+.3f}%"


def _schema_short(schema: str) -> str:
    token = (schema or "").strip().split(" ", 1)[0] if schema else ""
    return token or "STEP"


def _changes_text(part: dict) -> str:
    flags = [label for key, label in _FLAG_LABELS if part.get(key)]
    if flags:
        return " + ".join(flags)
    return "门禁阻断（未确认变更）" if part.get("gate_reasons") else "无"


def _shape_limit(topology: object) -> str:
    if not isinstance(topology, dict) or type(topology.get("faces")) is not int or topology["faces"] != 0:
        return ""
    # A face-less wire/point item is not an empty object. Require all counters
    # before making the stronger statement; don't assign a cause to missing data.
    empty = all(type(topology.get(key)) is int and topology[key] == 0 for key in _TOPOLOGY_COUNTERS)
    return "导入拓扑为空" if empty else "导入拓扑无面"


def _surface_gap(part: dict) -> str:
    surface = part.get("surface")
    if not isinstance(surface, dict) or surface.get("computed") is not False or surface.get("identical") is not False:
        return ""
    topology = part.get("topology")
    topology = topology if isinstance(topology, dict) else {}
    base = _shape_limit(topology.get("base"))
    head = _shape_limit(topology.get("head"))
    if base and base == head:
        detail = f"两侧{base}"
    else:
        detail = "；".join(hint for hint in (f"基线{base}" if base else "", f"当前{head}" if head else "") if hint)
    return f"表面检查未完成（{detail or '无可用测值'}）"


def _key_numbers(part: dict) -> str:
    bits: list[str] = []
    metrics = part.get("metrics", {})
    for name in ("volume", "surface_area"):
        metric = metrics.get(name, {})
        chans = metric.get("channels", [])
        if chans and chans[0].get("exceeded"):
            ch = chans[0]
            unit = _METRIC_UNITS.get(name, "")
            bits.append(f"Δ{_METRIC_LABELS[name]} {ch['delta']:+.4g} {unit} ({_pct(ch.get('rel'))})")
    for name in ("obb_dims", "principal_moments"):
        metric = metrics.get(name, {})
        if metric.get("exceeded"):
            bits.append(f"{_METRIC_LABELS[name]}超差")
    surface = part.get("surface") or {}
    surface_gap = _surface_gap(part)
    if surface_gap:
        bits.append(surface_gap)
    elif surface.get("computed") and surface.get("exceeded"):
        bits.append(
            f"Hausdorff {surface['hausdorff_mm']:.4f} mm > 容差 {surface['tolerance_mm']:.4f} mm"
        )
    elif part.get("changed") and surface.get("computed"):
        bits.append(
            f"Hausdorff {surface['hausdorff_mm']:.4f} mm ≤ 容差 {surface['tolerance_mm']:.4f} mm"
        )
    placement = part.get("placement", {})
    if part.get("moved"):
        bits.append(
            f"位移 {placement.get('translation_mm', 0.0):.3f} mm / 旋转 {placement.get('rotation_deg', 0.0):.3f}°"
        )
    if part.get("renamed"):
        bits.append(f"重命名自 {_md(part.get('base_path', ''))}")
    if part.get("changed") and not part.get("exceeded_metrics") and not surface_gap:
        bits.append("在策略容差内")
    return "；".join(bits) if bits else "—"


def _metrics_table(part: dict) -> list[str]:
    metrics = part.get("metrics", {})
    rows: list[str] = []
    for name in ("volume", "surface_area", "obb_dims", "principal_moments"):
        metric = metrics.get(name)
        if not metric:
            continue
        gated = bool(metric.get("gated"))
        for i, ch in enumerate(metric.get("channels", [])):
            if name in ("obb_dims", "principal_moments"):
                label = f"{_METRIC_LABELS[name]}[{i + 1}]"
            else:
                label = _METRIC_LABELS[name]
            unit = _METRIC_UNITS.get(name, "")
            if ch.get("exceeded"):
                status = "⛔ 超差" if gated else "⚠️ 超差（提示）"
            else:
                status = "✓" if gated else "·"
            rows.append(
                "| {label} | {base} → {head} | {delta} | {rel} | {tol} | {status} |".format(
                    label=label,
                    base=_num(ch.get("base")),
                    head=_num(ch.get("head")),
                    delta=_num(ch.get("delta"), sign=True),
                    rel=_pct(ch.get("rel")),
                    tol=_num(ch.get("tolerance")),
                    status=status,
                )
            )
    if not rows:
        return []
    lines = [
        "| 指标 | 基线 → 当前 | 变化量 | 相对变化 | 容差 | 判定 |",
        "| --- | --- | --- | --- | --- | --- |",
        *rows,
    ]
    topo = part.get("topology", {})
    if topo.get("changed"):
        tb, th = topo.get("base", {}), topo.get("head", {})
        lines.append("")
        lines.append(
            "拓扑计数（Face / Edge / Shell / Solid）：{b} → {h}".format(
                b=f"{tb.get('faces')} / {tb.get('edges')} / {tb.get('shells')} / {tb.get('solids')}",
                h=f"{th.get('faces')} / {th.get('edges')} / {th.get('shells')} / {th.get('solids')}",
            )
        )
    surface = part.get("surface", {})
    if surface.get("computed") and not surface.get("identical"):
        lines.append("")
        lines.append(
            "表面距离：Hausdorff {h:.4f} mm（base→head {bh:.4f} / head→base {hb:.4f}），"
            "Chamfer {c:.4f} mm，P95 {p:.4f} mm，容差 {tol:.4f} mm（{n} 个采样点）".format(
                h=float(surface.get("hausdorff_mm", 0.0)),
                bh=float(surface.get("hausdorff_base_to_head_mm", 0.0)),
                hb=float(surface.get("hausdorff_head_to_base_mm", 0.0)),
                c=float(surface.get("chamfer_mm", 0.0)),
                p=float(surface.get("p95_mm", 0.0)),
                tol=float(surface.get("tolerance_mm", 0.0)),
                n=int(surface.get("sample_points", 0)),
            )
        )
    return lines


def render_markdown(result: DiffResult) -> str:
    """Render the PR comment.  Starts with MARKER so bots can upsert their own comment."""
    report = result.report
    summary = report["summary"]
    counts = summary["counts"]
    gate = summary["gate"]
    status = summary["status"]
    base = report["base"]
    head = report["head"]
    timing = summary.get("timing_ms", {})
    tool = report.get("tool", {})

    lines: list[str] = [MARKER, f"## STEP-Diff · CAD-CI 审阅报告 · {_STATUS_ICON.get(status, status)}", ""]

    gate_phrase = (
        f"**{gate['failed_count']} 项门禁未通过**" if gate["failed"] else "**全部门禁通过**"
    )
    change_phrase = (
        "检测到模型变更" if summary.get("has_changes") else "未检测到几何 / BOM 变化"
    )
    review_parts = [
        part for part in report.get("parts", [])
        if part.get("status") != "unchanged" or part.get("gate_reasons")
    ]
    if not summary.get("has_changes") and any(p.get("gate_reasons") and _surface_gap(p) for p in review_parts):
        change_phrase = "未确认几何 / BOM 变化（有表面检查未完成）"
    lines.append(f"**结论**：{change_phrase} · {gate_phrase}")
    lines.append("")

    base_name = Path(base.get("path", "")).name or "base"
    head_name = Path(head.get("path", "")).name or "head"
    lines.append(
        "- **Base**：`{name}` · {schema} · {unit} · sha256 {sha}".format(
            name=_md(base_name),
            schema=_schema_short(base.get("schema", "")),
            unit=_md(base.get("length_unit", "MM")),
            sha=_md((base.get("sha256") or base.get("canonical_hash") or "—")[:12]),
        )
    )
    lines.append(
        "- **Head**：`{name}` · {schema} · {unit} · sha256 {sha}".format(
            name=_md(head_name),
            schema=_schema_short(head.get("schema", "")),
            unit=_md(head.get("length_unit", "MM")),
            sha=_md((head.get("sha256") or head.get("canonical_hash") or "—")[:12]),
        )
    )
    lines.append(f"- **策略**：`.stepdiff.toml` 容差 {result.policy.tolerances['volume'].rel * 100:g}% 体积 / "
                 f"Hausdorff {result.policy.surface.max_hausdorff:g} mm 或 {result.policy.surface.rel * 100:g}% 特征尺寸")
    lines.append("")

    lines.append("| 匹配 | 未变化 | 几何变更 | 位移 | 重命名 | 新增 | 删除 | 忽略 |")
    lines.append("| ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |")
    lines.append(
        "| {matched} | {unchanged} | {changed} | {moved} | {renamed} | {added} | {removed} | {ignored} |".format(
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
    lines.append("")
    lines.append(
        "> 计数口径：「位移 / 重命名」是标记计数，可与「几何变更」重叠（同一零件可同时计入）；"
        "「未变化 / 几何变更」按零件状态互斥计数，因此各行之和可能大于匹配零件数。"
    )
    lines.append("")

    if gate["failed"]:
        lines.append("### 门禁未通过原因")
        lines.append("")
        for reason in gate["reasons"]:
            lines.append(f"- {_md(reason)}")
        lines.append("")

    gate_only_rows = any(p.get("status") == "unchanged" for p in review_parts)
    lines.append("### 变更与阻断零件" if gate_only_rows else "### 变更零件")
    lines.append("")
    if review_parts:
        lines.append("| 零件 | 路径 | 变化 | 匹配 | 超标指标 | 关键数值 |")
        lines.append("| --- | --- | --- | --- | --- | --- |")
        for p in review_parts:
            metrics_exceeded = ", ".join(_md(m) for m in p.get("exceeded_metrics", [])) or "—"
            match = f"{_md(p.get('match_method', ''))} ({float(p.get('match_confidence', 0.0)):.2f})"
            part_label = _md(p.get("name", ""))
            if p.get("base_name") and p.get("base_name") != p.get("name"):
                part_label = f"{_md(p.get('base_name'))} → {part_label}"
            lines.append(
                "| {name} | {path} | {changes} | {match} | {exceeded} | {numbers} |".format(
                    name=part_label,
                    path=_code(p.get("head_path", "")),
                    changes=_changes_text(p),
                    match=match,
                    exceeded=metrics_exceeded,
                    numbers=_key_numbers(p),
                )
            )
    else:
        lines.append("无零件级几何 / 位置 / 名称变化。")
    lines.append("")

    added = report.get("added", [])
    removed = report.get("removed", [])
    if added or removed:
        lines.append("### BOM 变化")
        lines.append("")
        lines.append("| 类型 | 路径 | 零件 | 策略判定 |")
        lines.append("| --- | --- | --- | --- |")
        for kind, items in (("新增", added), ("删除", removed)):
            for item in items:
                if item.get("gated"):
                    verdict = "⛔ 门禁阻断"
                elif item.get("allowed"):
                    verdict = "✅ 规则允许"
                else:
                    verdict = "自动通过（门禁关闭）"
                lines.append(
                    f"| {kind} | {_code(item.get('path', ''))} | {_md(item.get('name', ''))} | {verdict} |"
                )
        lines.append("")

    ignored = summary.get("ignored", {})
    ignored_paths = list(ignored.get("base", [])) + [
        p for p in ignored.get("head", []) if p not in ignored.get("base", [])
    ]
    if ignored_paths:
        lines.append(
            "**已按正则忽略**："
            + "、".join(_code(p) for p in ignored_paths)
        )
        lines.append("")

    detail_parts = [p for p in report.get("parts", []) if p.get("changed")]
    if detail_parts:
        lines.append("### 变更明细")
        lines.append("")
        for p in detail_parts:
            title = _md(p.get("name", "")) + " · " + _code(p.get("head_path", ""))
            lines.append(f"<details><summary><b>{title}</b>（{_md(p.get('match_method', ''))} 匹配）</summary>")
            lines.append("")
            table = _metrics_table(p)
            if table:
                lines.extend(table)
                lines.append("")
            lines.append("</details>")
            lines.append("")

    lines.append(
        "<sub>stepdiff {ver} · 生成于 {ts} · alignment {a} ms / parts {p} ms / total {t} ms · "
        "完整明细见 report.json 与 diff_3d.html</sub>".format(
            ver=_md(tool.get("version", "")),
            ts=_md(tool.get("generated_at", "")),
            a=timing.get("alignment", 0.0),
            p=timing.get("parts", 0.0),
            t=timing.get("total", 0.0),
        )
    )
    lines.append("")
    return "\n".join(lines)


def write_markdown_report(result: DiffResult, path: str | Path) -> Path:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(render_markdown(result), encoding="utf-8")
    return target

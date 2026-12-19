"""Single-sided reports for STEP files that exist on only one side of a PR.

``stepdiff compare`` needs two STEP files.  In CI a pull request can add a
brand-new STEP file (there is no base copy to check out) or delete one (no head
copy).  Comparing against an explicit empty model keeps the ordinary gate and
report semantics instead of silently skipping the file:

* ``added``   — empty base vs. the new head file: every part is reported as
  added and judged by ``[gate].added`` / ``[gate].allow_added``.
* ``removed`` — the deleted base file vs. an empty head: every part is
  reported as removed and judged by ``[gate].removed`` / ``[gate].allow_removed``.

The exit codes mirror ``stepdiff compare``: ``0`` pass, ``2`` gate failed,
``3`` error (bad STEP file, policy or output path).

Run as ``python -m stepdiff.reporters.empty_baseline added|removed PATH ...``.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import Sequence

from ..diff.engine import DiffResult, compare_models
from ..ingest import ingest_step
from ..models import IngestError, Model, PolicyError, SourceInfo
from ..policy import Policy
from ..report_paths import check_report_paths
from .html_report import write_html_report
from .json_report import write_json_report
from .markdown import write_markdown_report

EXIT_OK = 0
EXIT_GATE_FAILED = 2
EXIT_ERROR = 3

SIDES = ("added", "removed")


def empty_model(label: str) -> Model:
    """Return a structurally valid model with no prototypes and no instances."""
    return Model(source=SourceInfo(path=label, length_unit="MM", length_unit_scale_mm=1.0))


def compare_single_sided(side: str, step_path: str | Path, policy: Policy) -> DiffResult:
    """Compare one STEP file against the empty model on the missing side."""
    if side not in SIDES:
        raise ValueError(f"side must be one of {SIDES}, got {side!r}")
    path = Path(step_path)
    if side == "added":
        return compare_models(empty_model("(empty baseline)"), ingest_step(path), policy)
    return compare_models(ingest_step(path), empty_model("(empty head)"), policy)


def compare_added(head_path: str | Path, policy: Policy) -> DiffResult:
    return compare_single_sided("added", head_path, policy)


def compare_removed(base_path: str | Path, policy: Policy) -> DiffResult:
    return compare_single_sided("removed", base_path, policy)


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m stepdiff.reporters.empty_baseline",
        description="Compare a STEP file that exists on only one side of the change against an empty model.",
    )
    parser.add_argument("side", choices=SIDES, help="added: file only exists in head; removed: only in base")
    parser.add_argument("step", type=Path, help="path to the added (head) or deleted (base) STEP file")
    parser.add_argument("--policy", "-p", type=Path, default=None, help=".stepdiff.toml policy file")
    parser.add_argument("--json", type=Path, dest="json_out", default=None, help="write report.json")
    parser.add_argument("--md", type=Path, dest="md_out", default=None, help="write Markdown summary")
    parser.add_argument("--html", type=Path, dest="html_out", default=None, help="write offline 3D HTML report")
    parser.add_argument("--quiet", "-q", action="store_true", help="do not print a summary to the terminal")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)

    try:
        check_report_paths({"STEP": args.step, "--policy": args.policy}, args.json_out, args.md_out, args.html_out)
    except (OSError, RuntimeError, ValueError) as exc:
        print(f"stepdiff: invalid report path: {exc}", file=sys.stderr)
        return EXIT_ERROR

    try:
        policy = Policy.load(args.policy)
    except PolicyError as exc:
        print(f"stepdiff: policy error: {exc}", file=sys.stderr)
        return EXIT_ERROR

    try:
        result = compare_single_sided(args.side, args.step, policy)
    except (IngestError, PolicyError) as exc:
        print(f"stepdiff: {exc}", file=sys.stderr)
        return EXIT_ERROR

    try:
        if args.json_out is not None:
            write_json_report(result, args.json_out)
        if args.md_out is not None:
            write_markdown_report(result, args.md_out)
        if args.html_out is not None:
            write_html_report(result, args.html_out)
    except OSError as exc:
        print(f"stepdiff: failed to write report: {exc}", file=sys.stderr)
        return EXIT_ERROR

    if not args.quiet:
        summary = result.report.get("summary", {})
        counts = summary.get("counts", {})
        gate = summary.get("gate", {})
        verdict = "PASS" if summary.get("status") == "pass" else "FAIL"
        print(
            f"stepdiff [{args.side}] {args.step}: {verdict} "
            f"(added={counts.get('added', 0)} removed={counts.get('removed', 0)} "
            f"gate_reasons={len(gate.get('reasons', []))})"
        )
        for reason in gate.get("reasons", []) or []:
            print(f"  - {reason}")

    return EXIT_GATE_FAILED if result.failed else EXIT_OK


if __name__ == "__main__":  # pragma: no cover - exercised through the module entry point
    raise SystemExit(main())

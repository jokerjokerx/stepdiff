"""Review a saved report from a source checkout using only Python's standard library."""
import argparse
import sys
from pathlib import Path


def main() -> int:
    if sys.version_info < (3, 11):
        print("Report review requires Python 3.11 or newer.", file=sys.stderr)
        return 3
    # Always use the adjacent checkout, not a globally installed stepdiff or
    # the current directory, which may only hold the reviewer's input files.
    sys.path.insert(0, str(Path(__file__).resolve().parent / "src"))
    from stepdiff.console_streams import configure_windows_pipes
    from stepdiff.review_commands import run_export_csv, run_verify_inputs

    configure_windows_pipes()

    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    subs = parser.add_subparsers(dest="command", required=True)
    export = subs.add_parser("export-csv", help="Export changed occurrences to a new CSV.", allow_abbrev=False)
    export.add_argument("report", type=Path)
    export.add_argument("-o", "--out", required=True, type=Path)
    export.add_argument("--only-gated", action="store_true")
    export.add_argument("--surface-evidence", action="store_true", help="Add recorded topology and surface evidence.")
    verify = subs.add_parser("verify-inputs", help="Check the bytes of one or both local files.", allow_abbrev=False)
    verify.add_argument("report", type=Path)
    verify.add_argument("--base", type=Path)
    verify.add_argument("--head", type=Path)

    args = parser.parse_args()
    if args.command == "export-csv":
        return run_export_csv(args.report, args.out, args.only_gated, surface_evidence=args.surface_evidence)
    return run_verify_inputs(args.report, args.base, args.head)


if __name__ == "__main__":
    raise SystemExit(main())

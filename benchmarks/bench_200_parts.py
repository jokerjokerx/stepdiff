"""Performance smoke benchmark: 200-instance assembly (spec target: < 5 s).

Usage::

    python benchmarks/bench_200_parts.py

Generates two synthetic 200-instance assemblies (10 modules x 20 parts, 20
unique prototypes), compares an identical re-export and a variant with one
prototype's hole moved 8 mm (10 instances affected, L3 computed once per
prototype pair), and prints ingest / align / diff timings.
"""

from __future__ import annotations

import json
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "tests"))

from stepgen import Node, emit_step, loc_translate, make_plate_with_hole  # noqa: E402

from stepdiff.diff import compare_models  # noqa: E402
from stepdiff.ingest import ingest_step, quiet_ocp_success  # noqa: E402
from stepdiff.policy import Policy  # noqa: E402

MODULES = 10
PARTS_PER_MODULE = 20  # 10 Bracket + 10 Plate instances per module


def build_assembly(hole_shift_mm: float = 0.0) -> list[Node]:
    """10 modules x 20 instances; the Bracket prototype of module 0 is shifted."""
    modules: list[Node] = []
    for m in range(MODULES):
        brackets: list[Node] = []
        plates: list[Node] = []
        # One shape per prototype; instances share the XCAF prototype label.
        shift = hole_shift_mm if m == 0 else 0.0
        bracket_shape = make_plate_with_hole(hole_x=20.0 + shift, hole_y=15.0)
        plate_shape = make_plate_with_hole(hole_x=40.0, hole_y=25.0, dz=6.0)
        for k in range(10):
            brackets.append(
                Node(
                    "Bracket",
                    bracket_shape,
                    loc=loc_translate(k * 100.0, 0.0, 0.0),
                    reuse=f"bracket-{m}",
                )
            )
            plates.append(
                Node(
                    "Plate",
                    plate_shape,
                    loc=loc_translate(k * 100.0, 80.0, 0.0),
                    reuse=f"plate-{m}",
                )
            )
        modules.append(Node(f"Module_{m:02d}", children=brackets + plates))
    return modules


def main() -> int:
    policy = Policy.load(None)
    tmp = Path(tempfile.mkdtemp(prefix="stepdiff-bench-"))
    print(f"fixture dir: {tmp}")

    t0 = time.perf_counter()
    # The OCP STEP writer prints statistics to stdout; keep the benchmark clean.
    with quiet_ocp_success():
        base_path = emit_step(tmp / "base_200.step", build_assembly(0.0))
        head_same_path = emit_step(tmp / "head_same_200.step", build_assembly(0.0))
        head_moved_path = emit_step(tmp / "head_moved_200.step", build_assembly(8.0))
    print(
        f"generated 3 STEP files in {time.perf_counter() - t0:.2f}s "
        f"({base_path.stat().st_size / 1e6:.2f} MB each)"
    )

    for label, head_path in (("identical re-export", head_same_path), ("one prototype changed (10 instances)", head_moved_path)):
        t0 = time.perf_counter()
        with quiet_ocp_success():
            base = ingest_step(base_path)
            t1 = time.perf_counter()
            head = ingest_step(head_path)
            t2 = time.perf_counter()
            result = compare_models(base, head, policy)
            t3 = time.perf_counter()
        summary = result.report["summary"]
        counts = summary["counts"]
        print(f"\n=== {label} ===")
        print(
            f"instances base={len(base.instances)} head={len(head.instances)} "
            f"prototypes base={len(base.prototypes)} head={len(head.prototypes)}"
        )
        print(
            f"ingest base {t1 - t0:.2f}s + head {t2 - t1:.2f}s, compare {t3 - t2:.2f}s, "
            f"total {t3 - t0:.2f}s  (spec budget 5.00s)"
        )
        print(
            f"status={summary['status']} counts={json.dumps(counts, separators=(',', ':'))} "
            f"gate_failed={summary['gate']['failed_count']}"
        )
        print(f"engine timing_ms={json.dumps(summary['timing_ms'])}")
        if summary["gate"]["reasons"]:
            print("first gate reason:", summary["gate"]["reasons"][0])
        assert (t3 - t0) < 5.0, f"{label}: total {t3 - t0:.2f}s exceeds 5s budget"
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

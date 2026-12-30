# Shared Evidence Index Adapter (ADR-04)

`stepdiff.evidence_index` provides a pure-stdlib adapter (`build_stepdiff_evidence_entry` and `validate_evidence_entry`) for linking STEP-Diff JSON report artifacts into a cross-tool work-order evidence index alongside `cnc-gate` and `plc-fat-gym`.

## Guarantees & Boundaries

- **Zero OCP import at module import time**: uses Python standard library only.
- **Independent scope**: records `tool_name="stepdiff"`, `declared_scope`, and `independent_status` without combining results into a unified pass verdict.
- **Fail-closed validation**:
  - Rejects unified-verdict keys (`overall_pass`, `overall_green`, `combined_green`, `unified_status`, `unified_verdict`, `machine_approved`, `safety_certified`).
  - Rejects raw source embedding keys (`raw_gcode`, `raw_line`, `step_content`, `st_source`).
  - Rejects absolute, UNC, and `..`-traversal `artifact_ref` paths.
  - Requires a 64-character lowercase hex `artifact_sha256` computed from the artifact bytes.

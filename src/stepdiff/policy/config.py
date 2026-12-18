"""Policy configuration for STEP-Diff: tolerances, gates and matching rules.

A policy file is a TOML document (see :data:`DEFAULT_POLICY_TOML`).  Every key is
optional; omitted values fall back to the built-in defaults.  Unknown keys are
rejected so that typos in a CI policy never silently weaken a gate.

Tolerance semantics
-------------------
Every numeric tolerance is a *dual threshold*: a change is within tolerance if
its absolute delta is at most ``max(abs, rel * |reference|)`` (absolute OR
relative).  This protects large parts from floating point / exporter jitter
(relative branch) while keeping small parts safe from precision loss (absolute
branch).
"""

from __future__ import annotations

import re
import tomllib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from ..models import PolicyError

DEFAULT_POLICY_TOML = """# STEP-Diff gate policy (schema version 1)
# All values below are the built-in defaults.  Delete any key to keep its default.

[general]
# Regexes (re.search) matched against part path or name.  Matching parts are
# reported but excluded from every gate rule.
ignore_patterns = []

[gate]
volume = true             # fail when volume drift exceeds [tolerances.volume]
surface_area = false      # fail when surface-area drift exceeds [tolerances.surface_area]
topology = true           # fail when B-Rep face/edge/shell/solid/vertex counts change
hausdorff = true          # fail when L3 bidirectional Hausdorff distance exceeds [surface]
added = true              # fail on added BOM parts
removed = true            # fail on removed BOM parts
placement = false         # fail when a part was moved/rotated
renamed = false           # fail when a part changed name or assembly path
# BOM add/remove allowances: regexes matched against part path or name.
allow_added = []
allow_removed = []

[tolerances.volume]       # mm^3
abs = 0.05
rel = 0.001               # 0.1 %

[tolerances.surface_area] # mm^2
abs = 0.1
rel = 0.001

[tolerances.centroid]     # mm (reported; local-frame reference only)
abs = 0.05
rel = 0.001

[tolerances.obb]          # mm, applies to each sorted OBB extent
abs = 0.05
rel = 0.001

[tolerances.principal_moments]  # mm^5
abs = 0.0
rel = 0.001

[surface]
max_hausdorff = 0.05      # mm, absolute branch
rel = 0.001               # relative branch against characteristic size
deflection = 0.02         # mm, linear tessellation deflection
angular_deflection = 0.25 # rad
sample_points = 2500      # area-weighted query points per direction (+ mesh vertices)
heatmap_vertices = 5000   # cap on per-direction heatmap vertices embedded in HTML

[placement]
translation_mm = 0.01
rotation_deg = 0.01

[matching]
fingerprint_rel = 0.01    # L2 rigid-invariant fingerprint tolerance (1 %)
fingerprint_abs = 1e-6    # extra absolute slack on relative comparisons
iou_min = 0.20            # L3 OBB IoU fallback minimum
"""


def _require_table(data: dict[str, Any], name: str, allowed: set[str], path: str) -> dict[str, Any]:
    value = data.get(name, {})
    if not isinstance(value, dict):
        raise PolicyError(f"policy key [{path}]{name} must be a table")
    unknown = sorted(set(value) - allowed)
    if unknown:
        raise PolicyError(
            f"unknown policy key(s) in [{path}{name}]: {', '.join(unknown)}; allowed: {', '.join(sorted(allowed))}"
        )
    return value


def _num(table: dict[str, Any], key: str, default: float, prefix: str, *, minimum: float = 0.0, strict: bool = False) -> float:
    if key not in table:
        return float(default)
    value = table[key]
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise PolicyError(f"policy key {prefix}.{key} must be a number, got {type(value).__name__}")
    value = float(value)
    if value != value or value in (float("inf"), float("-inf")):
        raise PolicyError(f"policy key {prefix}.{key} must be finite")
    if value < minimum or (strict and value <= minimum):
        raise PolicyError(f"policy key {prefix}.{key} must be {'>' if strict else '>='} {minimum}, got {value}")
    return value


def _flag(table: dict[str, Any], key: str, default: bool, prefix: str) -> bool:
    if key not in table:
        return bool(default)
    value = table[key]
    if not isinstance(value, bool):
        raise PolicyError(f"policy key {prefix}.{key} must be a boolean, got {type(value).__name__}")
    return value


def _patterns(table: dict[str, Any], key: str, prefix: str) -> list[str]:
    value = table.get(key, [])
    if not isinstance(value, list) or not all(isinstance(item, str) for item in value):
        raise PolicyError(f"policy key {prefix}.{key} must be an array of strings")
    for pattern in value:
        try:
            re.compile(pattern)
        except re.error as exc:
            raise PolicyError(f"invalid regex in {prefix}.{key}: {pattern!r}: {exc}") from exc
    return list(value)


@dataclass(frozen=True)
class DualTolerance:
    """Absolute-or-relative tolerance pair."""

    abs: float = 0.05
    rel: float = 0.001

    def allowed(self, reference: float) -> float:
        """Return the larger of the absolute and relative tolerance."""
        return max(abs(float(self.abs)), abs(float(self.rel)) * abs(float(reference)))


@dataclass
class GatePolicy:
    volume: bool = True
    surface_area: bool = False
    topology: bool = True
    hausdorff: bool = True
    added: bool = True
    removed: bool = True
    placement: bool = False
    renamed: bool = False
    allow_added: list[str] = field(default_factory=list)
    allow_removed: list[str] = field(default_factory=list)


@dataclass
class SurfacePolicy:
    max_hausdorff: float = 0.05
    rel: float = 0.001
    deflection: float = 0.02
    angular_deflection: float = 0.25
    sample_points: int = 2500
    heatmap_vertices: int = 5000

    def allowed(self, characteristic_size: float) -> float:
        """Dual-threshold allowance for bidirectional Hausdorff (mm)."""
        return max(float(self.max_hausdorff), abs(float(self.rel)) * abs(float(characteristic_size)))


@dataclass
class PlacementPolicy:
    translation_mm: float = 0.01
    rotation_deg: float = 0.01


@dataclass
class MatchingPolicy:
    fingerprint_rel: float = 0.01
    fingerprint_abs: float = 1e-6
    iou_min: float = 0.20


@dataclass
class Policy:
    """Fully resolved policy."""

    source: str = "defaults"
    ignore_patterns: list[str] = field(default_factory=list)
    gate: GatePolicy = field(default_factory=GatePolicy)
    tolerances: dict[str, DualTolerance] = field(
        default_factory=lambda: {
            "volume": DualTolerance(0.05, 0.001),
            "surface_area": DualTolerance(0.1, 0.001),
            "centroid": DualTolerance(0.05, 0.001),
            "obb": DualTolerance(0.05, 0.001),
            "principal_moments": DualTolerance(0.0, 0.001),
        }
    )
    surface: SurfacePolicy = field(default_factory=SurfacePolicy)
    placement: PlacementPolicy = field(default_factory=PlacementPolicy)
    matching: MatchingPolicy = field(default_factory=MatchingPolicy)

    # -- loading ---------------------------------------------------------
    @classmethod
    def load(cls, path: str | Path | None = None) -> "Policy":
        policy = cls()
        if path is None:
            return policy
        path = Path(path)
        if not path.is_file():
            raise PolicyError(f"policy file not found: {str(path)!r}")
        try:
            data = tomllib.loads(path.read_text(encoding="utf-8-sig"))
        except tomllib.TOMLDecodeError as exc:
            raise PolicyError(f"invalid TOML in policy file {str(path)!r}: {exc}") from exc
        policy._apply(data, str(path))
        policy.source = str(path)
        return policy

    @classmethod
    def default_toml(cls) -> str:
        return DEFAULT_POLICY_TOML

    def to_dict(self) -> dict[str, Any]:
        return {
            "source": self.source,
            "general": {"ignore_patterns": list(self.ignore_patterns)},
            "gate": {
                "volume": self.gate.volume,
                "surface_area": self.gate.surface_area,
                "topology": self.gate.topology,
                "hausdorff": self.gate.hausdorff,
                "added": self.gate.added,
                "removed": self.gate.removed,
                "placement": self.gate.placement,
                "renamed": self.gate.renamed,
                "allow_added": list(self.gate.allow_added),
                "allow_removed": list(self.gate.allow_removed),
            },
            "tolerances": {
                name: {"abs": tol.abs, "rel": tol.rel} for name, tol in self.tolerances.items()
            },
            "surface": {
                "max_hausdorff": self.surface.max_hausdorff,
                "rel": self.surface.rel,
                "deflection": self.surface.deflection,
                "angular_deflection": self.surface.angular_deflection,
                "sample_points": self.surface.sample_points,
                "heatmap_vertices": self.surface.heatmap_vertices,
            },
            "placement": {
                "translation_mm": self.placement.translation_mm,
                "rotation_deg": self.placement.rotation_deg,
            },
            "matching": {
                "fingerprint_rel": self.matching.fingerprint_rel,
                "fingerprint_abs": self.matching.fingerprint_abs,
                "iou_min": self.matching.iou_min,
            },
        }

    def _apply(self, data: dict[str, Any], path: str) -> None:
        root_allowed = {"general", "gate", "tolerances", "surface", "placement", "matching"}
        unknown_root = sorted(set(data) - root_allowed)
        if unknown_root:
            raise PolicyError(
                f"unknown top-level policy section(s) in {path!r}: {', '.join(unknown_root)}; "
                f"allowed: {', '.join(sorted(root_allowed))}"
            )

        general = _require_table(data, "general", {"ignore_patterns"}, "")
        self.ignore_patterns = _patterns(general, "ignore_patterns", "[general]")

        gate = _require_table(
            data,
            "gate",
            {
                "volume", "surface_area", "topology", "hausdorff", "added", "removed",
                "placement", "renamed", "allow_added", "allow_removed",
            },
            "",
        )
        default_gate = GatePolicy()
        self.gate = GatePolicy(
            volume=_flag(gate, "volume", default_gate.volume, "[gate]"),
            surface_area=_flag(gate, "surface_area", default_gate.surface_area, "[gate]"),
            topology=_flag(gate, "topology", default_gate.topology, "[gate]"),
            hausdorff=_flag(gate, "hausdorff", default_gate.hausdorff, "[gate]"),
            added=_flag(gate, "added", default_gate.added, "[gate]"),
            removed=_flag(gate, "removed", default_gate.removed, "[gate]"),
            placement=_flag(gate, "placement", default_gate.placement, "[gate]"),
            renamed=_flag(gate, "renamed", default_gate.renamed, "[gate]"),
            allow_added=_patterns(gate, "allow_added", "[gate]"),
            allow_removed=_patterns(gate, "allow_removed", "[gate]"),
        )

        tolerances = data.get("tolerances", {})
        if not isinstance(tolerances, dict):
            raise PolicyError("policy key [tolerances] must be a table")
        allowed_metrics = set(self.tolerances)
        unknown = sorted(set(tolerances) - allowed_metrics)
        if unknown:
            raise PolicyError(
                f"unknown tolerance metric(s): {', '.join(unknown)}; allowed: {', '.join(sorted(allowed_metrics))}"
            )
        for name, table in tolerances.items():
            if not isinstance(table, dict):
                raise PolicyError(f"policy key [tolerances.{name}] must be a table")
            bad = sorted(set(table) - {"abs", "rel"})
            if bad:
                raise PolicyError(f"unknown key(s) in [tolerances.{name}]: {', '.join(bad)}")
            base = self.tolerances[name]
            abs_val = _num(table, "abs", base.abs, f"[tolerances.{name}]")
            rel_val = _num(table, "rel", base.rel, f"[tolerances.{name}]")
            self.tolerances[name] = DualTolerance(abs=abs_val, rel=rel_val)

        surface = _require_table(
            data,
            "surface",
            {"max_hausdorff", "rel", "deflection", "angular_deflection", "sample_points", "heatmap_vertices"},
            "",
        )
        default_surface = SurfacePolicy()
        sample_points = surface.get("sample_points", default_surface.sample_points)
        heatmap_vertices = surface.get("heatmap_vertices", default_surface.heatmap_vertices)
        for key, value in (("sample_points", sample_points), ("heatmap_vertices", heatmap_vertices)):
            if isinstance(value, bool) or not isinstance(value, int) or value < 1:
                raise PolicyError(f"policy key [surface].{key} must be a positive integer")
        self.surface = SurfacePolicy(
            max_hausdorff=_num(surface, "max_hausdorff", default_surface.max_hausdorff, "[surface]"),
            rel=_num(surface, "rel", default_surface.rel, "[surface]"),
            deflection=_num(surface, "deflection", default_surface.deflection, "[surface]", minimum=0.0, strict=True),
            angular_deflection=_num(
                surface, "angular_deflection", default_surface.angular_deflection, "[surface]", minimum=0.0, strict=True
            ),
            sample_points=int(sample_points),
            heatmap_vertices=int(heatmap_vertices),
        )

        placement = _require_table(data, "placement", {"translation_mm", "rotation_deg"}, "")
        default_placement = PlacementPolicy()
        self.placement = PlacementPolicy(
            translation_mm=_num(placement, "translation_mm", default_placement.translation_mm, "[placement]"),
            rotation_deg=_num(placement, "rotation_deg", default_placement.rotation_deg, "[placement]"),
        )

        matching = _require_table(
            data, "matching", {"fingerprint_rel", "fingerprint_abs", "iou_min"}, ""
        )
        default_matching = MatchingPolicy()
        iou_min = _num(matching, "iou_min", default_matching.iou_min, "[matching]")
        if iou_min > 1.0:
            raise PolicyError(f"policy key [matching].iou_min must be <= 1.0, got {iou_min}")
        self.matching = MatchingPolicy(
            fingerprint_rel=_num(matching, "fingerprint_rel", default_matching.fingerprint_rel, "[matching]"),
            fingerprint_abs=_num(matching, "fingerprint_abs", default_matching.fingerprint_abs, "[matching]", minimum=0.0),
            iou_min=iou_min,
        )

    # -- matching helpers ------------------------------------------------
    def compiled_ignore(self) -> list[re.Pattern[str]]:
        return [re.compile(p) for p in self.ignore_patterns]

    def compiled_allow_added(self) -> list[re.Pattern[str]]:
        return [re.compile(p) for p in self.gate.allow_added]

    def compiled_allow_removed(self) -> list[re.Pattern[str]]:
        return [re.compile(p) for p in self.gate.allow_removed]

    def is_ignored(self, *labels: str | None) -> bool:
        """True when any of the given path/name labels matches an ignore regex."""
        for regex in self.compiled_ignore():
            for label in labels:
                if label and regex.search(label):
                    return True
        return False

    def is_allowed(self, kind: str, *labels: str | None) -> bool:
        """True when an added/removed part is permitted by allow rules."""
        regexes = self.compiled_allow_added() if kind == "added" else self.compiled_allow_removed()
        for regex in regexes:
            for label in labels:
                if label and regex.search(label):
                    return True
        return False

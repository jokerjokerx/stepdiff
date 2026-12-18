"""Comparison layer: BOM alignment, geometric diff, L3 surface distances."""

from .alignment import AlignmentResult, MatchedPair, align_models
from .engine import DiffResult, MetricDelta, PartReport, compare_models
from .surface import SurfaceDiff, compare_surfaces

__all__ = [
    "AlignmentResult",
    "MatchedPair",
    "align_models",
    "DiffResult",
    "MetricDelta",
    "PartReport",
    "compare_models",
    "SurfaceDiff",
    "compare_surfaces",
]

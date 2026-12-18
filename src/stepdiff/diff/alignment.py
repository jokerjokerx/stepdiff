"""Three-level BOM alignment between two ingested models.

L1  exact path match (assembly structure + names unchanged)
L2  rigid-invariant fingerprint match: volume + sorted OBB extents + sorted
    principal inertia moments, solved with an optimal assignment so that
    renamed or moved parts are still recognised as the same part
L3  oriented-bounding-box IoU fallback for parts whose geometry changed too
    much for L2 (e.g. a re-export that shifted a hole and changed volume)

Anything still unmatched is reported as removed (base-only) or added
(head-only).
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

import numpy as np
from scipy.optimize import linear_sum_assignment

from ..models import Model, PartInstance, Prototype
from ..policy.config import Policy
from .geometry import obb_iou, world_obb


@dataclass
class MatchedPair:
    base: PartInstance
    head: PartInstance
    method: str  # "L1" | "L2" | "L3"
    confidence: float
    l2_cost: float | None = None
    l2_channels: dict[str, float] = field(default_factory=dict)
    l3_iou: float | None = None

    def to_dict(self) -> dict:
        return {
            "base_path": self.base.path,
            "head_path": self.head.path,
            "method": self.method,
            "confidence": round(float(self.confidence), 6),
            "l2_cost": None if self.l2_cost is None else round(float(self.l2_cost), 6),
            "l2_channels": {k: round(float(v), 6) for k, v in self.l2_channels.items()},
            "l3_iou": None if self.l3_iou is None else round(float(self.l3_iou), 6),
        }


@dataclass
class AlignmentResult:
    pairs: list[MatchedPair]
    added: list[PartInstance]
    removed: list[PartInstance]
    passes: list[dict] = field(default_factory=list)
    ignored_base: list[PartInstance] = field(default_factory=list)
    ignored_head: list[PartInstance] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {
            "pair_count": len(self.pairs),
            "added": [i.path for i in self.added],
            "removed": [i.path for i in self.removed],
            "ignored": [i.path for i in self.ignored_base] + [i.path for i in self.ignored_head],
            "passes": self.passes,
        }


# ---------------------------------------------------------------------------
# L2 fingerprint compatibility
# ---------------------------------------------------------------------------
def fingerprint_channels(a: Prototype, b: Prototype, policy: Policy) -> dict[str, float] | None:
    """Return per-channel *normalised* deviations when a,b are fingerprint-compatible.

    Each channel value is ``|delta| / allowed`` where ``allowed`` is the dual
    tolerance ``max(fingerprint_abs, fingerprint_rel * scale)``.  All values
    must be <= 1 for the pair to be considered the same rigid part.
    ``None`` means incompatible (or missing metrics).
    """
    ma, mb = a.metrics, b.metrics
    if ma is None or mb is None:
        return None
    m = policy.matching
    fp_abs, fp_rel = m.fingerprint_abs, m.fingerprint_rel

    def allowed(scale: float) -> float:
        return max(fp_abs, fp_rel * abs(scale))

    da = np.sort(np.asarray(ma.obb_dims, dtype=float))[::-1]
    db = np.sort(np.asarray(mb.obb_dims, dtype=float))[::-1]
    if da.shape != db.shape or da.size != 3:
        return None
    vol_allowed = allowed(max(abs(ma.volume), abs(mb.volume)))
    dims_allowed = max(allowed(max(abs(da[i]), abs(db[i]))) for i in range(3))
    mom_a = np.sort(np.asarray(ma.principal_moments, dtype=float))
    mom_b = np.sort(np.asarray(mb.principal_moments, dtype=float))
    if mom_a.shape != mom_b.shape or mom_a.size != 3:
        return None
    mom_allowed = max(allowed(max(abs(mom_a[i]), abs(mom_b[i]))) for i in range(3))

    r_vol = abs(ma.volume - mb.volume) / vol_allowed if vol_allowed > 0 else (0.0 if ma.volume == mb.volume else np.inf)
    r_dims = float(np.max(np.abs(da - db))) / dims_allowed if dims_allowed > 0 else (
        0.0 if np.allclose(da, db, atol=0.0, rtol=0.0) else np.inf
    )
    r_mom = float(np.max(np.abs(mom_a - mom_b))) / mom_allowed if mom_allowed > 0 else (
        0.0 if np.allclose(mom_a, mom_b, atol=0.0, rtol=0.0) else np.inf
    )
    channels = {"volume": float(r_vol), "obb_dims": float(r_dims), "principal_moments": float(r_mom)}
    if not all(np.isfinite(v) for v in channels.values()):
        return None
    if max(channels.values()) > 1.0:
        return None
    return channels


def _proximity_cost(a: PartInstance, b: PartInstance) -> float:
    """Tie-breaker in ]0, 1]: prefers pairing occurrences that stayed close."""
    ca = a.world_centroid
    cb = b.world_centroid
    d = float(np.linalg.norm(ca - cb))
    pa = a.proto.metrics if a.proto is not None else None
    pb = b.proto.metrics if b.proto is not None else None
    size = max(
        pa.char_size if pa is not None else 0.0,
        pb.char_size if pb is not None else 0.0,
        1.0,
    )
    return 1.0 - 1.0 / (1.0 + 0.5 * d / size)  # in [0.25, 1)


def _match_l1(base: list[PartInstance], head: list[PartInstance]):
    base_by_path: dict[str, list[PartInstance]] = {}
    for inst in base:
        base_by_path.setdefault(inst.path, []).append(inst)
    pairs: list[tuple[PartInstance, PartInstance]] = []
    used_base: set[int] = set()
    remaining_head: list[PartInstance] = []
    for h in head:
        bucket = base_by_path.get(h.path)
        match = None
        while bucket:
            cand = bucket.pop(0)
            if id(cand) not in used_base:
                match = cand
                break
        if match is not None:
            used_base.add(id(match))
            pairs.append((match, h))
        else:
            remaining_head.append(h)
    remaining_base = [inst for inst in base if id(inst) not in used_base]
    return pairs, remaining_base, remaining_head


_AUTO_SUFFIX_RE = re.compile(r"^(?P<stem>.+)#(?P<index>[0-9]+)$")


def _auto_suffix_stem(path: str) -> str | None:
    """Return ``path`` with an ingest-generated ``#k`` suffix removed, if any."""
    parent, sep, leaf = path.rpartition("/")
    match = _AUTO_SUFFIX_RE.match(leaf)
    if match is None:
        return None
    return f"{parent}{sep}{match.group('stem')}"


def _canonical_sort(instances: list[PartInstance]) -> list[PartInstance]:
    """Order instances purely by their content, never by ingest list order."""

    def key(inst: PartInstance):
        proto_id = inst.proto.proto_id if inst.proto is not None else ""
        return (
            inst.path,
            inst.name,
            tuple(float(v) for v in np.round(inst.world_centroid, 6)),
            tuple(float(v) for v in np.round(np.asarray(inst.world_rotation).reshape(-1), 6)),
            proto_id,
        )

    return sorted(instances, key=key)


def _fingerprint_compatible(b: PartInstance, h: PartInstance, policy: Policy) -> bool:
    if b.proto is None or h.proto is None:
        return True
    return fingerprint_channels(b.proto, h.proto, policy) is not None


def _match_auto_suffix_groups(base: list[PartInstance], head: list[PartInstance], policy: Policy):
    """Match duplicate-name siblings independently of ingest-assigned ``#k`` suffixes.

    Ingest disambiguates identical instance paths with ``#1``, ``#2``, ... in
    centroid order.  Moving one sibling can therefore swap the suffixes between
    base and head, so raw-string L1 matching would pair unrelated parts.  For
    each sibling group that exists on both sides with more than one member we
    (A) pair equal full paths only when their fingerprints agree, (B) pair the
    remaining fingerprint-compatible members through L2, and (C) keep exact
    same-path leftovers together as in-place geometry edits.
    """
    base_groups: dict[str, list[PartInstance]] = {}
    head_groups: dict[str, list[PartInstance]] = {}
    ungrouped_base: list[PartInstance] = []
    ungrouped_head: list[PartInstance] = []
    for inst in base:
        stem = _auto_suffix_stem(inst.path)
        if stem is None:
            ungrouped_base.append(inst)
        else:
            base_groups.setdefault(stem, []).append(inst)
    for inst in head:
        stem = _auto_suffix_stem(inst.path)
        if stem is None:
            ungrouped_head.append(inst)
        else:
            head_groups.setdefault(stem, []).append(inst)

    l1_pairs: list[tuple[PartInstance, PartInstance]] = []
    l2_pairs: list[tuple[PartInstance, PartInstance, float, dict[str, float]]] = []
    rem_base: list[PartInstance] = list(ungrouped_base)
    rem_head: list[PartInstance] = list(ungrouped_head)

    for stem in sorted(set(base_groups) | set(head_groups)):
        gb = base_groups.get(stem, [])
        gh = head_groups.get(stem, [])
        if not gb or not gh or (len(gb) < 2 and len(gh) < 2):
            # Lone "#k" segments may be literal user names, not ingest suffixes:
            # leave them to the ordinary L1/L2/L3 passes.
            rem_base.extend(gb)
            rem_head.extend(gh)
            continue
        rb, rh = list(gb), list(gh)
        # (A) same full path AND still the same rigid part
        for b in list(rb):
            for h in list(rh):
                if h.path == b.path and _fingerprint_compatible(b, h, policy):
                    l1_pairs.append((b, h))
                    rb = [x for x in rb if x is not b]
                    rh = [x for x in rh if x is not h]
                    break
        # (B) cross-suffix fingerprint-compatible pairing (optimal assignment)
        if rb and rh:
            matched, rb, rh = _match_l2(rb, rh, policy)
            l2_pairs.extend(matched)
        # (C) remaining same-path siblings are geometry-changed in place
        if rb and rh:
            exact, rb, rh = _match_l1(rb, rh)
            l1_pairs.extend(exact)
        rem_base.extend(rb)
        rem_head.extend(rh)

    return l1_pairs, l2_pairs, _canonical_sort(rem_base), _canonical_sort(rem_head)


def _match_l2(base: list[PartInstance], head: list[PartInstance], policy: Policy):
    """Match leftover instances by rigid-invariant fingerprints (volume/OBB/inertia).

    Geometric-identity-first semantics.  L2 deliberately does NOT use instance
    path, name, or world pose: deleting an old instance at one location and
    inserting a same-shape instance under a new name/path far away is paired as
    ``moved`` + ``renamed`` rather than as ``removed`` + ``added``.  From
    rigid-invariant geometry alone, "move + rename" and "delete old + insert
    new" are indistinguishable.  The proximity term (``1e-3 * _proximity_cost``)
    is only a deterministic tie-breaker among otherwise-equal assignments; it
    is NOT a distance cutoff -- a hard radius would misclassify legitimate
    large relocations of the same part as remove/add.  Workflows that require
    strict BOM/path identity should rely on the ``gate.renamed`` /
    ``gate.placement`` gates or on ``allow_added`` / ``allow_removed`` /
    ``ignore_patterns`` policy rules to express expected adds/removes.
    """
    if not base or not head:
        return [], list(base), list(head)
    nb, nh = len(base), len(head)
    BIG = 1e9
    cost = np.full((nb, nh), BIG, dtype=float)
    channel_cache: dict[tuple[int, int], dict[str, float]] = {}
    for i, b in enumerate(base):
        if b.proto is None:
            continue
        for j, h in enumerate(head):
            if h.proto is None:
                continue
            ch = fingerprint_channels(b.proto, h.proto, policy)
            if ch is None:
                continue
            l2 = max(ch.values())
            cost[i, j] = l2 + 1e-3 * _proximity_cost(b, h)
            channel_cache[(i, j)] = ch
    pairs: list[tuple[PartInstance, PartInstance, float, dict[str, float]]] = []
    matched_base: set[int] = set()
    matched_head: set[int] = set()
    if np.any(cost < BIG):
        rows, cols = linear_sum_assignment(cost)
        for i, j in zip(rows, cols):
            if cost[i, j] >= BIG:
                continue
            matched_base.add(int(i))
            matched_head.add(int(j))
            pairs.append((base[i], head[j], float(cost[i, j]), channel_cache.get((int(i), int(j)), {})))
    rem_base = [inst for idx, inst in enumerate(base) if idx not in matched_base]
    rem_head = [inst for idx, inst in enumerate(head) if idx not in matched_head]
    return pairs, rem_base, rem_head


def _match_l3(base: list[PartInstance], head: list[PartInstance], policy: Policy):
    if not base or not head:
        return [], list(base), list(head)
    min_iou = float(policy.matching.iou_min)
    nb, nh = len(base), len(head)
    BIG = 1e6
    iou_matrix = np.zeros((nb, nh), dtype=float)
    cost = np.full((nb, nh), BIG, dtype=float)
    base_boxes = []
    for b in base:
        bb = world_obb(b)
        base_boxes.append(bb)
    for i, b in enumerate(base):
        bb = base_boxes[i]
        for j, h in enumerate(head):
            hb = world_obb(h)
            iou = obb_iou(bb, hb)
            iou_matrix[i, j] = iou
            if iou >= min_iou:
                cost[i, j] = 1.0 - iou
    pairs: list[tuple[PartInstance, PartInstance, float]] = []
    matched_base: set[int] = set()
    matched_head: set[int] = set()
    if np.any(cost < BIG):
        rows, cols = linear_sum_assignment(cost)
        for i, j in zip(rows, cols):
            if cost[i, j] >= BIG:
                continue
            matched_base.add(int(i))
            matched_head.add(int(j))
            pairs.append((base[i], head[j], float(iou_matrix[i, j])))
    rem_base = [inst for idx, inst in enumerate(base) if idx not in matched_base]
    rem_head = [inst for idx, inst in enumerate(head) if idx not in matched_head]
    return pairs, rem_base, rem_head


def _split_ignored(instances: list[PartInstance], policy: Policy):
    kept, ignored = [], []
    for inst in instances:
        labels = (inst.path, inst.name, *inst.path_parts)
        if policy.is_ignored(*labels):
            ignored.append(inst)
        else:
            kept.append(inst)
    return kept, ignored


def align_models(base: Model, head: Model, policy: Policy) -> AlignmentResult:
    """Align base and head instances through L1 → L2 → L3."""
    base_all, ignored_base = _split_ignored(_canonical_sort(list(base.instances)), policy)
    head_all, ignored_head = _split_ignored(_canonical_sort(list(head.instances)), policy)

    passes: list[dict] = []
    pairs: list[MatchedPair] = []

    # ---- L1 exact path -----------------------------------------------------
    auto_l1, auto_l2, rem_base, rem_head = _match_auto_suffix_groups(base_all, head_all, policy)
    rest_l1, rem_base, rem_head = _match_l1(rem_base, rem_head)
    l1_pairs = auto_l1 + rest_l1
    for b, h in l1_pairs:
        pairs.append(MatchedPair(base=b, head=h, method="L1", confidence=1.0))
    passes.append(
        {
            "level": "L1",
            "rule": "same normalized instance path",
            "matched": len(l1_pairs),
            "remaining_base": len(rem_base),
            "remaining_head": len(rem_head),
        }
    )

    # ---- L2 rigid-invariant fingerprint -----------------------------------
    l2_pairs, rem_base, rem_head = _match_l2(rem_base, rem_head, policy)
    l2_pairs = auto_l2 + l2_pairs
    for b, h, _cost, channels in l2_pairs:
        worst = max(channels.values()) if channels else 0.0
        pairs.append(
            MatchedPair(
                base=b,
                head=h,
                method="L2",
                confidence=1.0 / (1.0 + worst),
                l2_cost=worst,
                l2_channels=channels,
            )
        )
    passes.append(
        {
            "level": "L2",
            "rule": "rigid-invariant fingerprint: volume + sorted OBB extents + sorted principal moments",
            "matched": len(l2_pairs),
            "remaining_base": len(rem_base),
            "remaining_head": len(rem_head),
        }
    )

    # ---- L3 OBB IoU fallback ----------------------------------------------
    l3_pairs, rem_base, rem_head = _match_l3(rem_base, rem_head, policy)
    for b, h, iou in l3_pairs:
        pairs.append(
            MatchedPair(
                base=b,
                head=h,
                method="L3",
                confidence=float(iou),
                l3_iou=float(iou),
            )
        )
    passes.append(
        {
            "level": "L3",
            "rule": f"oriented-bounding-box IoU >= {policy.matching.iou_min}",
            "matched": len(l3_pairs),
            "remaining_base": len(rem_base),
            "remaining_head": len(rem_head),
        }
    )

    pairs.sort(key=lambda p: (p.head.path, p.base.path))
    added = sorted(rem_head, key=lambda i: i.path)
    removed = sorted(rem_base, key=lambda i: i.path)
    return AlignmentResult(
        pairs=pairs,
        added=added,
        removed=removed,
        passes=passes,
        ignored_base=ignored_base,
        ignored_head=ignored_head,
    )

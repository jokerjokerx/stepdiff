"""Regression tests for the Part 21 ingest fast paths and OCP log quieting.

These tests are deterministic: they compare the regex fast paths against the
original character scanners (kept as ``*_slow`` reference implementations) on
randomly generated text, verify the tokenised canonical hash is bit-identical
to the reference Weisfeiler-Lehman implementation, and check a coarse linear
scaling guard rather than fragile absolute timings.
"""

from __future__ import annotations

import hashlib
import os
import random
import subprocess
import sys
import time
from pathlib import Path

import pytest

import stepdiff.ingest.part21 as p21
from stepdiff.ingest import canonical_entity_hash, quiet_ocp_success

ROOT = Path(__file__).resolve().parents[1]
ALPHABET = [
    "'", "''", "/*", "*/", ";", "#", "1", "2", "34", " ", "\t", "\n",
    "a", "Z", "_", "(", ")", ",", "=", ".", "-", "é", "0",
]


def _random_text(rng: random.Random, length: int | None = None) -> str:
    if length is None:
        length = rng.randint(0, 25)
    return "".join(rng.choice(ALPHABET) for _ in range(length))


def _reference_canonical_hash(entities: dict[int, str]) -> str:
    """The original WL colour-refinement using the slow character scanners."""
    if not entities:
        return hashlib.sha256(b"<empty>").hexdigest()
    entities = {eid: p21._normalize_ws_outside_strings_slow(rhs) for eid, rhs in entities.items()}

    def digest(text: str) -> str:
        return hashlib.sha1(text.encode("utf-8")).hexdigest()[:20]

    colors = {eid: digest(p21._map_refs_slow(rhs, lambda _r: "#")) for eid, rhs in entities.items()}
    for _ in range(64):
        new_colors = {}
        for eid, rhs in entities.items():
            text = p21._map_refs_slow(rhs, lambda r: "@" + colors.get(r, "?"))
            new_colors[eid] = digest(text)
        old_classes = len(set(colors.values()))
        new_classes = len(set(new_colors.values()))
        colors = new_colors
        if new_classes == old_classes:
            break

    lines = []
    for eid, rhs in entities.items():
        text = p21._map_refs_slow(rhs, lambda r: "@" + colors.get(r, "?"))
        lines.append(colors[eid] + "::" + text)
    lines.sort()
    return hashlib.sha256("\n".join(lines).encode("utf-8")).hexdigest()


def _random_entities(seed: int, n: int | None = None) -> dict[int, str]:
    rng = random.Random(seed)
    if n is None:
        n = rng.randint(1, 30)
    pieces = ["BOX(", ")", ",", " ", "2.0", "'s'", "'#1'", "#", "0", "1", "5", "7", "12", ";"]
    entities: dict[int, str] = {}
    for eid in range(1, n + 1):
        parts = []
        for _ in range(rng.randint(2, 8)):
            piece = rng.choice(pieces)
            if piece == "#":
                parts.append(f"#{rng.randint(1, n)}")
            else:
                parts.append(piece)
        entities[eid] = "".join(parts)
    return entities


# ---------------------------------------------------------------------------
# Scanner fast paths must be character-for-character equivalent
# ---------------------------------------------------------------------------
def test_fast_scanners_match_reference_on_random_text():
    rng = random.Random(20261217)
    cases = [_random_text(rng) for _ in range(300)]
    cases += [
        "'unterminated",
        "a/* x",
        "'/* not comment */' ; b",
        "'it''s #99' ; #1",
        "  x  ; ; y ",
        "#1  ;  #22",
        "a'b'c",
        "'a''b'",
        "/* comment */",
        "a/*x*/b",
        "/* é'*/',;Z- $",  # quote inside a comment changes later scanner state
    ]
    for text in cases:
        assert p21._strip_comments(text) == p21._strip_comments_slow(text), repr(text)
        assert p21._split_statements(text) == p21._split_statements_slow(text), repr(text)
        assert p21._map_refs(text, lambda r: f"<{r}>") == p21._map_refs_slow(text, lambda r: f"<{r}>"), repr(text)
        assert p21._collect_refs(text) == p21._collect_refs_slow(text), repr(text)
        assert p21._normalize_ws_outside_strings(text) == p21._normalize_ws_outside_strings_slow(text), repr(text)


def test_normalize_ws_keeps_string_literals_and_word_boundaries():
    assert p21._normalize_ws_outside_strings("  BOX ( 1.0 , 2.0 ) ; ") == "BOX(1.0,2.0);"
    assert p21._normalize_ws_outside_strings("  'a  /* b */  c'  ") == "'a  /* b */  c'"
    assert p21._normalize_ws_outside_strings("1 2") == "1 2"
    assert p21._normalize_ws_outside_strings("A B_2 C") == "A B_2 C"
    # A quote at the very end is an unterminated string: whitespace is preserved.
    assert p21._normalize_ws_outside_strings("a  '  b") == p21._normalize_ws_outside_strings_slow("a  '  b")


def test_strip_comments_handles_unterminated_comment():
    assert p21._strip_comments("a/*x*/b") == "a b"
    assert p21._strip_comments("a/*unterminated") == "a"
    assert p21._strip_comments_slow("a/*unterminated") == "a"


# ---------------------------------------------------------------------------
# Tokenised canonical hash must be bit-identical to the reference algorithm
# ---------------------------------------------------------------------------
def test_tokenize_refs_roundtrip():
    rng = random.Random(7)
    for _ in range(200):
        rhs = _random_text(rng).replace(";", "")
        normalized = p21._normalize_ws_outside_strings(rhs)
        chunks, refs = p21._tokenize_refs(normalized)
        rebuilt = chunks[0] + "".join(f"#{ref}{chunk}" for ref, chunk in zip(refs, chunks[1:]))
        # References are canonicalised as ints (#02 -> #2), same as _map_refs.
        canonical = p21._map_refs_slow(normalized, lambda r: f"#{r}")
        assert rebuilt == canonical
        assert refs == p21._collect_refs(normalized)


def test_canonical_hash_matches_reference_algorithm():
    for seed in range(30):
        entities = _random_entities(seed)
        assert canonical_entity_hash(entities) == _reference_canonical_hash(entities), f"seed {seed}"
    assert canonical_entity_hash({}) == hashlib.sha256(b"<empty>").hexdigest()


def test_canonical_hash_is_invariant_to_ids_order_and_whitespace():
    for seed in range(10):
        entities = _random_entities(100 + seed)
        expected = canonical_entity_hash(entities)
        ids = list(entities)
        perm = {eid: 1000 + i for i, eid in enumerate(ids)}
        remapped = {perm[eid]: text for eid, text in entities.items()}
        # Renumber every reference inside the RHS as well.
        remapped = {
            eid: _renumber_refs(text, perm)
            for eid, text in remapped.items()
        }
        shuffled = dict(reversed(list(remapped.items())))
        assert canonical_entity_hash(shuffled) == expected
        # Whitespace outside string literals is semantically irrelevant.
        pretty = {eid: " " + text.replace(",", " , ").replace("(", " ( ") + " " for eid, text in entities.items()}
        assert canonical_entity_hash(pretty) == expected


def _renumber_refs(text: str, mapping: dict[int, int]) -> str:
    """Renumber #id references outside string literals in a whitespace-normalised RHS."""
    chunks, refs = p21._tokenize_refs(text)
    return chunks[0] + "".join(f"#{mapping.get(r, r)}{c}" for r, c in zip(refs, chunks[1:]))


# ---------------------------------------------------------------------------
# OCP log quieting
# ---------------------------------------------------------------------------
def test_quiet_ocp_success_raises_info_and_restores_on_error():
    Message = pytest.importorskip("OCP.Message")
    messenger = Message.Message.DefaultMessenger_s()
    printers = messenger.Printers()
    if printers.Length() == 0:
        pytest.skip("no OCP printers configured")
    warning = Message.Message_Gravity.Message_Warning

    def levels() -> list[int]:
        return [int(printers.Value(i).GetTraceLevel()) for i in range(1, printers.Length() + 1)]

    before = levels()
    with quiet_ocp_success():
        during = levels()
    assert during == [int(warning) if lv < int(warning) else lv for lv in before]
    assert levels() == before

    with pytest.raises(RuntimeError):
        with quiet_ocp_success():
            assert levels() == [int(warning) if lv < int(warning) else lv for lv in before]
            raise RuntimeError("boom")
    assert levels() == before


# ---------------------------------------------------------------------------
# Lightweight guards: coarse linear scaling, lazy CLI imports, clean stdout
# ---------------------------------------------------------------------------
def _chain_entities(n: int) -> dict[int, str]:
    # A chain of references keeps colour classes growing for the full 64 rounds.
    entities: dict[int, str] = {}
    for i in range(1, n + 1):
        nxt = i + 1 if i < n else 1
        entities[i] = f"ADVANCED_FACE('surf {i}  x',(#10),#{nxt})"
    return entities


def test_canonical_hash_scales_roughly_linearly():
    small = _chain_entities(350)
    large = _chain_entities(1400)

    def best_of(entities: dict[int, str]) -> float:
        samples = []
        for _ in range(3):
            t0 = time.perf_counter()
            canonical_entity_hash(entities)
            samples.append(time.perf_counter() - t0)
        return min(samples)

    t_small = best_of(small)
    t_large = best_of(large)
    # 4x the entities should cost about 4x (allow wide margin for noisy hosts);
    # the old quadratic-ish round-by-round full rescans would exceed this.
    assert t_large <= t_small * 12 + 0.05, f"t_small={t_small:.4f}s t_large={t_large:.4f}s"


def test_cli_import_does_not_pull_ocp_or_scipy():
    code = (
        "import sys; import stepdiff.cli; "
        "heavy=[m for m in ('OCP.OCP','scipy','scipy.optimize','stepdiff.diff.engine') if m in sys.modules]; "
        "print(','.join(heavy)); "
        "raise SystemExit(1 if heavy else 0)"
    )
    env = dict(os.environ)
    env["PYTHONPATH"] = str(ROOT / "src") + os.pathsep + env.get("PYTHONPATH", "")
    proc = subprocess.run(
        [sys.executable, "-c", code], cwd=ROOT, env=env, capture_output=True, text=True, timeout=120
    )
    assert proc.returncode == 0, f"heavy imports on `import stepdiff.cli`: {proc.stdout!r} {proc.stderr!r}"


def test_cli_compare_quiet_stdout_is_clean(tmp_path):
    stepgen = pytest.importorskip("stepgen")
    with quiet_ocp_success():
        base = stepgen.emit_step(tmp_path / "base.step", [stepgen.Node("Plate", stepgen.make_plate_with_hole())])
        head = stepgen.emit_step(tmp_path / "head.step", [stepgen.Node("Plate", stepgen.make_plate_with_hole())])
    env = dict(os.environ)
    env["PYTHONPATH"] = str(ROOT / "src") + os.pathsep + env.get("PYTHONPATH", "")
    report = tmp_path / "report.json"
    proc = subprocess.run(
        [sys.executable, "-m", "stepdiff", "compare", str(base), str(head), "--quiet", "--json", str(report)],
        cwd=ROOT,
        env=env,
        capture_output=True,
        text=True,
        timeout=180,
    )
    assert proc.returncode == 0, proc.stderr
    assert proc.stdout == "", f"stepdiff compare wrote to stdout: {proc.stdout!r}"
    assert proc.stderr == "", f"stepdiff compare wrote to stderr: {proc.stderr!r}"
    assert report.is_file()

"""Unit tests for Part 21 text analysis (normalisation, units, canonical hash)."""

from __future__ import annotations

from pathlib import Path

import pytest

from stepdiff.ingest.part21 import analyze_part21, canonical_entity_hash, decode_step_string

SCHEMA_214 = "AUTOMOTIVE_DESIGN { 1 0 10303 214 1 1 1 1 }"

MM_UNIT = "#4 = ( LENGTH_UNIT() NAMED_UNIT(*) SI_UNIT(.MILLI.,.METRE.) );"


def _step(entities: list[str], *, timestamp: str = "2026-01-01T00:00:00", name: str = "part.step") -> str:
    body = "\n".join(entities)
    return f"""ISO-10303-21;
HEADER;
FILE_DESCRIPTION(('STEP-Diff unit-test file'),'2;1');
FILE_NAME('{name}','{timestamp}',('tester'),('STEP-Diff'),'test-generator','0.0','');
FILE_SCHEMA(('{SCHEMA_214}'));
ENDSEC;
DATA;
{body}
ENDSEC;
END-ISO-10303-21;
"""


def _write(tmp_path: Path, name: str, text: str) -> Path:
    path = tmp_path / name
    path.write_text(text, encoding="utf-8")
    return path


# ---------------------------------------------------------------------------
# ISO 10303-21 string escapes
# ---------------------------------------------------------------------------
def test_decode_step_string_escapes():
    assert decode_step_string("plain") == "plain"
    assert decode_step_string("\\X2\\4E2D6587\\X0\\") == "中文"
    assert decode_step_string("\\X4\\0001F600\\X0\\") == "😀"
    assert decode_step_string(r"\X\41") == "A"
    assert decode_step_string(r"\S\A") == chr(ord("A") + 128)
    assert decode_step_string(r"a\\b") == "a\\b"
    assert decode_step_string("") == ""


# ---------------------------------------------------------------------------
# Header / schema / unit detection
# ---------------------------------------------------------------------------
def test_analyze_part21_header_schema_units_and_entities(tmp_path):
    text = _step(
        [
            "#1 = CARTESIAN_POINT('',(0.,0.,0.));",
            "#2 = CARTESIAN_POINT('',(10.,0.,0.));",
            "#3 = LINE('',#1,#2);",
            MM_UNIT,
        ],
        name="bracket.step",
    )
    written = _write(tmp_path, "a.step", text)
    info = analyze_part21(written)

    assert info.schema == SCHEMA_214
    assert info.length_unit == "MM"
    # length_unit_scale_mm is millimetres per source unit: mm -> 1.0 (the SI
    # prefix factor 1e-3 metres is converted to mm at the unit-detection root).
    assert info.length_unit_scale_mm == pytest.approx(1.0)
    assert info.entity_count == 4
    # The synthetic file has no GLOBAL_UNIT_ASSIGNED_CONTEXT link, so the unit
    # is picked up by scanning entities; that path is flagged as a warning.
    assert all("inferred by scanning entities" in w for w in info.warnings)
    assert info.header["file_name"]["name"] == "bracket.step"
    assert info.header["file_name"]["author"] == ["tester"]
    assert info.header["file_description"] == ["STEP-Diff unit-test file"]
    assert info.header["file_schema"] == [SCHEMA_214]
    assert info.size_bytes == written.stat().st_size
    assert len(info.sha256) == 64 and len(info.canonical_hash) == 64


def test_analyze_part21_warns_on_missing_header_and_empty_body(tmp_path):
    info = analyze_part21(_write(tmp_path, "broken.step", "ISO-10303-21;\nEND-ISO-10303-21;\n"))
    assert info.entity_count == 0
    assert any("no HEADER" in w for w in info.warnings)
    assert any("no DATA entities" in w for w in info.warnings)


def test_analyze_part21_decodable_unicode_in_header(tmp_path):
    text = _step([MM_UNIT], name="\\X2\\96F6 4EF6\\X0\\")
    info = analyze_part21(_write(tmp_path, "u.step", text))
    assert info.header["file_name"]["name"] == "零件"


# ---------------------------------------------------------------------------
# Canonical entity graph hash
# ---------------------------------------------------------------------------
def test_canonical_hash_invariant_to_entity_ids_and_order():
    a = {
        1: "CARTESIAN_POINT('',(0.,0.,0.))",
        2: "CARTESIAN_POINT('',(10.,0.,0.))",
        3: "LINE('',#1,#2)",
    }
    b = {
        30: "LINE('',#10,#20)",
        10: "CARTESIAN_POINT('',(0.,0.,0.))",
        20: "CARTESIAN_POINT('',(10.,0.,0.))",
    }
    assert canonical_entity_hash(a) == canonical_entity_hash(b)

    c = dict(a)
    c[2] = "CARTESIAN_POINT('',(11.,0.,0.))"
    assert canonical_entity_hash(a) != canonical_entity_hash(c)

    assert canonical_entity_hash({}) == canonical_entity_hash({})


def test_analyze_renumbered_and_reformatted_files_share_canonical_hash(tmp_path):
    entities_a = [
        "#1 = CARTESIAN_POINT('',(0.,0.,0.));",
        "#2 = CARTESIAN_POINT('',(10.,0.,0.));",
        "#3 = LINE('',#1,#2);",
        MM_UNIT,
    ]
    # Same graph, renumbered ids, reordered records, extra spaces, different timestamp/name.
    entities_b = [
        "#12 =  (  LENGTH_UNIT() NAMED_UNIT(*) SI_UNIT(.MILLI.,.METRE.) );",
        "#20 = CARTESIAN_POINT ( '', ( 10., 0., 0. ) );",
        "#10 = CARTESIAN_POINT('',(0.,0.,0.));",
        "#30 = LINE('', #10, #20);",
    ]
    a = analyze_part21(_write(tmp_path, "a.step", _step(entities_a, timestamp="2026-01-01T00:00:00", name="a.step")))
    b = analyze_part21(_write(tmp_path, "b.step", _step(entities_b, timestamp="2027-02-03T04:05:06", name="b.step")))

    assert a.sha256 != b.sha256  # raw bytes differ
    assert a.canonical_hash == b.canonical_hash
    assert a.entity_count == b.entity_count == 4
    assert a.length_unit == b.length_unit == "MM"

    entities_c = list(entities_a)
    entities_c[1] = "#2 = CARTESIAN_POINT('',(10.0001,0.,0.));"
    c = analyze_part21(_write(tmp_path, "c.step", _step(entities_c)))
    assert c.canonical_hash != a.canonical_hash

"""ISO 10303-21 (STEP Part 21) envelope parsing, normalisation and units.

The geometry itself is read by OpenCascade (see :mod:`stepdiff.ingest.xcaf`).
This module provides the CAD-CI specific normalisation layer that OpenCascade
does not expose:

* strip comments, collapse whitespace and drop exporter noise in the HEADER
  section (timestamps, author, pre-processor strings, schema revision);
* detect the declared length unit directly from the Part 21 entity graph,
  including ``CONVERSION_BASED_UNIT`` chains such as inches;
* compute a **shape-graph fingerprint** (colour refinement over the entity
  reference graph) that is invariant to arbitrary entity-ID renumbering and to
  the order in which entities are written.  Two files exported by different
  CAD systems from the same model get the same canonical hash, while any
  geometry, name or placement edit changes it.
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Iterable

# --------------------------------------------------------------------------- #
# Public result type
# --------------------------------------------------------------------------- #


@dataclass
class Part21Info:
    path: str
    size_bytes: int
    sha256: str
    canonical_hash: str
    schema: str
    header: dict[str, Any]
    length_unit: str
    length_unit_scale_mm: float
    entity_count: int
    warnings: list[str] = field(default_factory=list)


# --------------------------------------------------------------------------- #
# Low level scanners
# --------------------------------------------------------------------------- #


# Regex tokens are matched in one C-level scan.  Every fast path below falls
# back to the original character scanner when the text has an unterminated
# string literal (odd number of quote characters), so malformed input keeps
# exactly the same semantics; valid Part 21 files always take the fast path.
_STRING_RE = re.compile(r"'(?:''|[^'])*'")
_REF_OR_STRING_RE = re.compile(r"'(?:''|[^'])*'|#([0-9]+)")
_COMMENT_OR_STRING_RE = re.compile(r"'(?:''|[^'])*'|'|/\*[\s\S]*?\*/|/\*")
_SEMI_OR_STRING_RE = re.compile(r"'(?:''|[^'])*'|;")
_WS_RUN_RE = re.compile(r"\s+")
_ISOLATED_SPACE_RE = re.compile(r"(?<!\w) | (?!\w)")


def _strip_comments_slow(text: str) -> str:
    out: list[str] = []
    i, n = 0, len(text)
    in_str = False
    while i < n:
        ch = text[i]
        if in_str:
            out.append(ch)
            if ch == "'":
                if i + 1 < n and text[i + 1] == "'":
                    out.append("'")
                    i += 2
                    continue
                in_str = False
            i += 1
            continue
        if ch == "'":
            in_str = True
            out.append(ch)
            i += 1
            continue
        if ch == "/" and i + 1 < n and text[i + 1] == "*":
            j = text.find("*/", i + 2)
            if j == -1:
                break
            out.append(" ")
            i = j + 2
            continue
        out.append(ch)
        i += 1
    return "".join(out)


def _strip_comments(text: str) -> str:
    """Remove C-style ``/* ... */`` comments outside of STEP string literals."""
    if "/*" not in text:
        return text
    if text.count("'") & 1:
        return _strip_comments_slow(text)
    out: list[str] = []
    pos = 0
    for m in _COMMENT_OR_STRING_RE.finditer(text):
        token = m.group(0)
        if token == "'":
            # Unterminated string literal: the reference scanner copies the
            # whole remainder verbatim (comments after it are not stripped).
            out.append(text[pos:])
            return "".join(out)
        if token[0] == "'":
            continue  # string literal: copied through with the surrounding text
        out.append(text[pos : m.start()])
        # The reference scanner consumes a terminated comment to a single
        # space but silently drops an unterminated one (and the rest of text).
        if len(token) < 4:
            return "".join(out)
        out.append(" ")
        pos = m.end()
    out.append(text[pos:])
    return "".join(out)


def _split_statements_slow(text: str) -> list[str]:
    stmts: list[str] = []
    buf: list[str] = []
    i, n = 0, len(text)
    in_str = False
    while i < n:
        ch = text[i]
        if in_str:
            buf.append(ch)
            if ch == "'":
                if i + 1 < n and text[i + 1] == "'":
                    buf.append("'")
                    i += 2
                    continue
                in_str = False
            i += 1
            continue
        if ch == "'":
            in_str = True
            buf.append(ch)
            i += 1
            continue
        if ch == ";":
            s = "".join(buf).strip()
            if s:
                stmts.append(s)
            buf = []
            i += 1
            continue
        buf.append(ch)
        i += 1
    tail = "".join(buf).strip()
    if tail:
        stmts.append(tail)
    return stmts


def _split_statements(text: str) -> list[str]:
    """Split on top-level semicolons, respecting STEP string literals."""
    if "'" not in text:
        return [s for s in (part.strip() for part in text.split(";")) if s]
    if text.count("'") & 1:
        return _split_statements_slow(text)
    stmts: list[str] = []
    pos = 0
    for m in _SEMI_OR_STRING_RE.finditer(text):
        if m.group(0) != ";":
            continue
        s = text[pos : m.start()].strip()
        if s:
            stmts.append(s)
        pos = m.end()
    tail = text[pos:].strip()
    if tail:
        stmts.append(tail)
    return stmts


def _map_refs_slow(text: str, fn: Callable[[int], str]) -> str:
    out: list[str] = []
    i, n = 0, len(text)
    in_str = False
    while i < n:
        ch = text[i]
        if in_str:
            out.append(ch)
            if ch == "'":
                if i + 1 < n and text[i + 1] == "'":
                    out.append("'")
                    i += 2
                    continue
                in_str = False
            i += 1
            continue
        if ch == "'":
            in_str = True
            out.append(ch)
            i += 1
            continue
        if ch == "#" and i + 1 < n and text[i + 1].isdigit():
            j = i + 1
            while j < n and text[j].isdigit():
                j += 1
            out.append(fn(int(text[i + 1 : j])))
            i = j
            continue
        out.append(ch)
        i += 1
    return "".join(out)


def _map_refs(text: str, fn: Callable[[int], str]) -> str:
    """Replace ``#123`` references outside string literals using ``fn``."""
    if "#" not in text:
        return text
    if text.count("'") & 1:
        return _map_refs_slow(text, fn)

    def repl(m: re.Match[str]) -> str:
        digits = m.group(1)
        if digits is None:
            return m.group(0)
        return fn(int(digits))

    return _REF_OR_STRING_RE.sub(repl, text)


def _collect_refs_slow(text: str) -> list[int]:
    refs: list[int] = []

    def add(r: int) -> str:
        refs.append(r)
        return ""

    _map_refs_slow(text, add)
    return refs


def _collect_refs(text: str) -> list[int]:
    if "#" not in text:
        return []
    if text.count("'") & 1:
        return _collect_refs_slow(text)
    return [int(m.group(1)) for m in _REF_OR_STRING_RE.finditer(text) if m.group(1) is not None]


def _normalize_ws_plain(chunk: str) -> str:
    """Normalise a fragment that contains no string literal."""
    if not chunk or not _WS_RUN_RE.search(chunk):
        return chunk
    collapsed = _WS_RUN_RE.sub(" ", chunk)
    return _ISOLATED_SPACE_RE.sub("", collapsed)


def _normalize_ws_outside_strings_slow(text: str) -> str:
    out: list[str] = []
    i, n = 0, len(text)
    in_str = False
    pending_space = False
    while i < n:
        ch = text[i]
        if in_str:
            out.append(ch)
            if ch == "'":
                if i + 1 < n and text[i + 1] == "'":
                    out.append("'")
                    i += 2
                    continue
                in_str = False
            i += 1
            continue
        if ch == "'":
            pending_space = False
            in_str = True
            out.append(ch)
            i += 1
            continue
        if ch.isspace():
            pending_space = True
            i += 1
            continue
        if pending_space and out and (out[-1].isalnum() or out[-1] == "_") and (ch.isalnum() or ch == "_"):
            out.append(" ")
        pending_space = False
        out.append(ch)
        i += 1
    return "".join(out).strip()


def _normalize_ws_outside_strings(text: str) -> str:
    """Remove insignificant whitespace outside strings; leave string contents intact.

    Part 21 whitespace is layout only: tokens are delimited by punctuation, so
    spaces around ``( ) , = #`` etc. are noise left behind by some exporters.
    A single space is kept only between two word characters (letters, digits
    or ``_``) where removing it would merge two tokens; this makes the
    canonical fingerprint independent of pretty-printing and indentation.
    """
    if "'" not in text:
        return _normalize_ws_plain(text).strip()
    if text.count("'") & 1:
        return _normalize_ws_outside_strings_slow(text)
    out: list[str] = []
    pos = 0
    for m in _STRING_RE.finditer(text):
        gap = text[pos : m.start()]
        if gap:
            out.append(_normalize_ws_plain(gap))
        out.append(m.group(0))
        pos = m.end()
    tail = text[pos:]
    if tail:
        out.append(_normalize_ws_plain(tail))
    return "".join(out).strip()


def _split_top_args(text: str) -> list[str]:
    """Split a comma separated argument list at top level."""
    parts: list[str] = []
    buf: list[str] = []
    depth = 0
    i, n = 0, len(text)
    in_str = False
    while i < n:
        ch = text[i]
        if in_str:
            buf.append(ch)
            if ch == "'":
                if i + 1 < n and text[i + 1] == "'":
                    buf.append("'")
                    i += 2
                    continue
                in_str = False
            i += 1
            continue
        if ch == "'":
            in_str = True
            buf.append(ch)
            i += 1
            continue
        if ch == "(":
            depth += 1
            buf.append(ch)
            i += 1
            continue
        if ch == ")":
            depth = max(0, depth - 1)
            buf.append(ch)
            i += 1
            continue
        if ch == "," and depth == 0:
            parts.append("".join(buf).strip())
            buf = []
            i += 1
            continue
        buf.append(ch)
        i += 1
    tail = "".join(buf).strip()
    if tail or parts:
        parts.append(tail)
    return parts


def _extract_calls(inner: str) -> list[tuple[str, str]]:
    """Extract ``TYPE(args)`` calls from a complex-entity body or simple RHS."""
    calls: list[tuple[str, str]] = []
    i, n = 0, len(inner)
    while i < n:
        ch = inner[i]
        if ch.isspace() or ch == ",":
            i += 1
            continue
        if ch == "(":  # parenthesised sub-expression outside a type call
            depth = 1
            i += 1
            while i < n and depth:
                if inner[i] == "(":
                    depth += 1
                elif inner[i] == ")":
                    depth -= 1
                elif inner[i] == "'":
                    i += 1
                    while i < n:
                        if inner[i] == "'":
                            if i + 1 < n and inner[i + 1] == "'":
                                i += 2
                                continue
                            break
                        i += 1
                i += 1
            continue
        m = re.match(r"[A-Za-z_][A-Za-z0-9_]*", inner[i:])
        if not m:
            i += 1
            continue
        name = m.group(0).upper()
        j = i + m.end()
        while j < n and inner[j].isspace():
            j += 1
        if j >= n or inner[j] != "(":
            i = j
            continue
        depth = 1
        k = j + 1
        in_str = False
        while k < n and depth:
            c = inner[k]
            if in_str:
                if c == "'":
                    if k + 1 < n and inner[k + 1] == "'":
                        k += 2
                        continue
                    in_str = False
                k += 1
                continue
            if c == "'":
                in_str = True
            elif c == "(":
                depth += 1
            elif c == ")":
                depth -= 1
            k += 1
        args = inner[j + 1 : k - 1]
        calls.append((name, args))
        i = k
    return calls


def _record_calls(rhs: str) -> list[tuple[str, str]]:
    """Return the typed components of a simple or complex STEP entity."""
    s = rhs.strip()
    if not s:
        return []
    if s.startswith("(") and s.endswith(")"):
        # Complex entity: outer parentheses around one or more typed records.
        outer = s[1:-1]
        depth = 0
        balanced = True
        in_str = False
        for c in outer:
            if in_str:
                if c == "'":
                    in_str = False
                continue
            if c == "'":
                in_str = True
            elif c == "(":
                depth += 1
            elif c == ")":
                depth -= 1
                if depth < 0:
                    balanced = False
                    break
        if balanced and depth == 0:
            return _extract_calls(outer)
    m = re.match(r"([A-Za-z_][A-Za-z0-9_]*)\s*\((.*)\)\s*$", s, re.S)
    if m:
        return [(m.group(1).upper(), m.group(2))]
    return []


def _quoted_strings(text: str) -> list[str]:
    return [m.group(0)[1:-1].replace("''", "'") for m in _STRING_RE.finditer(text)]


def _unquote(text: str) -> str:
    s = text.strip()
    if len(s) >= 2 and s[0] == "'" and s[-1] == "'":
        return s[1:-1].replace("''", "'")
    return s


def _first_number(text: str) -> float | None:
    m = re.search(r"[-+]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][-+]?\d+)?", text)
    if not m:
        return None
    try:
        return float(m.group(0))
    except ValueError:
        return None


# --------------------------------------------------------------------------- #
# ISO 10303 string escape decoding (for human readable header fields)
# --------------------------------------------------------------------------- #

_ESCAPE_RE = re.compile(r"\\X2\\(.*?)\\X0\\|\\X4\\(.*?)\\X0\\|\\X\\([0-9A-Fa-f]{2})|\\S\\(.)|\\\\", re.S)


def decode_step_string(value: str) -> str:
    """Decode the common STEP string escapes (\\X2\\, \\X4\\, \\X\\, \\S\\, \\\\)."""

    def repl(match: re.Match[str]) -> str:
        if match.group(1) is not None:
            hexs = re.sub(r"\s+", "", match.group(1))
            try:
                return bytes.fromhex(hexs).decode("utf-16-be", errors="replace")
            except ValueError:
                return match.group(0)
        if match.group(2) is not None:
            hexs = re.sub(r"\s+", "", match.group(2))
            try:
                return bytes.fromhex(hexs).decode("utf-32-be", errors="replace")
            except ValueError:
                return match.group(0)
        if match.group(3) is not None:
            try:
                return chr(int(match.group(3), 16))
            except ValueError:
                return match.group(0)
        if match.group(4) is not None:
            return chr(ord(match.group(4)[0]) + 128)
        return "\\"

    return _ESCAPE_RE.sub(repl, value)


# --------------------------------------------------------------------------- #
# Length unit resolution
# --------------------------------------------------------------------------- #

_PREFIX_FACTORS = {
    "$": 1.0,
    "": 1.0,
    ".EXA.": 1e18,
    ".PETA.": 1e15,
    ".TERA.": 1e12,
    ".GIGA.": 1e9,
    ".MEGA.": 1e6,
    ".KILO.": 1e3,
    ".HECTO.": 1e2,
    ".DECA.": 1e1,
    ".DECI.": 1e-1,
    ".CENTI.": 1e-2,
    ".MILLI.": 1e-3,
    ".MICRO.": 1e-6,
    ".NANO.": 1e-9,
    ".PICO.": 1e-12,
    ".FEMTO.": 1e-15,
    ".ATTO.": 1e-18,
}

_PREFIX_NAMES = {
    "$": "M",
    "": "M",
    ".EXA.": "EM",
    ".PETA.": "PM",
    ".TERA.": "TM",
    ".GIGA.": "GM",
    ".MEGA.": "MEGAM",
    ".KILO.": "KM",
    ".HECTO.": "HM",
    ".DECA.": "DAM",
    ".DECI.": "DM",
    ".CENTI.": "CM",
    ".MILLI.": "MM",
    ".MICRO.": "UM",
    ".NANO.": "NM",
    ".PICO.": "PICOM",
    ".FEMTO.": "FM",
    ".ATTO.": "AM",
}


def _si_unit_scale(args: str) -> tuple[str, float] | None:
    """Return ``(unit_name, scale_mm)`` for an SI length unit.

    ``_PREFIX_FACTORS`` are metres per SI unit (the SI base length unit is the
    metre; e.g. MILLI METRE = 1e-3 m).  The harvested
    ``length_unit_scale_mm`` metadata is millimetres per source unit, so the
    SI root scale is converted metres -> millimetres (x1000).  Conversion-based
    units such as INCH multiply their measured value by this same root scale,
    so the whole conversion chain yields millimetres (mm = 1.0, inch = 25.4).
    """
    parts = _split_top_args(args)
    if len(parts) < 2:
        return None
    prefix = parts[0].strip().upper()
    unit = parts[1].strip().strip(".").upper()
    if unit != "METRE":
        return None
    if prefix not in _PREFIX_FACTORS:
        return None
    scale_mm = float(_PREFIX_FACTORS[prefix]) * 1000.0
    return _PREFIX_NAMES.get(prefix, f"{prefix.strip('.')}M"), scale_mm


def _measure_with_unit_scale(
    entities: dict[int, str], eid: int, seen: set[int]
) -> tuple[str, float] | None:
    if eid in seen or eid not in entities:
        return None
    seen = seen | {eid}
    calls = _record_calls(entities[eid])
    for name, args in calls:
        if name not in ("LENGTH_MEASURE_WITH_UNIT", "MEASURE_WITH_UNIT"):
            continue
        refs = _collect_refs(args)
        value = _first_number(re.sub(r"#[0-9]+", " ", args))
        if value is None:
            continue
        for ref in refs:
            if ref in seen:
                continue
            base = _unit_entity_scale(entities, ref, seen)
            if base is not None:
                return base[0], value * base[1]
    return None


def _unit_entity_scale(
    entities: dict[int, str], eid: int, seen: set[int]
) -> tuple[str, float] | None:
    if eid in seen or eid not in entities:
        return None
    seen = seen | {eid}
    rhs = entities[eid]
    calls = _record_calls(rhs)
    for name, args in calls:
        if name == "SI_UNIT":
            got = _si_unit_scale(args)
            if got is not None:
                return got
    for name, args in calls:
        if name == "CONVERSION_BASED_UNIT":
            args_parts = _split_top_args(args)
            if not args_parts:
                continue
            unit_name = _unquote(args_parts[0]).strip().upper() or "UNKNOWN"
            for ref in _collect_refs(args):
                if ref in seen:
                    continue
                got = _measure_with_unit_scale(entities, ref, seen)
                if got is not None:
                    return unit_name, got[1]
    return None


def _detect_length_unit(entities: dict[int, str], warnings: list[str]) -> tuple[str, float]:
    """Detect the declared length unit and its scale to millimetres."""
    context_refs: list[int] = []
    for eid, rhs in entities.items():
        if "GLOBAL_UNIT_ASSIGNED_CONTEXT" not in rhs:
            continue
        for name, args in _record_calls(rhs):
            if name == "GLOBAL_UNIT_ASSIGNED_CONTEXT":
                context_refs.extend(_collect_refs(args))
                break

    # Prefer units reachable from the global unit assignment context.
    for uid in context_refs:
        got = _unit_entity_scale(entities, uid, set())
        if got is not None:
            return got

    # Fallback: scan every entity for a length SI unit (or conversion chain).
    for eid, rhs in entities.items():
        if "SI_UNIT" not in rhs and "CONVERSION_BASED_UNIT" not in rhs:
            continue
        got = _unit_entity_scale(entities, eid, set())
        if got is not None:
            warnings.append("length unit inferred by scanning entities (no GLOBAL_UNIT_ASSIGNED_CONTEXT link)")
            return got

    warnings.append("no explicit length unit found; assuming millimetres")
    return "MM", 1.0


# --------------------------------------------------------------------------- #
# Canonical graph fingerprint
# --------------------------------------------------------------------------- #


def _tokenize_refs(text: str) -> tuple[list[str], list[int]]:
    """Split a normalized RHS into literal chunks and referenced entity ids.

    ``chunks[0] + "#" + refs[0] + chunks[1] + ...`` reconstructs the RHS and
    string literal contents are never scanned for references.  Parsing once
    lets every refinement round rebuild the text by concatenating chunks
    instead of rescanning the characters of the whole RHS.
    """
    if "#" not in text:
        return [text], []
    if text.count("'") & 1:
        return _tokenize_refs_slow(text)
    chunks: list[str] = []
    refs: list[int] = []
    pos = 0
    for m in _REF_OR_STRING_RE.finditer(text):
        digits = m.group(1)
        if digits is None:
            continue  # inside a string literal
        chunks.append(text[pos : m.start()])
        refs.append(int(digits))
        pos = m.end()
    chunks.append(text[pos:])
    return chunks, refs


def _tokenize_refs_slow(text: str) -> tuple[list[str], list[int]]:
    chunks: list[str] = []
    refs: list[int] = []
    buf: list[str] = []
    i, n = 0, len(text)
    in_str = False
    while i < n:
        ch = text[i]
        if in_str:
            buf.append(ch)
            if ch == "'":
                if i + 1 < n and text[i + 1] == "'":
                    buf.append("'")
                    i += 2
                    continue
                in_str = False
            i += 1
            continue
        if ch == "'":
            in_str = True
            buf.append(ch)
            i += 1
            continue
        if ch == "#" and i + 1 < n and text[i + 1].isdigit():
            j = i + 1
            while j < n and text[j].isdigit():
                j += 1
            chunks.append("".join(buf))
            buf = []
            refs.append(int(text[i + 1 : j]))
            i = j
            continue
        buf.append(ch)
        i += 1
    chunks.append("".join(buf))
    return chunks, refs


def _render_refs(chunks: list[str], refs: list[int], colors: dict[int, str]) -> str:
    """Rebuild the RHS with each reference replaced by ``@<neighbour colour>``."""
    if not refs:
        return chunks[0]
    parts: list[str] = [chunks[0]]
    append = parts.append
    get = colors.get
    for i, ref in enumerate(refs):
        append("@" + get(ref, "?"))
        append(chunks[i + 1])
    return "".join(parts)


def canonical_entity_hash(entities: dict[int, str]) -> str:
    """Hash the entity graph independently of entity IDs and record order.

    A Weisfeiler-Lehman style colour refinement is run over the reference
    graph.  Each entity starts with a colour derived from its RHS with all
    references abstracted; colours are then iteratively refined by plugging
    neighbour colours into the references.  The final digest is computed over
    the sorted multiset of ``(colour, RHS-with-colour-refs)`` records, which is
    invariant to any permutation of entity IDs and statement order.
    """
    if not entities:
        return hashlib.sha256(b"<empty>").hexdigest()

    # Accept raw RHS text too: whitespace outside strings never changes meaning.
    normalized = {eid: _normalize_ws_outside_strings(rhs) for eid, rhs in entities.items()}
    return _canonical_hash_normalized(normalized)


def _canonical_hash_normalized(entities: dict[int, str]) -> str:
    """Colour refinement on RHS strings that are already whitespace-normalised."""
    if not entities:
        return hashlib.sha256(b"<empty>").hexdigest()

    tokens: dict[int, tuple[list[str], list[int]]] = {}
    colors: dict[int, str] = {}
    for eid, rhs in entities.items():
        chunks, refs = _tokenize_refs(rhs)
        tokens[eid] = (chunks, refs)
        # Initial colour: every reference abstracted to "#".
        colors[eid] = hashlib.sha1("#".join(chunks).encode("utf-8")).hexdigest()[:20]

    for _ in range(64):
        new_colors: dict[int, str] = {}
        for eid, (chunks, refs) in tokens.items():
            text = _render_refs(chunks, refs, colors)
            new_colors[eid] = hashlib.sha1(text.encode("utf-8")).hexdigest()[:20]
        old_classes = len(set(colors.values()))
        new_classes = len(set(new_colors.values()))
        colors = new_colors
        if new_classes == old_classes:
            break

    lines: list[str] = []
    for eid, (chunks, refs) in tokens.items():
        text = _render_refs(chunks, refs, colors)
        lines.append(colors[eid] + "::" + text)
    lines.sort()
    payload = "\n".join(lines).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


# --------------------------------------------------------------------------- #
# Main entry point
# --------------------------------------------------------------------------- #

_ENTITY_RE = re.compile(r"^#\s*(\d+)\s*=\s*(.*)$", re.S)
_HEAD_SPLIT_RE = re.compile(r"[\s(]")
_HEADER_STMT_RE = re.compile(r"^\s*([A-Za-z_][A-Za-z0-9_]*)\s*\((.*)\)\s*$", re.S)


def analyze_part21(path: str | Path) -> Part21Info:
    path = Path(path)
    raw_bytes = path.read_bytes()
    size_bytes = len(raw_bytes)
    raw_sha = hashlib.sha256(raw_bytes).hexdigest()
    try:
        text = raw_bytes.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = raw_bytes.decode("latin-1")

    warnings: list[str] = []
    clean = _strip_comments(text)
    statements = _split_statements(clean)

    header_stmts: list[str] = []
    entities: dict[int, str] = {}
    state = "preamble"
    saw_header = False
    single_data_sections = 0

    for st in statements:
        # Fast path: entity records make up nearly every statement.
        if state == "data" and st[0] == "#":
            m = _ENTITY_RE.match(st)
            if not m:
                warnings.append(f"ignored DATA statement: {st[:60]!r}")
                continue
            eid = int(m.group(1))
            rhs = _normalize_ws_outside_strings(m.group(2))
            if eid in entities:
                warnings.append(f"duplicate entity id #{eid}; last definition kept")
            entities[eid] = rhs
            continue
        head = _HEAD_SPLIT_RE.split(st, 1)[0].strip().upper()
        if state == "preamble":
            if head == "HEADER":
                saw_header = True
                state = "header"
            continue
        if state == "header":
            if head == "ENDSEC":
                state = "body"
            else:
                header_stmts.append(st)
            continue
        if state == "body":
            if head == "DATA":
                state = "data"
                if not st.strip().upper().startswith("DATA;"):
                    single_data_sections += 1
            elif head == "ENDSEC":
                continue
            elif head == "END-ISO-10303-21":
                break
            continue
        if state == "data":
            if head == "ENDSEC":
                state = "body"
                continue
            if head == "END-ISO-10303-21":
                break
            # Every record starting with "#" was handled by the fast path.
            warnings.append(f"ignored DATA statement: {st[:60]!r}")

    if not saw_header:
        warnings.append("no HEADER section found")
    if not entities:
        warnings.append("no DATA entities found")

    # ---- header ---------------------------------------------------------- #
    header: dict[str, Any] = {
        "file_description": [],
        "file_name": {},
        "file_schema": [],
    }
    for st in header_stmts:
        m = _HEADER_STMT_RE.match(st)
        if not m:
            continue
        name = m.group(1).upper()
        args = m.group(2)
        if name == "FILE_DESCRIPTION":
            parts = _split_top_args(args)
            header["file_description"] = [
                decode_step_string(_unquote(s)) for s in _quoted_strings(parts[0] if parts else args)
            ]
        elif name == "FILE_NAME":
            parts = _split_top_args(args)
            fields = ["name", "time_stamp", "author", "organization", "preprocessor_version", "originating_system", "authorization"]
            fn: dict[str, Any] = {}
            for i, key in enumerate(fields):
                if i >= len(parts):
                    break
                part = parts[i].strip()
                if key in ("author", "organization"):
                    fn[key] = [decode_step_string(_unquote(s)) for s in _quoted_strings(part)]
                elif part.startswith("("):
                    fn[key] = [decode_step_string(_unquote(s)) for s in _quoted_strings(part)]
                else:
                    fn[key] = decode_step_string(_unquote(part))
            header["file_name"] = fn
        elif name == "FILE_SCHEMA":
            raw_schemas = _quoted_strings(args)
            header["file_schema"] = [decode_step_string(s) for s in raw_schemas]

    schema = "; ".join(s for s in header.get("file_schema", []) if s).strip()

    # ---- canonical hash --------------------------------------------------- #
    # ``entities`` is already whitespace-normalised above; skip re-normalising.
    canonical_hash = _canonical_hash_normalized(entities)

    # ---- declared length unit -------------------------------------------- #
    unit_name, unit_scale = _detect_length_unit(entities, warnings)

    return Part21Info(
        path=str(path),
        size_bytes=size_bytes,
        sha256=raw_sha,
        canonical_hash=canonical_hash,
        schema=schema,
        header=header,
        length_unit=unit_name,
        length_unit_scale_mm=unit_scale,
        entity_count=len(entities),
        warnings=warnings,
    )

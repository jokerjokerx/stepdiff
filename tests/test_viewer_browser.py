"""Real-browser checks for the offline 3D HTML viewer.

Skipped automatically when no Chromium/Chrome build can be launched (the
playwright package alone is not enough: it also needs a browser binary, and on
CI runners the browser is usually absent).  Set ``STEPDIFF_BROWSER`` to point
at a specific Chrome/Chromium/Edge executable when automatic discovery fails.

The fixture renders three self-contained ``file://`` pages from STEP files:

* ``rich``     - changed + moved + renamed + added + removed parts, written to
  a directory whose name contains a space and Chinese characters.
* ``nochange`` - identical base/head (nothing changed).
* ``empty``    - empty model on both sides (no renderable geometry).

Core assertions (all inside ~30 s on a desktop Chrome with SwiftShader):

* no console errors / uncaught page errors, zero network requests (fully
  offline: Three.js is inlined), no fallback banner, real WebGL context;
* WebGL canvas paints non-background pixels (``readPixels`` snapshot);
* HUD / tables / part list agree with the embedded report and its
  ``report.json`` summary counts;
* status heat-map on/off actually changes vertex colours;
* selecting a table row isolates the part, updates the HUD, focus-camera and
  active markers; "show all" clears it;
* head / base / overlay modes show the expected roles;
* the only-changed filter hides unchanged parts and can be switched off;
* orbit drag + wheel change the camera;
* the no-change and empty-scene pages do not crash and never render garbage.

Screenshots are written to ``tests/evidence/viewer/`` for manual inspection.
"""

from __future__ import annotations

import json
import os
import shutil
import sys
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:  # allow ``from stepgen import ...``
    sys.path.insert(0, str(HERE))

from stepgen import Node, emit_step, loc_translate, make_box, make_plate_with_hole  # noqa: E402
from stepdiff.diff import compare_models  # noqa: E402
from stepdiff.ingest import ingest_step  # noqa: E402
from stepdiff.policy import Policy  # noqa: E402
from stepdiff.reporters import render_json, write_html_report  # noqa: E402
from stepdiff.reporters.empty_baseline import empty_model  # noqa: E402

EVIDENCE = HERE / "evidence" / "viewer"
CHROME_ARGS = [
    "--enable-unsafe-swiftshader",
    "--use-angle=swiftshader",
    "--no-sandbox",
    "--disable-dev-shm-usage",
    "--hide-scrollbars",
]


def _browser_candidates() -> list[str]:
    found: list[str] = []
    env = os.environ.get("STEPDIFF_BROWSER")
    if env:
        found.append(env)
    if os.name == "nt":
        roots = [
            os.environ.get("PROGRAMFILES", r"C:\Program Files"),
            os.environ.get("PROGRAMFILES(X86)", r"C:\Program Files (x86)"),
        ]
        for root in roots:
            for rel in (
                r"Google\Chrome\Application\chrome.exe",
                r"Microsoft\Edge\Application\msedge.exe",
            ):
                path = Path(root) / rel
                if path.is_file():
                    found.append(str(path))
        local = os.environ.get("LOCALAPPDATA", "")
        if local:
            edge = Path(local) / "Microsoft" / "Edge" / "Application" / "msedge.exe"
            if edge.is_file():
                found.append(str(edge))
            for chrome in sorted((Path(local) / "ms-playwright").glob("chromium-*/chrome-win*/chrome.exe")):
                found.append(str(chrome))
    else:
        for name in ("google-chrome", "google-chrome-stable", "chromium", "chromium-browser"):
            exe = shutil.which(name)
            if exe:
                found.append(exe)
    # keep order, drop duplicates
    seen: set[str] = set()
    return [p for p in found if not (p in seen or seen.add(p))]


def _launch(pw, error_sink: list[str]):
    candidates = _browser_candidates()
    attempts = candidates or [None]
    for exe in attempts:
        try:
            if exe:
                browser = pw.chromium.launch(executable_path=exe, headless=True, args=CHROME_ARGS)
            else:
                browser = pw.chromium.launch(headless=True, args=CHROME_ARGS)
        except Exception as exc:  # noqa: BLE001 - try next candidate
            error_sink.append(f"{exe or 'playwright-default'}: {str(exc).splitlines()[0][:160]}")
            continue
        page = browser.new_page()
        try:
            has_gl = page.evaluate(
                "() => { const c = document.createElement('canvas');"
                " return !!(c.getContext('webgl2') || c.getContext('webgl')); }"
            )
        except Exception:  # noqa: BLE001
            has_gl = False
        page.close()
        if has_gl:
            return browser, exe
        error_sink.append(f"{exe or 'playwright-default'}: launched but no WebGL context")
        browser.close()
    return None, None


@pytest.fixture(scope="module")
def viewer_session(tmp_path_factory):
    sync_api = pytest.importorskip("playwright.sync_api")
    root = tmp_path_factory.mktemp("viewer-browser")
    policy = Policy.load(None)

    base_nodes = [
        Node("Plate", make_box()),
        Node("Bracket", make_plate_with_hole(hole_x=20.0)),
        Node("Moved", make_box(dx=20.0, dy=15.0, dz=10.0), loc=loc_translate(10, 0, 0)),
        Node("OldName", make_box(dx=15.0, dy=15.0, dz=15.0), loc=loc_translate(0, 60, 0)),
        Node("Gone", make_box(dx=5.0, dy=5.0, dz=5.0), loc=loc_translate(0, -60, 0)),
        Node("Fixed", make_box(dx=12.0, dy=12.0, dz=12.0), loc=loc_translate(0, 0, 40)),
    ]
    head_nodes = [
        Node("Plate", make_box()),
        Node("Bracket", make_plate_with_hole(hole_x=28.0)),
        Node("Moved", make_box(dx=20.0, dy=15.0, dz=10.0), loc=loc_translate(30, 0, 0)),
        Node("NewName", make_box(dx=15.0, dy=15.0, dz=15.0), loc=loc_translate(0, 60, 0)),
        Node("Fresh", make_box(dx=6.0, dy=7.0, dz=8.0, origin=(200.0, 0.0, 0.0))),
        Node("Fixed", make_box(dx=12.0, dy=12.0, dz=12.0), loc=loc_translate(0, 0, 40)),
    ]
    base = emit_step(root / "base.step", base_nodes)
    head = emit_step(root / "head.step", head_nodes)
    same = emit_step(root / "same.step", base_nodes)

    rich = compare_models(ingest_step(base), ingest_step(head), policy)
    nochange = compare_models(ingest_step(base), ingest_step(same), policy)
    empty = compare_models(empty_model("(empty base)"), empty_model("(empty head)"), policy)
    assert rich.report["summary"]["counts"]["changed"] == 1
    assert rich.report["summary"]["counts"]["renamed"] == 1
    assert rich.report["summary"]["counts"]["added"] == 1
    assert rich.report["summary"]["counts"]["removed"] == 1

    # space + Chinese characters in the path: the offline page must still load
    # from a file:// URI (no extra URL encoding of the inline payload needed).
    out = root / "证据 目录"
    html = {"rich": out / "diff 3d.html", "nochange": out / "no change.html", "empty": out / "empty.html"}
    write_html_report(rich, html["rich"])
    write_html_report(nochange, html["nochange"])
    write_html_report(empty, html["empty"])

    errors: list[str] = []
    with sync_api.sync_playwright() as pw:
        browser, exe = _launch(pw, errors)
        if browser is None:
            pytest.skip("no Chromium/Chrome with WebGL available for viewer tests: " + " | ".join(errors))
        yield {
            "browser": browser,
            "exe": exe,
            "html": html,
            "rich_result": rich,
            "report_counts": json.loads(render_json(rich))["summary"]["counts"],
        }
        browser.close()


def _open(context, path: Path):
    page = context.new_page()
    page.set_default_timeout(10_000)
    page_errors: list[str] = []
    console_errors: list[str] = []
    requests: list[str] = []
    page.on("pageerror", lambda exc: page_errors.append(str(exc)))
    page.on(
        "console",
        lambda msg: console_errors.append(msg.text[:300]) if msg.type == "error" else None,
    )
    page.on("request", lambda req: requests.append(req.url))
    page.goto(path.as_uri())
    page.wait_for_function("window.__stepdiffViewer && window.__stepdiffViewer.ready()", timeout=12_000)
    page.wait_for_timeout(250)
    return page, page_errors, console_errors, requests


def _visible(page):
    return sorted(page.evaluate("window.__stepdiffViewer.records().filter(r => r.visible).map(r => r.id + '@' + r.role)"))


def _record(page, part_id: str, role: str):
    return page.evaluate(
        "(a) => window.__stepdiffViewer.records().find(r => r.id === a[0] && r.role === a[1])",
        [part_id, role],
    )


def _shot(page, name: str):
    EVIDENCE.mkdir(parents=True, exist_ok=True)
    page.screenshot(path=str(EVIDENCE / name), full_page=True)
    return EVIDENCE / name


def test_rich_viewer_interactions(viewer_session):
    browser = viewer_session["browser"]
    context = browser.new_context(viewport={"width": 1180, "height": 840})
    page, page_errors, console_errors, requests = _open(context, viewer_session["html"]["rich"])
    try:
        info = page.evaluate(
            """() => {
              const v = window.__stepdiffViewer;
              const fb = document.getElementById('viewerFallback');
              return {
                state: {...v.state},
                hasDiff: v.hasDifferences,
                fallbackHidden: fb.classList.contains('hidden'),
                fallbackText: fb.textContent.trim(),
                webgl: v.webgl(),
                snap: v.snapshot(),
                records: v.records(),
                reportCounts: v.report.summary.counts,
                parts: v.view.parts.map(p => ({id: p.id, status: p.status})),
                hud: document.getElementById('hudTop').textContent,
                rows: Array.from(document.querySelectorAll('#partsBody tr')).map(tr => tr.getAttribute('data-id')),
                rowBadge: document.querySelector('#partsBody tr[data-id="TopAsm/Bracket"]').textContent,
                movedRowBadge: document.querySelector('#partsBody tr[data-id="TopAsm/Moved"]')?.textContent ?? null,
                list: Array.from(document.querySelectorAll('#partList .part-item')).map(b => b.getAttribute('data-id')),
                onlyChanged: document.getElementById('onlyChanged').checked,
                heatChecked: document.getElementById('heatToggle').checked,
                chips: document.getElementById('countChips').textContent,
                orbit: v.orbit(),
              };
            }"""
        )
        # --- load / offline / WebGL -------------------------------------
        assert page_errors == [], page_errors
        assert console_errors == [], console_errors
        assert all(u.startswith("file:") for u in requests), requests
        assert info["fallbackHidden"] is True and info["fallbackText"] == ""
        assert info["webgl"] and "WebGL" in info["webgl"]["version"], info["webgl"]
        assert info["webgl"]["contextLost"] is False
        assert info["hasDiff"] is True
        assert info["state"] == {
            "selected": None,
            "onlyChanged": True,
            "heat": True,
            "overlayMode": "overlay",
        }
        assert info["onlyChanged"] is True and info["heatChecked"] is True

        # --- canvas really painted --------------------------------------
        snap = info["snap"]
        assert snap["ok"] is True and snap["contextLost"] is False
        assert snap["width"] > 400 and snap["height"] > 300
        assert snap["nonBackgroundPixels"] > 1000, snap
        assert snap["bounds"] is not None

        # --- report.json consistency ------------------------------------
        counts = viewer_session["report_counts"]
        assert info["reportCounts"] == counts, info["reportCounts"]
        expected_rows = sorted(p["id"] for p in info["parts"] if p["status"] != "unchanged")
        assert sorted(info["rows"]) == expected_rows
        assert len(info["rows"]) == 5
        assert sorted(info["list"]) == expected_rows
        # Bracket is an in-place hole edit with an identical instance world
        # matrix: a geometry change only. The placement fix stops volume
        # centroid drift from being reported as a rigid move, so it must NOT
        # carry the "位移" badge (the old "几何 + 位移" expectation encoded that
        # false positive). The genuine rigid translation lives on Moved below.
        assert "几何" in info["rowBadge"] and "TopAsm/Bracket" in info["rowBadge"]
        assert "位移" not in info["rowBadge"], info["rowBadge"]
        # Moved is translated by loc (10,0,0) -> (30,0,0), a real +20 mm pose
        # change; it must still carry the displacement badge, proving rigid
        # move detection itself is intact after the centroid-drift fix.
        assert info["movedRowBadge"] is not None
        assert "位移" in info["movedRowBadge"], info["movedRowBadge"]
        assert "L1" in info["rowBadge"] and "hausdorff" in info["rowBadge"]
        part_status = {}
        for part in info["parts"]:
            part_status[part["status"]] = part_status.get(part["status"], 0) + 1
        # The engine's summary "moved" counter also counts a renamed part that
        # moved, so only the unambiguous statuses are compared one-to-one here.
        assert part_status.get("unchanged", 0) == counts["unchanged"], (part_status, counts)
        assert part_status.get("changed", 0) == counts["changed"], (part_status, counts)
        assert part_status.get("renamed", 0) == counts["renamed"], (part_status, counts)
        assert part_status.get("added", 0) == counts["added"] == 1, (part_status, counts)
        assert part_status.get("removed", 0) == counts["removed"] == 1, (part_status, counts)
        assert part_status.get("moved", 0) <= counts["moved"], (part_status, counts)
        assert "8 / 12 个网格" in info["hud"], info["hud"]
        _shot(page, "01_overview.png")

        records = info["records"]
        assert len(records) == 12
        visible = sorted(r["id"] + "@" + r["role"] for r in records if r["visible"])
        assert visible == _visible(page)
        assert "TopAsm/Fresh@head" in visible and "TopAsm/Gone@base" in visible
        assert "TopAsm/Fresh@base" not in visible and "TopAsm/Gone@head" not in visible
        assert "TopAsm/Plate@head" not in visible and "TopAsm/Plate@base" not in visible
        base_bracket = next(r for r in records if r["id"] == "TopAsm/Bracket" and r["role"] == "base")
        assert base_bracket["transparent"] is True and abs(base_bracket["opacity"] - 0.2) < 1e-6

        # --- status heat-map on/off changes vertex colours --------------
        hot = _record(page, "TopAsm/Bracket", "head")
        assert hot["colorSpread"] > 0.05, hot
        page.click("#heatToggle")
        page.wait_for_timeout(100)
        assert page.evaluate("window.__stepdiffViewer.state.heat") is False
        cool = _record(page, "TopAsm/Bracket", "head")
        assert cool["colorSpread"] < 1e-6, cool
        r, g, b = cool["firstColor"]
        assert r > 0.9 and 0.4 < g < 0.8 and b < 0.15, cool["firstColor"]  # changed = warning orange
        page.click("#heatToggle")
        page.wait_for_timeout(100)
        assert _record(page, "TopAsm/Bracket", "head")["colorSpread"] > 0.05

        # --- click a table row: isolate, focus, mark active -------------
        before = info["orbit"]
        page.click('#partsBody tr[data-id="TopAsm/Bracket"]')
        page.wait_for_timeout(150)
        selected = page.evaluate(
            """() => ({
              selected: window.__stepdiffViewer.state.selected,
              hud: document.getElementById('hudTop').textContent,
              orbit: window.__stepdiffViewer.orbit(),
              activeBtn: (document.querySelector('#partList .part-item.active') || {}).getAttribute?.('data-id') || null,
              activeRow: (document.querySelector('#partsBody tr.active') || {}).getAttribute?.('data-id') || null,
            })"""
        )
        assert selected["selected"] == "TopAsm/Bracket"
        assert _visible(page) == ["TopAsm/Bracket@base", "TopAsm/Bracket@head"]
        assert "几何变更" in selected["hud"] and "Hausdorff" in selected["hud"] and "匹配 L1" in selected["hud"]
        assert selected["activeBtn"] == "TopAsm/Bracket" and selected["activeRow"] == "TopAsm/Bracket"
        assert selected["orbit"]["radius"] < before["radius"], (before, selected["orbit"])
        assert selected["orbit"]["target"] != before["target"]
        _shot(page, "02_selected_bracket.png")

        page.click("#showAllBtn")
        page.wait_for_timeout(100)
        assert page.evaluate("window.__stepdiffViewer.state.selected") is None
        visible_all = _visible(page)
        assert len(visible_all) == 8 and "TopAsm/Bracket@head" in visible_all

        # --- overlay modes: head / base / overlay ------------------------
        page.select_option("#overlayMode", "head")
        assert _visible(page) == [
            "TopAsm/Bracket@head",
            "TopAsm/Fresh@head",
            "TopAsm/Moved@head",
            "TopAsm/NewName@head",
        ]
        _shot(page, "03_head_only.png")
        # heat off in head-only mode: added part must lose the gradient too
        page.click("#heatToggle")
        assert _record(page, "TopAsm/Fresh", "head")["colorSpread"] < 1e-6
        page.click("#heatToggle")
        page.select_option("#overlayMode", "base")
        assert _visible(page) == [
            "TopAsm/Bracket@base",
            "TopAsm/Gone@base",
            "TopAsm/Moved@base",
            "TopAsm/NewName@base",
        ]
        _shot(page, "04_base_only.png")
        page.select_option("#overlayMode", "overlay")
        assert len(_visible(page)) == 8
        assert page.evaluate("window.__stepdiffViewer.state.overlayMode") == "overlay"

        # --- only-changed filter ----------------------------------------
        page.click("#onlyChanged")
        page.wait_for_timeout(150)
        filtered = page.evaluate(
            """() => ({
              checked: document.getElementById('onlyChanged').checked,
              state: window.__stepdiffViewer.state.onlyChanged,
              list: Array.from(document.querySelectorAll('#partList .part-item')).map(b => b.getAttribute('data-id')),
              visible: window.__stepdiffViewer.records().filter(r => r.visible).length,
              snap: window.__stepdiffViewer.snapshot(),
            })"""
        )
        assert filtered["checked"] is False and filtered["state"] is False
        assert sorted(filtered["list"]) == sorted(expected_rows + ["TopAsm/Fixed", "TopAsm/Plate"])
        # unchanged parts now show the head copy in overlay mode
        assert filtered["visible"] == 10
        assert filtered["snap"]["nonBackgroundPixels"] > 1000
        _shot(page, "05_all_parts.png")
        page.click("#onlyChanged")
        page.wait_for_timeout(100)
        assert page.evaluate("document.querySelectorAll('#partList .part-item').length") == 5

        # --- orbit drag + wheel -----------------------------------------
        box = page.locator("#viewport canvas").bounding_box()
        assert box and box["width"] > 300 and box["height"] > 300
        cx, cy = box["x"] + box["width"] / 2, box["y"] + box["height"] / 2
        orbit0 = page.evaluate("window.__stepdiffViewer.orbit()")
        page.mouse.move(cx, cy)
        page.mouse.down()
        page.mouse.move(cx + 90, cy + 25, steps=6)
        page.mouse.up()
        orbit1 = page.evaluate("window.__stepdiffViewer.orbit()")
        assert orbit1["theta"] != orbit0["theta"] and orbit1["phi"] != orbit0["phi"], (orbit0, orbit1)
        page.mouse.move(cx, cy)
        page.mouse.wheel(0, -260)
        page.wait_for_timeout(100)
        orbit2 = page.evaluate("window.__stepdiffViewer.orbit()")
        assert orbit2["radius"] < orbit1["radius"], (orbit1, orbit2)

        # Both existing mouse pan gestures and double-click fit still work.
        for button, shift in (("right", False), ("left", True)):
            old_target = page.evaluate("window.__stepdiffViewer.orbit().target")
            page.mouse.move(cx, cy)
            if shift:
                page.keyboard.down("Shift")
            try:
                page.mouse.down(button=button)
                page.mouse.move(cx + 40, cy + 30, steps=4)
                page.mouse.up(button=button)
            finally:
                if shift:
                    page.keyboard.up("Shift")
            assert page.evaluate("window.__stepdiffViewer.orbit().target") != old_target
        page.mouse.dblclick(cx, cy)
        fitted = page.evaluate("window.__stepdiffViewer.orbit()")
        assert fitted["target"] == orbit0["target"]
        assert fitted["radius"] == pytest.approx(orbit0["radius"])

        assert page.evaluate("window.__stepdiffViewer.fallback().hidden") is True
        assert page_errors == [], page_errors
        assert console_errors == [], console_errors
    finally:
        context.close()


def test_nochange_and_empty_scene_pages(viewer_session):
    browser = viewer_session["browser"]
    context = browser.new_context(viewport={"width": 1180, "height": 840})

    # --- identical base/head: nothing changed ---------------------------
    page, page_errors, console_errors, requests = _open(context, viewer_session["html"]["nochange"])
    try:
        state = page.evaluate(
            """() => {
              const v = window.__stepdiffViewer;
              return {
                state: {...v.state},
                hasDiff: v.hasDifferences,
                checked: document.getElementById('onlyChanged').checked,
                list: Array.from(document.querySelectorAll('#partList .part-item')).map(b => b.getAttribute('data-id')),
                rows: document.querySelectorAll('#partsBody tr').length,
                emptyCell: !!document.querySelector('#partsBody td.empty'),
                hud: document.getElementById('hudTop').textContent,
                fallbackHidden: document.getElementById('viewerFallback').classList.contains('hidden'),
                snap: v.snapshot(),
                visible: v.records().filter(r => r.visible).map(r => r.id + '@' + r.role),
              };
            }"""
        )
        assert page_errors == [] and console_errors == [], (page_errors, console_errors)
        assert all(u.startswith("file:") for u in requests), requests
        assert state["hasDiff"] is False
        assert state["state"]["onlyChanged"] is False and state["checked"] is False
        assert len(state["list"]) == 6  # all unchanged parts remain browsable
        assert state["rows"] == 1 and state["emptyCell"] is True
        assert state["fallbackHidden"] is True
        assert state["snap"]["ok"] is True and state["snap"]["nonBackgroundPixels"] > 1000
        assert len(state["visible"]) == 6 and all(v.endswith("@head") for v in state["visible"])
        assert "6 / 12 个网格" in state["hud"]
        _shot(page, "06_nochange.png")
        # clicking an unchanged part (part list, since the changed-parts table
        # is empty here) still focuses it
        page.click('#partList .part-item[data-id="TopAsm/Plate"]')
        page.wait_for_timeout(100)
        assert page.evaluate("window.__stepdiffViewer.state.selected") == "TopAsm/Plate"
    finally:
        page.close()

    # --- empty model on both sides: no renderable geometry --------------
    page2, page_errors2, console_errors2, requests2 = _open(context, viewer_session["html"]["empty"])
    try:
        empty = page2.evaluate(
            """() => {
              const v = window.__stepdiffViewer;
              return {
                hasDiff: v.hasDifferences,
                checked: document.getElementById('onlyChanged').checked,
                state: {...v.state},
                records: v.records().length,
                listText: document.getElementById('partList').textContent.trim(),
                rows: document.querySelectorAll('#partsBody tr').length,
                emptyCell: !!document.querySelector('#partsBody td.empty'),
                hud: document.getElementById('hudTop').textContent,
                fallbackHidden: document.getElementById('viewerFallback').classList.contains('hidden'),
                snap: v.snapshot(),
                webgl: v.webgl(),
              };
            }"""
        )
        assert page_errors2 == [] and console_errors2 == [], (page_errors2, console_errors2)
        assert all(u.startswith("file:") for u in requests2), requests2
        assert empty["hasDiff"] is False and empty["checked"] is False
        assert empty["records"] == 0
        assert empty["listText"] == "无可显示的零件"
        assert empty["rows"] == 1 and empty["emptyCell"] is True
        assert "不含可渲染的几何" in empty["hud"], empty["hud"]
        assert empty["fallbackHidden"] is True
        assert empty["webgl"] and empty["webgl"]["contextLost"] is False
        assert empty["snap"]["ok"] is True and empty["snap"]["nonBackgroundPixels"] == 0
        _shot(page2, "07_empty_scene.png")
    finally:
        page2.close()
        context.close()


def test_keyboard_camera_is_scoped_to_focused_viewport(viewer_session):
    """Navigate the actual report by Tab, not just by dispatching JS events."""
    context = viewer_session["browser"].new_context()
    page, errors, console_errors, requests = _open(context, viewer_session["html"]["rich"])
    try:
        keys = page.keyboard
        canvas = page.locator("#viewport canvas")
        def orbit():
            return page.evaluate("window.__stepdiffViewer.orbit()")

        # The last sidebar part is followed by the scene in the normal Tab order.
        # Enter isolates that part, so Home must refit that selection, not the assembly.
        last = page.locator("#partList button").last
        last.focus()
        keys.press("Enter")
        selected = last.get_attribute("data-id")
        assert page.evaluate("window.__stepdiffViewer.state.selected") == selected
        start = orbit()
        keys.press("Tab")
        assert canvas.evaluate("(c) => c === document.activeElement")
        assert canvas.get_attribute("aria-label")
        hint = canvas.get_attribute("aria-describedby")
        assert hint and "Home" in page.locator(f"#{hint}").inner_text()

        keys.press("ArrowRight")
        keys.press("ArrowUp")
        rotated = orbit()
        assert rotated["theta"] != start["theta"] and rotated["phi"] != start["phi"]
        assert rotated["target"] == start["target"] and rotated["radius"] == start["radius"]
        keys.press("Shift+ArrowDown")
        panned = orbit()
        assert panned["target"] != rotated["target"]
        assert (panned["theta"], panned["phi"]) == (rotated["theta"], rotated["phi"])
        keys.press("=")
        assert orbit()["radius"] < panned["radius"]
        keys.press("-")
        assert orbit()["radius"] == pytest.approx(panned["radius"])
        keys.press("Shift+=")
        assert orbit()["radius"] < panned["radius"]
        keys.press("Home")
        fit = orbit()
        assert fit["target"] == start["target"] and fit["radius"] == pytest.approx(start["radius"])
        assert page.evaluate("window.__stepdiffViewer.state.selected") == selected

        # Let the browser/OS keep its modifier shortcuts and let reviewers tab out.
        page.evaluate("""window.addEventListener('keydown', e => {window.lastPrevented = e.defaultPrevented;});""")
        keys.press("Control+Home")
        assert page.evaluate("window.lastPrevented") is False and orbit() == fit
        keys.press("Shift+Tab")
        assert last.evaluate("(b) => b === document.activeElement")
        keys.press("ArrowLeft")
        assert orbit() == fit
        keys.press("Tab")
        keys.press("Tab")
        assert not canvas.evaluate("(c) => c === document.activeElement")
        assert not errors and not console_errors
        assert all(url.startswith("file:") for url in requests)
    finally:
        context.close()


def _assert_single_side_selection(page, part_id, present, absent, side_name):
    page.select_option("#overlayMode", "overlay")
    page.click(f'#partList .part-item[data-id="{part_id}"]')
    hint = page.locator("#hudTop .missing-side")
    assert _visible(page) == [f"{part_id}@{present}"]
    assert hint.count() == 0

    page.select_option("#overlayMode", absent)
    assert page.evaluate("window.__stepdiffViewer.state.selected") == part_id
    assert _visible(page) == []
    assert f"该零件只存在于{side_name}" in hint.inner_text(timeout=1_000)
    assert "叠加" in hint.inner_text()
    assert f"仅{side_name}" in hint.inner_text()
    # The full message must be painted inside the viewport, not underneath
    # the opaque legend. Check each wrapped line, not the union rectangle.
    assert hint.evaluate("""(hint) => {
      const range = document.createRange();
      range.selectNodeContents(hint);
      const lines = [...range.getClientRects()];
      const viewport = document.querySelector('#viewport').getBoundingClientRect();
      const legend = document.querySelector('#legend').getBoundingClientRect();
      return lines.length > 0 && lines.every(line =>
        line.width > 0 && line.height > 0 &&
        line.left >= viewport.left && line.right <= viewport.right &&
        line.top >= viewport.top && line.bottom <= viewport.bottom &&
        (line.right <= legend.left || legend.right <= line.left ||
         line.bottom <= legend.top || legend.bottom <= line.top));
    }"""), "part guidance is clipped by the viewport or covered by the legend"
    assert page.evaluate("window.__stepdiffViewer.snapshot().nonBackgroundPixels") == 0

    page.select_option("#overlayMode", present)
    assert _visible(page) == [f"{part_id}@{present}"]
    assert hint.count() == 0
    assert page.evaluate("window.__stepdiffViewer.snapshot().nonBackgroundPixels") > 10


def test_one_sided_parts_explain_empty_view_in_generated_report(viewer_session):
    context = viewer_session["browser"].new_context(viewport={"width": 1180, "height": 840})
    page, errors, console_errors, requests = _open(context, viewer_session["html"]["rich"])
    try:
        _assert_single_side_selection(page, "TopAsm/Fresh", "head", "base", "当前 Head")
        _assert_single_side_selection(page, "TopAsm/Gone", "base", "head", "基线 Base")
        assert not errors and not console_errors
        assert all(url.startswith("file:") for url in requests)
    finally:
        context.close()


@pytest.mark.parametrize("width", [430, 800, 1180, 1440])
def test_recorded_pages_demo_has_selection_hint(viewer_session, project_root, width):
    demo = project_root / "examples" / "demo" / "diff_3d.html"
    context = viewer_session["browser"].new_context(viewport={"width": width, "height": 840})
    page, errors, console_errors, requests = _open(context, demo)
    try:
        _assert_single_side_selection(page, "Gearbox/Sensor", "head", "base", "当前 Head")
        assert "2.9674 mm" in page.locator("#gateReasons").inner_text()
        assert not errors and not console_errors
        assert all(url.startswith("file:") for url in requests)
    finally:
        context.close()


@pytest.mark.parametrize("mixed", [False, True], ids=["only-blocker", "with-allowed-bom"])
@pytest.mark.parametrize("missing_mesh", [False, True], ids=["mesh", "no-mesh"])
def test_gate_blocker_is_reviewable_even_without_a_geometry_change(viewer_session, tmp_path, monkeypatch, mixed, missing_mesh):
    from stepdiff.diff import engine
    from stepdiff.models import IngestError, StepDiffError
    from stepdiff.reporters import html_report

    base_nodes = [Node("Blocked", make_box(dx=80.0)),
                  Node("Reference", make_box(dx=30), loc=loc_translate(100, 0, 0))]
    head_nodes = [Node("Blocked", make_box(dx=80.002)),
                  Node("Reference", make_box(dx=30), loc=loc_translate(100, 0, 0))]
    if mixed:
        head_nodes.append(Node("NewSpacer", make_box(dx=6, dy=7, dz=8), loc=loc_translate(150, 0, 0)))
    base = ingest_step(emit_step(tmp_path / "base.step", base_nodes))
    head = ingest_step(emit_step(tmp_path / "head.step", head_nodes))
    policy = Policy.load(None)
    policy.gate.allow_added = ["NewSpacer"]
    compare_surfaces = engine.compare_surfaces

    def unavailable(base_proto, head_proto, policy):
        if base_proto.name == "Blocked":
            raise StepDiffError("synthetic measured-evidence loss")
        return compare_surfaces(base_proto, head_proto, policy)

    with monkeypatch.context() as faults:
        faults.setattr(engine, "compare_surfaces", unavailable)
        result = compare_models(base, head, policy)
    blocked = next(p for p in result.report["parts"] if p["name"] == "Blocked")
    assert result.exit_code == 2 and blocked["status"] == "unchanged"
    assert result.report["summary"]["gate"]["failed_count"] == 1
    assert "synthetic measured-evidence loss" in blocked["gate_reasons"][0]
    original_report = render_json(result)
    output = tmp_path / "report.html"

    def unavailable_mesh(proto, policy):
        if proto.name == "Blocked":
            raise IngestError("synthetic absent render mesh")
        return mesh_for_prototype(proto, policy)

    with monkeypatch.context() as faults:
        mesh_for_prototype = html_report.mesh_for_prototype
        if missing_mesh:
            faults.setattr(html_report, "mesh_for_prototype", unavailable_mesh)
        write_html_report(result, output)
    assert render_json(result) == original_report

    context = viewer_session["browser"].new_context()
    page, errors, console_errors, requests = _open(context, output)
    try:
        row = page.locator('#partsBody tr[data-id="TopAsm/Blocked"]')
        assert row.count() == 1
        assert "门禁阻断" in row.inner_text() and "synthetic measured-evidence loss" in row.inner_text()
        filtered = page.locator("#onlyChanged")
        assert filtered.is_checked() == mixed
        filtered.check()
        sidebar = page.locator("#partList")
        assert "Blocked" in sidebar.inner_text() and "门禁阻断" in sidebar.inner_text()
        assert "Reference" not in sidebar.inner_text()
        if mixed:
            assert "NewSpacer" in sidebar.inner_text()
            assert "规则允许" in page.locator('#partsBody tr[data-id="TopAsm/NewSpacer"]').inner_text()
        row.click()
        hud = page.locator("#hudTop").inner_text()
        assert "Blocked" in hud and "门禁阻断" in hud
        assert "未变化" not in hud
        if missing_mesh:
            assert "没有可渲染的网格" in hud
            assert _visible(page) == []
            assert page.evaluate("window.__stepdiffViewer.snapshot().nonBackgroundPixels") == 0
        else:
            assert _visible(page) == ["TopAsm/Blocked@head"]
            assert page.evaluate("window.__stepdiffViewer.snapshot().nonBackgroundPixels") > 10
        assert not errors and not console_errors
        assert all(url.startswith("file:") for url in requests)
    finally:
        context.close()


def test_sampling_without_complete_faces_does_not_draw_invented_triangles(viewer_session, tmp_path):
    from OCP.BRep import BRep_Builder
    from OCP.TopoDS import TopoDS_Compound

    shape = TopoDS_Compound()
    builder = BRep_Builder()
    builder.MakeCompound(shape)
    for x in range(8):
        for y in range(8):
            builder.Add(shape, make_box(3, 3, 3, origin=(x * 15, y * 15, 0)))
    source = emit_step(tmp_path / "grid.step", [Node("SeparatedBoxes", shape)])
    model = ingest_step(source)

    context = viewer_session["browser"].new_context()
    try:
        for budget in (64, 5000):
            policy = Policy.load(None)
            policy.surface.heatmap_vertices = budget
            unchanged = compare_models(model, model, policy)
            assert unchanged.exit_code == 0
            out = tmp_path / f"grid-{budget}.html"
            write_html_report(unchanged, out)
            page, errors, console_errors, requests = _open(context, out)
            try:
                page.click('#partList button[data-id="TopAsm/SeparatedBoxes"]')
                shot = page.evaluate("window.__stepdiffViewer.snapshot()")
                # A box has 12 triangles; disconnected boxes must retain
                # their valid indexed faces when they fit the vertex budget.
                triangle_count = page.evaluate("""() => {
                  const viewer = window.__stepdiffViewer;
                  const part = viewer.view.parts.find(part => part.name === 'SeparatedBoxes');
                  return viewer.view.meshes[part.geo_head].indices.length / 3;
                }""")
                if budget == 64:
                    assert triangle_count == 0
                    assert _visible(page) == []
                    assert shot["nonBackgroundPixels"] == 0
                    assert "当前视图没有可渲染的网格" in page.locator("#hudTop").inner_text()
                else:
                    assert triangle_count == 64 * 12
                    assert _visible(page) == ["TopAsm/SeparatedBoxes@head"]
                    assert shot["nonBackgroundPixels"] > 10
                assert not errors and not console_errors
                assert all(url.startswith("file:") for url in requests)
            finally:
                page.close()
    finally:
        context.close()

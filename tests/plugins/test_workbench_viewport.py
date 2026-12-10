"""The hosted simulation follows the space left by the shell at any window size."""
import json
from pathlib import Path

import pytest

from gatecar_plugins.assembly import Application


ROOT = Path(__file__).resolve().parents[2]


def browser_configuration(tmp_path):
    config = json.loads((ROOT / "examples/browser.json").read_text(encoding="utf-8"))
    for service, folder in (
        ("storage.file", "documents"), ("storage.replays", "replays"),
        ("legacy.host", "installed"), ("distribution.local", "installed"),
        ("updates.github", "updates"),
    ):
        config.setdefault("parameters", {}).setdefault(service, {})["root"] = str(tmp_path / folder)
    return config


def test_hosted_simulation_fills_the_available_viewport(tmp_path):
    playwright = pytest.importorskip("playwright.sync_api")
    with Application(browser_configuration(tmp_path), ROOT / "examples") as app, playwright.sync_playwright() as runtime:
        browser = runtime.chromium.launch()
        try:
            page = browser.new_page(viewport={"width": 2560, "height": 1440})
            page.goto(app.kernel.root.get("transport.http").endpoint)
            page.wait_for_function("window.__gatecarWorkbench?.ready")
            iframe = page.locator('iframe[data-workbench-page="simulation"]')
            document = page.frame_locator('iframe[data-workbench-page="simulation"]')
            for width, height in ((2560, 1440), (1366, 768), (1024, 640), (390, 844)):
                page.set_viewport_size({"width": width, "height": height})
                box = iframe.bounding_box()
                assert abs(box["x"]) <= 1 and abs(box["width"] - width) <= 1, (width, box)
                assert abs(box["y"] + box["height"] - height) <= 1, (height, box)
                assert page.evaluate("document.documentElement.scrollHeight <= innerHeight + 1")
                assert document.locator("body").evaluate(
                    "() => document.documentElement.scrollWidth <= innerWidth + 1"
                )
                if width > 900:
                    assert document.locator("main").evaluate(
                        "main => Math.abs(main.getBoundingClientRect().bottom - innerHeight) <= 1"
                    )
                    assert document.locator(".viewport").bounding_box()["height"] > 160
        finally:
            browser.close()


def test_paused_view_reuses_image_until_camera_or_pose_changes(tmp_path):
    playwright = pytest.importorskip("playwright.sync_api")
    with Application(browser_configuration(tmp_path), ROOT / "examples") as app, playwright.sync_playwright() as runtime:
        browser = runtime.chromium.launch()
        try:
            page = browser.new_page(viewport={"width": 1280, "height": 800})
            page.goto(app.kernel.root.get("transport.http").endpoint)
            canvas = page.frame_locator('iframe[data-workbench-page="simulation"]').locator("#scene3d canvas")
            canvas.wait_for()
            frame = canvas.element_handle().owner_frame()
            frame.wait_for_function("window.__threewheelTest?.get3d()?.modelLoaded", polling=100)
            # Wait for any late model loads or resize to finish. Six consecutive
            # animation callbacks with one draw count rule out a busy render loop.
            frame.evaluate("""() => {
                let last = -1, quiet = 0;
                window.viewIsQuiet = () => {
                    const count = __threewheelTest.get3d().renderFrameCount;
                    quiet = count === last ? quiet + 1 : 0;
                    last = count;
                    return quiet >= 6;
                };
            }""")
            frame.wait_for_function("window.viewIsQuiet()")
            orbit = canvas.screenshot()
            count = frame.evaluate("__threewheelTest.get3d().renderFrameCount")
            frame.locator("#cameraView").select_option("top")
            frame.wait_for_function("count => __threewheelTest.get3d().renderFrameCount > count", arg=count)
            assert canvas.screenshot() != orbit
            frame.evaluate("__threewheelTest.step(4)")
            frame.wait_for_function("Math.abs(__threewheelTest.get3d().renderedPose.timeS - .02) < 1e-8")
        finally:
            browser.close()

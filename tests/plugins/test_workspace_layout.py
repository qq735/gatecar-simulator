"""Long projects must leave the status and compiler diagnostics usable."""
import os
from pathlib import Path

from playwright.sync_api import expect, sync_playwright

from gatecar_plugins.assembly import Application
from test_workbench_viewport import ROOT, browser_configuration


def test_long_project_and_collapsible_diagnostics(tmp_path):
    project = tmp_path / "project"
    project.mkdir()
    (project / "controller.c").write_text("// source line\n" * 1200, encoding="utf-8")
    for i in range(99):
        (project / f"long_header_file_name_{i:02}.h").write_text("// header\n", encoding="utf-8")

    with Application(browser_configuration(tmp_path / "app"), ROOT / "examples") as app, sync_playwright() as p:
        browser = p.chromium.launch()
        try:
            page = browser.new_page(viewport={"width": 1280, "height": 917})
            # Keep diagnostic locations and the log length independent of the platform compiler.
            log = "controller.c:1100:1: error: test diagnostic\n" * 200
            page.route(
                "**/api/controller/workspace/run",
                lambda route: route.fulfill(status=400, json={"error": log}),
            )
            page.goto(app.kernel.root.get("transport.http").endpoint)
            page.get_by_role("button", name="代码工作区", exact=True).click()
            frame = page.frame_locator('iframe[data-workbench-page="simulation"]')
            with page.expect_file_chooser() as chooser:
                frame.locator("#importWorkspaceFolder").click()
            chooser.value.set_files(str(project))
            expect(frame.locator("#workspaceFiles button")).to_have_count(100)
            compile_button = frame.locator("#compileWorkspace")
            compile_button.click()
            output = frame.locator("#compileOutput")
            expect(output.locator("button")).to_have_count(200)
            layout = frame.locator(".editor-layout")
            for width, height in [(1280, 917), (1024, 640), (390, 844)]:
                page.set_viewport_size({"width": width, "height": height})
                frame.locator("#copyCompileLog").scroll_into_view_if_needed()
                if directory := os.environ.get("GATECAR_EVIDENCE_DIR"):
                    page.screenshot(path=str(Path(directory) / f"workspace-log-{width}.png"))
                for selector in (".editor-files", "#sourceEditor"):
                    assert frame.locator(selector).evaluate("""node => node.getBoundingClientRect().bottom
                        <= document.querySelector('#editorStatus').getBoundingClientRect().top + 1"""), selector
                for selector in ("#workspaceFiles", "#sourceEditor .cm-scroller", "#compileOutput"):
                    assert frame.locator(selector).evaluate("""node => {
                        node.scrollTop = 100;
                        return node.clientHeight > 0 && node.scrollTop > 0;
                    }"""), selector
                assert frame.locator("#workspaceFiles button").last.evaluate(
                    "button => button.clientHeight >= button.scrollHeight"
                )
            page.set_viewport_size({"width": 1280, "height": 917})
            output.locator("button").last.click()
            expect(frame.locator(".cm-lineNumbers .cm-activeLineGutter")).to_have_text("1100")
            fold = frame.locator('[aria-controls="compileOutput"]')
            original_height = layout.bounding_box()["height"]
            fold.click()
            expect(fold).to_have_attribute("aria-expanded", "false")
            expect(output).to_be_hidden()
            assert layout.bounding_box()["height"] > original_height
            fold.press("Enter")
            expect(fold).to_have_attribute("aria-expanded", "true")
            expect(output).to_be_visible()
            # A denied clipboard request must select visible text for manual copying.
            output.evaluate("""() => {
                Object.defineProperty(navigator, 'clipboard', {value: undefined});
            }""")
            fold.click()
            frame.locator("#copyCompileLog").click()
            expect(output).to_be_visible()
            assert output.evaluate("() => window.getSelection().toString().includes('test diagnostic')")
            fold.click()
            compile_button.click()
            expect(output.locator("button").first).to_be_visible()
            expect(fold).to_have_attribute("aria-expanded", "true")
            assert output.evaluate("node => node.scrollTop") == 0
        finally:
            browser.close()

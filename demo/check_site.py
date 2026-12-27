"""Exercise the Pages build in a clean browser, locally or via DEMO_URL."""

import json
import os
import unittest
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from threading import Thread

from playwright.sync_api import expect, sync_playwright
from runtime import ROOT, SITE


class Assets(SimpleHTTPRequestHandler):
    def do_GET(self):
        try:
            super().do_GET()
        except (BrokenPipeError, ConnectionResetError):
            # The startup failure test cancels the concurrent runtime downloads.
            pass

    def log_message(self, *args):
        pass


class DemoTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.url = os.getenv("DEMO_URL")
        if not cls.url:
            if not (SITE / "index.html").is_file():
                raise RuntimeError("Build the demo with python demo/build.py first")
            handler = partial(Assets, directory=str(SITE.parent))
            server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
            Thread(target=server.serve_forever, daemon=True).start()
            cls.addClassCleanup(server.server_close)
            cls.addClassCleanup(server.shutdown)
            cls.url = f"http://127.0.0.1:{server.server_port}/site/"
        pw = sync_playwright().start()
        cls.addClassCleanup(pw.stop)
        cls.browser = pw.chromium.launch(channel=os.getenv("BROWSER_CHANNEL"))
        cls.addClassCleanup(cls.browser.close)

    def setUp(self):
        self.page = self.browser.new_page(reduced_motion="reduce")
        self.addCleanup(self.page.context.close)
        self.errors = []
        self.requests = []
        self.page.on("pageerror", lambda e: self.errors.append(str(e)))
        self.page.context.on("request", lambda r: self.requests.append((r.method, r.url)))

    def tearDown(self):
        self.assertEqual(self.errors, [])
        for method, url in self.requests:
            if not url.startswith("blob:"):
                self.assertEqual(method, "GET")
                self.assertTrue(url.startswith(self.url), url)

    def open_demo(self):
        response = self.page.goto(self.url)
        self.assertEqual(response.status, 200)
        expect(self.page.locator("#edit")).to_be_enabled(timeout=60000)
        expect(self.page.locator(".matched dd")).to_have_text("8")

    def download(self, kind):
        self.page.locator("#export").click()
        with self.page.expect_download() as ready:
            self.page.locator(f'[data-format="{kind}"]').click()
        return ready.value.path().read_text(encoding="utf-8")

    def test_browser_exports_match_native_reconciliation(self):
        import sys

        sys.path.insert(0, str(ROOT))
        from rowdelta.compare import reconcile
        from rowdelta.render import html_report

        self.open_demo()
        page = self.page
        reports = []
        report = reconcile(
            ROOT / "examples/fills.csv",
            ROOT / "examples/settlements.csv",
            on_break=lambda item: reports.append(item.record()),
        )
        self.assertEqual(self.download("html"), html_report(report))
        self.assertEqual(json.loads(self.download("json")), report.record())
        self.assertEqual(
            [json.loads(line) for line in self.download("jsonl").splitlines()], reports
        )
        page.locator("#correct").click()
        expect(page.locator(".matched dd")).to_have_text("9")
        edited = json.loads(self.download("json"))
        self.assertEqual(edited["counts"]["breaks"], 4)
        self.assertEqual(edited["cash"]["EUR"]["delta"], "-300.00")
        page.locator("#reset").click()
        expect(page.locator(".matched dd")).to_have_text("8")

    def test_edit_validate_upload_and_recover_offline(self):
        self.open_demo()
        page = self.page
        page.context.set_offline(True)
        page.locator("#edit").click()
        page.locator("#settlements").fill("bad,headers")
        page.locator("#apply").click()
        expect(page.locator("#error")).to_contain_text("missing columns")
        expect(page.locator(".matched dd")).to_have_text("8")
        file = page.locator('input[data-for="settlements"]')
        for data, warning in [(b"\xff", "UTF-8"), (bytes(131073), "128 KiB")]:
            file.set_input_files({"name": "input.csv", "mimeType": "text/csv", "buffer": data})
            expect(page.locator("#error")).to_contain_text(warning)
        for name in ("fills", "settlements"):
            header = (ROOT / f"examples/{name}.csv").read_bytes().splitlines()[0]
            page.locator(f'input[data-for="{name}"]').set_input_files(
                {"name": "empty.csv", "mimeType": "text/csv", "buffer": header}
            )
            expect(page.locator("#" + name)).to_have_value(header.decode())
        page.locator("#apply").click()
        expect(page.locator("#report")).to_contain_text("No orders in either file.")
        self.assertEqual(self.download("jsonl"), "")
        page.locator("#reset").click()
        page.locator("#edit").click()
        fills = page.locator("#fills")
        fills.fill(fills.input_value().replace("EX-1042", "<em>EX-1042</em>"))
        page.locator("#apply").click()
        expect(page.locator("#report")).to_contain_text("<em>EX-1042</em>")
        expect(page.locator("#report em")).to_have_count(0)

    def test_narrow_layout_and_keyboard(self):
        self.open_demo()
        page = self.page
        for width in [320, 375, 768]:
            page.set_viewport_size({"width": width, "height": 770})
            self.assertTrue(page.evaluate("document.documentElement.scrollWidth <= innerWidth"))
            page.locator("#edit").focus()
            page.keyboard.press("Enter")
            expect(page.locator("#editor")).to_be_visible()
            self.assertTrue(page.locator("#editor").evaluate("d => d.scrollWidth <= d.clientWidth"))
            page.keyboard.press("Escape")
            expect(page.locator("#edit")).to_be_focused()

    def test_runtime_failure_keeps_example_readable(self):
        self.page.context.route("**/app.zip", lambda route: route.abort())
        self.page.goto(self.url)
        expect(self.page.locator("#reload")).to_be_visible(timeout=30000)
        expect(self.page.locator("#edit")).to_be_disabled()
        expect(self.page.locator(".matched dd")).to_have_text("8")


if __name__ == "__main__":
    unittest.main(verbosity=2)

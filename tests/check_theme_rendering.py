"""Render the real pages with short/long content and compare background pixels."""
import io
import threading
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from PIL import Image
from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[1]
class QuietHandler(SimpleHTTPRequestHandler):
    def log_message(self, *args):
        pass

server = ThreadingHTTPServer(("127.0.0.1", 0), partial(QuietHandler, directory=str(ROOT / "site")))
threading.Thread(target=server.serve_forever, daemon=True).start()

def edge_pixels(page):
    image = Image.open(io.BytesIO(page.screenshot())).convert("RGB")
    return [image.getpixel((x, y)) for x in (2, image.width - 3)
            for y in (120, image.height // 2, image.height - 12)]

try:
    with sync_playwright() as playwright:
        for engine in (playwright.chromium, playwright.webkit):
            browser = engine.launch()
            for width in (390, 1325):
                page = browser.new_page(viewport={"width": width, "height": 940}, device_scale_factor=1)
                # No credentials or live services. Only the real static HTML and styles.
                page.route("**/*", lambda route: route.abort() if route.request.resource_type == "script" else route.continue_())
                reference = None
                for path in ("", "stickers/", "allstickers/", "admin/", "sounds/"):
                    page.goto(f"http://127.0.0.1:{server.server_port}/{path}")
                    page.evaluate("document.fonts.ready")
                    # Hide content paint while preserving its geometry, so card shadows
                    # and sticky controls do not contaminate background samples.
                    page.add_style_tag(content="body > * { visibility: hidden !important; }")
                    # Keep the same short layout, then emulate an album with hundreds of entries.
                    page.evaluate("document.body.style.setProperty('min-height','940px','important')")
                    original = edge_pixels(page)
                    assert len(set(original)) > 1, (engine.name, width, path, "gradient not visible")
                    if reference is None:
                        reference = original
                    assert original == reference, (engine.name, width, path, "page colours differ", original, reference)
                    page.evaluate("""() => {
                        const spacer = document.createElement('div');
                        spacer.style.height = '12000px';
                        document.body.append(spacer);
                    }""")
                    assert edge_pixels(page) == reference, (engine.name, width, path, "long page changes colours")
                    page.evaluate("window.scrollTo(0, 2000)")
                    scrolled = edge_pixels(page)
                    assert scrolled == reference, (engine.name, width, path, "scroll changes colours", scrolled, reference)
                    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth"), (engine.name, width, path, "overflow")
                page.close()
            browser.close()
    print("Chromium and WebKit: identical background pixels across five pages, two widths, long content and scroll.")
finally:
    server.shutdown()

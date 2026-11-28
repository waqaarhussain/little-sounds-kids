"""Audit the shared background and retired activity entry point."""
import re
from pathlib import Path

root = Path(__file__).resolve().parents[1]
pages = list((root / "site").rglob("*.html"))
for page in pages:
    content = page.read_text()
    assert 'href="/assets/learning-theme.css"' in content, str(page)
theme = (root / "site/assets/learning-theme.css").read_text()
assert "radial-gradient" not in theme
assert "html::before" in theme and "position: fixed" in theme
assert "background: transparent !important" in theme
assert "body::before" in theme and "content: none" in theme
home = (root / "site/index.html").read_text()
assert "number-hunt/" not in home
assert "Number Hunt" not in home
retired = (root / "site/number-hunt/index.html").read_text()
assert 'http-equiv="refresh"' in retired and "url=/" in retired
assert 'data-progress-activity' not in retired
print(f"Shared colour-only background linked on {len(pages)} pages; Number Hunt removed.")

"""Syntax-check the browser code without running a browser or contacting APIs."""
import re
import subprocess
import tempfile
from pathlib import Path

root = Path(__file__).resolve().parents[1]
with tempfile.TemporaryDirectory() as directory:
    for file in (root / "site").rglob("*.js"):
        subprocess.run(["node", "--check", str(file)], check=True)
    for file in (root / "site").rglob("*.html"):
        for index, match in enumerate(re.finditer(r"<script\b([^>]*)>([\s\S]*?)</script>", file.read_text(), re.I)):
            if "src=" in match[1] or not match[2].strip():
                continue
            target = Path(directory) / (file.parent.name + "-" + str(index) + ".js")
            target.write_text(match[2])
            subprocess.run(["node", "--check", str(target)], check=True)
print("Browser script syntax checks passed.")

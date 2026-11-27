#!/usr/bin/env python3
"""Snapshot only deployment configuration, without copying credentials or user data."""
import json
import shutil
import sys
from pathlib import Path

FILES = [
    "/etc/nginx/sites-available/little-sounds",
    "/etc/systemd/system/little-learners-admin-worker.service",
    "/etc/systemd/system/little-sounds.service.d/parent-admin.conf",
    "/etc/systemd/system/little-sounds-sticker-generator.service.d/generation-lock.conf",
    "/etc/systemd/system/little-sounds-book-generator.service.d/generation-lock.conf",
    "/etc/systemd/system/little-sounds-phonics-cache.service.d/generation-lock.conf",
]


def capture(destination):
    destination.mkdir(parents=True, exist_ok=True)
    present = []
    for index, name in enumerate(FILES):
        source = Path(name)
        if source.is_file():
            shutil.copy2(source, destination / str(index))
            present.append(name)
    (destination / "manifest.json").write_text(json.dumps(present))


def restore(destination):
    present = json.loads((destination / "manifest.json").read_text())
    for index, name in enumerate(FILES):
        target = Path(name)
        if name in present:
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(destination / str(index), target)
        else:
            target.unlink(missing_ok=True)


if __name__ == "__main__":
    {"capture": capture, "restore": restore}[sys.argv[1]](Path(sys.argv[2]))

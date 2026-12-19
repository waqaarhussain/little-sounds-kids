"""Consistent Little Learners application snapshots and fresh-server restore."""
import hashlib
import json
import os
import pwd
import re
import shutil
import sqlite3
import tarfile
import tempfile
import time
from contextlib import contextmanager, closing
from pathlib import Path, PurePosixPath
import fcntl
import sys

DB = Path("/var/lib/little-sounds/little-sounds.sqlite3")
ADMIN = DB.parent / "admin/admin.sqlite3"
SETTINGS = Path("/etc/little-sounds.env")
KEY = Path("/root/.config/little-sounds/openai.env")
CATALOG = Path("/root/stickers/catalog")
LEGACY = Path("/root/stickers/openai")
SITE = Path("/var/www/little-sounds")
REVISION = Path("/opt/little-sounds/source-commit")
GENERATION_LOCK = Path("/var/lib/little-sounds-jobs/generation.lock")
SITE_DIRS = ("sticker-images", "generated-books", "phonics-audio", "sticker-generator")
PROFILE_KEYS = ("LITTLE_SOUNDS_PARENT", "LITTLE_SOUNDS_CHILD_1", "LITTLE_SOUNDS_CHILD_2", "LITTLE_SOUNDS_PIN")


def file_hash(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


@contextmanager
def generation_lock():
    print("Waiting for current sticker, book and audio generation to finish...", flush=True)
    with GENERATION_LOCK.open("a") as lock:
        deadline = time.monotonic() + 6 * 3600
        while True:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                if time.monotonic() >= deadline:
                    raise ValueError("Generation remained busy")
                time.sleep(10)
        yield


def check_db(path):
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as db:
        if db.execute("PRAGMA integrity_check").fetchall() != [("ok",)]:
            raise ValueError("SQLite integrity check failed")


def copy_db(source, target):
    if not source.is_file() or source.is_symlink():
        raise ValueError("Missing database")
    with closing(sqlite3.connect(source.as_uri() + "?mode=ro", uri=True, timeout=60)) as original:
        with closing(sqlite3.connect(target, timeout=60)) as copy:
            original.backup(copy, pages=512, sleep=.1)
    check_db(target)


def read_profiles(path):
    profiles = {}
    for line in path.read_text().splitlines():
        key, separator, value = line.partition("=")
        if separator and key in PROFILE_KEYS:
            profiles[key] = value.strip().removeprefix('"').removesuffix('"')
    if set(profiles) != set(PROFILE_KEYS) or not re.fullmatch(r"[0-9]{4}", profiles[PROFILE_KEYS[-1]]):
        raise ValueError("Invalid saved profiles")
    for key in PROFILE_KEYS[:-1]:
        value = profiles[key]
        if not 1 <= len(value) <= 30 or not all(c.isalnum() or c in " .'-" for c in value):
            raise ValueError("Invalid saved profile name")
    return profiles


def add_path(output, source, destination):
    if source.is_symlink():
        raise ValueError("Unexpected symbolic link in application data")
    if source.is_dir():
        output.add(source, arcname=destination, recursive=False)
        for child in sorted(source.iterdir()):
            add_path(output, child, destination + "/" + child.name)
    elif source.is_file():
        output.add(source, arcname=destination, recursive=False)
    else:
        raise ValueError("Unexpected non-regular application file")


def snapshot(archive):
    # Capture live databases through SQLite's online backup; generation is
    # serialized with the existing shared lock until all assets are archived.
    read_profiles(SETTINGS)
    with generation_lock(), tempfile.TemporaryDirectory(dir=archive.parent) as stage:
        stage = Path(stage)
        copy_db(DB, stage / "database.sqlite3")
        if ADMIN.exists():
            copy_db(ADMIN, stage / "admin.sqlite3")
        revision = REVISION.read_text().strip() if REVISION.is_file() else ""
        if not re.fullmatch("[0-9a-f]{40}", revision):
            revision = ""
        (stage / "manifest.json").write_text(json.dumps({"format": 1, "application": "little-learners", "source_commit": revision}))
        with tarfile.open(archive, "w") as output:
            for name in ("manifest.json", "database.sqlite3", "admin.sqlite3"):
                if (stage / name).is_file():
                    add_path(output, stage / name, "snapshot/" + name)
            add_path(output, SETTINGS, "snapshot/settings.env")
            for source, name in [(KEY, "openai.env"), (CATALOG, "catalog"), (LEGACY, "legacy-stickers")]:
                if source.exists():
                    add_path(output, source, "snapshot/" + name)
            for name in SITE_DIRS:
                if (SITE / name).exists():
                    add_path(output, SITE / name, "snapshot/site/" + name)
    archive.chmod(0o600)


def validate(folder):
    record = json.loads((folder / "manifest.json").read_text())
    if record.get("application") != "little-learners" or record.get("format") != 1:
        raise ValueError("Not a Little Learners cloud snapshot")
    read_profiles(folder / "settings.env")
    check_db(folder / "database.sqlite3")
    if (folder / "admin.sqlite3").exists():
        check_db(folder / "admin.sqlite3")
    return folder


def unpack(archive, destination):
    files = {"manifest.json", "database.sqlite3", "admin.sqlite3", "settings.env", "openai.env"}
    with tarfile.open(archive, "r:") as source:
        members = source.getmembers()
        seen = set()
        for item in members:
            parts = PurePosixPath(item.name).parts
            if (not parts or parts[0] != "snapshot" or ".." in parts or item.name.startswith("/")
                    or not (item.isfile() or item.isdir()) or parts in seen):
                raise ValueError("Unsafe backup archive")
            paths = parts[1:]
            allowed = (len(paths) == 1 and paths[0] in files and item.isfile()
                       or paths and paths[0] in {"catalog", "legacy-stickers"}
                       or len(paths) >= 2 and paths[0] == "site" and paths[1] in SITE_DIRS)
            if not allowed:
                raise ValueError("Unexpected backup entry")
            seen.add(parts)
        source.extractall(destination, members=members, filter="data")
    return validate(destination / "snapshot")


def fresh_target():
    if DB.exists() or SETTINGS.exists() or ADMIN.exists() or CATALOG.exists() or (SITE / "generated-books").exists():
        raise ValueError("Little Learners already exists; use a fresh VPS for cloud restore")


def apply(folder):
    # Called by the installer before starting the web service or parent worker.
    validate(folder)
    if DB.exists() or ADMIN.exists():
        raise ValueError("Refusing to overwrite an existing database")
    owner = pwd.getpwnam("www-data")
    DB.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(folder / "database.sqlite3", DB)
    os.chown(DB, owner.pw_uid, owner.pw_gid)
    DB.chmod(0o660)
    if (folder / "admin.sqlite3").exists():
        ADMIN.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(folder / "admin.sqlite3", ADMIN)
        # Previous downloads and transient sessions are not migrated. Do not
        # automatically run an old generation job a second time on a new VPS.
        with closing(sqlite3.connect(ADMIN)) as db, db:
            db.execute("DELETE FROM admin_sessions")
            db.execute("DELETE FROM admin_jobs WHERE command='backup'")
            db.execute("UPDATE admin_jobs SET status='failed',error='Restored from backup; retry if needed' WHERE status IN ('running','queued')")
        os.chown(ADMIN, owner.pw_uid, owner.pw_gid)
        ADMIN.chmod(0o660)
    for name, destination in [("catalog", CATALOG), ("legacy-stickers", LEGACY)] + [
            ("site/" + name, SITE / name) for name in SITE_DIRS]:
        original = folder / name
        if original.is_dir():
            shutil.copytree(original, destination, dirs_exist_ok=True)
    if (folder / "openai.env").is_file():
        KEY.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        KEY.parent.chmod(0o700)
        shutil.copyfile(folder / "openai.env", KEY)
        KEY.chmod(0o600)
    # Files extracted from a root-private archive must have the expected web
    # permissions, but the private catalogue and key stay root-only.
    for root in (CATALOG, LEGACY):
        if root.exists():
            root.chmod(0o700)
            for path in root.rglob("*"):
                path.chmod(0o700 if path.is_dir() else 0o600)
    for name in SITE_DIRS:
        root = SITE / name
        if root.exists():
            root.chmod(0o755)
            for path in root.rglob("*"):
                path.chmod(0o755 if path.is_dir() else 0o644)


if __name__ == "__main__":
    if len(sys.argv) != 3 or sys.argv[1] != "apply" or os.geteuid() != 0:
        raise SystemExit("Run as root: cloud_state.py apply SNAPSHOT")
    apply(Path(sys.argv[2]).resolve())

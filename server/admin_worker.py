#!/usr/bin/env python3
"""Run a fixed set of parent jobs independently of browser requests."""
import fcntl
import grp
import json
import os
import re
import secrets
import sqlite3
import subprocess
import sys
import tempfile
import time
import uuid
from pathlib import Path

import admin_store as store

APP_ROOT = Path("/opt/little-sounds")
AI_PYTHON = "/opt/little-sounds-ai-venv/bin/python"
SITE_ROOT = Path(os.environ.get("LITTLE_SOUNDS_SITE", "/var/www/little-sounds"))
KEY_ROOT = Path("/root/.config/little-sounds")
KEY_FILE = KEY_ROOT / "openai.env"
LOCK_FILE = Path("/var/lib/little-sounds-jobs/generation.lock")
THEMES = {"bluey", "pj-masks", "super-kitties", "paw-patrol", "numberblocks", "alphablocks", "colourblocks"}


def read_saved_key():
    try:
        for line in KEY_FILE.read_text().splitlines():
            if line.startswith("OPENAI_API_KEY="):
                return line.split("=", 1)[1].strip()
    except OSError:
        pass
    return ""


def sync_key():
    if store.KEY_REQUEST.is_file() and not store.KEY_REQUEST.is_symlink():
        value = store.KEY_REQUEST.read_text().strip()
        if not re.fullmatch(r"sk-[A-Za-z0-9_-]{20,512}", value):
            raise ValueError("The pending API key is invalid.")
        KEY_ROOT.mkdir(mode=0o700, parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(mode="w", dir=KEY_ROOT, delete=False) as output:
            temporary = Path(output.name)
            output.write("OPENAI_API_KEY=" + value + "\n")
        temporary.chmod(0o600)
        temporary.replace(KEY_FILE)
        store.KEY_REQUEST.unlink(missing_ok=True)
    return read_saved_key()


def redact(text, key):
    if key:
        text = text.replace(key, "[redacted]")
    return re.sub(r"sk-[A-Za-z0-9_-]{12,}", "[redacted]", text)


def update_job(job_id, **values):
    allowed = {"payload", "status", "started_at", "completed_at", "progress", "label", "error"}
    if not values or not set(values).issubset(allowed):
        raise ValueError("Invalid job update.")
    assignments = ",".join(name + "=?" for name in values)
    with store.database() as connection:
        connection.execute(
            "UPDATE admin_jobs SET " + assignments + " WHERE id=?",
            (*values.values(), job_id),
        )


def job_directory(job_id):
    if str(uuid.UUID(job_id)) != job_id:
        raise ValueError("Invalid job identity.")
    store.JOB_ROOT.mkdir(mode=0o750, parents=True, exist_ok=True)
    directory = store.JOB_ROOT / job_id
    directory.mkdir(mode=0o750, exist_ok=True)
    os.chown(directory, 0, grp.getgrnam("www-data").gr_gid)
    directory.chmod(0o750)
    return directory


def prepare_payload(job):
    payload = json.loads(job["payload"])
    if not isinstance(payload, dict):
        raise ValueError("Invalid job input.")
    command = job["command"]
    if command not in store.COMMANDS:
        raise ValueError("Unsupported parent command.")
    if command == "generate-book":
        topic = payload.get("topic", "")
        if not isinstance(topic, str) or not 3 <= len(topic) <= 1200:
            raise ValueError("A valid story idea is required.")
        if "start_count" not in payload:
            try:
                manifest = json.loads((SITE_ROOT / "generated-books/books.json").read_text())
                payload["start_count"] = len(manifest.get("books", []))
            except (OSError, ValueError):
                payload["start_count"] = 0
            payload["recipe_seed"] = secrets.token_hex(16)
    if command == "generate-stickers":
        theme = payload.get("theme", "all")
        count = payload.get("count", 0)
        if theme not in THEMES | {"all"} or type(count) is not int or not 0 <= count <= 20:
            raise ValueError("Invalid sticker request.")
        if count and "target_serials" not in payload:
            selected = sorted(THEMES) if theme == "all" else [theme]
            database = sqlite3.connect(store.DATA_ROOT / "little-sounds.sqlite3")
            try:
                payload["target_serials"] = {
                    category: database.execute(
                        "SELECT COALESCE(MAX(serial),0) FROM catalog_stickers WHERE category=?",
                        (category,),
                    ).fetchone()[0] + count
                    for category in selected
                }
            finally:
                database.close()
    update_job(job["id"], payload=json.dumps(payload))
    return payload


def run_process(arguments, environment, job_id, log_file, key):
    last_message = ""
    with subprocess.Popen(
        arguments, cwd=APP_ROOT, env=environment,
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
        text=True, encoding="utf-8", errors="replace", bufsize=1,
    ) as process:
        for line in process.stdout:
            safe = redact(line, key)
            log_file.write(safe)
            log_file.flush()
            last_message = safe.strip()[-800:] or last_message
            label = safe.strip()[-350:]
            if label:
                values = {"label": label}
                match = re.search(r"\[(\d+)/(\d+)\]", safe)
                if match and int(match[2]):
                    values["progress"] = min(99, int(match[1]) * 100 // int(match[2]))
                update_job(job_id, **values)
        result = process.wait()
        if result:
            raise RuntimeError(last_message or "Generation stopped. Retry to resume.")


def execute(job, key):
    payload = prepare_payload(job)
    directory = job_directory(job["id"])
    environment = {
        **os.environ, "OPENAI_API_KEY": key, "PYTHONUNBUFFERED": "1",
    }
    command = job["command"]
    if command != "backup" and not key:
        raise RuntimeError("Save an OpenAI API key in Parent Admin first.")
    log_path = directory / "task.log"
    with log_path.open("a", encoding="utf-8") as output:
        log_path.chmod(0o640)
        os.chown(log_path, 0, grp.getgrnam("www-data").gr_gid)
        if command == "backup":
            import sticker_pack
            sticker_pack.create_pack(directory / "backup.tar.gz", include_books=True)
            archive = directory / "backup.tar.gz"
            archive.chmod(0o640)
            os.chown(archive, 0, grp.getgrnam("www-data").gr_gid)
        elif command == "generate-book":
            environment.update(
                BOOK_COUNT="1", BOOK_START_COUNT=str(payload["start_count"]),
                BOOK_RECIPE_SEED=payload["recipe_seed"],
                LITTLE_LEARNERS_BOOK_TOPIC=payload["topic"],
            )
            run_process([AI_PYTHON, str(APP_ROOT / "generate_book.py")], environment, job["id"], output, key)
        elif command == "generate-stickers":
            selected = sorted(THEMES) if payload["theme"] == "all" else [payload["theme"]]
            for category in selected:
                arguments = [AI_PYTHON, str(APP_ROOT / "generate_stickers.py"), "--category", category]
                if payload["count"]:
                    arguments += ["--through-serial", str(payload["target_serials"][category])]
                run_process(arguments, environment, job["id"], output, key)
        elif command == "narrate-books":
            run_process([AI_PYTHON, str(APP_ROOT / "narrate_books.py")], environment, job["id"], output, key)
        elif command == "cache-phonics":
            run_process([AI_PYTHON, str(APP_ROOT / "cache_phonics_audio.py")], environment, job["id"], output, key)


def main():
    if os.geteuid() != 0:
        raise SystemExit("Run this worker using the Little Learners systemd service.")
    os.umask(0o002)
    store.initialise()
    store.JOB_ROOT.mkdir(mode=0o750, parents=True, exist_ok=True)
    os.chown(store.JOB_ROOT, 0, grp.getgrnam("www-data").gr_gid)
    store.JOB_ROOT.chmod(0o750)
    with store.database() as connection:
        connection.execute(
            "UPDATE admin_jobs SET status='queued',label='Resuming after service restart' "
            "WHERE status='running'"
        )
    while True:
        key = ""
        try:
            key = sync_key()
            with store.database() as connection:
                store.set_meta(connection, "worker_last_seen", time.time())
                store.set_meta(connection, "api_key_present", bool(key))
                job = connection.execute(
                    "SELECT * FROM admin_jobs WHERE status='queued' ORDER BY created_at,id LIMIT 1"
                ).fetchone()
                if job:
                    connection.execute(
                        "UPDATE admin_jobs SET status='running',started_at=?,error=NULL,"
                        "label='Waiting for the generation service' WHERE id=? AND status='queued'",
                        (store.timestamp(), job["id"]),
                    )
            if not job:
                time.sleep(2)
                continue
            try:
                with LOCK_FILE.open("a") as lock:
                    fcntl.flock(lock, fcntl.LOCK_EX)
                    update_job(job["id"], label="Running " + job["command"])
                    execute(job, key)
                update_job(
                    job["id"], status="complete", progress=100,
                    label="Complete", completed_at=store.timestamp(), error=None,
                )
            except Exception as error:
                message = redact(str(error), key)[:1000]
                update_job(job["id"], status="failed", label="Task stopped", error=message)
                print("Parent task stopped: " + message, flush=True)
        except Exception as error:
            print("Parent worker will retry: " + redact(str(error), key)[:500], flush=True)
            time.sleep(5)


if __name__ == "__main__":
    main()

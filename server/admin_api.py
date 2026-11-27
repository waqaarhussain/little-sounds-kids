"""PIN-protected parent controls backed by the existing VPS services."""
import hashlib
import hmac
import json
import os
import re
import secrets
import time
import uuid
from pathlib import Path
from urllib.parse import urlsplit

from flask import jsonify, request, send_file

import admin_store as store

COOKIE = "little_learners_admin"
THEMES = {"bluey", "pj-masks", "super-kitties", "paw-patrol", "numberblocks", "alphablocks", "colourblocks"}


def valid_job_id(value):
    try:
        return str(uuid.UUID(value)) == value
    except (ValueError, TypeError, AttributeError):
        return False


def public_job(row):
    complete = row["status"] == "complete"
    result = {
        "id": row["id"],
        "type": row["command"],
        "status": row["status"],
        "done": 100 if complete else row["progress"],
        "total": 100,
        "label": row["label"],
        "error": row["error"],
        "created_at": row["created_at"],
    }
    if complete and row["command"] == "backup":
        result["download_url"] = "/api/admin/backup?job=" + row["id"]
    return result


def register_admin(app, context):
    store.initialise()
    parent = context["PARENT_PROFILE"]
    children = context["CHILD_PROFILES"]
    site_root = context["SITE_ROOT"]
    switch_pin = context["SWITCH_PIN"]
    device_cookie = context["COOKIE_NAME"]

    def current_device():
        with context["database"]() as connection:
            return context["current_device"](connection)

    def is_unlocked():
        device = current_device()
        if not device or device["profile"] != parent:
            return False
        token = request.cookies.get(COOKIE, "")
        with store.database() as connection:
            row = connection.execute(
                "SELECT device_token,expires_at FROM admin_sessions WHERE token=?", (token,)
            ).fetchone()
        return bool(
            row and row["expires_at"] > int(time.time())
            and hmac.compare_digest(row["device_token"], device["token"])
        )

    def secure_cookie():
        return request.is_secure or request.headers.get("X-Forwarded-Proto", "").split(",")[0] == "https"

    def json_body():
        if not request.is_json:
            return None
        body = request.get_json(silent=True)
        return body if isinstance(body, dict) else None

    @app.before_request
    def protect_parent_pin():
        if request.method != "POST" or request.path not in {
            "/api/admin/unlock", "/api/profile/switch", "/api/rewards/bonus",
        }:
            return None
        body = json_body()
        if body is None:
            return jsonify(error="Send a JSON object."), 415
        # Nginx overwrites this header. The API itself listens only on localhost.
        address = request.headers.get("X-Real-IP") or request.remote_addr or "local"
        identity = hashlib.sha256(address.encode()).hexdigest()
        with store.database() as connection:
            attempt = connection.execute(
                "SELECT count,locked_until FROM admin_attempts WHERE identity=?", (identity,)
            ).fetchone()
            if attempt and attempt["locked_until"] > int(time.time()):
                return jsonify(error="Too many PIN attempts. Wait five minutes."), 429
            submitted = str(body.get("pin", ""))
            if not re.fullmatch(r"[0-9]{4}", submitted) or not hmac.compare_digest(submitted, switch_pin):
                count = (attempt["count"] if attempt else 0) + 1
                lock_until = int(time.time()) + 300 if count >= 8 else 0
                connection.execute(
                    "INSERT INTO admin_attempts(identity,count,locked_until) VALUES(?,?,?) "
                    "ON CONFLICT(identity) DO UPDATE SET count=excluded.count,locked_until=excluded.locked_until",
                    (identity, 0 if lock_until else count, lock_until),
                )
                return jsonify(error="That PIN is not correct."), 403
            connection.execute("DELETE FROM admin_attempts WHERE identity=?", (identity,))
        return None

    @app.before_request
    def parent_access():
        if not request.path.startswith("/api/admin/"):
            return None
        if request.method == "POST":
            origin = request.headers.get("Origin")
            if origin:
                remote = urlsplit(origin)
                if remote.netloc != request.host:
                    return jsonify(error="The request origin is invalid."), 403
            if json_body() is None:
                return jsonify(error="Send a JSON object."), 415
        if request.path not in {"/api/admin/status", "/api/admin/unlock"} and not is_unlocked():
            return jsonify(error="Unlock Parent Admin with your existing parent PIN."), 403
        return None

    @app.get("/api/admin/status")
    def parent_status():
        unlocked = is_unlocked()
        with store.database() as connection:
            jobs = connection.execute(
                "SELECT * FROM admin_jobs ORDER BY created_at DESC,id DESC LIMIT 30"
            ).fetchall() if unlocked else []
            key_set = bool(store.KEY_REQUEST.is_file() or store.get_meta(connection, "api_key_present", False))
            last_seen = store.get_meta(connection, "worker_last_seen", 0)
        with context["database"]() as connection:
            stickers = connection.execute("SELECT COUNT(*) FROM catalog_stickers").fetchone()[0]
            albums = connection.execute("SELECT COUNT(*) FROM catalog_rewards").fetchone()[0]
        try:
            books = json.loads((site_root / "generated-books/books.json").read_text()).get("books", [])
        except (OSError, ValueError):
            books = []
        return jsonify(
            setup_required=False, unlocked=unlocked, api_key_set=key_set,
            profiles=[parent, *children], stickers=stickers, album_entries=albums,
            book_count=len(books), backup_ready=True,
            worker_ready=time.time() - last_seen < 30,
            jobs=[public_job(row) for row in jobs],
        )

    @app.post("/api/admin/unlock")
    def unlock_parent():
        body = json_body()
        device = current_device()
        device_token = device["token"] if device else secrets.token_urlsafe(32)
        with context["database"]() as connection:
            if device:
                connection.execute(
                    "UPDATE devices SET profile=?,updated_at=? WHERE token=?",
                    (parent, context["now"](), device_token),
                )
            else:
                connection.execute(
                    "INSERT INTO devices(token,profile,created_at,updated_at) VALUES(?,?,?,?)",
                    (device_token, parent, context["now"](), context["now"]()),
                )
        token = secrets.token_urlsafe(32)
        with store.database() as connection:
            connection.execute("DELETE FROM admin_sessions WHERE expires_at<?", (int(time.time()),))
            connection.execute(
                "INSERT INTO admin_sessions(token,device_token,expires_at) VALUES(?,?,?)",
                (token, device_token, int(time.time()) + 3600),
            )
        response = jsonify(ok=True)
        context["set_device_cookie"](response, device_token)
        response.set_cookie(COOKIE, token, httponly=True, secure=secure_cookie(), samesite="Lax", max_age=3600)
        return response

    @app.post("/api/admin/lock")
    def lock_parent():
        with store.database() as connection:
            connection.execute("DELETE FROM admin_sessions WHERE token=?", (request.cookies.get(COOKIE, ""),))
        response = jsonify(ok=True)
        response.delete_cookie(COOKIE, samesite="Lax")
        return response

    @app.post("/api/admin/key")
    def save_key():
        value = str(json_body().get("key", "")).strip()
        if not re.fullmatch(r"sk-[A-Za-z0-9_-]{20,512}", value):
            return jsonify(error="Enter a complete OpenAI API key."), 400
        store.PRIVATE_ROOT.mkdir(mode=0o700, exist_ok=True)
        temporary = store.PRIVATE_ROOT / ("key-" + secrets.token_hex(12))
        descriptor = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        try:
            with os.fdopen(descriptor, "w") as stream:
                stream.write(value)
            temporary.replace(store.KEY_REQUEST)
        finally:
            temporary.unlink(missing_ok=True)
        return jsonify(ok=True)

    @app.post("/api/admin/jobs")
    def create_parent_job():
        body = json_body()
        command = body.get("command")
        if command not in store.COMMANDS:
            return jsonify(error="Choose a supported parent command."), 400
        payload = {}
        if command != "backup":
            with store.database() as connection:
                available_key = store.KEY_REQUEST.is_file() or store.get_meta(connection, "api_key_present", False)
            if not available_key:
                return jsonify(error="Save your OpenAI API key first."), 400
        if command == "generate-stickers":
            theme = str(body.get("theme", "all"))
            count = body.get("count", 0)
            if theme not in THEMES | {"all"} or type(count) is not int or not 0 <= count <= 20:
                return jsonify(error="Choose a theme and 0 to 20 stickers."), 400
            payload = {"theme": theme, "count": count}
        elif command == "generate-book":
            topic = str(body.get("topic", "")).strip()
            if not 3 <= len(topic) <= 1200:
                return jsonify(error="Describe the story in 3 to 1200 characters."), 400
            payload = {"topic": topic}
        job_id = str(uuid.uuid4())
        with store.database() as connection:
            connection.execute(
                "INSERT INTO admin_jobs(id,command,payload,created_at) VALUES(?,?,?,?)",
                (job_id, command, json.dumps(payload), store.timestamp()),
            )
            row = connection.execute("SELECT * FROM admin_jobs WHERE id=?", (job_id,)).fetchone()
        return jsonify(public_job(row))

    @app.post("/api/admin/step")
    def parent_job_status():
        body = json_body()
        job_id = str(body.get("id", ""))
        if not valid_job_id(job_id):
            return jsonify(error="Task was not found."), 404
        with store.database() as connection:
            row = connection.execute("SELECT * FROM admin_jobs WHERE id=?", (job_id,)).fetchone()
            if not row:
                return jsonify(error="Task was not found."), 404
            if row["status"] == "failed" and body.get("retry") is True:
                connection.execute(
                    "UPDATE admin_jobs SET status='queued',error=NULL,label='Waiting to retry' "
                    "WHERE id=? AND status='failed'", (job_id,)
                )
                row = connection.execute("SELECT * FROM admin_jobs WHERE id=?", (job_id,)).fetchone()
        return jsonify(public_job(row))

    @app.get("/api/admin/backup")
    def download_parent_backup():
        job_id = str(request.args.get("job", ""))
        if not valid_job_id(job_id):
            return jsonify(error="Create a backup from Parent Admin first."), 400
        with store.database() as connection:
            row = connection.execute(
                "SELECT status FROM admin_jobs WHERE id=? AND command='backup'", (job_id,)
            ).fetchone()
        filename = store.JOB_ROOT / job_id / "backup.tar.gz"
        if not row or row["status"] != "complete" or not filename.is_file():
            return jsonify(error="This backup is not ready yet."), 409
        download_name = "little-learners-backup-" + job_id[:8] + ".tar.gz"
        if os.environ.get("LITTLE_LEARNERS_ACCEL_BACKUPS") == "1":
            response = app.response_class()
            response.headers["X-Accel-Redirect"] = "/private-little-learners-backups/" + job_id + "/backup.tar.gz"
            response.headers["Content-Disposition"] = 'attachment; filename="' + download_name + '"'
            response.headers["Content-Type"] = "application/gzip"
            response.headers["Cache-Control"] = "no-store"
            return response
        return send_file(filename, as_attachment=True, download_name=download_name, mimetype="application/gzip")

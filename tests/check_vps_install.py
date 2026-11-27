"""Exercise systemd, nginx, permissions and background jobs on a disposable CI VM."""
import http.cookiejar
import json
import os
import pwd
import re
import shutil
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

if os.geteuid() != 0:
    raise SystemExit("This check requires root on a disposable VM.")
root = Path(__file__).resolve().parents[1]
app = Path("/opt/little-sounds")
app.mkdir(parents=True, exist_ok=True)
for source in (root / "server/app.py", root / "sticker_pack.py"):
    shutil.copy2(source, app / source.name)
site = Path("/var/www/little-sounds")
site.mkdir(parents=True, exist_ok=True)
(site / "generated-books").mkdir(exist_ok=True)
(site / "generated-books/books.json").write_text('{"books":[]}')
owner = pwd.getpwnam("www-data")
data = Path("/var/lib/little-sounds")
data.mkdir(exist_ok=True)
os.chown(data, owner.pw_uid, owner.pw_gid)
Path("/etc/little-sounds.env").write_text(
    'LITTLE_SOUNDS_PARENT="Test Parent"\nLITTLE_SOUNDS_CHILD_1="Ada"\n'
    'LITTLE_SOUNDS_CHILD_2="Eli"\nLITTLE_SOUNDS_PIN="6248"\n'
)
installer = (root / "install.sh").read_text()
nginx = re.search(r"sites-available/little-sounds <<'NGINX'\n([\s\S]*?)\nNGINX", installer)[1]
Path("/etc/nginx/sites-available/little-sounds").write_text(nginx)
Path("/etc/nginx/sites-enabled/default").unlink(missing_ok=True)
enabled = Path("/etc/nginx/sites-enabled/little-sounds")
enabled.unlink(missing_ok=True)
enabled.symlink_to("/etc/nginx/sites-available/little-sounds")
Path("/etc/systemd/system/little-sounds.service").write_text(
    "[Unit]\nDescription=Little Learners CI API\nAfter=network.target\n"
    "[Service]\nUser=www-data\nGroup=www-data\nWorkingDirectory=/opt/little-sounds\n"
    "EnvironmentFile=/etc/little-sounds.env\nExecStart=" + sys.executable +
    " -m gunicorn --workers 2 --bind 127.0.0.1:8787 app:app\n"
    "Restart=on-failure\nProtectSystem=full\nProtectHome=true\n"
    "ReadWritePaths=/var/lib/little-sounds\n"
)
subprocess.run(["systemctl", "restart", "nginx"], check=True)
subprocess.run(["bash", str(root / "setup-admin")], check=True)
subprocess.run(["systemctl", "restart", "little-sounds.service"], check=True)
cookies = http.cookiejar.CookieJar()
client = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(cookies))


def request(path, body=None):
    payload = json.dumps(body).encode() if body is not None else None
    return client.open(urllib.request.Request(
        "http://127.0.0.1" + path, data=payload,
        headers={"Content-Type": "application/json"} if payload else {},
    ), timeout=5)


try:
    for attempt in range(30):
        try:
            with request("/api/health") as response:
                assert json.load(response)["ok"]
            break
        except (OSError, urllib.error.HTTPError):
            time.sleep(1)
    else:
        raise AssertionError("The web service did not start.")
    subprocess.run(["systemctl", "is-active", "--quiet", "little-learners-admin-worker.service"], check=True)
    with request("/api/admin/unlock", {"pin": "6248"}) as response:
        assert json.load(response)["ok"]
    with request("/api/admin/jobs", {"command": "backup"}) as response:
        job = json.load(response)
    for attempt in range(20):
        with request("/api/admin/step", {"id": job["id"]}) as response:
            result = json.load(response)
        if result["status"] == "failed":
            assert "active stickers" in result["error"]
            break
        time.sleep(1)
    else:
        raise AssertionError("The worker did not process the queued backup.")
    # Empty fixture collections cannot be backed up, but the authenticated
    # download path must support a completed worker artifact.
    directory = Path("/var/lib/little-sounds-jobs") / job["id"]
    archive = directory / "backup.tar.gz"
    archive.write_bytes(b"fixture download")
    os.chown(archive, 0, owner.pw_gid)
    archive.chmod(0o640)
    import sqlite3
    with sqlite3.connect(data / "admin/admin.sqlite3") as connection:
        connection.execute("UPDATE admin_jobs SET status='complete' WHERE id=?", (job["id"],))
    with request("/api/admin/backup?job=" + job["id"]) as response:
        assert response.read() == b"fixture download"
    try:
        request("/private-little-learners-backups/" + job["id"] + "/backup.tar.gz")
        raise AssertionError("Private files were accessible directly.")
    except urllib.error.HTTPError as error:
        assert error.code == 404
    print("VPS installation, worker permissions and private nginx downloads passed.")
except Exception:
    subprocess.run(["journalctl", "-u", "little-sounds", "-u", "little-learners-admin-worker", "-n", "100", "--no-pager"])
    raise
finally:
    subprocess.run(["systemctl", "stop", "little-sounds", "little-learners-admin-worker"], check=False)

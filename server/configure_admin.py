#!/usr/bin/env python3
"""Install the Little Learners admin worker on an existing VPS."""
import json
import os
import pwd
import re
import subprocess
from pathlib import Path

import admin_store as store


def unit_path(path):
    return json.dumps(str(path))


def configure():
    if os.geteuid() != 0:
        raise SystemExit("Run setup-admin as root.")
    owner = pwd.getpwnam("www-data")
    for directory, mode in ((store.ADMIN_ROOT, 0o2770), (store.PRIVATE_ROOT, 0o700)):
        directory.mkdir(parents=True, exist_ok=True)
        os.chown(directory, owner.pw_uid, owner.pw_gid)
        directory.chmod(mode)
    store.JOB_ROOT.mkdir(parents=True, exist_ok=True)
    os.chown(store.JOB_ROOT, 0, owner.pw_gid)
    store.JOB_ROOT.chmod(0o750)
    for directory in [
        Path("/root/.config/little-sounds"), Path("/root/stickers/catalog"),
        Path("/var/www/little-sounds/generated-books"),
        Path("/var/www/little-sounds/phonics-audio"),
        Path("/var/www/little-sounds/sticker-images"),
        Path("/var/www/little-sounds/sticker-generator"),
    ]:
        directory.mkdir(parents=True, exist_ok=True)
    store.initialise()
    with store.database() as connection:
        store.set_meta(
            connection, "api_key_present",
            Path("/root/.config/little-sounds/openai.env").is_file(),
        )
    lock = Path("/var/lib/little-sounds-jobs/generation.lock")
    lock.touch(exist_ok=True)
    lock.chmod(0o600)
    writable = [
        store.DATA_ROOT, store.JOB_ROOT,
        Path("/root/.config/little-sounds"), Path("/root/stickers"),
        Path("/var/www/little-sounds/generated-books"),
        Path("/var/www/little-sounds/phonics-audio"),
        Path("/var/www/little-sounds/sticker-images"),
        Path("/var/www/little-sounds/sticker-generator"), lock,
    ]
    worker_unit = """[Unit]
Description=Little Learners parent background jobs
After=network-online.target little-sounds.service
Wants=network-online.target

[Service]
Type=simple
User=root
Group=root
WorkingDirectory=/opt/little-sounds
EnvironmentFile=/etc/little-sounds.env
ExecStart=/usr/bin/python3 /opt/little-sounds/admin_worker.py
Restart=on-failure
RestartSec=3
KillMode=control-group
TimeoutStopSec=30
UMask=0002
Nice=10
NoNewPrivileges=true
PrivateTmp=true
ProtectSystem=strict
ReadWritePaths=__WRITABLE__

[Install]
WantedBy=multi-user.target
""".replace("__WRITABLE__", " ".join(unit_path(path) for path in writable))
    Path("/etc/systemd/system/little-learners-admin-worker.service").write_text(worker_unit)
    web_dropin = Path("/etc/systemd/system/little-sounds.service.d")
    web_dropin.mkdir(parents=True, exist_ok=True)
    (web_dropin / "parent-admin.conf").write_text(
        "[Service]\nEnvironment=LITTLE_LEARNERS_ACCEL_BACKUPS=1\n"
    )
    scripts = {
        "little-sounds-sticker-generator.service": "generate_stickers.py",
        "little-sounds-book-generator.service": "generate_book.py",
        "little-sounds-phonics-cache.service": "cache_phonics_audio.py",
    }
    for service, script in scripts.items():
        if not (Path("/etc/systemd/system") / service).is_file():
            continue
        dropin = Path("/etc/systemd/system") / (service + ".d")
        dropin.mkdir(parents=True, exist_ok=True)
        (dropin / "generation-lock.conf").write_text(
            "[Service]\nExecStart=\nExecStart=/usr/bin/flock "
            "/var/lib/little-sounds-jobs/generation.lock "
            "/opt/little-sounds-ai-venv/bin/python /opt/little-sounds/" + script + "\n"
        )
    config_file = Path("/etc/nginx/sites-available/little-sounds")
    if not config_file.is_file():
        raise RuntimeError("The existing Little Learners nginx configuration is missing.")
    config = config_file.read_text()
    marker = "/private-little-learners-backups/"
    if marker not in config:
        block = (
            "\n    location ^~ " + marker + " {\n"
            "        internal;\n"
            "        alias " + json.dumps(str(store.JOB_ROOT) + "/") + ";\n"
            "        add_header Cache-Control \"no-store\" always;\n"
            "    }\n"
        )
        config, changed = re.subn(r"server\s*\{", lambda match: match[0] + block, config, count=1)
        if changed != 1:
            raise RuntimeError("Could not identify the nginx server block.")
    if "proxy_set_header X-Forwarded-Proto" not in config:
        config = config.replace(
            "proxy_set_header X-Real-IP $remote_addr;",
            "proxy_set_header X-Real-IP $remote_addr;\n        proxy_set_header X-Forwarded-Proto $scheme;",
        )
    old_config = config_file.read_text()
    config_file.write_text(config)
    try:
        subprocess.run(["nginx", "-t"], check=True)
    except Exception:
        config_file.write_text(old_config)
        raise
    subprocess.run(["systemctl", "daemon-reload"], check=True)
    subprocess.run(["systemctl", "enable", "little-learners-admin-worker.service"], check=True)
    subprocess.run(["systemctl", "restart", "little-learners-admin-worker.service"], check=True)
    subprocess.run(["systemctl", "reload", "nginx"], check=True)
    print("Little Learners parent background jobs are installed.")


if __name__ == "__main__":
    configure()

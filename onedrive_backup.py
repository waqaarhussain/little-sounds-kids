"""Encrypted Little Learners OneDrive backups, adapted from the n8n helper."""
import argparse
import base64
import configparser
from contextlib import contextmanager
from datetime import datetime, timezone
import fcntl
import getpass
import json
import os
from pathlib import Path, PurePosixPath
import re
import secrets
import shutil
import sqlite3
import subprocess
import sys
import tarfile
import tempfile
from urllib.parse import urlsplit
from urllib.request import Request

import cloud_state as restore

ROOT = Path(__file__).resolve().parent
PRIVATE = Path('/root/.config/little-learners-cloud')
CONFIG = PRIVATE / 'settings.json'
RCLONE = PRIVATE / 'rclone.conf'
STATE = PRIVATE / 'state.json'
LOCK = PRIVATE / 'cloud.lock'
UNITS = Path('/etc/systemd/system')
REMOTE = 'learners_backup:'
NAMESPACE = 'little-learners-v1'
NAME = re.compile(r'snapshot-[0-9]{8}T[0-9]{12}Z-[0-9a-f]{12}')
CONNECT = 'https://raw.githubusercontent.com/waqaarhussain/onedrive-backup/main/scripts/onedrive-connect.ps1'
SERVICE = '''[Unit]
Description=Encrypted Little Learners OneDrive backup
After=network-online.target little-sounds.service
Wants=network-online.target

[Service]
Type=oneshot
ExecStart=/usr/local/bin/cloud-backup run --scheduled
UMask=0077
TimeoutStartSec=8h
Restart=on-failure
RestartSec=300
'''
TIMER = '''[Unit]
Description=Daily midnight UK Little Learners OneDrive backup

[Timer]
OnCalendar=*-*-* 00:00:00 Europe/London
Persistent=true
AccuracySec=1s
Unit=little-learners-onedrive-backup.service

[Install]
WantedBy=timers.target
'''


class BackupError(ValueError):
    """Only fixed non-secret messages belong in this exception."""


def run(*args, **kwargs):
    options = dict(check=True, text=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=3600)
    options.update(kwargs)
    return subprocess.run(list(map(str, args)), **options)


def private_write(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + '.tmp-' + secrets.token_hex(6))
    fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        with os.fdopen(fd, 'w') as stream:
            stream.write(text)
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)


def read_json(path, default=None):
    return json.loads(path.read_text()) if path.exists() else ({} if default is None else default)


@contextmanager
def cloud_lock():
    LOCK.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    LOCK.parent.chmod(0o700)
    with LOCK.open('a') as stream:
        try:
            fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise BackupError('Another OneDrive backup/setup is already running') from None
        yield


def rc(config, *args, **kwargs):
    return run('rclone', '--config', config, '--log-level', 'ERROR',
               '--retries', '3', '--low-level-retries', '3', *args, **kwargs)


def ensure_rclone():
    if not shutil.which('rclone'):
        print('Installing the Ubuntu rclone package...', flush=True)
        run('apt-get', '-o', 'DPkg::Lock::Timeout=600', 'update', timeout=900)
        run('apt-get', '-o', 'DPkg::Lock::Timeout=600', 'install', '-y', 'rclone', timeout=900)


def graph(token, path):
    # Never follow a redirect carrying the bearer token to another host.
    from urllib.request import HTTPRedirectHandler, build_opener
    class NoRedirect(HTTPRedirectHandler):
        def redirect_request(self, *args, **kwargs):
            return None
    request = Request('https://graph.microsoft.com/v1.0' + path,
                      headers={'Authorization': 'Bearer ' + token['access_token']})
    with build_opener(NoRedirect).open(request, timeout=30) as response:
        return json.load(response)


def folder_target(token, value):
    drive = graph(token, '/me/drive')
    if drive.get('driveType') != 'personal':
        raise BackupError('Sign in with your personal OneDrive account')
    target = {'drive_id': drive['id'], 'drive_type': 'personal'}
    if value.startswith('https://'):
        url = urlsplit(value)
        if url.hostname not in {'1drv.ms', 'onedrive.live.com', 'onedrive.com'} or url.username or url.password:
            raise BackupError('Use a personal OneDrive folder link or a folder path')
        encoded = 'u!' + base64.urlsafe_b64encode(value.encode()).decode().rstrip('=')
        item = graph(token, '/shares/' + encoded + '/driveItem')
        if 'folder' not in item or item.get('parentReference', {}).get('driveId', '').lower() != drive['id'].lower():
            raise BackupError('Choose a folder owned by the signed-in personal OneDrive account')
        target['root_folder_id'] = item['id']
        return target, '', item['name']
    path = PurePosixPath(value.strip('/'))
    if (not value.strip('/') or value.startswith('/') or ':' in value or '\\' in value
            or '..' in path.parts or any(ord(c) < 32 for c in value)):
        raise BackupError('Use a relative folder path inside OneDrive')
    return target, path.as_posix(), path.as_posix()


def write_connection(path, token, target, folder, password):
    # Obscuring protects against accidental display, not theft of this file.
    # The entire connection file is root-private and is not exported in snapshots.
    obscured = run('rclone', 'obscure', '-', input=password + '\n').stdout.strip()
    config = configparser.RawConfigParser()
    config['learners_onedrive'] = {'type': 'onedrive', 'token': json.dumps(token), **target}
    config['learners_backup'] = {'type': 'crypt', 'remote': 'learners_onedrive:' + '/'.join(filter(None, (folder, NAMESPACE))),
                          'password': obscured, 'filename_encryption': 'off', 'directory_name_encryption': 'false'}
    import io
    stream = io.StringIO()
    config.write(stream)
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    path.parent.chmod(0o700)
    private_write(path, stream.getvalue())


def recovery_password(recovering=False):
    if not recovering:
        print('Choose a recovery password. If this folder already contains backups, reuse their original password.')
    while True:
        password = getpass.getpass('Recovery password (hidden): ' if recovering else 'Choose a recovery password (hidden): ')
        if not password or '\n' in password or '\r' in password:
            print('Enter a non-empty password on one line. Your Microsoft sign-in is still available.')
            continue
        if not recovering and getpass.getpass('Repeat recovery password (hidden): ') != password:
            print('Passwords did not match. Try again; your Microsoft sign-in is still available.')
            continue
        return password


def connect(path, recovering=False):
    print('On your Windows PC, open a SEPARATE PowerShell window and run:\n')
    version = re.search(r'[0-9]+\.[0-9]+\.[0-9]+', run('rclone', 'version').stdout).group()
    print("& ([scriptblock]::Create((irm '" + CONNECT + "'))) -RcloneVersion '" + version + "'\n")
    print('Copy using the terminal copy action (often Ctrl+Shift+C), not Ctrl+C, which cancels this command.')
    print('Sign into your personal Microsoft account and approve MFA. The helper copies a connection token.')
    print('Paste that token ONLY into the hidden prompt below, never into chat.')
    raw = getpass.getpass('OneDrive connection token (hidden): ')
    token = json.loads(raw)
    if not all(isinstance(token.get(k), str) and token[k] for k in ('access_token', 'refresh_token')):
        raise BackupError('The copied connection token is incomplete; rerun the Windows helper')
    value = input('OneDrive folder link or path [Backups/Little Learners]: ').strip() or 'Backups/Little Learners'
    target, folder, label = folder_target(token, value)
    password = recovery_password(recovering)
    write_connection(path, token, target, folder, password)
    return {'format': 1, 'enabled': True, 'folder_label': label, 'retention': 30}


def completions(config):
    entries = json.loads(rc(config, 'lsjson', REMOTE, '--files-only').stdout)
    names = [entry['Name'][:-5] for entry in entries
             if entry.get('IsDir') is False and entry['Name'].endswith('.json') and NAME.fullmatch(entry['Name'][:-5])]
    return sorted(names, reverse=True)


def marker(config, name):
    if not NAME.fullmatch(name):
        raise BackupError('Invalid backup identity')
    text = rc(config, 'cat', REMOTE + name + '.json', '--count', '16385').stdout
    if len(text) > 16384:
        raise BackupError('Invalid completed backup metadata')
    value = json.loads(text)
    if (value.get('format') != 1 or value.get('archive') != name + '.tar'
            or not re.fullmatch('[0-9a-f]{64}', value.get('sha256', ''))
            or type(value.get('size')) is not int or value['size'] <= 0):
        raise BackupError('Invalid completed backup metadata')
    return value


def probe(config):
    # Read an existing marker first: a mistaken password must never create a
    # second incompatible encryption key in a folder with real backups.
    rc(config, 'mkdir', REMOTE)
    existing = completions(config)
    if existing:
        marker(config, existing[0])
    name = 'connection-test-' + secrets.token_hex(12)
    payload = secrets.token_hex(32)
    try:
        rc(config, 'rcat', REMOTE + name, input=payload)
        if rc(config, 'cat', REMOTE + name).stdout != payload:
            raise BackupError('OneDrive encryption verification failed')
    finally:
        rc(config, 'deletefile', REMOTE + name)


def install_timer(restore_pending=False):
    (UNITS/'little-learners-onedrive-backup.service').write_text(SERVICE)
    (UNITS/'little-learners-onedrive-backup.timer').write_text(TIMER)
    run('systemctl', 'daemon-reload')
    enabled = read_json(CONFIG).get('enabled', False) and RCLONE.is_file() and not restore_pending
    run('systemctl', 'enable' if enabled else 'disable', '--now', 'little-learners-onedrive-backup.timer')


def download(config, name, directory):
    record = marker(config, name)
    archive = directory/(name + '.tar')
    rc(config, 'copyto', REMOTE + record['archive'], archive)
    if archive.stat().st_size != record['size'] or restore.file_hash(archive) != record['sha256']:
        raise BackupError('Downloaded backup checksum failed; nothing restored')
    return archive


def prune(config, keep):
    if type(keep) is not int or not 2 <= keep <= 365:
        raise BackupError('Retention must keep between 2 and 365 completed backups')
    # Only this application's completed snapshots in its own namespace. Never sync
    # or purge the user's OneDrive folder, and never prune before upload verification.
    for name in completions(config)[keep:]:
        marker(config, name)
        rc(config, 'deletefile', REMOTE + name + '.json')
        rc(config, 'deletefile', REMOTE + name + '.tar')


LOCAL = PRIVATE / 'snapshots'


def backup(config=None, settings=None):
    settings = settings if settings is not None else read_json(CONFIG)
    config = config if config is not None else RCLONE
    if not settings.get('enabled') or not config.is_file():
        raise BackupError('OneDrive backup is not connected/enabled; run cloud-backup setup')
    ensure_rclone()
    LOCAL.mkdir(parents=True, exist_ok=True, mode=0o700)
    LOCAL.chmod(0o700)
    phase = 'checking OneDrive'
    state = read_json(STATE)
    try:
        probe(config)
        phase = 'capturing Little Learners'
        name = 'snapshot-' + datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ') + '-' + secrets.token_hex(6)
        with tempfile.TemporaryDirectory(prefix='.cloud-', dir=LOCAL) as temporary:
            directory = Path(temporary)
            archive = directory / (name + '.tar')
            restore.snapshot(archive)
            record = {'format': 1, 'archive': archive.name, 'sha256': restore.file_hash(archive),
                      'size': archive.stat().st_size, 'created_at': datetime.now(timezone.utc).isoformat()}
            phase = 'uploading encrypted snapshot'
            rc(config, 'copyto', archive, REMOTE + archive.name)
            phase = 'verifying encrypted upload'
            verified = directory / 'verified.tar'
            rc(config, 'copyto', REMOTE + archive.name, verified)
            if verified.stat().st_size != record['size'] or restore.file_hash(verified) != record['sha256']:
                raise BackupError('Cloud upload verification failed')
            rc(config, 'rcat', REMOTE + name + '.json', input=json.dumps(record))
            if marker(config, name) != record:
                raise BackupError('Cloud completion metadata verification failed')
            archive.replace(LOCAL / archive.name)
        owned = sorted(p for p in LOCAL.glob('snapshot-*.tar') if NAME.fullmatch(p.stem))
        for old in owned[:-2]:
            old.unlink()
        state.update(last_success=datetime.now(timezone.utc).isoformat(), latest=name, last_error='')
        private_write(STATE, json.dumps(state, indent=2) + '\n')
        phase = 'retaining dated backups'
        prune(config, settings.get('retention', 30))
        print('Full encrypted backup uploaded and downloaded again to verify it. Latest: ' + name)
        print('Keeping the newest ' + str(settings.get('retention', 30)) + ' completed cloud backups and two automatic local snapshots.')
    except (ValueError, OSError, subprocess.SubprocessError, tarfile.TarError, KeyError, sqlite3.Error):
        state.update(last_attempt=datetime.now(timezone.utc).isoformat(), last_error=phase)
        private_write(STATE, json.dumps(state, indent=2) + '\n')
        raise BackupError('OneDrive backup failed while ' + phase + '. Previous completed backups are kept. Run cloud-backup status; reconnect using setup if needed.') from None


def setup():
    ensure_rclone()
    with tempfile.TemporaryDirectory(prefix='.connect-', dir=PRIVATE) as directory:
        candidate = Path(directory) / 'rclone.conf'
        settings = connect(candidate)
        print('Making and verifying the first full backup now...', flush=True)
        backup(candidate, settings)
        private_write(RCLONE, candidate.read_text())
        private_write(CONFIG, json.dumps(settings, indent=2) + '\n')
    install_timer()
    print('Connected. Backups run daily at midnight UK time. Keep your recovery password outside this VPS.')


def recover():
    if not (ROOT / 'install.sh').is_file():
        raise BackupError('Use the fresh-VPS OneDrive restore command in the GitHub README')
    try:
        restore.fresh_target()
    except ValueError as error:
        raise BackupError(str(error)) from None
    ensure_rclone()
    with tempfile.TemporaryDirectory(prefix='little-learners-restore-') as temporary:
        directory = Path(temporary)
        connection = directory / 'connection/rclone.conf'
        settings = connect(connection, recovering=True)
        names = completions(connection)
        if not names:
            raise BackupError('No completed Little Learners backups found in this folder')
        print('Downloading and verifying latest completed backup: ' + names[0], flush=True)
        archive = download(connection, names[0], directory)
        folder = restore.unpack(archive, directory / 'extracted')
        profiles = restore.read_profiles(folder / 'settings.env')
        print('Restoring the saved profiles, PIN, progress, books, stickers, audio and API key using the current site code.')
        if input('Fresh VPS ready? Type RESTORE to continue: ').strip() != 'RESTORE':
            raise BackupError('Restore cancelled; nothing installed')
        env = {**os.environ, **profiles, 'LITTLE_LEARNERS_CLOUD_RESTORE_DIR': str(folder)}
        run('bash', ROOT / 'install.sh', timeout=7200, env=env, stdout=None, stderr=None)
        private_write(RCLONE, connection.read_text())
        private_write(CONFIG, json.dumps(settings, indent=2) + '\n')
        install_timer()
        print('Restored Little Learners and reconnected daily OneDrive backups.')


def status():
    settings, state = read_json(CONFIG), read_json(STATE)
    print('OneDrive backup: ' + ('ON' if settings.get('enabled') and RCLONE.is_file() else 'OFF / not connected'))
    print('Schedule: daily 00:00 Europe/London; waits for generation to finish')
    print('Folder: ' + settings.get('folder_label', '(not connected)') + '/' + NAMESPACE)
    print('Last verified upload: ' + state.get('last_success', '(none)'))
    print('Last error stage: ' + (state.get('last_error') or '(none)'))
    print('Logs: journalctl -u little-learners-onedrive-backup.service -n 30 --no-pager')


def main():
    if os.geteuid() != 0:
        raise BackupError('Run cloud-backup as root')
    os.umask(0o077)
    parser = argparse.ArgumentParser()
    parser.add_argument('action', choices=('setup', 'run', 'now', 'status', 'disable', 'enable', 'restore', 'reset'))
    parser.add_argument('--scheduled', action='store_true')
    if len(sys.argv) == 1:
        print('OneDrive backups: 1) Setup/connect  2) Back up now  3) Status  4) Disable  5) Clear connection  0) Exit')
        action = {'1':'setup','2':'now','3':'status','4':'disable','5':'reset'}.get(input('Choose action: ').strip())
        if not action:
            return
        sys.argv.append(action)
    args = parser.parse_args()
    if args.action == 'status':
        status()
        return
    with cloud_lock():
        if args.action == 'setup':
            setup()
        elif args.action in ('run', 'now'):
            backup()
        elif args.action == 'restore':
            recover()
        elif args.action == 'reset':
            if (UNITS / 'little-learners-onedrive-backup.timer').exists():
                run('systemctl', 'disable', '--now', 'little-learners-onedrive-backup.timer')
            if (UNITS / 'little-learners-onedrive-backup.service').exists():
                run('systemctl', 'stop', 'little-learners-onedrive-backup.service')
            RCLONE.unlink(missing_ok=True)
            CONFIG.unlink(missing_ok=True)
            print('Connection cleared; local and OneDrive backups retained.')
        else:
            settings = read_json(CONFIG)
            if args.action == 'enable' and not RCLONE.is_file():
                raise BackupError('Run cloud-backup setup first')
            settings['enabled'] = args.action == 'enable'
            private_write(CONFIG, json.dumps(settings, indent=2) + '\n')
            install_timer()
            status()


def cli():
    try:
        main()
    except (KeyboardInterrupt, EOFError):
        print('Cancelled. Existing backups retained.', file=sys.stderr)
        return 130
    except (ValueError, OSError, subprocess.SubprocessError, tarfile.TarError, KeyError, sqlite3.Error) as error:
        print(str(error) if isinstance(error, BackupError) else 'OneDrive operation failed. No credentials printed. Check connection and recovery password.', file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    raise SystemExit(cli())

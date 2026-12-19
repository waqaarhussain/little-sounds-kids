import io
import json
import shutil
import sqlite3
import subprocess
import tarfile
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

import cloud_state as state
import onedrive_backup as cloud


@unittest.skipUnless(shutil.which("rclone"), "rclone not installed")
class CloudBackupTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        root = self.root
        self.paths = dict(DB=root/"live/db.sqlite3", ADMIN=root/"live/admin.sqlite3",
                          SETTINGS=root/"live/settings.env", KEY=root/"live/openai.env",
                          CATALOG=root/"live/catalog", LEGACY=root/"live/legacy",
                          SITE=root/"live/site", REVISION=root/"live/revision",
                          GENERATION_LOCK=root/"live/generation.lock")
        self.paths["DB"].parent.mkdir()
        self.addCleanup(patch.stopall)
        patch.multiple(state, **self.paths).start()
        private = root/"private"
        private.mkdir(mode=0o700)
        patch.multiple(cloud, PRIVATE=private, LOCK=private/"lock", CONFIG=private/"settings.json",
                       RCLONE=private/"rclone.conf", STATE=private/"state.json",
                       LOCAL=private/"snapshots", UNITS=root/"units").start()
        (root/"units").mkdir()
        with closing(sqlite3.connect(state.DB)) as db, db:
            db.execute("PRAGMA journal_mode=WAL")
            db.execute("CREATE TABLE rewards (name TEXT)")
            db.execute("INSERT INTO rewards VALUES ('private-child-record')")
        with closing(sqlite3.connect(state.ADMIN)) as db, db:
            db.executescript("CREATE TABLE admin_sessions (token TEXT); INSERT INTO admin_sessions VALUES ('secret-session');"
                             "CREATE TABLE admin_jobs (command TEXT, status TEXT, error TEXT);"
                             "INSERT INTO admin_jobs VALUES ('backup','complete',NULL),('generate-book','running',NULL);")
        state.SETTINGS.write_text('LITTLE_SOUNDS_PARENT="Parent"\nLITTLE_SOUNDS_CHILD_1="Ada"\nLITTLE_SOUNDS_CHILD_2="Eli"\nLITTLE_SOUNDS_PIN="1234"\n')
        state.KEY.write_text("OPENAI_API_KEY=fixture-private-key\n")
        state.REVISION.write_text("a"*40)
        for path in (state.CATALOG, state.LEGACY, *(state.SITE / name for name in state.SITE_DIRS)):
            path.mkdir(parents=True)
            (path/"fixture.dat").write_text("private-content")
        self.remote = root/"cloud"/cloud.NAMESPACE
        self.remote.mkdir(parents=True)
        password = subprocess.run(["rclone", "obscure", "-"], input="test-recovery-password\n", text=True, check=True, capture_output=True).stdout.strip()
        cloud.RCLONE.write_text("[learners_backup]\ntype = crypt\nremote = "+str(self.remote)+"\npassword = "+password+"\nfilename_encryption = off\ndirectory_name_encryption = false\n")
        cloud.CONFIG.write_text(json.dumps({"enabled": True, "retention": 2}))

    def test_real_encrypted_upload_and_fresh_restore(self):
        cloud.backup()
        names = cloud.completions(cloud.RCLONE)
        self.assertEqual(len(names), 1)
        self.assertEqual(len(list(cloud.LOCAL.glob("*.tar"))), 1)
        for file in self.remote.iterdir():
            self.assertNotIn(b"private", file.read_bytes())
        archive = cloud.download(cloud.RCLONE, names[0], self.root)
        folder = state.unpack(archive, self.root/"unpacked")
        self.assertEqual(state.read_profiles(folder/"settings.env")["LITTLE_SOUNDS_PIN"], "1234")
        with closing(sqlite3.connect(folder/"database.sqlite3")) as db:
            self.assertEqual(db.execute("SELECT name FROM rewards").fetchone(), ("private-child-record",))
        self.assertEqual((folder/"openai.env").read_text(), state.KEY.read_text())
        for name in state.SITE_DIRS:
            self.assertEqual((folder/"site"/name/"fixture.dat").read_text(), "private-content")
        fresh = {name: self.root/"fresh"/path.relative_to(self.root/"live")
                 for name,path in self.paths.items()}
        with patch.multiple(state, **fresh), patch.object(state.os, "chown"):
            state.fresh_target()
            state.apply(folder)
            self.assertEqual(state.KEY.read_text(), "OPENAI_API_KEY=fixture-private-key\n")
            self.assertEqual((state.SITE/"generated-books/fixture.dat").read_text(), "private-content")
            with closing(sqlite3.connect(state.ADMIN)) as db:
                self.assertEqual(db.execute("SELECT count(*) FROM admin_sessions").fetchone(), (0,))
                self.assertEqual(db.execute("SELECT command,status FROM admin_jobs").fetchall(), [("generate-book","failed")])
            with self.assertRaises(ValueError):
                state.fresh_target()

    def test_failed_verification_does_not_publish_marker(self):
        cloud.backup()
        before = cloud.completions(cloud.RCLONE)
        original = cloud.rc
        def fail(config, *args, **kwargs):
            if args[0] == "copyto" and str(args[1]).startswith(cloud.REMOTE):
                Path(args[2]).write_bytes(b"bad")
                return
            return original(config, *args, **kwargs)
        with patch.object(cloud, "rc", side_effect=fail):
            with self.assertRaises(cloud.BackupError):
                cloud.backup()
        self.assertEqual(cloud.completions(cloud.RCLONE), before)
        self.assertEqual(cloud.read_json(cloud.STATE)["last_error"], "verifying encrypted upload")

    def test_retention_keeps_completed_and_unrelated_files(self):
        unrelated = self.remote.parent/"not-this-application.txt"
        unrelated.write_text("unrelated")
        for _ in range(3):
            cloud.backup()
        self.assertEqual(len(cloud.completions(cloud.RCLONE)), 2)
        self.assertEqual(len(list(cloud.LOCAL.glob("*.tar"))), 2)
        self.assertEqual(unrelated.read_text(), "unrelated")

    def test_unsafe_archive_rejected(self):
        archive = self.root/"evil.tar"
        with tarfile.open(archive,"w") as tar:
            member = tarfile.TarInfo("snapshot/../../escape")
            member.size = 1
            tar.addfile(member, io.BytesIO(b"x"))
        with self.assertRaises(ValueError):
            state.unpack(archive, self.root/"bad")
        self.assertFalse((self.root/"escape").exists())

    def test_timer_midnight_uk(self):
        with patch.object(cloud, "run") as run:
            cloud.install_timer()
        timer = (cloud.UNITS/"little-learners-onedrive-backup.timer").read_text()
        self.assertIn("OnCalendar=*-*-* 00:00:00 Europe/London", timer)
        self.assertIn("Persistent=true", timer)
        run.assert_any_call("systemctl", "enable", "--now", "little-learners-onedrive-backup.timer")

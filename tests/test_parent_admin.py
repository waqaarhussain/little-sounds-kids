import importlib
import json
import os
import stat
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


class ParentAdminTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temporary = tempfile.TemporaryDirectory()
        cls.root = Path(cls.temporary.name)
        cls.site = cls.root / "site"
        (cls.site / "generated-books").mkdir(parents=True)
        (cls.site / "generated-books/books.json").write_text('{"books":[]}')
        cls.environment = {
            "LITTLE_SOUNDS_DATA": str(cls.root / "data"),
            "LITTLE_SOUNDS_SITE": str(cls.site),
            "LITTLE_LEARNERS_JOB_ROOT": str(cls.root / "jobs"),
            "LITTLE_SOUNDS_PARENT": "Test Parent",
            "LITTLE_SOUNDS_CHILD_1": "Ada",
            "LITTLE_SOUNDS_CHILD_2": "Eli",
            "LITTLE_SOUNDS_PIN": "6248",
        }
        cls.old_environment = {name: os.environ.get(name) for name in cls.environment}
        os.environ.update(cls.environment)
        sys.path.insert(0, str(ROOT / "server"))
        import admin_store
        importlib.reload(admin_store)
        cls.module = importlib.import_module("app")
        cls.app = cls.module.app
        cls.app.config.update(TESTING=True)
        import admin_store
        cls.store = admin_store
        with cls.module.database() as connection:
            connection.execute(
                "INSERT INTO catalog_stickers(category,serial,image_path,active,staged,created_at,sha256) "
                "VALUES('bluey',1,'/sticker-images/bluey/0001.webp',1,0,?,?)",
                (cls.module.now(), "a" * 64),
            )

    @classmethod
    def tearDownClass(cls):
        cls.temporary.cleanup()
        for name, value in cls.old_environment.items():
            if value is None:
                os.environ.pop(name, None)
            else:
                os.environ[name] = value

    def unlocked_client(self):
        client = self.app.test_client()
        response = client.post("/api/admin/unlock", json={"pin": "6248"})
        self.assertEqual(response.status_code, 200)
        return client

    def test_parent_commands_need_pin(self):
        client = self.app.test_client()
        self.assertEqual(client.post("/api/admin/jobs", json={"command": "backup"}).status_code, 403)
        self.assertEqual(client.post("/api/admin/unlock", json={"pin": "日本語"}).status_code, 403)
        status = client.get("/api/admin/status").get_json()
        self.assertFalse(status["setup_required"])
        self.assertFalse(status["unlocked"])

    def test_backup_queue_and_authenticated_download(self):
        client = self.unlocked_client()
        response = client.post("/api/admin/jobs", json={"command": "backup"})
        self.assertEqual(response.status_code, 200)
        job = response.get_json()
        self.assertEqual(job["status"], "queued")
        self.assertEqual(client.post("/api/admin/step", json={"id": job["id"]}).get_json()["id"], job["id"])
        with self.store.database() as connection:
            connection.execute("UPDATE admin_jobs SET status='complete' WHERE id=?", (job["id"],))
        directory = self.store.JOB_ROOT / job["id"]
        directory.mkdir(parents=True)
        (directory / "backup.tar.gz").write_bytes(b"test backup")
        response = client.get("/api/admin/backup", query_string={"job": job["id"]})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data, b"test backup")
        response.close()
        self.assertEqual(
            client.get("/api/admin/backup", query_string={"job": "../../etc/passwd"}).status_code,
            400,
        )
        self.assertEqual(
            self.app.test_client().get("/api/admin/backup", query_string={"job": job["id"]}).status_code,
            403,
        )

    def test_key_is_private_and_commands_are_allowlisted(self):
        client = self.unlocked_client()
        key = "sk-" + "x" * 32
        response = client.post("/api/admin/key", json={"key": key})
        self.assertEqual(response.status_code, 200)
        self.assertNotIn(key, response.get_data(as_text=True))
        self.assertEqual(stat.S_IMODE(self.store.KEY_REQUEST.stat().st_mode), 0o600)
        self.assertEqual(client.post("/api/admin/jobs", json={"command": "backup; touch /tmp/unsafe"}).status_code, 400)
        self.assertEqual(
            client.post("/api/admin/key", json={"key": key}, headers={"Origin": "https://other.example"}).status_code,
            403,
        )
        self.assertEqual(client.post("/api/profile/switch", json={"profile": "Ada", "pin": "6248"}).status_code, 200)
        self.assertEqual(client.post("/api/admin/jobs", json={"command": "backup"}).status_code, 403)

    def test_different_devices_keep_independent_questions_and_rewards(self):
        first = self.app.test_client()
        second = self.app.test_client()
        for client in (first, second):
            self.assertEqual(client.post("/api/profile/select", json={"profile": "Ada"}).status_code, 200)
        a = first.get("/api/activity/start?activity=count-and-choose").get_json()
        b = second.get("/api/activity/start?activity=count-and-choose").get_json()
        self.assertNotEqual(a["variant"]["plan"], b["variant"]["plan"])
        self.assertEqual(a["profile"], "Ada")
        tokens = []
        for client in (first, second):
            for number in range(1, 21):
                response = client.post("/api/progress/complete", json={
                    "activity": "count-and-choose", "item": "round-" + str(number),
                })
                self.assertEqual(response.status_code, 200, response.get_data(as_text=True))
                if client is first and number == 1:
                    self.assertEqual(
                        second.get("/api/progress?activity=count-and-choose").get_json()["count"], 0
                    )
            result = response.get_json()
            self.assertTrue(result["exercise_completed"])
            tokens.append(result["reward_token"])
        self.assertNotEqual(tokens[0], tokens[1])
        with self.module.database() as connection:
            rows = connection.execute(
                "SELECT token,profile FROM pending_rewards WHERE token IN (?,?)", tokens
            ).fetchall()
        self.assertEqual(len(rows), 2)
        self.assertEqual({row["profile"] for row in rows}, {"Ada"})

    def test_pin_limit_cannot_be_bypassed_by_changing_device_cookie(self):
        with self.store.database() as connection:
            connection.execute("DELETE FROM admin_attempts")
        client = self.app.test_client()
        for number in range(8):
            client.set_cookie(self.module.COOKIE_NAME, "random-" + str(number))
            self.assertEqual(client.post("/api/admin/unlock", json={"pin": "9999"}).status_code, 403)
        client.set_cookie(self.module.COOKIE_NAME, "another-device")
        self.assertEqual(client.post("/api/admin/unlock", json={"pin": "6248"}).status_code, 429)
        self.assertEqual(client.post("/api/profile/switch", json={"profile": "Ada", "pin": "6248"}).status_code, 429)
        with self.store.database() as connection:
            connection.execute("DELETE FROM admin_attempts")

    def test_phonics_library_and_parent_buttons(self):
        sounds = json.loads((ROOT / "site/sounds/sounds.json").read_text())
        self.assertEqual(len({sound["id"] for sound in sounds}), len(sounds))
        self.assertTrue(set("abcdefghijklmnopqrstuvwxyz").issubset({s["letters"] for s in sounds}))
        self.assertTrue({"sh", "ck", "ch", "th", "ng"}.issubset({s["letters"] for s in sounds}))
        html = (ROOT / "site/admin/index.html").read_text()
        self.assertIn('data-command="backup"', html)
        self.assertIn('data-command="cache-phonics"', html)
        self.assertNotIn(".wav", (ROOT / "site/sounds/index.html").read_text())


if __name__ == "__main__":
    unittest.main()

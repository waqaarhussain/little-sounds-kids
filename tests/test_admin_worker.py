"""Check background resume behavior without calling OpenAI."""
import importlib
import io
import json
import sys
import tempfile
import unittest
import uuid
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "server"))
worker = importlib.import_module("admin_worker")
store = worker.store


class BackgroundWorkerTests(unittest.TestCase):
    def test_book_retry_retains_its_original_generation_target(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            with patch.multiple(store, ADMIN_ROOT=root / "admin", PRIVATE_ROOT=root / "admin/private", DATABASE=root / "admin/admin.sqlite3"), patch.object(worker, "SITE_ROOT", root / "site"):
                store.initialise()
                shelf = root / "site/generated-books/books.json"
                shelf.parent.mkdir(parents=True)
                shelf.write_text('{"books":[{},{}]}')
                identity = str(uuid.uuid4())
                with store.database() as connection:
                    connection.execute(
                        "INSERT INTO admin_jobs(id,command,payload,created_at) VALUES(?,?,?,?)",
                        (identity, "generate-book", json.dumps({"topic": "A day in the woods"}), store.timestamp()),
                    )
                    job = connection.execute("SELECT * FROM admin_jobs WHERE id=?", (identity,)).fetchone()
                first = worker.prepare_payload(job)
                self.assertEqual(first["start_count"], 2)
                shelf.write_text('{"books":[{},{},{}]}')
                with store.database() as connection:
                    retry = connection.execute("SELECT * FROM admin_jobs WHERE id=?", (identity,)).fetchone()
                second = worker.prepare_payload(retry)
                self.assertEqual(first, second)

    def test_child_process_output_redacts_keys_and_reports_failure(self):
        with tempfile.TemporaryDirectory() as temporary:
            output = io.StringIO()
            key = "sk-" + "x" * 32
            with patch.object(worker, "APP_ROOT", Path(temporary)), patch.object(worker, "update_job") as update:
                with self.assertRaisesRegex(RuntimeError, "failed"):
                    worker.run_process(
                        [sys.executable, "-c", "print('failed " + key + "');raise SystemExit(1)"],
                        {}, str(uuid.uuid4()), output, key,
                    )
                self.assertNotIn(key, output.getvalue())
                self.assertIn("[redacted]", output.getvalue())
                self.assertTrue(update.called)

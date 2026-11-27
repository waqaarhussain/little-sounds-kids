"""Exercise content backup and restore using tiny fixture files."""
import hashlib
import importlib
import json
import sys
import tarfile
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
pack = importlib.import_module("sticker_pack")


class ContentBackupTests(unittest.TestCase):
    def paths(self, root):
        return {
            "DATABASE": root / "data.sqlite3",
            "PRIVATE_ROOT": root / "private",
            "SITE_ROOT": root / "site",
            "PUBLIC_ROOT": root / "site/sticker-images",
            "BOOKS_ROOT": root / "site/generated-books",
            "TARGET": 1,
        }

    def test_stickers_albums_books_and_phonics_survive_restore(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            archive = root / "content.tar.gz"
            with patch.multiple(pack, **self.paths(root / "source")), patch.object(pack, "configured_children", return_value=("Ada", "Eli")):
                pack.DATABASE.parent.mkdir()
                connection = pack.database()
                pack.ensure_schema(connection)
                for category in pack.THEMES:
                    for serial in range(1, 3 if category == "bluey" else 2):
                        data = (category + str(serial)).encode()
                        checksum = hashlib.sha256(data).hexdigest()
                        private = pack.PRIVATE_ROOT / category / (str(serial).zfill(4) + ".png")
                        public = pack.PUBLIC_ROOT / category / (str(serial).zfill(4) + ".webp")
                        for path in (private, public):
                            path.parent.mkdir(parents=True, exist_ok=True)
                            path.write_bytes(data)
                        connection.execute(
                            "INSERT INTO catalog_stickers(category,serial,image_path,active,staged,created_at,sha256) VALUES(?,?,?,?,?,?,?)",
                            (category, serial, "/sticker-images/" + category + "/" + public.name, int(serial == 1), int(serial == 2), pack.utc_now(), checksum),
                        )
                connection.execute(
                    "INSERT INTO catalog_rewards(profile,position,sticker_id,activity,cycle,earned_at) VALUES('Ada',1,1,'phonics',1,?)", (pack.utc_now(),)
                )
                for device in ("one", "two"):
                    connection.execute(
                        "INSERT INTO activity_variants(profile,activity,attempt,signature,plan_json,completed,created_at) VALUES(?, 'count-and-choose',1,?, '{}',1,?)",
                        ("Ada|device:" + device, hashlib.sha256(device.encode()).hexdigest(), pack.utc_now()),
                    )
                connection.commit()
                connection.close()
                for directory, filename, content in (
                    (pack.BOOKS_ROOT / "sample", "book.json", b'{"title":"Sample"}'),
                    (pack.BOOKS_ROOT / "narration/sample", "spread-1.mp3", b"narration"),
                    (pack.SITE_ROOT / "phonics-audio/sounds", "1.mp3", b"phoneme"),
                ):
                    directory.mkdir(parents=True, exist_ok=True)
                    (directory / filename).write_bytes(content)
                pack.create_pack(archive)
                with tarfile.open(archive) as saved:
                    manifest = json.load(saved.extractfile("manifest.json"))
                self.assertEqual(len(manifest["stickers"]), 8)
                self.assertEqual([v["attempt"] for v in manifest["activity_variants"]], [1, 2])
                self.assertNotIn("Ada", json.dumps(manifest["rewards"]))
            with patch.multiple(pack, **self.paths(root / "restored")), patch.object(pack, "configured_children", return_value=("New Child", "Sibling")):
                pack.DATABASE.parent.mkdir()
                self.assertTrue(pack.restore_pack(archive))
                self.assertEqual((pack.SITE_ROOT / "phonics-audio/sounds/1.mp3").read_bytes(), b"phoneme")
                self.assertEqual((pack.BOOKS_ROOT / "narration/sample/spread-1.mp3").read_bytes(), b"narration")
                with pack.database() as connection:
                    self.assertEqual(connection.execute("SELECT COUNT(*) FROM catalog_stickers").fetchone()[0], 8)
                    self.assertEqual(connection.execute("SELECT COUNT(*) FROM catalog_stickers WHERE staged=1").fetchone()[0], 1)
                    self.assertEqual(connection.execute("SELECT profile FROM catalog_rewards").fetchone()[0], "New Child")

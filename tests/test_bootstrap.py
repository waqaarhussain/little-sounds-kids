"""Test migration bootstrap selection and failure handling without installing a server."""
import io
import json
import os
import shutil
import subprocess
import tarfile
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


class BootstrapTests(unittest.TestCase):
    def run_bootstrap(self, valid=True, install_exit=0):
        with tempfile.TemporaryDirectory() as temporary:
            directory = Path(temporary)
            commands = directory / "bin"
            commands.mkdir()
            (commands / "id").write_text("#!/bin/sh\necho 0\n")
            (commands / "id").chmod(0o755)
            backup = directory / "backup.tar.gz"
            with tarfile.open(backup, "w:gz") as archive:
                content = json.dumps({"format": 6 if valid else 999, "stickers": [{"fixture": True}]}).encode()
                info = tarfile.TarInfo("manifest.json")
                info.size = len(content)
                archive.addfile(info, io.BytesIO(content))
            repository = directory / "repository"
            repository.mkdir()
            (repository / "install.sh").write_text(
                "#!/bin/bash\nset -eu\n"
                'test "$LITTLE_SOUNDS_STICKER_BACKUP_URL" = "file://$EXPECTED_BACKUP"\n'
                'test "$LITTLE_LEARNERS_REQUIRE_BACKUP" = 1\n'
                'test "$LITTLE_SOUNDS_SOURCE_COMMIT" = aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa\n'
                'echo "Fixture installer received local backup"\n'
                'exit "$STUB_INSTALL_EXIT"\n'
            )
            source = directory / "source.tar.gz"
            with tarfile.open(source, "w:gz") as archive:
                archive.add(repository, arcname="source")
            downloader = commands / "curl"
            downloader.write_text(
                "#!/usr/bin/env python3\nimport json,os,shutil,sys\n"
                "args=sys.argv[1:]; output=args[args.index('-o')+1]\n"
                "if any('/branches/main' in arg for arg in args):\n"
                "    open(output,'w').write(json.dumps({'commit':{'sha':'a'*40}}))\n"
                "else:\n"
                "    shutil.copyfile(os.environ['FIXTURE_SOURCE'],output)\n"
            )
            downloader.chmod(0o755)
            environment = {
                **os.environ,
                "PATH": str(commands) + os.pathsep + os.environ["PATH"],
                "LITTLE_LEARNERS_BACKUP": str(backup),
                "EXPECTED_BACKUP": str(backup),
                "FIXTURE_SOURCE": str(source),
                "STUB_INSTALL_EXIT": str(install_exit),
            }
            return subprocess.run(
                ["bash", str(ROOT / "bootstrap.sh")], env=environment,
                capture_output=True, text=True,
            )

    def test_restore_uses_local_backup_and_pinned_source(self):
        result = self.run_bootstrap()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("Fixture installer received local backup", result.stdout)

    def test_invalid_archive_stops_before_installation(self):
        result = self.run_bootstrap(valid=False)
        self.assertNotEqual(result.returncode, 0)
        self.assertNotIn("Fixture installer", result.stdout)

    def test_installer_failure_is_not_reported_as_success(self):
        result = self.run_bootstrap(install_exit=7)
        self.assertEqual(result.returncode, 7)
        self.assertNotIn("installation and content restore finished", result.stdout)

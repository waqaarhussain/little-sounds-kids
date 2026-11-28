"""Validate the bundled recordings and female whole-word playback."""
import array
import hashlib
import json
import shutil
import subprocess
import sys
import tarfile
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import install_phonics


class RecordedPhonicsTests(unittest.TestCase):
    def test_all_cards_install_and_replace_old_generated_clips(self):
        sounds = json.loads((ROOT / "site/sounds/sounds.json").read_text())
        with tempfile.TemporaryDirectory() as temporary:
            destination = Path(temporary)
            (destination / "5.mp3").write_bytes(b"old generated eff")
            self.assertEqual(install_phonics.install_all(destination=destination), 52)
            self.assertEqual(install_phonics.install_all(destination=destination), 0)
            for sound in sounds:
                self.assertFalse(install_phonics.install_sound(sound, destination))
                self.assertTrue((destination / (str(sound["id"]) + ".mp3")).is_file())
            self.assertEqual((destination / "2.mp3").read_bytes(), (destination / "30.mp3").read_bytes())
            self.assertNotEqual((destination / "28.mp3").read_bytes(), (destination / "29.mp3").read_bytes())
            self.assertNotEqual((destination / "38.mp3").read_bytes(), (destination / "39.mp3").read_bytes())
            self.assertIn("Debbie Dann", (destination / "CREDITS.txt").read_text())

    def test_word_button_uses_cached_audio_not_device_speech(self):
        html = (ROOT / "site/sounds/index.html").read_text()
        self.assertNotIn("speechSynthesis", html)
        self.assertNotIn("SpeechSynthesisUtterance", html)
        self.assertIn("/phonics-audio/blends/", html)
        self.assertNotIn("/phonics-audio/words/", html)
        self.assertIn("recorded-uk-v1", html)
        generator = (ROOT / "cache_phonics_audio.py").read_text()
        self.assertIn('TTS_VOICE = os.environ.get("LITTLE_SOUNDS_TTS_VOICE", "marin")', generator)
        self.assertIn("feminine-sounding British English", generator)

    @unittest.skipUnless(shutil.which("ffmpeg"), "ffmpeg needed")
    def test_recorded_f_is_fricative_without_the_voiced_vowel_in_eff(self):
        with tempfile.TemporaryDirectory() as temporary:
            filename = Path(temporary) / "f.mp3"
            with tarfile.open(install_phonics.ARCHIVE, "r:gz") as archive:
                filename.write_bytes(archive.extractfile("5.mp3").read())
            pcm = subprocess.check_output([
                "ffmpeg", "-v", "error", "-i", str(filename),
                "-ac", "1", "-ar", "16000", "-f", "s16le", "-",
            ])
            samples = array.array("h", pcm)
            measured = 0
            for start in range(0, len(samples) - 800, 400):
                frame = [value / 32768 for value in samples[start:start+800]]
                mean = sum(frame) / len(frame)
                frame = [value - mean for value in frame]
                energy = sum(value * value for value in frame)
                if energy < 0.001:
                    continue
                # A spoken vowel in "eff" produces a strong periodic segment.
                periodicity = max(
                    sum(frame[index] * frame[index+lag] for index in range(800-lag)) / energy
                    for lag in range(45, 180)
                )
                self.assertLess(periodicity, .5, "The f clip contains a voiced vowel-like section")
                measured += 1
            self.assertGreater(measured, 2)


class RecordedBlendTests(unittest.TestCase):
    @unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "ffmpeg needed")
    def test_every_blend_is_rendered_from_its_recorded_phonemes(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            sounds = root / "sounds"
            install_phonics.install_all(destination=sounds)
            for word in install_phonics.BLENDS:
                filename = root / "blends" / (word + ".mp3")
                self.assertGreater(filename.stat().st_size, 1024)
                decoded = subprocess.run(
                    ["ffmpeg", "-v", "error", "-xerror", "-i", str(filename), "-f", "null", "-"],
                    capture_output=True,
                )
                self.assertEqual(decoded.returncode, 0, word)
            with tarfile.open(install_phonics.ARCHIVE, "r:gz") as archive:
                entries = install_phonics.read_manifest(archive)
            self.assertEqual(install_phonics.build_blends(entries, sounds), 0)
            self.assertEqual(install_phonics.BLENDS["coin"], ("c", "oi", "n"))
            self.assertEqual(install_phonics.BLENDS["fish"], ("f", "i", "sh"))

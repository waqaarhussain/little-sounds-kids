"""Check phonics request contents and real ffmpeg processing without API calls."""
import importlib.util
import json
import shutil
import subprocess
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
fake_openai = types.ModuleType("openai")
for name in ("APIConnectionError", "APIStatusError", "APITimeoutError", "RateLimitError"):
    setattr(fake_openai, name, type(name, (Exception,), {}))
fake_openai.OpenAI = object
spec = importlib.util.spec_from_file_location("phonics_generator_under_test", ROOT / "cache_phonics_audio.py")
generator = importlib.util.module_from_spec(spec)
with patch.dict(sys.modules, {"openai": fake_openai}):
    spec.loader.exec_module(generator)


class PhonicsAudioTests(unittest.TestCase):
    def test_only_phoneme_is_spoken_and_context_is_in_instructions(self):
        sounds = json.loads((ROOT / "site/sounds/sounds.json").read_text())
        with patch.object(generator, "create_clip", return_value=False) as create:
            for sound in sounds:
                generator.create_sound(object(), sound, 1, len(sounds))
                arguments = create.call_args.kwargs
                self.assertEqual(arguments["input_text"], sound["ipa"])
                self.assertNotIn("The isolated British", arguments["input_text"])
                self.assertIn(sound["word"], arguments["instructions"])
                self.assertIsNone(arguments["max_duration"])
                self.assertTrue(arguments["reject_long_audio"])
                self.assertEqual(arguments["cache_version"], "pure-sounds-uk-v2")

    @unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "ffmpeg tools needed")
    def test_long_utterance_is_rejected_without_overwriting_saved_clip(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            source = root / "source.mp3"
            subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "sine=frequency=440:duration=4", str(source)], check=True)
            destination = root / "1.mp3"
            destination.write_bytes(b"existing clip")
            client, response = self.client(source)
            with patch.object(generator, "SOUND_AUDIO_ROOT", root):
                with self.assertRaisesRegex(ValueError, "rejected, not cut short"):
                    generator.create_sound(client, {"id": 1, "ipa": "b", "letters": "b", "word": "bat"}, 1, 1)
            self.assertEqual(destination.read_bytes(), b"existing clip")
            self.assertEqual(response.request["input"], "b")
            self.assertFalse((root / ".1.raw.mp3").exists())

    @unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "ffmpeg tools needed")
    def test_short_audio_is_published_then_reused_from_cache(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            source = root / "source.mp3"
            subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "sine=frequency=440:duration=0.6", str(source)], check=True)
            client, response = self.client(source)
            sound = {"id": 1, "ipa": "b", "letters": "b", "word": "bat"}
            with patch.object(generator, "SOUND_AUDIO_ROOT", root):
                self.assertTrue(generator.create_sound(client, sound, 1, 1))
                self.assertGreater((root / "1.mp3").stat().st_size, 1024)
                self.assertLess(generator.validate_sound_duration(root / "1.mp3"), 1)
                self.assertFalse(generator.create_sound(client, sound, 1, 1))
            self.assertEqual(response.calls, 1)

    def client(self, source):
        class Response:
            calls = 0
            def create(self, **arguments):
                self.request = arguments
                self.calls += 1
                return self
            def __enter__(self): return self
            def __exit__(self, *arguments): return False
            def stream_to_file(self, destination): shutil.copyfile(source, destination)
        response = Response()
        return types.SimpleNamespace(audio=types.SimpleNamespace(speech=types.SimpleNamespace(with_streaming_response=response))), response

"""Exercise word-audio rejection, repair, transcription and cache reuse."""
import array
import importlib.util
import json
import math
import shutil
import sys
import tempfile
import types
import unittest
import wave
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
fake_openai = types.ModuleType("openai")
for name in ("APIConnectionError", "APIStatusError", "APITimeoutError", "RateLimitError"):
    setattr(fake_openai, name, type(name, (Exception,), {}))
fake_openai.OpenAI = object
spec = importlib.util.spec_from_file_location("word_audio_under_test", ROOT / "cache_phonics_audio.py")
audio = importlib.util.module_from_spec(spec)
with patch.dict(sys.modules, {"openai": fake_openai}):
    spec.loader.exec_module(audio)


@unittest.skipUnless(shutil.which("ffmpeg"), "ffmpeg needed")
class WordAudioTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name)
        self.good = self.fixture("good", .8)
        self.pop = self.fixture("pop", .8, pop=True)

    def tearDown(self):
        self.temporary.cleanup()

    def fixture(self, name, duration, pop=False, silent=False, clipped=False):
        filename = self.root / (name + ".wav")
        samples = []
        for index in range(int(16000 * duration)):
            value = 0 if silent else .2 * math.sin(2 * math.pi * 220 * index / 16000)
            if pop:
                value = .8 if 500 <= index < 520 else 0
            if clipped:
                value = 1 if index % 2 else -1
            samples.append(int(value * 32767))
        with wave.open(str(filename), "wb") as output:
            output.setnchannels(1); output.setsampwidth(2); output.setframerate(16000)
            output.writeframes(array.array("h", samples).tobytes())
        return filename

    def client(self, sources, heard="ant"):
        calls = []
        checks = []
        class Speech:
            def create(inner, **arguments):
                calls.append(arguments)
                inner.source = sources[min(len(calls) - 1, len(sources) - 1)]
                return inner
            def __enter__(inner): return inner
            def __exit__(inner, *arguments): return False
            def stream_to_file(inner, destination): shutil.copyfile(inner.source, destination)
        def transcribe(**arguments):
            checks.append({name: value for name, value in arguments.items() if name != "file"})
            checks[-1]["upload_name"] = arguments["file"][0]
            return types.SimpleNamespace(text=heard)
        speech = Speech()
        client = types.SimpleNamespace(audio=types.SimpleNamespace(
            speech=types.SimpleNamespace(with_streaming_response=speech),
            transcriptions=types.SimpleNamespace(create=transcribe),
        ))
        return client, calls, checks

    def test_rejects_pop_silence_tiny_and_clipped_audio(self):
        for filename in (
            self.pop, self.fixture("silence", .8, silent=True),
            self.fixture("tiny", .1), self.fixture("clipped", .8, clipped=True),
        ):
            with self.subTest(filename=filename.name), self.assertRaises(audio.WordAudioError):
                audio.inspect_word_audio(filename)
        self.assertGreater(audio.inspect_word_audio(self.good)["audible_seconds"], .5)
        with self.assertRaises(audio.WordAudioError):
            audio.inspect_word_audio(self.fixture("old-cutoff", 3.5), legacy=True)

    def test_bad_generation_is_retried_before_publication_and_cached_after_success(self):
        client, calls, checks = self.client([self.pop, self.good])
        with patch.object(audio, "WORD_AUDIO_ROOT", self.root / "published"):
            self.assertTrue(audio.create_word(client, "ant", 1, 1))
            self.assertFalse(audio.create_word(client, "ant", 1, 1))
        self.assertEqual(len(calls), 2)
        self.assertEqual(len(checks), 1, "A pop is rejected before spending a transcription call")
        self.assertEqual(calls[1]["voice"], audio.TTS_VOICE)
        self.assertNotIn("prompt", checks[0], "Do not bias recognition with the expected word")
        self.assertEqual(checks[0]["upload_name"], "word-audio.mp3")
        details = json.loads((self.root / "published/ant.sha256").read_text().splitlines()[1])
        self.assertEqual(details["transcript"], "ant")
        self.assertEqual(details["version"], audio.WORD_QA_VERSION)

    def test_wrong_spoken_word_is_never_published_and_previous_file_is_kept(self):
        destination = self.root / "published"
        destination.mkdir()
        original = destination / "ant.mp3"
        original.write_bytes(b"previous file" * 200)
        client, calls, checks = self.client([self.good], heard="elephant")
        with patch.object(audio, "WORD_AUDIO_ROOT", destination):
            with self.assertRaises(audio.WordAudioError):
                audio.create_word(client, "ant", 1, 1)
        self.assertEqual(original.read_bytes(), b"previous file" * 200)
        self.assertEqual(len(calls), 2)
        self.assertFalse((destination / "ant.sha256").exists())

    def test_valid_old_audio_is_checked_without_generating_it_again(self):
        destination = self.root / "published"
        destination.mkdir()
        shutil.copyfile(self.good, destination / "ant.mp3")
        (destination / "ant.sha256").write_text(audio.signature("ant", audio.WORD_INSTRUCTIONS, "object-words-uk-marin-v4"))
        client, calls, checks = self.client([self.good])
        with patch.object(audio, "WORD_AUDIO_ROOT", destination):
            self.assertFalse(audio.create_word(client, "ant", 1, 1))
        self.assertEqual(len(calls), 0)
        self.assertEqual(len(checks), 1)

    def test_recognises_homophones_and_british_spelling_variants(self):
        client, calls, checks = self.client([], heard="Bare.")
        self.assertEqual(audio.check_spoken_word(client, self.good, "bear"), "Bare.")
        self.assertEqual(audio.normalised_word("airplane"), audio.normalised_word("aeroplane"))

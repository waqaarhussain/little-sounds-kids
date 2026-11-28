"""Check that only a book's ending needs rebuilding and closes in one voice."""
import importlib.util
import json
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
spec = importlib.util.spec_from_file_location("narration_under_test", ROOT / "narrate_books.py")
narration = importlib.util.module_from_spec(spec)
with patch.dict(sys.modules, {"openai": fake_openai}):
    spec.loader.exec_module(narration)


class CombinedEndingTests(unittest.TestCase):
    def book(self):
        pages = []
        for number in range(1, 9):
            pages.extend([
                {"type": "image", "src": "picture.webp"},
                {"type": "end" if number == 8 else "text", "text": "Page " + str(number) + ".", "title": "The End" if number == 8 else "Heading"},
            ])
        return {"slug": "sample-book", "title": "Sample book", "pages": pages}

    def test_final_words_are_included_only_in_the_last_spread(self):
        texts = narration.spread_texts(self.book())
        self.assertEqual(texts[:7], ["Page " + str(number) + "." for number in range(1, 8)])
        self.assertEqual(texts[7], "Page 8. The End.")
        self.assertEqual(texts[7].count("The End"), 1)

    def test_existing_pages_are_reused_and_only_final_clip_is_generated(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            book = self.book()
            shelf = root / "books.json"
            shelf.write_text(json.dumps({"books": [book]}))
            folder = root / "narration/sample-book"
            folder.mkdir(parents=True)
            # Seed the previous version's valid clips, including its old ending.
            for number in range(1, 9):
                (folder / ("spread-" + str(number) + ".mp3")).write_bytes(b"old clip" * 300)
                (folder / ("spread-" + str(number) + ".sha256")).write_text(narration.audio_signature("Page " + str(number) + "."))
            calls = []
            class Response:
                def create(self, **arguments):
                    calls.append(arguments)
                    return self
                def __enter__(self): return self
                def __exit__(self, *arguments): return False
                def stream_to_file(self, destination): destination.write_bytes(b"new audio" * 300)
            response = Response()
            client = types.SimpleNamespace(audio=types.SimpleNamespace(speech=types.SimpleNamespace(with_streaming_response=response)))
            def normalise(arguments, **kwargs):
                Path(arguments[-1]).write_bytes(b"normalised audio" * 300)
            with patch.multiple(narration, BOOK_ROOT=root, NARRATION_ROOT=root / "narration", MANIFEST=shelf), patch.object(narration.subprocess, "run", side_effect=normalise):
                self.assertEqual(narration.narrate_book(client, book), 1)
                self.assertEqual(narration.narrate_book(client, book), 0)
            self.assertEqual(len(calls), 1)
            self.assertEqual(calls[0]["voice"], narration.TTS_VOICE)
            self.assertEqual(calls[0]["input"], "Page 8. The End.")
            for number in range(1, 8):
                self.assertEqual((folder / ("spread-" + str(number) + ".mp3")).read_bytes(), b"old clip" * 300)
            self.assertTrue(book["combined_ending"])
            self.assertTrue(json.loads(shelf.read_text())["books"][0]["combined_ending"])
            self.assertEqual(json.loads((root / "sample-book/book.json").read_text())["narration_revision"], "combined-ending-v2")
            self.assertFalse((folder / "spread-8-end.mp3").exists())

    def test_failed_ending_does_not_publish_the_combined_flag(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            book = self.book()
            shelf = root / "books.json"
            shelf.write_text(json.dumps({"books": [book]}))
            def generate(client, destination, filename, text, label):
                if filename == "spread-8":
                    raise RuntimeError("Generation failed")
                return 0
            with patch.multiple(narration, BOOK_ROOT=root, NARRATION_ROOT=root / "narration", MANIFEST=shelf), patch.object(narration, "create_cached_audio", side_effect=generate):
                with self.assertRaisesRegex(RuntimeError, "Generation failed"):
                    narration.narrate_book(object(), book)
            self.assertNotIn("combined_ending", book)
            self.assertNotIn("combined_ending", json.loads(shelf.read_text())["books"][0])

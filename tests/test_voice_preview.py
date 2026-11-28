import base64
import importlib.util
import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("voice_preview", ROOT / "preview_ai_phonics.py")
preview = importlib.util.module_from_spec(spec)
spec.loader.exec_module(preview)


class VoicePreviewTests(unittest.TestCase):
    def socket(self, status="completed", audio=b"\\0" * 24000):
        class Socket:
            def __init__(self):
                self.sent = []
                self.events = [
                    {"type":"session.created"}, {"type":"session.updated"},
                    {"type":"response.output_audio.delta", "delta":base64.b64encode(audio).decode()},
                    {"type":"response.done", "response":{"status":status}},
                ]
            def send(self, message): self.sent.append(json.loads(message))
            def recv(self, **kwargs): return json.dumps(self.events.pop(0))
            def __enter__(self): return self
            def __exit__(self, *args): pass
        return Socket()

    def test_sends_audio_reference_and_uses_marin_without_publishing_live_audio(self):
        socket = self.socket()
        sample = preview.generate_pcm("test-key", {"letters":"f","ipa":"f","word":"fish"}, b"reference", connector=lambda *a,**kw: socket)
        self.assertTrue(sample)
        session = socket.sent[0]["session"]
        self.assertEqual(session["audio"]["output"]["voice"], "marin")
        self.assertIsNone(session["audio"]["input"]["turn_detection"])
        reference = socket.sent[1]["item"]["content"][0]
        self.assertEqual(base64.b64decode(reference["audio"]), b"reference")
        self.assertIn("voice-preview", str(preview.OUTPUT))
        self.assertNotEqual(preview.OUTPUT.name, "sounds")

    def test_incomplete_output_is_not_accepted(self):
        socket = self.socket(status="incomplete")
        with self.assertRaisesRegex(RuntimeError, "cut-off"):
            preview.generate_pcm("test-key", {"letters":"b","ipa":"b","word":"bat"}, b"reference", connector=lambda *a,**kw: socket)

    def test_empty_output_is_not_accepted(self):
        socket = self.socket(audio=b"")
        with self.assertRaisesRegex(RuntimeError, "empty"):
            preview.generate_pcm("test-key", {"letters":"b","ipa":"b","word":"bat"}, b"reference", connector=lambda *a,**kw: socket)

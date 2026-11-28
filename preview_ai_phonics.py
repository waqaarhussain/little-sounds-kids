#!/usr/bin/env python3
"""Generate a small, separate Marin phonics comparison. Never replace live sounds."""
import base64
import html
import json
import os
import re
import subprocess
import tempfile
from pathlib import Path
from urllib.parse import quote

SITE_ROOT = Path("/var/www/little-sounds")
OUTPUT = SITE_ROOT / "phonics-audio/voice-preview"
MODEL = os.environ.get("LITTLE_LEARNERS_PHONICS_PREVIEW_MODEL", "gpt-realtime-2.1-mini")
VOICE = "marin"
TARGETS = ("f", "sh", "m", "b")


def instructions(sound):
    return (
        "Reproduce the one isolated UK English school phoneme in the supplied audio. "
        "Use your configured Marin voice, not the recording speaker's identity. "
        "Match the phoneme itself exactly. Make only that phoneme once. "
        "Do not speak a letter name, word, introduction, instruction or explanation. "
        "Do not append an uh vowel to consonants. Keep stop consonants short. "
        f"The target is /{sound['ipa']}/, the sound represented by {sound['letters']} "
        f"in British English {sound['word']}. Do not say that example word."
    )


def generate_pcm(key, sound, reference_pcm, connector=None):
    if connector is None:
        from websockets.sync.client import connect
        connector = connect
    with connector(
        "wss://api.openai.com/v1/realtime?model=" + quote(MODEL, safe=""),
        additional_headers={"Authorization": "Bearer " + key},
        open_timeout=30, close_timeout=5, max_size=4 * 1024 * 1024,
    ) as socket:
        socket.send(json.dumps({
            "type": "session.update",
            "session": {
                "type": "realtime",
                "instructions": instructions(sound),
                "output_modalities": ["audio"],
                "audio": {
                    "input": {"format": {"type": "audio/pcm", "rate": 24000}, "turn_detection": None},
                    "output": {"format": {"type": "audio/pcm", "rate": 24000}, "voice": VOICE},
                },
            },
        }))
        for _ in range(100):
            event = json.loads(socket.recv(timeout=60))
            if event["type"] == "error":
                raise RuntimeError(event.get("error", {}).get("message", "Realtime setup failed"))
            if event["type"] == "session.updated":
                break
        else:
            raise RuntimeError("Realtime did not confirm its settings.")
        socket.send(json.dumps({
            "type": "conversation.item.create",
            "item": {"type": "message", "role": "user", "content": [
                {"type": "input_audio", "audio": base64.b64encode(reference_pcm).decode()},
            ]},
        }))
        socket.send(json.dumps({
            "type": "response.create",
            "response": {"output_modalities": ["audio"], "max_output_tokens": 256},
        }))
        parts = []
        for _ in range(500):
            event = json.loads(socket.recv(timeout=60))
            kind = event["type"]
            if kind == "error":
                raise RuntimeError(event.get("error", {}).get("message", "Realtime generation failed"))
            if kind == "response.output_audio.delta":
                parts.append(base64.b64decode(event["delta"], validate=True))
                if sum(map(len, parts)) > 3 * 24000 * 2:
                    raise RuntimeError("The output was too long for an isolated phoneme.")
            if kind == "response.done":
                if event.get("response", {}).get("status") != "completed":
                    raise RuntimeError("Generation did not complete. A cut-off result was not saved.")
                pcm = b"".join(parts)
                duration = len(pcm) / (24000 * 2)
                if len(pcm) % 2 or not .06 <= duration <= 3:
                    raise RuntimeError("The output was empty, incomplete or too long.")
                return pcm
        raise RuntimeError("Realtime did not finish the sample.")


def make_sample(key, sound):
    reference = SITE_ROOT / "phonics-audio/sounds" / (str(sound["id"]) + ".mp3")
    if not reference.is_file():
        raise RuntimeError("Run update-live first to install the reference phonics.")
    reference_pcm = subprocess.check_output([
        "ffmpeg", "-v", "error", "-i", str(reference),
        "-af", "adelay=150:all=1,apad=pad_dur=0.15",
        "-ac", "1", "-ar", "24000", "-f", "s16le", "-",
    ])
    pcm = generate_pcm(key, sound, reference_pcm)
    with tempfile.TemporaryDirectory() as temporary:
        raw = Path(temporary) / "sound.pcm"
        rendered = Path(temporary) / "sample.mp3"
        raw.write_bytes(pcm)
        subprocess.run([
            "ffmpeg", "-v", "error", "-y", "-f", "s16le", "-ar", "24000",
            "-ac", "1", "-i", str(raw),
            "-af", "adelay=80:all=1,apad=pad_dur=0.12,loudnorm=I=-18:TP=-2:LRA=7",
            "-ar", "44100", "-codec:a", "libmp3lame", "-b:a", "128k", str(rendered),
        ], check=True)
        filename = OUTPUT / (sound["letters"] + "-ai.mp3")
        filename.write_bytes(rendered.read_bytes())
        filename.chmod(0o644)


def write_comparison(sounds):
    cards = []
    tips = {"f": "A steady ffff, not eff or fuh.", "sh": "A shhh sound without a word.",
            "m": "A humming mmm, not em or muh.", "b": "A short b release, not bee."}
    for sound in sounds:
        letters = sound["letters"]
        word_example = {"f": "fish", "sh": "fish", "m": "moon", "b": "boat"}[letters]
        cards.append(
            "<section><h2>" + html.escape(letters) + "</h2><p>" + tips[letters] + "</p>"
            "<p>Current recorded pronunciation</p><audio controls src='/phonics-audio/sounds/" +
            str(sound["id"]) + ".mp3'></audio><p>Marin AI candidate. Check pronunciation yourself.</p>"
            "<audio controls src='" + letters + "-ai.mp3?v=" + str(os.stat(OUTPUT / (letters + "-ai.mp3")).st_mtime_ns) +
            "'></audio><p>Existing whole-word AI voice</p><audio controls src='/phonics-audio/words/" +
            html.escape(word_example) + ".mp3'></audio></section>"
        )
    page = (
        "<!doctype html><html lang='en-GB'><meta charset='utf-8'><meta name='viewport' content='width=device-width,initial-scale=1'>"
        "<title>Phonics voice comparison</title><style>body{font:18px system-ui;background:#f3f0ff;color:#253653;"
        "max-width:800px;margin:30px auto;padding:15px}section{background:white;border-radius:20px;padding:20px;margin:20px 0}"
        "audio{width:100%}</style><h1>Phonics voice comparison</h1>"
        "<p>For grown-ups. These are experimental samples. The live activities still use the working recordings.</p>"
        "<p>Listen for the pure sound, UK pronunciation and voice match. A successful API response does not establish phonics correctness.</p>"
        + "".join(cards) + "<p><a href='/sounds/'>Back to learning</a></p></html>"
    )
    (OUTPUT / "index.html").write_text(page)
    (OUTPUT / "index.html").chmod(0o644)


def main():
    key = os.environ.get("OPENAI_API_KEY", "")
    if not key:
        raise RuntimeError("The saved OpenAI API key is missing.")
    bank = json.loads((SITE_ROOT / "sounds/sounds.json").read_text())
    sounds = [next(sound for sound in bank if sound["letters"] == letters) for letters in TARGETS]
    OUTPUT.mkdir(parents=True, exist_ok=True)
    OUTPUT.chmod(0o755)
    for sound in sounds:
        print("Creating separate Marin test: " + sound["letters"], flush=True)
        make_sample(key, sound)
    write_comparison(sounds)
    print("Open /phonics-audio/voice-preview/ on your VPS. Live phonics were not changed.", flush=True)


if __name__ == "__main__":
    try:
        main()
    except Exception as error:
        safe = re.sub(r"sk-[A-Za-z0-9_-]{12,}", "[redacted]", str(error))
        raise SystemExit("Voice preview stopped: " + safe)

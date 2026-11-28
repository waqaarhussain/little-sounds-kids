#!/usr/bin/env python3

import argparse
import array
import math
import hashlib
import json
import os
import random
import re
import subprocess
import time
from pathlib import Path

from openai import APIConnectionError, APIStatusError, APITimeoutError, OpenAI, RateLimitError


WORD_BANK = Path("/var/www/little-sounds/phonicsbook/words.json")
WORD_AUDIO_ROOT = Path("/var/www/little-sounds/phonics-audio/words")
TTS_MODEL = os.environ.get("LITTLE_SOUNDS_TTS_MODEL", "gpt-4o-mini-tts")
TTS_VOICE = os.environ.get("LITTLE_SOUNDS_TTS_VOICE", "marin")
VOICE_PROFILE = (
    "Use the Marin voice in the same warm, friendly, feminine-sounding British English style as the Little Learners book Read Aloud voice. "
    "Speak slowly and clearly for children aged three to five. Keep exactly the same voice character, speaking pace, energy, "
    "microphone distance and volume for every object name. Use natural British vocabulary and pronunciation, never American wording."
)
WORD_CACHE_VERSION = "object-words-uk-marin-v5-qa"
WORD_QA_VERSION = "word-qa-v1"
QA_MODEL = os.environ.get("LITTLE_SOUNDS_QA_MODEL", "gpt-transcribe")
WORD_INSTRUCTIONS = (
    f"{VOICE_PROFILE} Say only the supplied object name, exactly once. Pronounce it naturally in British English "
    "for a four-year-old child. Do not introduce it, spell it, define it, place it in a sentence or add a sound effect."
)

SOUND_BANK = Path("/var/www/little-sounds/sounds/sounds.json")
SOUND_AUDIO_ROOT = Path("/var/www/little-sounds/phonics-audio/sounds")
SOUND_CACHE_VERSION = "recorded-uk-v1"


def slug(word):
    return re.sub(r"[^a-z0-9]+", "-", word.lower()).strip("-")


def request_with_retry(label, action):
    last_error = None
    for attempt in range(6):
        try:
            return action()
        except (RateLimitError, APITimeoutError, APIConnectionError) as error:
            last_error = error
        except APIStatusError as error:
            last_error = error
            if error.status_code < 500 and error.status_code != 429:
                raise
        delay = min(45, 5 * (attempt + 1)) + random.random() * 2
        print(f"{label}: waiting {delay:.0f} seconds before trying again.", flush=True)
        time.sleep(delay)
    raise RuntimeError(f"{label} failed: {last_error}")


def signature(input_text, instructions, cache_version):
    value = "\n".join((TTS_MODEL, TTS_VOICE, instructions, cache_version, input_text))
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


class WordAudioError(ValueError):
    """An audio clip failed a check and must not be published."""


def normalised_word(text):
    value = re.sub(r"[^a-z0-9]", "", str(text).casefold())
    return {
        "airplane": "aeroplane", "ax": "axe", "yogurt": "yoghurt",
        "bare": "bear", "pair": "pear", "hare": "hair", "flour": "flower",
        "son": "sun", "see": "sea", "i": "eye", "be": "bee", "dear": "deer",
        "won": "one", "to": "two", "too": "two", "ate": "eight", "for": "four",
        "night": "knight", "right": "write", "heal": "heel", "sale": "sail",
    }.get(value, value)


def inspect_word_audio(filename, legacy=False):
    try:
        result = subprocess.run(
            ["ffmpeg", "-v", "error", "-xerror", "-err_detect", "explode",
             "-i", str(filename), "-ac", "1", "-ar", "16000", "-f", "s16le", "-"],
            capture_output=True, check=True, timeout=30,
        )
    except subprocess.CalledProcessError as error:
        raise WordAudioError("The audio cannot be decoded cleanly.") from error
    samples = array.array("h", result.stdout)
    import sys
    if sys.byteorder != "little":
        samples.byteswap()
    duration = len(samples) / 16000
    if not .25 <= duration <= 10:
        raise WordAudioError("The word clip is too short or too long.")
    if legacy and 3.4 <= duration <= 3.65:
        raise WordAudioError("The old clip may have been cut at the previous 3.5-second limit.")
    frames = []
    for start in range(0, len(samples), 320):
        frame = samples[start:start + 320]
        frames.append(math.sqrt(sum(value * value for value in frame) / len(frame)) / 32768)
    threshold = max(.003, max(frames, default=0) * .1)
    audible = sum(value >= threshold for value in frames) * .02
    if audible < .12:
        raise WordAudioError("The clip contains only silence or a short pop.")
    clipped = sum(abs(value) >= 32700 for value in samples) / len(samples)
    if clipped > .002:
        raise WordAudioError("The audio has excessive digital clipping.")
    return {"duration": round(duration, 3), "audible_seconds": round(audible, 3)}


def check_spoken_word(client, filename, expected_word):
    def transcribe():
        with filename.open("rb") as audio:
            return client.audio.transcriptions.create(
                model=QA_MODEL, file=("word-audio.mp3", audio, "audio/mpeg"),
                language="en", response_format="json",
            )
    result = request_with_retry("Word audio check", transcribe)
    heard = result.get("text", "") if isinstance(result, dict) else result.text
    if normalised_word(heard) != normalised_word(expected_word):
        raise WordAudioError("The spoken word did not match " + expected_word + ".")
    return str(heard).strip()


def process_and_check_word(client, source, output, expected_word, audio_filter, legacy=False):
    inspect_word_audio(source, legacy=legacy)
    subprocess.run(
        ["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-i", str(source),
         "-af", "adelay=80:all=1,apad=pad_dur=0.12," + audio_filter +
         ",afade=t=in:d=0.005,areverse,afade=t=in:d=0.005,areverse",
         "-ar", "44100", "-codec:a", "libmp3lame", "-b:a", "128k", str(output)],
        check=True, capture_output=True, text=True, timeout=30,
    )
    details = inspect_word_audio(output)
    details.update(
        version=WORD_QA_VERSION,
        checksum=hashlib.sha256(output.read_bytes()).hexdigest(),
        transcript=check_spoken_word(client, output, expected_word),
    )
    return details


def create_clip(
    client, *, label, input_text, instructions, cache_version,
    destination, audio_filter, max_duration, number, total,
):
    # Never trim a spoken word to a fixed duration.
    destination.parent.mkdir(parents=True, exist_ok=True)
    hash_path = destination.with_suffix(".sha256")
    expected = signature(input_text, instructions, cache_version)
    lines = hash_path.read_text().splitlines() if hash_path.is_file() else []
    previous = lines[0] if lines else ""
    legacy_hash = signature(input_text, instructions, "object-words-uk-marin-v4")
    metadata = {}
    if len(lines) > 1:
        try:
            metadata = json.loads(lines[1])
        except ValueError:
            pass
    if not isinstance(metadata, dict):
        metadata = {}
    exists = destination.is_file() and destination.stat().st_size > 1024
    if (exists and previous == expected and metadata.get("version") == WORD_QA_VERSION
            and metadata.get("checksum") == hashlib.sha256(destination.read_bytes()).hexdigest()
            and normalised_word(metadata.get("transcript", "")) == normalised_word(input_text)):
        return False

    raw = destination.parent / ("." + destination.stem + ".raw.mp3")
    checked = destination.parent / ("." + destination.stem + ".checked.mp3")
    raw.unlink(missing_ok=True)
    checked.unlink(missing_ok=True)

    def publish(details):
        checked.chmod(0o644)
        checked.replace(destination)
        temporary_hash = hash_path.with_suffix(".sha256.tmp")
        temporary_hash.write_text(expected + "\n" + json.dumps(details) + "\n")
        temporary_hash.chmod(0o644)
        temporary_hash.replace(hash_path)

    try:
        if exists and previous in {expected, legacy_hash}:
            try:
                details = process_and_check_word(
                    client, destination, checked, input_text, audio_filter,
                    legacy=previous == legacy_hash,
                )
                publish(details)
                print(f"[{number}/{total}] Checked existing {input_text}.", flush=True)
                return False
            except WordAudioError as error:
                print(f"Repairing {input_text}: {error}", flush=True)
                checked.unlink(missing_ok=True)

        for attempt in range(1, 3):
            print(f"[{number}/{total}] Creating and checking {label}, attempt {attempt}/2…", flush=True)
            def create_audio():
                with client.audio.speech.with_streaming_response.create(
                    model=TTS_MODEL, voice=TTS_VOICE, input=input_text,
                    instructions=instructions, response_format="mp3",
                ) as response:
                    response.stream_to_file(raw)
            request_with_retry(label, create_audio)
            try:
                details = process_and_check_word(client, raw, checked, input_text, audio_filter)
                publish(details)
                return True
            except WordAudioError as error:
                print(f"Rejected {input_text}: {error}", flush=True)
                if attempt == 2:
                    raise
    finally:
        raw.unlink(missing_ok=True)
        checked.unlink(missing_ok=True)


def create_word(client, word, number, total):
    return create_clip(
        client,
        label=f"object word: {word}",
        input_text=word,
        instructions=WORD_INSTRUCTIONS,
        cache_version=WORD_CACHE_VERSION,
        destination=WORD_AUDIO_ROOT / f"{slug(word)}.mp3",
        audio_filter="loudnorm=I=-18:TP=-2:LRA=7",
        max_duration=None,
        number=number,
        total=total,
    )


def load_words():
    data = json.loads(WORD_BANK.read_text(encoding="utf-8"))
    words = []
    seen = set()
    for letter in data.get("letters", []):
        for entry in letter.get("items", []):
            if not isinstance(entry, list) or len(entry) != 2:
                continue
            word = str(entry[1]).strip()
            if word and word.casefold() not in seen:
                words.append(word)
                seen.add(word.casefold())
    # Whole-word blending playback uses the same cached female voice.
    for word in ("cat", "dog", "pig", "sun", "hat", "fish", "duck", "ring", "rain",
                 "bee", "boat", "star", "cow", "coin", "light"):
        if word.casefold() not in seen:
            words.append(word)
            seen.add(word.casefold())
    if len(words) < 100:
        raise RuntimeError("The phonics word bank is incomplete.")
    return words



def create_sound(client, sound, number, total):
    from install_phonics import install_sound
    return install_sound(sound, SOUND_AUDIO_ROOT)


def load_sounds():
    data = json.loads(SOUND_BANK.read_text(encoding="utf-8"))
    if not isinstance(data, list) or len(data) < 40:
        raise RuntimeError("The UK phonics sound bank is incomplete.")
    identifiers = set()
    for sound in data:
        if (
            not isinstance(sound, dict)
            or type(sound.get("id")) is not int
            or not 0 <= sound["id"] <= 200
            or sound["id"] in identifiers
            or any(not isinstance(sound.get(key), str) or not sound[key] for key in ("letters", "word", "ipa"))
        ):
            raise RuntimeError("The UK phonics sound bank contains an invalid entry.")
        identifiers.add(sound["id"])
    return data


def main():
    parser = argparse.ArgumentParser(description="Prepare cached UK phonics and object words.")
    parser.add_argument("--sound", help="Generate only a selected spelling, for example b or sh.")
    args = parser.parse_args()
    key = os.environ.get("OPENAI_API_KEY", "")
    if not args.sound and not WORD_BANK.is_file():
        raise RuntimeError("The phonics word bank is missing.")

    WORD_AUDIO_ROOT.mkdir(parents=True, exist_ok=True)
    WORD_AUDIO_ROOT.chmod(0o755)
    words = [] if args.sound else load_words()
    sounds = load_sounds()
    if args.sound:
        sounds = [sound for sound in sounds if sound["letters"] == args.sound.lower()]
        if not sounds:
            raise ValueError("That spelling is not in the phonics sound bank.")
    client = None

    made_sounds = 0
    for number, sound in enumerate(sounds, 1):
        made_sounds += int(create_sound(None, sound, number, len(sounds)))

    made_words = 0
    failed_words = []
    if words:
        if not key:
            raise RuntimeError("Recorded phonics are installed. OPENAI_API_KEY is needed only to prepare whole words.")
        client = OpenAI(api_key=key, timeout=180.0, max_retries=0)
        request_with_retry("API key check", lambda: client.models.list())
        for number, word in enumerate(words, 1):
            try:
                made_words += int(create_word(client, word, number, len(words)))
            except WordAudioError:
                failed_words.append(word)
                print(f"FAILED audio check for {word}; a faulty replacement was not published.", flush=True)

    print(f"Recorded sounds ready: {made_sounds} replaced, {len(sounds)} available.", flush=True)
    print(
        f"Object-word cache ready: {made_words} new UK object word(s), "
        f"{len(words)} object word(s) available locally.",
        flush=True,
    )

    if failed_words:
        raise RuntimeError("Some words still failed audio checks: " + ", ".join(failed_words))


if __name__ == "__main__":
    main()

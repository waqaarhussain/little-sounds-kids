#!/usr/bin/env python3
"""Install fixed UK phonics recordings. No TTS or API key is used."""
import argparse
import hashlib
import json
import os
import subprocess
import tarfile
import tempfile
from pathlib import Path

ARCHIVE = Path(__file__).resolve().parent / "references/uk-phonics-recorded.tar.gz"
DESTINATION = Path("/var/www/little-sounds/phonics-audio/sounds")
VERSION = "recorded-uk-v1"


def read_manifest(archive):
    member = archive.getmember("manifest.json")
    if not member.isfile() or member.size > 100000:
        raise ValueError("Invalid phonics manifest.")
    manifest = json.load(archive.extractfile(member))
    if manifest.get("version") != VERSION:
        raise ValueError("Unsupported phonics recording version.")
    sounds = manifest.get("sounds", [])
    if len(sounds) != 52 or {item.get("id") for item in sounds} != set(range(52)):
        raise ValueError("The phonics recording bank is incomplete.")
    return sounds


def atomic_write(destination, content):
    destination.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=destination.parent, prefix=".phonics-", delete=False) as stream:
        temporary = Path(stream.name)
        stream.write(content)
    try:
        temporary.chmod(0o644)
        temporary.replace(destination)
    finally:
        temporary.unlink(missing_ok=True)


def copy_recording(archive, entry, destination):
    identity = entry["id"]
    if type(identity) is not int or not 0 <= identity <= 51:
        raise ValueError("Invalid sound identity.")
    member = archive.getmember(str(identity) + ".mp3")
    if not member.isfile() or not 1000 < member.size < 1000000:
        raise ValueError("Invalid phonics audio member.")
    content = archive.extractfile(member).read()
    checksum = hashlib.sha256(content).hexdigest()
    if checksum != entry["sha256"]:
        raise ValueError("The phonics recording checksum did not match.")
    filename = destination / (str(identity) + ".mp3")
    signature = VERSION + ":" + checksum + "\n"
    hash_path = filename.with_suffix(".sha256")
    if (filename.is_file() and hashlib.sha256(filename.read_bytes()).hexdigest() == checksum
            and hash_path.is_file() and hash_path.read_text() == signature):
        return False
    atomic_write(filename, content)
    atomic_write(hash_path, signature.encode())
    return True


def install_sound(sound, destination=DESTINATION, archive_path=ARCHIVE):
    with tarfile.open(archive_path, "r:gz") as archive:
        entries = read_manifest(archive)
        entry = next((item for item in entries if item["id"] == sound["id"]), None)
        if entry is None or entry["ipa"] != sound["ipa"]:
            raise ValueError("The sound card does not match its recording.")
        return copy_recording(archive, entry, Path(destination))


BLEND_VERSION = "recorded-blend-v1"
BLENDS = {
    "cat": ("c", "a", "t"), "dog": ("d", "o", "g"),
    "pig": ("p", "i", "g"), "sun": ("s", "u", "n"),
    "hat": ("h", "a", "t"), "fish": ("f", "i", "sh"),
    "duck": ("d", "u", "ck"), "ring": ("r", "i", "ng"),
    "rain": ("r", "ai", "n"), "bee": ("b", "ee"),
    "boat": ("b", "oa", "t"), "star": ("s", "t", "ar"),
    "cow": ("c", "ow"), "coin": ("c", "oi", "n"),
    "light": ("l", "igh", "t"),
}


def build_blends(entries, sound_directory):
    sound_directory = Path(sound_directory)
    destination = sound_directory.parent / "blends"
    destination.mkdir(parents=True, exist_ok=True)
    by_letters = {}
    for entry in entries:
        by_letters.setdefault(entry["letters"], entry)
    made = 0
    for word, parts in BLENDS.items():
        selected = [by_letters[part] for part in parts]
        fingerprint = hashlib.sha256(json.dumps(
            [BLEND_VERSION, [item["sha256"] for item in selected]],
            separators=(",", ":"),
        ).encode()).hexdigest()
        output = destination / (word + ".mp3")
        hash_file = destination / (word + ".sha256")
        saved = hash_file.read_text().splitlines() if hash_file.is_file() else []
        if (output.is_file() and len(saved) == 2 and saved[0] == fingerprint
                and saved[1] == hashlib.sha256(output.read_bytes()).hexdigest()):
            continue
        with tempfile.TemporaryDirectory(dir=destination) as directory:
            temporary = Path(directory) / "blend.mp3"
            arguments = ["ffmpeg", "-v", "error", "-xerror", "-y"]
            for entry in selected:
                arguments += ["-i", str(sound_directory / (str(entry["id"]) + ".mp3"))]
            filters = []
            for index in range(len(selected)):
                filters.append(
                    f"[{index}:a]aformat=sample_fmts=fltp:sample_rates=44100:channel_layouts=mono,"
                    f"asetpts=PTS-STARTPTS,afade=t=in:d=0.002,areverse,"
                    f"afade=t=in:d=0.002,areverse[s{index}]"
                )
            inputs = "".join(f"[s{index}]" for index in range(len(selected)))
            filters.append(
                inputs + f"concat=n={len(selected)}:v=0:a=1,"
                "atempo=1.15,adelay=40:all=1,apad=pad_dur=0.08[out]"
            )
            arguments += ["-filter_complex", ";".join(filters), "-map", "[out]",
                          "-ar", "44100", "-codec:a", "libmp3lame", "-b:a", "128k", str(temporary)]
            subprocess.run(arguments, check=True, capture_output=True, timeout=30)
            duration = float(subprocess.check_output([
                "ffprobe", "-v", "error", "-show_entries", "format=duration",
                "-of", "default=noprint_wrappers=1:nokey=1", str(temporary),
            ]))
            if not .2 <= duration <= 6 or temporary.stat().st_size <= 1024:
                raise ValueError("Invalid recorded blend: " + word)
            content = temporary.read_bytes()
            atomic_write(output, content)
            atomic_write(hash_file, (
                fingerprint + "\n" + hashlib.sha256(content).hexdigest() + "\n"
            ).encode())
        made += 1
    print(f"Recorded blends ready: {made} built, {len(BLENDS)} words available. No AI voice.")
    return made


def install_all(archive_path=ARCHIVE, destination=DESTINATION):
    with tarfile.open(archive_path, "r:gz") as archive:
        entries = read_manifest(archive)
        count = sum(copy_recording(archive, entry, Path(destination)) for entry in entries)
        credits = archive.extractfile("CREDITS.txt").read()
        atomic_write(Path(destination) / "CREDITS.txt", credits)
    build_blends(entries, Path(destination))
    print(f"Recorded UK phonics ready: {count} replaced, {len(entries)} cards available. No API generation.")
    return count


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--archive", type=Path, default=ARCHIVE)
    parser.add_argument("--destination", type=Path, default=DESTINATION)
    args = parser.parse_args()
    install_all(args.archive, args.destination)

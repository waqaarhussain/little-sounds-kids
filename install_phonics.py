#!/usr/bin/env python3
"""Install fixed UK phonics recordings. No TTS or API key is used."""
import argparse
import hashlib
import json
import os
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


def install_all(archive_path=ARCHIVE, destination=DESTINATION):
    with tarfile.open(archive_path, "r:gz") as archive:
        entries = read_manifest(archive)
        count = sum(copy_recording(archive, entry, Path(destination)) for entry in entries)
        credits = archive.extractfile("CREDITS.txt").read()
        atomic_write(Path(destination) / "CREDITS.txt", credits)
    print(f"Recorded UK phonics ready: {count} replaced, {len(entries)} cards available. No API generation.")
    return count


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--archive", type=Path, default=ARCHIVE)
    parser.add_argument("--destination", type=Path, default=DESTINATION)
    args = parser.parse_args()
    install_all(args.archive, args.destination)

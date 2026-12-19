#!/usr/bin/env bash
# Download the current source and restore a local content backup on a fresh VPS.
set -euo pipefail

if [ "$(id -u)" -ne 0 ]; then echo "Run this command as root."; exit 1; fi
if [ -f /var/lib/little-sounds/little-sounds.sqlite3 ]; then
  echo "Little Learners is already installed. Use update-live on that server."
  exit 1
fi
for command in curl tar python3; do
  command -v "$command" >/dev/null || { echo "Install $command before continuing."; exit 1; }
done

if [ "${1:-}" = "--restore-onedrive" ]; then
  [ "$#" = 1 ] || { echo "Use --restore-onedrive on its own."; exit 1; }
  source_dir="$(mktemp -d /tmp/little-learners-cloud-bootstrap.XXXXXX)"
  trap 'rm -rf "$source_dir"' EXIT
  repository="waqaarhussain/little-sounds-kids"
  curl -fsSL --retry 3 "https://api.github.com/repos/$repository/branches/main" -o "$source_dir/head.json"
  source_sha="$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["commit"]["sha"])' "$source_dir/head.json")"
  [[ "$source_sha" =~ ^[0-9a-f]{40}$ ]] || { echo "Invalid source commit."; exit 1; }
  curl -fL --retry 3 "https://api.github.com/repos/$repository/tarball/$source_sha" -o "$source_dir/source.tar.gz"
  mkdir "$source_dir/source"
  tar -xzf "$source_dir/source.tar.gz" --strip-components=1 -C "$source_dir/source"
  LITTLE_SOUNDS_SOURCE_COMMIT="$source_sha" python3 "$source_dir/source/onedrive_backup.py" restore
  exit $?
fi
if [ "$#" != 0 ]; then echo "Use: bootstrap.sh [--restore-onedrive]"; exit 1; fi

backup_path="${LITTLE_LEARNERS_BACKUP:-}"
if [ -z "$backup_path" ]; then
  candidates=()
  for candidate in /root/little-sounds-sticker-pack.tar.gz /root/stickers/little-sounds-sticker-pack.tar.gz /root/little-learners-backup-*.tar.gz; do
    [ -s "$candidate" ] && candidates+=("$candidate")
  done
  if [ "${#candidates[@]}" -eq 0 ]; then
    echo "Upload your backup to /root/little-sounds-sticker-pack.tar.gz on this NEW VPS, then run this command again."
    exit 1
  fi
  if [ "${#candidates[@]}" -ne 1 ]; then
    echo "Several backups were found. Choose one explicitly:"
    printf '  %s\n' "${candidates[@]}"
    echo "Run: LITTLE_LEARNERS_BACKUP=/absolute/path/to/backup.tar.gz bash /root/little-learners-bootstrap.sh"
    exit 1
  fi
  backup_path="${candidates[0]}"
fi
[ -s "$backup_path" ] || { echo "Backup file missing or empty: $backup_path"; exit 1; }
backup_path="$(readlink -f "$backup_path")"
python3 - "$backup_path" <<'PY'
import json, sys, tarfile
with tarfile.open(sys.argv[1], "r:gz") as archive:
    member = archive.getmember("manifest.json")
    if not member.isfile() or member.size > 20 * 1024 * 1024:
        raise SystemExit("Invalid backup manifest.")
    manifest = json.load(archive.extractfile(member))
    if manifest.get("format") not in (2, 3, 4, 5, 6) or not manifest.get("stickers"):
        raise SystemExit("Not a compatible Little Learners content backup.")
print("Local backup found and readable.")
PY

repository="waqaarhussain/little-sounds-kids"
source_dir="$(mktemp -d /tmp/little-learners-bootstrap.XXXXXX)"
trap 'rm -rf "$source_dir"' EXIT
curl -fsSL --retry 3 "https://api.github.com/repos/$repository/branches/main" -o "$source_dir/head.json"
source_sha="$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["commit"]["sha"])' "$source_dir/head.json")"
[[ "$source_sha" =~ ^[0-9a-f]{40}$ ]] || { echo "GitHub did not return a valid source commit."; exit 1; }
curl -fL --retry 3 "https://api.github.com/repos/$repository/tarball/$source_sha" -o "$source_dir/source.tar.gz"
mkdir "$source_dir/source"
tar -xzf "$source_dir/source.tar.gz" --strip-components=1 -C "$source_dir/source"

echo "Restoring local backup: $backup_path"
LITTLE_SOUNDS_STICKER_BACKUP_URL="file://$backup_path" \
LITTLE_SOUNDS_SOURCE_COMMIT="$source_sha" \
LITTLE_LEARNERS_REQUIRE_BACKUP=1 \
  bash "$source_dir/source/install.sh"
echo "Little Learners installation and content restore finished. Check books and albums before retiring the old VPS."

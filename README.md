# Little Learners

A mobile-friendly family learning website hosted on your own Ubuntu VPS.

## Learning
- UK English phonics A to Z, letter teams including sh, ch, ck, th, ng, and blending practice at `/sounds/`.
- Picture phonics, handwriting, counting, pairs, sorting, patterns, comparisons, letter and number activities.
- Generated storybooks with read-aloud narration and separate children's sticker albums.
- Independent random activity plans for each device. Progress and rewards remain attached to the chosen child.

## Parent controls
Open the settings cog or `/admin/` and enter your existing parent PIN. Create and download a full content backup, generate stickers or a book from a story idea, narrate books, and prepare phonics audio.

Tasks run in a background service on the VPS. You can close the page and return to see progress or retry a failed task. Only the listed commands can run. The website does not expose a terminal.

The worker reuses the API key already saved on the VPS. A replacement key can be saved from Parent Admin. Use HTTPS for access over the internet. Generating content uses your OpenAI API account and its normal usage charges. Learning from cached audio and existing books does not call OpenAI.

New phonics audio must be prepared once from Parent Admin or with `cache-phonics`. Listen to the generated sounds before using them with children and follow your school's phonics programme.

## Update an existing VPS
Run as root:

```sh
update-live
```

Accept the offered code snapshot. This installs the current main branch, configures the parent worker, preserves existing data and checks the web service. Failed updates restore the preceding code and service configuration. `rollback-live` restores a saved code snapshot.

Keep the current OpenAI-hosted copy until the VPS version has been checked.

## Backups
The parent backup includes sticker originals, served pictures, sticker albums, activity memory, staged stickers, cached phonics and generated books including their audio. Profile names in album records are anonymised. Story text inside books is retained. API keys and the parent PIN are excluded.

These content archives are not full machine backups. Save your VPS snapshot and configuration separately if you need disaster recovery of credentials and server settings. The parent worker keeps completed archives in a private server directory so you can download them. They are not published to GitHub.

The existing CLI `backup` retains its release-publishing workflow. `backup no-books` excludes books.

## Fresh installation
Use `install.sh` as root on Ubuntu. It asks for the parent profile, two child profiles and four-digit PIN. Existing commands remain available: `generate-stickers`, `generate-book`, `narrate-books`, `cache-phonics`, `repair-book`, `school-dinner-book`, `backup`, `update-live`, and `rollback-live`.

## Services and compatibility
Nginx serves the frontend. Gunicorn runs the Flask API on localhost port 8787. A root background worker executes only validated, fixed generator commands. It shares a lock with the CLI generators so content jobs cannot overlap.

Existing `little-sounds` directory and service names remain for compatibility with saved content and installed commands. The site and project are called **Little Learners**. GitHub source URLs keep the original repository address until its repository name is changed in GitHub settings.

- Data: `/var/lib/little-sounds/little-sounds.sqlite3`
- Site: `/var/www/little-sounds`
- Application: `/opt/little-sounds`
- Key: `/root/.config/little-sounds/openai.env`
- Worker: `little-learners-admin-worker.service`
- Worker logs: `journalctl -u little-learners-admin-worker`

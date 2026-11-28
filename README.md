# Little Learners

A mobile-friendly family learning website hosted on your own Ubuntu VPS.

## Learning
- UK English phonics A to Z, letter teams including sh, ch, ck, th, ng, and blending practice at `/sounds/`.
- Picture phonics, handwriting, counting, pairs, sorting, patterns, comparisons, letter and number activities.
- Generated storybooks with read-aloud narration and separate children's sticker albums.
- Independent random activity plans for each device. Progress and rewards remain attached to the chosen child.

## Experimental AI phonics voice comparison

The live activities use recorded UK phonemes because text-to-speech was unreliable for isolated sounds. To test the Marin AI voice using those recordings as pronunciation references, run this on the VPS as root:

```bash
curl -fL --retry 3 https://raw.githubusercontent.com/waqaarhussain/little-sounds-kids/main/test-ai-phonics -o /root/test-ai-phonics && bash /root/test-ai-phonics
```

This uses the saved OpenAI key and API balance to try f, sh, m and b with audio-to-audio generation in Marin. It installs the WebSocket dependency in the existing AI virtual environment if needed. It does not change any live phonics or word audio.

Open `/phonics-audio/voice-preview/` to compare the recorded pronunciation, AI candidate and existing whole-word voice. Check pure UK phonemes, absence of letter names/added vowels, and voice consistency. Technical checks reject empty, incomplete and overlong output. A successful API response is not evidence that a phoneme is correct. No automatic promotion to live audio is implemented.

## Word audio quality

Picture words and blending words use complete, untrimmed audio. Each new clip is decoded and checked for duration, silence, isolated pops and excessive digital clipping. A transcription check verifies the spoken word before publication. The expected word is not supplied to the transcriber as a hint. Invalid output is retried at most twice and never replaces a saved clip. These checks catch common defects; they do not guarantee accent or pronunciation quality.

Run `cache-phonics` or use Parent Admin to audit the old word cache. Valid older clips are checked and reused; failed ones are regenerated. Successful check metadata and content checksums are saved with the cache, so unchanged validated clips are reused without another API check. Whole-word checks use the OpenAI API as well as generation. Recorded letter phonemes and book narration are separate.

## Parent controls
Open the settings cog or `/admin/` and enter your existing parent PIN. Create and download a full content backup, generate stickers or a book from a story idea, narrate books, and prepare phonics audio.

Tasks run in a background service on the VPS. You can close the page and return to see progress or retry a failed task. Only the listed commands can run. The website does not expose a terminal.

The worker reuses the API key already saved on the VPS. A replacement key can be saved from Parent Admin. Use HTTPS for access over the internet. Generating content uses your OpenAI API account and its normal usage charges. Learning from cached audio and existing books does not call OpenAI.

Recorded UK phonics clips are installed automatically by `update-live` and fresh installations. `cache-phonics` installs those recordings and prepares missing whole-word audio in the existing female British English Marin voice. The sound cards never use AI to pronounce phoneme symbols. Whole-word playback never falls back to a device voice.

The recorded sound bank includes attribution and the upstream MIT licence in `references/uk-phonics-recorded.tar.gz` and `/phonics-audio/sounds/CREDITS.txt`. Main recordings are from Debbie Dann's buzzphonics project. The separately identified voiced th comes from learn-letters' public-use UK female phoneme set. Recordings are trimmed and level-matched. Equivalent spellings share their phoneme recording; both th and oo variants remain distinct.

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

## Windows migration helper

Run the helper in PowerShell **on your PC**, outside an SSH session. It uses Windows OpenSSH to move the backup between your Downloads folder and the selected VPS.

```powershell
Invoke-Expression (Invoke-RestMethod 'https://raw.githubusercontent.com/waqaarhussain/little-sounds-kids/main/helper.ps1')
```

The menu offers:
1. Create a fresh backup on the old VPS and save it in your PC's Downloads.
2. Upload the backup from Downloads to the new VPS and run the installer there.
3. Download an existing backup from the old VPS.
0. Exit.

Enter each VPS IP when asked. SSH/scp request the root passwords directly; the helper does not save passwords. At the owner's request, the helper automatically trusts host keys and ignores saved host-key records for its own SSH/scp commands. This skips server identity verification in the helper, including after a rebuild. Other SSH commands and your existing known_hosts file are unchanged. A previous local backup is kept beside the replacement. A failed backup or upload stops the dependent step.

After loading the helper, run `helper` again in the same PowerShell window to reopen it. A VPS SSH shell, including an SSH tab inside mRemoteNG, cannot read your PC's Downloads. The PC-side helper performs the upload before the remote curl installer runs. Nothing needs to be uploaded to a public GitHub release.

## Move to a new VPS using your downloaded backup

On your Windows PC, upload the file from Downloads to the **new** VPS. Replace NEW_VPS_IP with its IP:

```powershell
scp "$env:USERPROFILE\Downloads\little-sounds-sticker-pack.tar.gz" root@NEW_VPS_IP:/root/little-sounds-sticker-pack.tar.gz
```

Then connect to the new VPS as root and run:

```bash
curl -fL --retry 3 https://raw.githubusercontent.com/waqaarhussain/little-sounds-kids/main/bootstrap.sh -o /root/little-learners-bootstrap.sh && bash /root/little-learners-bootstrap.sh
```

The bootstrap finds an uploaded backup at /root/little-sounds-sticker-pack.tar.gz, /root/stickers/little-sounds-sticker-pack.tar.gz or /root/little-learners-backup-*.tar.gz. It validates the manifest before installation, downloads the current source and restores that local archive. If several candidates exist, it asks you to select one explicitly. It does not fall back to an older GitHub Release when a local backup is missing or restoration fails.

Enter the parent and child names and a four-digit PIN when asked. Keep the child names in their original order to map their albums correctly. Add your OpenAI API key again because it is excluded from content backups.

This bootstrap is for a fresh VPS. Existing installations should use update-live. Keep the old VPS until books, narration, phonics audio and both albums have been checked on the new site.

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

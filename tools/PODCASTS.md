# Nursing Podcast Library: adding episodes

The page at `podcasts/` reads `podcasts/episodes.json`. `tools/podcasts.py` keeps that file up to date
from the NotebookLM downloads on your PC, so you never edit `index.html` by hand.

**Audio never goes into this repository.** It is public, and GitHub Pages is not built for large media.
Audio files are uploaded to Cloudflare R2, and `episodes.json` only holds their URLs.
`.gitignore` blocks `*.m4a` so one can't be committed by accident.

Your private settings, the record of what was imported and the backups of `episodes.json` stay on your PC
in `%USERPROFILE%\.nursing-podcasts\` (outside the repo):

| File | What it is |
| --- | --- |
| `config.json` | Your settings (below). Created the first time you run the script. |
| `manifest.json` | A fingerprint (SHA-256) of every imported file, so nothing is imported twice even if it is renamed, re-downloaded or copied into another folder. |
| `backups\` | A copy of `episodes.json` taken before every change. |

## Requirements

- Python 3.8 or newer. Check with `python --version`; if it's missing: `winget install Python.Python.3.12`
- For uploading: rclone (`winget install Rclone.Rclone`) and, optionally, ffmpeg (`winget install Gyan.FFmpeg`) to make files smaller and strip their metadata.

## Each time you download new podcasts

Run these from the repository folder.

1. See what is new. This changes nothing:
   `python tools/podcasts.py scan`
2. Add the new episodes to `episodes.json`. Run it without `--apply` first to preview:
   `python tools/podcasts.py import --apply`
3. Test locally, playing straight from your PC files. Open http://127.0.0.1:8000/podcasts/ (add `--lan` to try it from your phone on the same Wi-Fi):
   `python tools/podcasts.py serve`
4. Upload the audio, then point each episode at its hosted URL. Run it without `--apply` first to preview:
   `python tools/podcasts.py upload --apply`
5. Confirm every episode plays from the host:
   `python tools/podcasts.py check`
6. Commit and push `podcasts/episodes.json`. That is the only file that changes.

How importing works:

- **Which podcasts are imported:** only those dated October 1, 2026 or later (the file's Date modified). Change `since` in `config.json` or pass `--since 2026-11-01`.
- **Subjects:** each podcast gets one of five subjects (Pharmacology, Pathophysiology, Med-Surg, Fundamentals or Health Assessment), guessed from its title. To correct a guess, add it under `subjects` in `config.json` and fix that episode's `subject` in `episodes.json`.
- **Episodes not uploaded yet:** new episodes are saved with no audio URL, and the public page hides them until step 4.

## config.json

```json
{
  "audio_root": "~/NotebookLM-Podcasts/Audio",
  "since": "2026-10-01",
  "audio_base_url": "https://audio.example.com/podcasts",
  "rclone_dest": "r2:nursing-podcasts/podcasts",
  "bitrate": "64k",
  "subjects": { "shock-and-sepsis-in-the-icu": "Pathophysiology" },
  "skip": [ "an-episode-id-you-never-want-published" ]
}
```

## One-time hosting setup: Cloudflare R2

1. In the Cloudflare dashboard, go to **R2**, then **Create bucket**, and name it `nursing-podcasts`. The free tier covers 10 GB of storage, and there are no download fees.
2. Make the audio reachable:
   - **Best:** in the bucket's **Settings**, add a **Custom Domain**, such as `audio.yourdomain.com`.
   - **Without a domain:** turn on the **r2.dev** public URL. Cloudflare rate-limits it and calls it for testing.
3. Under **Settings → CORS policy**, allow `GET` and `HEAD` from `https://fjnchar-cell.github.io` and `http://127.0.0.1:8000`.
4. Create an API token for uploading. Under **R2 → Manage API tokens → Create API token**, choose **Object Read & Write** limited to this one bucket.
5. Run `rclone config` and create a remote named `r2`:
   - **Storage:** Amazon S3 compatible, with provider Cloudflare.
   - **Keys:** paste the token's Access Key ID and Secret Access Key when rclone asks for them.
   - **Endpoint:** `https://<account id>.r2.cloudflarestorage.com`.

   The keys are stored only in rclone's own config on your PC. Never put them in this repo, in `config.json` or in a chat.
6. In `config.json`, set `audio_base_url` to your public URL followed by `/podcasts`, and set `rclone_dest` to `r2:nursing-podcasts/podcasts`.

**Privacy:** anyone who has an episode's URL can play it. A public website can't make audio truly private. What R2 does give you:

- The bucket can't be listed or browsed.
- Only your token can upload.
- Episodes you never publish are never uploaded.
- ffmpeg strips file metadata before upload.

To keep other sites from embedding your files, add a Cloudflare WAF rule on the custom domain that allows only requests whose Referer is your site.

## Moving the existing episodes out of the repo

The nine episodes published by the old sync still live in `podcasts/audio`.

1. Upload them: `upload --apply` finds them there and uploads them too.
2. Check them: `check` should report that every episode plays from external hosting.
3. Remove the transcript text, which can include names: `strip-transcripts --apply`.
4. Delete the in-repo files:
   `git rm -r podcasts/audio podcasts/transcripts`

Earlier commits still hold the old files. Clearing them out of the history needs a history rewrite, which is a separate decision.

Turn off the podcast-publishing step of the old sync script. It writes `podcasts/episodes.json` and pushes audio into the repo, which would undo all of this.

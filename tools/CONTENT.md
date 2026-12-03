# Adding podcasts and notes

You keep working the way you do now:

- **NotebookLM** makes the audio overviews. Download each one into Google Drive under
  **Nursing Website Content / NotebookLM Podcasts**.
- **Notability** backs your notes up to **Nursing Website Content / Notability Notes** as PDFs.
  To put a note on the site, copy its PDF into **Nursing Website Content / Approved for Website**.

Three scripts in `tools/`, run on your PC, do the rest:

| Script | What it does |
| --- | --- |
| `podcasts.py` | Finds new podcasts and adds them to the Podcast Library. Transcribes them privately. Uploads the audio to external hosting. Publishes a transcript only when you ask. |
| `notes.py` | Extracts note text privately. Puts the notes in **Approved for Website** on the site, with search. |
| `publish.py` | Sends the changes to GitHub as a pull request. The site changes only when you merge it. |

Nothing private is published:

- **Transcripts and note text** stay in `private/` inside your copy of the repo. Git never commits that folder. Claude Code reads it there (see `CLAUDE.md`).
- **Audio** goes to Cloudflare R2, never to GitHub.
- **Anything published** first passes a privacy check, on your PC and again on GitHub. The check looks for emails, phone numbers, patient identifiers, people's names, and your own list of private words.
- **Every command that changes something** only previews until you add `--apply`.

Your settings, the record of what was imported (file fingerprints, so nothing is imported twice) and backups of the data files are kept in `%USERPROFILE%\.nursing-podcasts\`, outside the repo.

## One-time setup

1. **Google Drive for desktop.** Install it and sign in. It shows your Drive as a drive letter (usually `G:\My Drive`), and the scripts find the three folders there by themselves.
   - Prefer not to install it? Use an rclone Google Drive remote instead (see "Without Google Drive for desktop" below).
2. **Git and a local copy of the repo.** If you don't have one yet:
   ```
   winget install Git.Git
   git clone https://github.com/fjnchar-cell/StudyCornerNursingEdition.git
   ```
3. **Python and the helper packages.** `faster-whisper` transcribes speech on your PC; no audio is sent anywhere. `pypdf` reads PDF text.
   ```
   winget install Python.Python.3.12
   python -m pip install faster-whisper pypdf
   ```
   Optional extras:
   - **ffmpeg** (`winget install Gyan.FFmpeg`) makes audio files smaller before upload.
   - **OCRmyPDF** reads printed text inside images in your notes; it does poorly on handwriting. It needs Tesseract and Ghostscript, so it is easiest in WSL: `sudo apt install ocrmypdf`.
4. **Audio hosting: Cloudflare R2.** See the next section.
5. **Your private word list.** Open `%USERPROFILE%\.nursing-podcasts\config.json`, which the first run of any script creates, and add words that must never be published, such as instructors', classmates' and clinical sites' names:
   ```json
   "private_terms": ["InstructorLastName", "Clinical Site Name"]
   ```

## Audio hosting: Cloudflare R2 (recommended)

Your current episodes average about 30 MB each. GitHub refuses files over 100 MB, and a Pages site should stay under 1 GB. The site will also keep growing every term. So audio lives on R2:

- 10 GB is free, with no download fees.
- The bucket can't be browsed or listed.
- Only your token can upload.

Setup:

1. In the Cloudflare dashboard, open **R2** and create a bucket called `nursing-podcasts`.
2. Make it reachable:
   - **Best:** in the bucket's **Settings**, add a **Custom Domain**.
   - **Without your own domain:** turn on the **r2.dev** URL, which Cloudflare rate-limits.
3. In **Settings → CORS policy**, allow `GET` and `HEAD` from `https://fjnchar-cell.github.io` and `http://127.0.0.1:8000`.
4. Go to **R2 → Manage API tokens → Create API token** and choose **Object Read & Write**, limited to this one bucket.
5. Install rclone with `winget install Rclone.Rclone`, then run `rclone config` and add a remote named `r2`:
   - **Type:** S3, provider **Cloudflare**.
   - **Keys:** the token's Access Key ID and Secret Access Key.
   - **Endpoint:** `https://<account id>.r2.cloudflarestorage.com`.

   The keys live only in rclone's config on your PC. Never put them in the repo, in `config.json` or in a chat.
6. In `config.json`, set these two lines:
   ```json
   "audio_base_url": "https://<your public R2 URL>/podcasts",
   "rclone_dest": "r2:nursing-podcasts/podcasts"
   ```

Anyone who has an episode's link can play it; no public site can prevent that. To stop other sites embedding your audio, add a Cloudflare WAF rule on the custom domain that allows only requests whose Referer is your site.

## Every time: new podcasts

Run these from the repo folder.

1. Get the latest site: `git pull`
2. See what's new. This changes nothing. It lists podcasts dated October 1, 2026 or later, and skips duplicates and anything already imported:
   `python tools/podcasts.py scan`
3. Add the new episodes to the library. Each gets a subject guessed from its title; to correct one, put it under `subjects` in `config.json`.
   `python tools/podcasts.py import --apply`
4. Transcribe privately into `private/transcripts/`. The first run downloads the speech model. An hour of audio takes roughly 10–20 minutes on a laptop.
   `python tools/podcasts.py transcribe --apply`
5. Test on your PC at http://127.0.0.1:8000/podcasts/ (add `--lan` to open it on your phone over Wi-Fi):
   `python tools/podcasts.py serve`
6. Upload the audio to R2:
   `python tools/podcasts.py upload --apply`
7. Check that every episode plays from R2:
   `python tools/podcasts.py check`
8. Optional: publish an episode's transcript, which makes it downloadable and searchable on the site. If the privacy check flags anything, nothing is published; add `--redact` to replace the flagged words, or edit the private transcript and run it again.
   `python tools/podcasts.py transcript <episode-id> --apply`
9. Send it all to GitHub for review:
   `python tools/publish.py --apply`
10. Open the link it prints. Wait for the **Content safety check** to pass, then click **Merge**. The site updates about a minute later.
11. Get the merged result back onto your PC: `git pull`

## Every time: notes

1. Notability backs up your notes by itself. Extract their text privately, so Claude Code can use it:
   `python tools/notes.py import --apply`
2. Copy the PDFs you want on the site into **Approved for Website**. Subfolders become subjects on the notes page.
3. Preview what would change on the site, then make the change:
   - `python tools/notes.py approved`
   - `python tools/notes.py approved --apply`
4. Publish and merge exactly as in steps 9–11 above.

How notes behave:

- **Updates and removals:** a changed PDF updates the site, and removing a PDF from **Approved for Website** takes the note off the site.
- **Search:** handwriting is drawn, not typed, so a handwritten note is searchable by its title only. Typed text, text boxes and imported slides are searchable in full.

## Without Google Drive for desktop

Make an rclone remote for Google Drive (`rclone config`, type **drive**, named `gdrive`). Then point the three folders at it in `config.json`:

```json
"audio_root": "gdrive:Nursing Website Content/NotebookLM Podcasts",
"notes_root": "gdrive:Nursing Website Content/Notability Notes",
"approved_root": "gdrive:Nursing Website Content/Approved for Website"
```

The scripts then copy new files into a local cache and never change anything in Drive.

## Using Claude Code with your content

- **Local sessions** (Claude Code on your PC, opened in the repo folder) can read `private/` and follow `CLAUDE.md`. For example: "Make 10 ATI-style questions from the Shock and Sepsis transcript."
- **Cloud sessions** only see what's on GitHub, so they can't read your private transcripts. If you want them to, a private GitHub repository just for `private/` is an option; ask before setting one up.

## Moving the old in-repo audio out

The nine episodes from the old sync still have their audio in `podcasts/audio` (233 MB). Moving them takes four steps:

1. Upload them with `upload --apply`, which finds them in the repo.
2. Confirm they play from R2 with `check`.
3. Delete them from the repo: `git rm -r podcasts/audio`
4. Publish as usual.

Notes:

- Earlier commits still contain the files unless the git history is rewritten. That is a separate decision.
- One already-published transcript names an instructor. You can unpublish it with `python tools/podcasts.py transcript survival-mechanics-of-the-human-brain --unpublish --apply`, transcribe it again, then republish it with `--redact`.
- Turn off the publishing step of the old sync script. It would put audio back into the repo.

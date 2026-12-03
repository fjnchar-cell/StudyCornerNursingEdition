# Study Corner (Nursing Edition)

A static site (plain HTML, CSS and JavaScript, no build step), served by GitHub Pages from `main`.
This repository is **public**. Merging to `main` deploys, so open a pull request and wait for the owner's approval before merging.

## Where content comes from

| Content | Source | Data file the pages read | How it gets there |
| --- | --- | --- | --- |
| Podcasts | NotebookLM Audio Overviews, saved to Google Drive in `Nursing Website Content/NotebookLM Podcasts` | `podcasts/episodes.json` | `tools/podcasts.py` |
| Notes | Notability PDFs: `Notability Notes` (private), `Approved for Website` (published) | `notes/notes.json` | `tools/notes.py` |
| Publishing | Content changes go through a `content/...` pull request | | `tools/publish.py` |

Before every pull request, `.github/workflows/content-check.yml` runs `tools/check_public.py`.
Workflow and setup: `tools/CONTENT.md`.

## Spoken content and note text

Claude can't listen to `.m4a` audio or read handwriting in a PDF. Don't try to open those files. Use the text versions instead.

They are in `private/`, which is git-ignored and exists only in the owner's local copy:

- `private/README.md` is the index.
- `private/transcripts/<episode-id>.txt` holds podcast transcripts, with `[mm:ss]` timestamps.
- `private/notes/<note-id>.txt` holds text extracted from Notability PDFs.

The transcripts are machine-made, so check drug names, doses and lab values against course material before building study items from them.

`podcasts/episodes.json` `text` and `notes/notes.json` `text` hold only what the owner chose to publish.

If `private/` is missing (for example in a cloud session), say so instead of guessing what an episode or note contains.

## Rules

- **Never commit:**
  - anything from `private/`
  - audio or video files: audio is hosted on Cloudflare R2, and `episodes.json` only links to it
  - files over 25 MB
- **Never put in public files** classmates', instructors' or patients' names, grades, or clinical details. When quoting from `private/`, paraphrase the nursing content and leave people out.
- **LevelUp RN** is a paid membership: link to its videos, never copy its material.
- **Keep the design.** Pages share a dark palette and the DM Serif Display, DM Sans and IBM Plex Mono fonts. Hub pages use `assets/hub.css`; the podcast and notes pages carry their own matching styles. Keep pages working on phones.

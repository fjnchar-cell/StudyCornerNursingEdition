#!/usr/bin/env python3
"""
Safety check for everything in the public repository. Runs on GitHub for every pull request
(.github/workflows/content-check.yml) and locally from tools/publish.py.

Fails on: audio or video files (they belong on external hosting), files over 25 MB, anything
under private/, broken episodes.json or notes.json, and email addresses, phone numbers or
patient identifiers in published titles, transcripts and note text.
Warns on: what looks like a person's name, and the old in-repo podcast audio.
"""
import json
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from podcasts import GENERIC_PATTERNS  # noqa: E402

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
MEDIA = (".m4a", ".mp3", ".wav", ".aac", ".flac", ".ogg", ".opus", ".mp4", ".mov", ".m4v", ".webm")
LEGACY_AUDIO = "podcasts/audio/"   # published before audio moved to external hosting
MAX_MB = 25
GH = os.environ.get("GITHUB_ACTIONS") == "true"
errors, warnings = [], []


def report(kind, path, msg):
    (errors if kind == "error" else warnings).append((path, msg))
    print("::%s file=%s::%s" % (kind, path, msg) if GH else "%-7s %s: %s" % (kind.upper(), path, msg))


def scan_text(path, text):
    for label, rx, blocking in GENERIC_PATTERNS:
        hits = sorted(set(m.group(0) for m in re.finditer(rx, text)))
        if hits:
            report("error" if blocking else "warning", path,
                   "%s: %s%s" % (label, ", ".join(hits[:5]), " ..." if len(hits) > 5 else ""))


def load(path):
    try:
        with open(os.path.join(REPO, path), encoding="utf-8") as f:
            d = json.load(f)
    except FileNotFoundError:
        return []
    except ValueError as e:
        report("error", path, "not valid JSON: %s" % e)
        return []
    if not isinstance(d, list):
        report("error", path, "should be a list")
        return []
    return d


def main():
    for dirpath, dirs, files in os.walk(REPO):
        dirs[:] = [d for d in dirs if d not in (".git", "__pycache__", "node_modules")]
        for n in files:
            full = os.path.join(dirpath, n)
            rel = os.path.relpath(full, REPO).replace(os.sep, "/")
            if rel.split("/")[0] == "private":
                if not os.path.exists(os.path.join(REPO, ".git")) or GH:
                    report("error", rel, "private/ must never be committed")
                continue  # locally it is git-ignored
            mb = os.path.getsize(full) / 1048576.0
            if n.lower().endswith(MEDIA):
                if rel.startswith(LEGACY_AUDIO):
                    report("warning", rel, "old in-repo audio (%.0f MB): move it to external hosting" % mb)
                    continue
                report("error", rel, "audio/video belongs on external hosting, not in the repository")
            elif mb > MAX_MB:
                report("error", rel, "%.0f MB is over the %d MB limit" % (mb, MAX_MB))

    eps = load("podcasts/episodes.json")
    ids = set()
    for i, e in enumerate(eps):
        where = "podcasts/episodes.json"
        if not isinstance(e, dict) or not e.get("id") or not e.get("title"):
            report("error", where, "episode %d has no id or title" % (i + 1))
            continue
        if e["id"] in ids:
            report("error", where, "duplicate episode id %s" % e["id"])
        ids.add(e["id"])
        a = e.get("audio", "")
        if a and not re.match(r"^https://", a) and not a.startswith(LEGACY_AUDIO.split("/", 1)[1]):
            report("error", where, "%s: audio must be an https:// URL on external hosting" % e["id"])
        t = e.get("transcript")
        if t and not os.path.exists(os.path.join(REPO, "podcasts", t)):
            report("error", where, "%s: transcript file %s is missing" % (e["id"], t))
        scan_text("%s (%s)" % (where, e["id"]), " ".join(str(e.get(k, "")) for k in ("title", "description", "text")))
    tdir = os.path.join(REPO, "podcasts", "transcripts")
    if os.path.isdir(tdir):
        for n in sorted(os.listdir(tdir)):
            if n.endswith((".txt", ".vtt")):
                with open(os.path.join(tdir, n), encoding="utf-8", errors="replace") as f:
                    scan_text("podcasts/transcripts/" + n, f.read())

    notes = load("notes/notes.json")
    nids = set()
    for i, n in enumerate(notes):
        if not isinstance(n, dict) or not n.get("id") or not n.get("file"):
            report("error", "notes/notes.json", "note %d has no id or file" % (i + 1))
            continue
        if n["id"] in nids:
            report("error", "notes/notes.json", "duplicate note id %s" % n["id"])
        nids.add(n["id"])
        if not os.path.exists(os.path.join(REPO, "notes", n["file"])):
            report("error", "notes/notes.json", "%s: file %s is missing" % (n["id"], n["file"]))
        scan_text("notes/notes.json (%s)" % n["id"], " ".join(str(n.get(k, "")) for k in ("title", "folder", "text")))

    print("\n%d error(s), %d warning(s)." % (len(errors), len(warnings)))
    if errors:
        print("Fix the errors before publishing. Nothing private should reach this public repository.")
    sys.exit(1 if errors else 0)


if __name__ == "__main__":
    main()

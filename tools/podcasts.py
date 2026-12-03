#!/usr/bin/env python3
"""
Nursing Podcast Library importer for the Study Corner site.

Finds NotebookLM .m4a podcasts on this PC, adds the new ones to podcasts/episodes.json
(the page reads that file, so index.html never needs editing), uploads the audio to
external hosting (Cloudflare R2 through rclone), and runs a local test server.

The audio never goes into the Git repository. Your private settings, the list of
files already imported and the backups live in ~/.nursing-podcasts/, outside the repo.

  python tools/podcasts.py scan                  list podcasts and what is new (changes nothing)
  python tools/podcasts.py import                preview what would be added
  python tools/podcasts.py import --apply        add the new episodes to podcasts/episodes.json
  python tools/podcasts.py serve                 local test at http://127.0.0.1:8000/podcasts/
  python tools/podcasts.py upload --apply        send audio to the host and point episodes at it
  python tools/podcasts.py check                 confirm every episode's audio URL answers
  python tools/podcasts.py strip-transcripts --apply   remove transcript text from episodes.json

Commands that change something only preview unless you add --apply.
Standard library only; ffmpeg and rclone are used when installed.
"""
import argparse
import datetime as dt
import hashlib
import http.server
import json
import os
import re
import shutil
import struct
import subprocess
import sys
import urllib.error
import urllib.parse
import urllib.request

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
EPISODES = os.path.join(REPO, "podcasts", "episodes.json")
HOME = os.path.join(os.path.expanduser("~"), ".nursing-podcasts")
CONFIG = os.path.join(HOME, "config.json")
MANIFEST = os.path.join(HOME, "manifest.json")

SUBJECTS = ["Pharmacology", "Pathophysiology", "Med-Surg", "Fundamentals", "Health Assessment"]
DEFAULT_CONFIG = {
    "audio_root": os.path.join("~", "NotebookLM-Podcasts", "Audio"),
    "since": "2026-10-01",
    "audio_base_url": "",
    "rclone_dest": "",
    "bitrate": "64k",
    "subjects": {},
    "skip": [],
}
# First match wins; anything unmatched is Med-Surg. Fix a wrong guess in config.json "subjects".
RULES = [
    ("Pharmacology", r"pharm|drug|medication|medicine|dose|dosage|suffix|insulin|anticoag|antibiot|opioid|analges|diuretic|vasopress|antihypert|beta.?block"),
    ("Health Assessment", r"assess|physical exam|head.to.toe|auscultat|vital sign|palpat|inspection|health history"),
    ("Fundamentals", r"fundamental|nutri|diet|swallow|digest|hygiene|infection control|safety|mobility|documentation|ethic|communicat|nursing process|care plan|delegat|prioriti"),
    ("Pathophysiology", r"patho|mechanic|how .* works?\b|what happens|disease process|cellular|inflammat|immun|physiolog"),
]


# ---------- small helpers ----------
def die(msg):
    print("Error: " + msg, file=sys.stderr)
    sys.exit(1)


def load_json(path, default):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except FileNotFoundError:
        return default
    except ValueError as e:
        die("%s is not valid JSON (%s). Fix or restore it from ~/.nursing-podcasts/backups." % (path, e))


def save_json(path, data):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8", newline="\n") as f:
        json.dump(data, f, indent=2, ensure_ascii=False)
        f.write("\n")
    os.replace(tmp, path)


def backup_episodes():
    if not os.path.exists(EPISODES):
        return None
    dest = os.path.join(HOME, "backups", "episodes-%s.json" % dt.datetime.now().strftime("%Y%m%d-%H%M%S"))
    os.makedirs(os.path.dirname(dest), exist_ok=True)
    shutil.copy2(EPISODES, dest)
    return dest


def config():
    if not os.path.exists(CONFIG):
        save_json(CONFIG, DEFAULT_CONFIG)
        print("Created your private settings file: %s" % CONFIG)
    cfg = dict(DEFAULT_CONFIG)
    cfg.update(load_json(CONFIG, {}))
    cfg["audio_root"] = os.path.expanduser(cfg["audio_root"])
    cfg["audio_base_url"] = cfg["audio_base_url"].rstrip("/")
    cfg["rclone_dest"] = cfg["rclone_dest"].rstrip("/")
    bad = [v for v in cfg["subjects"].values() if v not in SUBJECTS]
    if bad:
        die("config.json 'subjects' has %s; use one of: %s" % (", ".join(bad), ", ".join(SUBJECTS)))
    return cfg


def manifest():
    m = load_json(MANIFEST, {})
    m.setdefault("files", {})      # sha256 -> {"id", "path"}
    m.setdefault("episodes", {})   # id -> {"sha256", "source", "uploaded"}
    return m


def episodes():
    d = load_json(EPISODES, [])
    if not isinstance(d, list):
        die("%s should hold a list of episodes." % EPISODES)
    return d


def key(s):
    return re.sub(r"[^a-z0-9]", "", s.lower())


def slug(s):
    return re.sub(r"-+", "-", re.sub(r"[^a-z0-9]+", "-", s.lower())).strip("-")[:80] or "episode"


def title_of(path):
    t = os.path.splitext(os.path.basename(path))[0]
    t = re.sub(r"\s*\(\d+\)$", "", t)          # "Title (1).m4a" from a second download
    return re.sub(r"[_\s]+", " ", t).strip()


def guess_subject(title):
    t = title.lower()
    for subject, pattern in RULES:
        if re.search(pattern, t):
            return subject
    return "Med-Surg"


def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def m4a_duration(path):
    """Seconds, read from the mp4 'mvhd' box; ffprobe as a fallback; 0 if unknown."""
    try:
        with open(path, "rb") as f:
            end_of_file = os.fstat(f.fileno()).st_size

            def boxes(start, end):
                pos = start
                while pos + 8 <= end:
                    f.seek(pos)
                    size, kind = struct.unpack(">I4s", f.read(8))
                    head = 8
                    if size == 1:
                        size = struct.unpack(">Q", f.read(8))[0]
                        head = 16
                    elif size == 0:
                        size = end - pos
                    if size < head:
                        return
                    yield kind, pos + head, pos + size
                    pos += size

            for kind, s, e in boxes(0, end_of_file):
                if kind != b"moov":
                    continue
                for kind2, s2, _ in boxes(s, e):
                    if kind2 == b"mvhd":
                        f.seek(s2)
                        version = f.read(4)[0]
                        if version == 1:
                            f.seek(16, 1)
                            scale, dur = struct.unpack(">IQ", f.read(12))
                        else:
                            f.seek(8, 1)
                            scale, dur = struct.unpack(">II", f.read(8))
                        if scale:
                            return int(round(dur / float(scale)))
    except (OSError, struct.error, IndexError):
        pass
    if shutil.which("ffprobe"):
        try:
            out = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", path],
                                 capture_output=True, text=True, timeout=60).stdout.strip()
            return int(round(float(out)))
        except (ValueError, OSError, subprocess.SubprocessError):
            pass
    return 0


def episode_date(e):
    return e.get("published") or e.get("added") or ""


# ---------- scanning ----------
def scan_files(cfg, since):
    """Every .m4a under audio_root, one record per distinct file content."""
    root = cfg["audio_root"]
    if not os.path.isdir(root):
        die("audio folder not found: %s\nSet \"audio_root\" in %s" % (root, CONFIG))
    m = manifest()
    by_hash = {}
    for dirpath, _, names in os.walk(root):
        for n in sorted(names):
            if not n.lower().endswith(".m4a"):
                continue
            p = os.path.join(dirpath, n)
            st = os.stat(p)
            h = sha256(p)
            day = dt.date.fromtimestamp(st.st_mtime).isoformat()
            rec = by_hash.get(h)
            if rec:
                rec["copies"].append(p)
                if day < rec["date"]:
                    rec["date"] = day
                continue
            by_hash[h] = {"sha256": h, "path": p, "copies": [p], "size": st.st_size, "date": day, "title": title_of(p)}

    eps = episodes()
    ids = {e["id"] for e in eps}
    titles = {key(e.get("title", "")): e["id"] for e in eps}
    titles.update({key(e["id"]): e["id"] for e in eps})
    taken = set(ids)
    out = []
    for rec in sorted(by_hash.values(), key=lambda r: (r["date"], r["title"].lower())):
        known = m["files"].get(rec["sha256"])
        tk = key(rec["title"])
        new_id = slug(rec["title"])
        rec["subject"] = cfg["subjects"].get(new_id) or guess_subject(rec["title"])
        if known:
            rec["status"], rec["id"] = "imported", known["id"]
        elif tk in titles:
            rec["status"], rec["id"] = "same title already on the site", titles[tk]
        elif new_id in cfg["skip"]:
            rec["status"], rec["id"] = "skipped (config skip list)", new_id
        elif rec["date"] < since:
            rec["status"], rec["id"] = "before %s" % since, new_id
        else:
            n = 2
            base = new_id
            while new_id in taken:
                new_id = "%s-%d" % (base, n)
                n += 1
            taken.add(new_id)
            titles[tk] = new_id
            rec["status"], rec["id"] = "NEW", new_id
        out.append(rec)
    return out


def print_table(recs):
    print("%-10s %7s  %-17s %-32s %s" % ("Date", "MB", "Subject", "Status", "Title"))
    for r in recs:
        dup = "  (+%d duplicate copy)" % (len(r["copies"]) - 1) if len(r["copies"]) > 1 else ""
        print("%-10s %7.1f  %-17s %-32s %s%s" % (r["date"], r["size"] / 1048576.0, r["subject"], r["status"][:32], r["title"], dup))


def cmd_scan(args):
    cfg = config()
    since = args.since or cfg["since"]
    recs = scan_files(cfg, since)
    print("Audio folder: %s\n" % cfg["audio_root"])
    print_table(recs)
    new = [r for r in recs if r["status"] == "NEW"]
    print("\n%d distinct podcast(s); %d new since %s. Nothing was changed." % (len(recs), len(new), since))
    if new:
        print("Next: python tools/podcasts.py import --apply")


# ---------- import ----------
def cmd_import(args):
    cfg = config()
    since = args.since or cfg["since"]
    recs = scan_files(cfg, since)
    new = [r for r in recs if r["status"] == "NEW"]
    linked = [r for r in recs if r["status"] == "same title already on the site"]
    if not new and not linked:
        print("Nothing new since %s. Episodes on the site: %d." % (since, len(episodes())))
        return
    for r in new:
        print("ADD  %-17s %s  (%s)" % (r["subject"], r["title"], r["date"]))
    for r in linked:
        print("LINK %-17s %s  (already on the site as %s; recorded so it is never imported twice)" % (r["subject"], r["title"], r["id"]))
    if not args.apply:
        print("\nPREVIEW ONLY. Nothing was changed. Add --apply to save.")
        return

    eps = episodes()
    m = manifest()
    today = dt.date.today().isoformat()
    base = cfg["audio_base_url"]
    for r in new:
        eps.append({
            "id": r["id"],
            "title": r["title"],
            "subject": r["subject"],
            "category": r["subject"],
            "course": "",
            "description": "",
            "published": r["date"],
            "added": today,
            "duration": m4a_duration(r["path"]),
            # Empty until the audio is uploaded; the page hides episodes without audio.
            "audio": "",
        })
        m["episodes"][r["id"]] = {"sha256": r["sha256"], "source": r["path"], "uploaded": None}
    for r in new + linked:
        m["files"][r["sha256"]] = {"id": r["id"], "path": r["path"]}
        if r in linked:
            m["episodes"].setdefault(r["id"], {"sha256": r["sha256"], "source": r["path"], "uploaded": None})
    b = backup_episodes()
    save_json(EPISODES, eps)
    save_json(MANIFEST, m)
    print("\nAdded %d episode(s) to podcasts/episodes.json." % len(new))
    if b:
        print("Backup of the previous file: %s" % b)
    print("Next: python tools/podcasts.py serve   (local test)")
    if base:
        print("Then: python tools/podcasts.py upload --apply")


# ---------- upload ----------
def local_source(ep, m):
    src = (m["episodes"].get(ep["id"]) or {}).get("source")
    if src and os.path.exists(src):
        return src
    a = ep.get("audio") or ""
    if a and not re.match(r"^https?://", a):
        p = os.path.join(REPO, "podcasts", a.replace("/", os.sep))
        if os.path.exists(p):
            return p
    return None


def url_ok(url):
    req = urllib.request.Request(url, method="HEAD", headers={"User-Agent": "podcast-library-check"})
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            return r.status == 200, "%s %s, %s bytes" % (r.status, r.headers.get("Content-Type", "?"), r.headers.get("Content-Length", "?"))
    except urllib.error.HTTPError as e:
        return False, "HTTP %s" % e.code
    except (urllib.error.URLError, OSError) as e:
        return False, str(getattr(e, "reason", e))


def already_small(path):
    if not shutil.which("ffprobe"):
        return False
    try:
        out = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "a:0", "-show_entries",
                              "stream=codec_name,channels,bit_rate", "-of", "csv=p=0", path],
                             capture_output=True, text=True, timeout=60).stdout.strip().split(",")
        return out[0] == "aac" and int(out[1]) == 1 and int(out[2]) <= 96000
    except (ValueError, IndexError, OSError, subprocess.SubprocessError):
        return False


def cmd_upload(args):
    cfg = config()
    base, dest = cfg["audio_base_url"], cfg["rclone_dest"]
    if not base or not dest:
        die("set \"audio_base_url\" and \"rclone_dest\" in %s first (see tools/PODCASTS.md)." % CONFIG)
    if not base.startswith("https://") and not base.startswith("http://127.0.0.1"):
        die("audio_base_url must start with https:// (the site is served over HTTPS).")
    eps, m = episodes(), manifest()
    todo = []
    for e in eps:
        want = "%s/%s.m4a" % (base, e["id"])
        done = (m["episodes"].get(e["id"]) or {}).get("uploaded")
        if e.get("audio") == want and done and not args.force:
            continue
        src = local_source(e, m)
        if not src:
            if e.get("audio") != want:
                print("SKIP %s: no local audio file found" % e["id"])
            continue
        todo.append((e, src, want))
    if not todo:
        print("Everything is already uploaded.")
        return
    for e, src, want in todo:
        print("UPLOAD %-55s %6.1f MB -> %s" % (e["id"], os.path.getsize(src) / 1048576.0, want))
    if not args.apply:
        print("\nPREVIEW ONLY. Nothing was uploaded or changed. Add --apply to upload.")
        return
    if not shutil.which("rclone"):
        die("rclone is not installed or not on PATH (see tools/PODCASTS.md).")
    use_ffmpeg = not args.no_reencode and shutil.which("ffmpeg")
    if not args.no_reencode and not use_ffmpeg:
        print("ffmpeg not found: uploading the original files (larger, and their metadata is kept).")
    work = os.path.join(HOME, "encoded")
    os.makedirs(work, exist_ok=True)
    b = backup_episodes()
    changed = 0
    for e, src, want in todo:
        up = src
        if use_ffmpeg:
            up = os.path.join(work, e["id"] + ".m4a")
            # Speech-quality mono AAC, metadata stripped, index at the front so playback starts at once.
            # A file that is already small mono AAC is only repackaged, so it loses no quality.
            codec = ["-c:a", "copy"] if already_small(src) else ["-c:a", "aac", "-b:a", cfg["bitrate"], "-ac", "1"]
            r = subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-i", src, "-vn", "-map_metadata", "-1"]
                               + codec + ["-movflags", "+faststart", up])
            if r.returncode != 0:
                print("FAILED to re-encode %s; skipped." % e["id"])
                continue
        r = subprocess.run(["rclone", "copyto", up, "%s/%s.m4a" % (dest, e["id"]),
                            "--header-upload", "Content-Type: audio/mp4",
                            "--header-upload", "Cache-Control: public, max-age=31536000",
                            "--s3-no-check-bucket"])
        if r.returncode != 0:
            print("FAILED to upload %s; skipped." % e["id"])
            continue
        ok, info = url_ok(want)
        if not ok:
            print("UPLOADED %s but %s does not answer yet (%s). The episode keeps its old audio." % (e["id"], want, info))
            continue
        e["audio"] = want
        if args.drop_captions:
            e.pop("captions", None)
        m["episodes"].setdefault(e["id"], {"sha256": None, "source": src})["uploaded"] = dt.datetime.now().isoformat(timespec="seconds")
        changed += 1
        save_json(EPISODES, eps)
        save_json(MANIFEST, m)
        print("OK %s (%s)" % (e["id"], info))
        if use_ffmpeg:
            os.remove(up)
    print("\n%d episode(s) now play from %s." % (changed, base))
    if b:
        print("Backup of the previous episodes.json: %s" % b)


def cmd_check(args):
    bad = 0
    eps = [e for e in episodes() if e.get("audio")]
    for e in eps:
        a = e["audio"]
        if not re.match(r"^https?://", a):
            print("IN REPO  %s -> %s" % (e["id"], a))
            bad += 1
            continue
        ok, info = url_ok(a)
        print("%-8s %s (%s)" % ("OK" if ok else "BROKEN", e["id"], info))
        bad += not ok
    print("\n%d of %d episode(s) need attention." % (bad, len(eps)) if bad else "\nAll %d episode(s) play from external hosting." % len(eps))
    sys.exit(1 if bad else 0)


def cmd_strip(args):
    eps = episodes()
    hits = [e["id"] for e in eps if any(k in e for k in ("text", "transcript", "captions"))]
    if not hits:
        print("No transcript fields in episodes.json.")
        return
    print("Would remove text, transcript and captions from %d episode(s)." % len(hits))
    if not args.apply:
        print("PREVIEW ONLY. Add --apply to save.")
        return
    b = backup_episodes()
    for e in eps:
        for k in ("text", "transcript", "captions"):
            e.pop(k, None)
    save_json(EPISODES, eps)
    print("Done. Backup: %s" % b)


# ---------- local test server ----------
class Handler(http.server.SimpleHTTPRequestHandler):
    local = {}  # id -> local audio file

    def __init__(self, *a, **kw):
        super().__init__(*a, directory=REPO, **kw)

    def end_headers(self):
        self.send_header("Cache-Control", "no-store")
        super().end_headers()

    def do_HEAD(self):
        self.do_GET(head=True)

    def do_GET(self, head=False):
        path = urllib.parse.urlparse(self.path).path
        if path == "/podcasts/episodes.json":
            eps = episodes()
            for e in eps:
                if e["id"] in self.local:
                    e["audio"] = "/local-audio/%s.m4a" % urllib.parse.quote(e["id"])
            body = json.dumps(eps, ensure_ascii=False).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            if not head:
                self.wfile.write(body)
            return
        if path.startswith("/local-audio/"):
            ep_id = urllib.parse.unquote(path[len("/local-audio/"):])[:-4]
            return self.send_audio(self.local.get(ep_id), head)
        if head:
            return super().do_HEAD()
        return super().do_GET()

    def send_audio(self, f, head):
        if not f:
            return self.send_error(404)
        size = os.path.getsize(f)
        start, end = 0, size - 1
        rng = re.match(r"bytes=(\d*)-(\d*)$", self.headers.get("Range", ""))
        if rng and (rng.group(1) or rng.group(2)):
            if rng.group(1):
                start = int(rng.group(1))
                end = min(int(rng.group(2)), size - 1) if rng.group(2) else size - 1
            else:
                start = max(0, size - int(rng.group(2)))
            if start > end:
                self.send_response(416)
                self.send_header("Content-Range", "bytes */%d" % size)
                self.end_headers()
                return
            self.send_response(206)
            self.send_header("Content-Range", "bytes %d-%d/%d" % (start, end, size))
        else:
            self.send_response(200)
        self.send_header("Content-Type", "audio/mp4")
        self.send_header("Accept-Ranges", "bytes")
        self.send_header("Content-Length", str(end - start + 1))
        self.end_headers()
        if head:
            return
        try:
            with open(f, "rb") as fh:
                fh.seek(start)
                left = end - start + 1
                while left > 0:
                    chunk = fh.read(min(1 << 16, left))
                    if not chunk:
                        break
                    self.wfile.write(chunk)
                    left -= len(chunk)
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            pass

    def log_message(self, fmt, *a):
        if not self.path.startswith("/local-audio/"):
            sys.stderr.write("  %s\n" % (fmt % a))


def cmd_serve(args):
    m = manifest()
    local = {}
    for e in episodes():
        src = local_source(e, m)
        if src:
            local[e["id"]] = src
    Handler.local = local
    host = "0.0.0.0" if args.lan else "127.0.0.1"
    srv = http.server.ThreadingHTTPServer((host, args.port), Handler)
    print("Local test: http://127.0.0.1:%d/podcasts/" % args.port)
    print("%d episode(s) play from this PC's files; the rest use their hosted URL. Nothing is uploaded." % len(local))
    if args.lan:
        print("Also open from a phone on the same Wi-Fi: http://<this PC's IP>:%d/podcasts/" % args.port)
    print("Press Ctrl+C to stop.")
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        print("\nStopped.")


def main():
    p = argparse.ArgumentParser(description="Nursing Podcast Library importer (see tools/PODCASTS.md).")
    sub = p.add_subparsers(dest="cmd")
    s = sub.add_parser("scan", help="list podcasts and what is new; changes nothing")
    s.add_argument("--since", help="YYYY-MM-DD (default from config, 2026-10-01)")
    s = sub.add_parser("import", help="add new podcasts to podcasts/episodes.json")
    s.add_argument("--since")
    s.add_argument("--apply", action="store_true")
    s = sub.add_parser("upload", help="upload audio to external hosting with rclone")
    s.add_argument("--apply", action="store_true")
    s.add_argument("--force", action="store_true", help="upload again even if already uploaded")
    s.add_argument("--no-reencode", action="store_true", help="upload the original file as it is")
    s.add_argument("--drop-captions", action="store_true", help="also remove in-repo caption links")
    sub.add_parser("check", help="check every episode's audio URL")
    s = sub.add_parser("strip-transcripts", help="remove transcript text and links from episodes.json")
    s.add_argument("--apply", action="store_true")
    s = sub.add_parser("serve", help="local test server")
    s.add_argument("--port", type=int, default=8000)
    s.add_argument("--lan", action="store_true", help="also allow phones on your Wi-Fi")
    a = p.parse_args()
    since = getattr(a, "since", None)
    if since and not re.match(r"^\d{4}-\d{2}-\d{2}$", since):
        die("--since must look like 2026-10-01")
    cmds = {"scan": cmd_scan, "import": cmd_import, "upload": cmd_upload, "check": cmd_check,
            "strip-transcripts": cmd_strip, "serve": cmd_serve}
    if a.cmd not in cmds:
        p.print_help()
        return
    cmds[a.cmd](a)


if __name__ == "__main__":
    main()

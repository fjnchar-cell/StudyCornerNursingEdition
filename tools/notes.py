#!/usr/bin/env python3
"""
Notability notes importer for the Study Corner site.

Google Drive, "Nursing Website Content":
  Notability Notes/       Notability's auto-backup (PDF), one subfolder per Notability subject.
                          Read privately: text goes to private/notes/ for Claude Code, never to the site.
  Approved for Website/   copy a PDF here to put it on the site; remove it to take it off.

  python tools/notes.py scan                   list notes and what is new or changed (changes nothing)
  python tools/notes.py import --apply         extract text from Notability Notes into private/notes/
  python tools/notes.py import --apply --ocr   also OCR pages that have no text (needs ocrmypdf)
  python tools/notes.py approved               preview the site's notes against Approved for Website
  python tools/notes.py approved --apply       publish what's there, remove what isn't
  python tools/notes.py publish ID --apply     or publish one imported note directly
  python tools/notes.py unpublish ID --apply   take one note off the site

Published notes go to notes/ and notes/notes.json (with their text, so the notes page can search
it), but only after a privacy check, and they go live only when you merge the pull request
(python tools/publish.py). Handwriting in Notability PDFs is drawn, not typed, so it usually has
no text to extract; typed text, text boxes and imported slides do. --ocr helps with printed text
in images and reads handwriting poorly. Settings and records are shared with tools/podcasts.py.
"""
import argparse
import datetime as dt
import os
import re
import shutil
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from podcasts import (REPO, HOME, config, manifest, load_json, save_json, sha256, slug, key, die,  # noqa: E402
                      source_dir, privacy_scan, redact, write_private_index, MANIFEST)

NOTES_DIR = os.path.join(REPO, "notes")
NOTES_JSON = os.path.join(NOTES_DIR, "notes.json")
MAX_PUBLIC_MB = 25        # bigger PDFs should be split or compressed before publishing
MAX_SEARCH_CHARS = 60000  # per note, in notes.json


def published():
    d = load_json(NOTES_JSON, [])
    if not isinstance(d, list):
        die("%s should hold a list." % NOTES_JSON)
    return d


def backup_notes():
    if not os.path.exists(NOTES_JSON):
        return None
    dest = os.path.join(HOME, "backups", "notes-%s.json" % dt.datetime.now().strftime("%Y%m%d-%H%M%S"))
    os.makedirs(os.path.dirname(dest), exist_ok=True)
    shutil.copy2(NOTES_JSON, dest)
    return dest


# ---------- text ----------
def pdf_text(path):
    """(pages, text). pypdf if installed, else poppler's pdftotext; ("?", "") if neither works."""
    try:
        from pypdf import PdfReader
        r = PdfReader(path)
        pages = [(pg.extract_text() or "") for pg in r.pages]
        return len(pages), "\n\f".join(pages)
    except ImportError:
        pass
    except Exception as e:  # a damaged or encrypted PDF
        print("  (could not read %s: %s)" % (os.path.basename(path), e))
        return "?", ""
    if shutil.which("pdftotext"):
        r = subprocess.run(["pdftotext", "-layout", path, "-"], capture_output=True, text=True, encoding="utf-8", errors="replace")
        if r.returncode == 0:
            return r.stdout.count("\f") or 1, r.stdout
    print("  (no PDF reader: run  python -m pip install pypdf)")
    return "?", ""


def clean(text):
    text = re.sub(r"[ \t]+", " ", text.replace("\r", ""))
    return re.sub(r"\n{3,}", "\n\n", text).strip()


def ocr(path):
    if not shutil.which("ocrmypdf"):
        print("  ocrmypdf not installed; skipping OCR (see tools/CONTENT.md)")
        return None
    out = os.path.join(HOME, "ocr", os.path.basename(path))
    os.makedirs(os.path.dirname(out), exist_ok=True)
    r = subprocess.run(["ocrmypdf", "--skip-text", "--quiet", path, out])
    return out if r.returncode == 0 else None


def extract(cfg, m, r, use_ocr):
    """Write r's text to private/notes/<id>.txt and record it. r: id, title, folder, path, sha256."""
    pages, text = pdf_text(r["path"])
    text, used_ocr = clean(text), False
    if use_ocr and len(text) < 40 * (pages if isinstance(pages, int) else 1):
        o = ocr(r["path"])
        if o:
            pages, text = pdf_text(o)
            text, used_ocr = clean(text), True
    pdir = os.path.join(cfg["private_dir"], "notes")
    os.makedirs(pdir, exist_ok=True)
    with open(os.path.join(pdir, r["id"] + ".txt"), "w", encoding="utf-8", newline="\n") as f:
        f.write("# %s / %s\n\nNotability PDF, %s page(s), text %s.\n\n%s\n" % (
            r["folder"], r["title"], pages, "from OCR" if used_ocr else "as exported" if text else "not extractable (handwriting)", text))
    rec = {"sha256": r["sha256"], "source": r["path"], "title": r["title"], "folder": r["folder"],
           "pages": pages, "chars": len(text), "ocr": used_ocr, "imported": dt.date.today().isoformat()}
    m.setdefault("notes", {})[r["id"]] = rec
    ipath = os.path.join(pdir, "index.json")
    index = {n["id"]: n for n in load_json(ipath, [])}
    index[r["id"]] = {"id": r["id"], "title": r["title"], "folder": r["folder"], "pages": pages, "chars": len(text)}
    save_json(ipath, sorted(index.values(), key=lambda n: (n["folder"], n["title"])))
    print("  %s / %s: %s" % (r["folder"], r["title"], "%d characters of text%s" % (len(text), " (OCR)" if used_ocr else "") if text else "no text (handwriting)"))
    return rec


def private_text(cfg, nid):
    try:
        with open(os.path.join(cfg["private_dir"], "notes", nid + ".txt"), encoding="utf-8") as f:
            return f.read().split("\n\n", 2)[-1].strip()
    except FileNotFoundError:
        return ""


# ---------- scanning ----------
def walk_pdfs(root):
    for dirpath, _, names in os.walk(root):
        for n in sorted(names):
            if n.lower().endswith(".pdf"):
                p = os.path.join(dirpath, n)
                rel = os.path.relpath(p, root)
                folder = rel.split(os.sep)[0] if os.sep in rel else ""
                title = re.sub(r"\s*\(\d+\)$", "", os.path.splitext(n)[0]).strip()
                yield p, folder, title


def identify(m, folder, title, h, taken):
    """A stable id: the one already used for this note, else its title, else subject + title."""
    known = m.get("notes", {})
    for k, v in known.items():
        if v["sha256"] == h:
            return k
    place = (key(folder), key(title))
    for k, v in known.items():
        if (key(v["folder"]), key(v["title"])) == place:
            return k
    for n in published():
        if (key(n.get("folder", "")), key(n["title"])) == place or (not folder and key(n["title"]) == key(title)):
            return n["id"]
    nid = slug(title)
    if nid in taken or (nid in known and key(known[nid]["folder"]) != key(folder)):
        nid = slug(folder + " " + title)
    return nid


def scan(cfg):
    root = source_dir(cfg, "notes")
    m = manifest()
    known = m.get("notes", {})
    seen, out = {}, []
    for p, folder, title in walk_pdfs(root):
        folder = folder or "Notes"
        h = sha256(p)
        nid = identify(m, folder, title, h, seen)
        if nid in seen:
            status = "duplicate copy"
        elif nid not in known:
            status = "NEW"
        elif known[nid]["sha256"] != h:
            status = "CHANGED"
        else:
            status = "imported"
        seen[nid] = True
        out.append({"id": nid, "title": title, "folder": folder, "path": p, "sha256": h,
                    "size": os.path.getsize(p), "date": dt.date.fromtimestamp(os.path.getmtime(p)).isoformat(), "status": status})
    return root, out


def cmd_scan(args):
    cfg = config()
    root, recs = scan(cfg)
    pub = {n["id"] for n in published()}
    print("Notes folder: %s\n" % root)
    print("%-10s %6s  %-14s %-8s %s" % ("Date", "MB", "Status", "On site", "Folder / title"))
    for r in recs:
        print("%-10s %6.1f  %-14s %-8s %s / %s" % (r["date"], r["size"] / 1048576.0, r["status"], "yes" if r["id"] in pub else "", r["folder"], r["title"]))
    todo = [r for r in recs if r["status"] in ("NEW", "CHANGED")]
    print("\n%d note(s); %d new or changed. Nothing was changed." % (len(recs), len(todo)))
    if todo:
        print("Next: python tools/notes.py import --apply")


def cmd_import(args):
    cfg = config()
    _, recs = scan(cfg)
    todo = [r for r in recs if r["status"] in ("NEW", "CHANGED") or (args.force and r["status"] == "imported")]
    if not todo:
        print("No new or changed notes.")
        return
    for r in todo:
        print("%-8s %s / %s" % (r["status"], r["folder"], r["title"]))
    if not args.apply:
        print("\nPREVIEW ONLY. Add --apply to extract text into private/notes/ (nothing is published).")
        return
    m = manifest()
    pub = {n["id"] for n in published()}
    for r in todo:
        extract(cfg, m, r, args.ocr)
        if r["id"] in pub:
            print("    on the site: update it with  python tools/notes.py approved --apply  (or publish %s --apply)" % r["id"])
    save_json(MANIFEST, m)
    write_private_index(cfg)
    print("\nPrivate text is in %s. Nothing was published." % os.path.join(cfg["private_dir"], "notes"))


# ---------- publishing ----------
def publish_items(cfg, items, removals, args):
    """items: [(id, title, folder, pdf path, text)]; removals: ids to take off the site."""
    pub = published()
    byid = {n["id"]: n for n in pub}
    plan, blocked = [], 0
    for nid, title, folder, path, text in items:
        mb = os.path.getsize(path) / 1048576.0
        if mb > MAX_PUBLIC_MB:
            print("SKIP    %s: %.0f MB is over the %d MB limit. Export fewer pages or compress it." % (nid, mb, MAX_PUBLIC_MB))
            continue
        found = privacy_scan(title + "\n" + text, cfg)
        for n, label, hit in found:
            print("  %s line %d: %s: %s" % (nid, n, label, hit))
        if found and not (args.redact or args.force):
            blocked += 1
            continue
        if found and args.redact:
            text = redact(text, found)
        same = nid in byid and os.path.exists(os.path.join(NOTES_DIR, byid[nid]["file"])) and \
            sha256(os.path.join(NOTES_DIR, byid[nid]["file"])) == sha256(path) and byid[nid].get("text", "") == text[:MAX_SEARCH_CHARS] and \
            byid[nid].get("pages") == (manifest().get("notes", {}).get(nid) or {}).get("pages", byid[nid].get("pages"))
        if same:
            continue
        plan.append((nid, title, folder, path, text, mb))
        print("%-7s %-40s %5.1f MB  %s" % ("UPDATE" if nid in byid else "PUBLISH", nid, mb, "searchable" if text else "title only (no text)"))
    for nid in removals:
        print("REMOVE  %-40s (no longer approved)" % nid)
    if blocked:
        print("\n%d note(s) held back for possible private details (above). The PDF itself shows them too:\n"
              "--redact removes them from the search text only, so check the PDF before using --redact or --force." % blocked)
    if not plan and not removals:
        print("The site's notes are already up to date.")
        return
    if not args.apply:
        print("\nPREVIEW ONLY. Add --apply (changes go live only when you merge the pull request).")
        return
    b = backup_notes()
    for nid, title, folder, path, text, mb in plan:
        f = byid.get(nid, {}).get("file") or nid + ".pdf"
        shutil.copyfile(path, os.path.join(NOTES_DIR, f))
        entry = byid.setdefault(nid, {"id": nid})
        entry.update({"title": title, "folder": folder, "file": f, "kb": int(round(mb * 1024)),
                      "updated": dt.date.fromtimestamp(os.path.getmtime(path)).isoformat()})
        pages = (manifest().get("notes", {}).get(nid) or {}).get("pages")
        if isinstance(pages, int):
            entry["pages"] = pages
        if text:
            entry["text"] = text[:MAX_SEARCH_CHARS]
        else:
            entry.pop("text", None)
    for nid in removals:
        f = os.path.join(NOTES_DIR, byid[nid]["file"])
        if os.path.exists(f):
            os.remove(f)
        del byid[nid]
    order = [n["id"] for n in pub if n["id"] in byid] + [i for i in byid if i not in {n["id"] for n in pub}]
    save_json(NOTES_JSON, [byid[i] for i in order])
    print("\nUpdated notes/ in the working copy.%s\nNext: python tools/publish.py" % (" Backup: %s" % b if b else ""))


def cmd_approved(args):
    cfg, m = config(), manifest()
    root = source_dir(cfg, "approved")
    print("Approved for Website: %s\n" % root)
    items, ids, changed = [], set(), False
    for p, folder, title in walk_pdfs(root):
        h = sha256(p)
        nid = identify(m, folder, title, h, ids)
        if nid in ids:
            print("SKIP    %s (a second copy of %s)" % (p, nid))
            continue
        ids.add(nid)
        rec = m.get("notes", {}).get(nid)
        folder = folder or (rec or {}).get("folder") or next((n.get("folder") for n in published() if n["id"] == nid), "") or "Notes"
        if not rec or rec["sha256"] != h:
            if not args.apply:
                print("        %s / %s: text is extracted when you add --apply" % (folder, title))
            else:
                extract(cfg, m, {"id": nid, "title": title, "folder": folder, "path": p, "sha256": h}, args.ocr)
                changed = True
        items.append((nid, title, folder, p, private_text(cfg, nid)))
    if changed:
        save_json(MANIFEST, m)
        write_private_index(cfg)
    removals = [n["id"] for n in published() if n["id"] not in ids]
    publish_items(cfg, items, removals, args)


def cmd_publish(args):
    cfg, m = config(), manifest()
    notes = m.get("notes", {})
    ids = [args.id] if args.id else [k for k, v in notes.items() if args.folder and v["folder"].lower() == args.folder.lower()]
    if not ids:
        die("nothing to publish: give a note id (see  python tools/notes.py scan) or --folder NAME")
    items = []
    for nid in ids:
        rec = notes.get(nid)
        if not rec:
            die("%s has not been imported yet: run  python tools/notes.py import --apply" % nid)
        if not os.path.exists(rec["source"]):
            print("SKIP    %s: the PDF is no longer at %s" % (nid, rec["source"]))
            continue
        items.append((nid, rec["title"], rec["folder"], rec["source"], private_text(cfg, nid)))
    publish_items(cfg, items, [], args)


def cmd_unpublish(args):
    if not any(n["id"] == args.id for n in published()):
        die("%s is not on the site." % args.id)
    args.redact = args.force = False
    publish_items(config(), [], [args.id], args)


def main():
    p = argparse.ArgumentParser(description="Notability notes importer (see tools/CONTENT.md).")
    sub = p.add_subparsers(dest="cmd")
    sub.add_parser("scan", help="list notes; changes nothing")
    s = sub.add_parser("import", help="extract text privately into private/notes/")
    s.add_argument("--apply", action="store_true")
    s.add_argument("--ocr", action="store_true", help="OCR notes that have no text (needs ocrmypdf)")
    s.add_argument("--force", action="store_true", help="extract again even if unchanged")
    for name, hlp in (("approved", "make the site's notes match Approved for Website"),
                      ("publish", "publish imported notes after a privacy check")):
        s = sub.add_parser(name, help=hlp)
        if name == "publish":
            s.add_argument("id", nargs="?")
            s.add_argument("--folder")
        else:
            s.add_argument("--ocr", action="store_true")
        s.add_argument("--apply", action="store_true")
        s.add_argument("--redact", action="store_true", help="remove flagged details from the search text")
        s.add_argument("--force", action="store_true", help="publish even with flagged details")
    s = sub.add_parser("unpublish", help="take a note off the site")
    s.add_argument("id")
    s.add_argument("--apply", action="store_true")
    a = p.parse_args()
    cmds = {"scan": cmd_scan, "import": cmd_import, "approved": cmd_approved, "publish": cmd_publish, "unpublish": cmd_unpublish}
    if a.cmd not in cmds:
        p.print_help()
        return
    cmds[a.cmd](a)


if __name__ == "__main__":
    main()

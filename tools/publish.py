#!/usr/bin/env python3
"""
Send imported content to GitHub for review. It never touches main or the live site.

  python tools/publish.py            preview: what would be committed, and the safety check
  python tools/publish.py --apply    commit it on a new content/... branch, push it, print the pull request link

Only podcasts/episodes.json, podcasts/transcripts/ and notes/ are ever committed; any other
change in your working copy is left alone. The safety check (tools/check_public.py) runs
first, and again on GitHub for the pull request. The site changes only when you merge it.
"""
import argparse
import datetime as dt
import os
import re
import subprocess
import sys

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CONTENT = ["podcasts/episodes.json", "podcasts/transcripts", "notes"]


def git(*args, check=True):
    r = subprocess.run(["git"] + list(args), cwd=REPO, capture_output=True, text=True)
    if check and r.returncode != 0:
        sys.exit("git %s failed:\n%s" % (" ".join(args), r.stderr.strip()))
    return r.stdout.rstrip("\n")  # keep leading spaces: git status uses them as columns


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--apply", action="store_true")
    p.add_argument("-m", "--message", help="commit message")
    a = p.parse_args()

    status = git("status", "--porcelain", "--untracked-files=all", "--", *CONTENT).splitlines()
    others = [l for l in git("status", "--porcelain").splitlines() if not any(l[3:].startswith(c) for c in CONTENT)]
    if not status:
        print("No content changes to publish.")
        return
    print("Will commit:")
    for l in status:
        print("  " + l)
    if others:
        print("Left alone (not content):")
        for l in others:
            print("  " + l)
    print("\nSafety check:")
    if subprocess.run([sys.executable, os.path.join(REPO, "tools", "check_public.py")], cwd=REPO).returncode != 0:
        sys.exit("\nNot published: fix the errors above first.")

    git("fetch", "--quiet", "origin", "main", check=False)
    behind = git("rev-list", "--count", "HEAD..origin/main", check=False).strip()
    if behind and behind != "0":
        print("\nYour copy is %s commit(s) behind GitHub. Run  git pull  first, then publish again." % behind)
        return
    if not a.apply:
        print("\nPREVIEW ONLY. Add --apply to push a content branch and open a pull request.")
        return

    start = git("rev-parse", "--abbrev-ref", "HEAD").strip()
    branch = "content/" + dt.datetime.now().strftime("%Y-%m-%d-%H%M")
    msg = a.message or "Content update %s" % dt.date.today().isoformat()
    git("switch", "-c", branch)
    try:
        git("add", "--all", "--", *CONTENT)
        git("commit", "-m", msg)
        git("push", "-u", "origin", branch)
    finally:
        git("switch", start, check=False)
    url = git("remote", "get-url", "origin").strip()
    m = re.search(r"github\.com[:/](.+?)(?:\.git)?$", url)
    print("\nPushed %s. Your working copy is back on %s." % (branch, start))
    if m:
        print("Open the pull request here, read the check results, and merge it when you're happy:\n"
              "  https://github.com/%s/compare/main...%s?expand=1" % (m.group(1), branch))
    print("After merging, run  git pull  so your copy has the new content.")


if __name__ == "__main__":
    main()

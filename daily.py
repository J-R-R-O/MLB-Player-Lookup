#!/usr/bin/env python3
"""
daily.py -- the whole refresh in one command.

  python3 daily.py                 # fetch, refresh, merge, validate, render
  python3 daily.py --skip-fetch    # reuse the pages already in fg/
  python3 daily.py --fetch-only    # just grab the two leaderboards

Fetching drives Safari through AppleScript: it loads the two leaderboard pages
you have bookmarked, waits for them to finish, and saves each one's HTML. That is
your browser, your session, one page load each -- the same thing as clicking the
bookmarks, minus having to be awake for it. No request is constructed, no
endpoint is called, nothing is evaded.

Requires, once: Safari > Settings > Advanced > "Show features for web developers",
then Develop > "Allow JavaScript from Apple Events".

Stdlib only. macOS only, since it drives Safari.
"""

import argparse
import os
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
FG_DIR = os.path.join(HERE, "fg")

# The two leaderboards. stats=bat and stats=pit is the only difference that
# matters -- leave it off and both URLs return batting.
PAGES = {
    "batters.html": (
        "https://www.fangraphs.com/leaders/major-league"
        "?type=c%2C58%2C61%2C6%2C39%2C62%2C34%2C35%2C199%2C111%2C40"
        "&pageitems=2000000000&qual=1&team=0%2Cto&month=0&pos=all&stats=bat"
        "&v_cr=202301&sortcol=0&sortdir=default"
    ),
    "pitchers.html": (
        "https://www.fangraphs.com/leaders/major-league"
        "?type=c%2C59%2C13%2C6%2C45%2C62%2C63%2C120%2C121%2C40%2C44"
        "&pageitems=2000000000&qual=1&team=0%2Cto&month=0&pos=all&stats=pit"
        "&v_cr=202301&sortcol=0&sortdir=default"
    ),
}

# pageitems=2000000000 renders every row on one page, so there is nothing to
# paginate through and one load gets the whole leaderboard.

APPLESCRIPT = r'''
on run argv
    set targetURL to item 1 of argv
    set outPath to item 2 of argv

    tell application "Safari"
        activate
        if (count of documents) = 0 then
            make new document
        end if
        set URL of document 1 to targetURL
    end tell

    -- Wait for the document to finish, then a little longer: the table is drawn
    -- by the page's own script after readyState flips to complete.
    -- Variable names here avoid AppleScript's ordinal tokens (st, nd, rd, th),
    -- which it reserves for date literals like "1st" and will not accept as
    -- identifiers.
    set didLoad to false
    repeat 90 times
        delay 1
        try
            tell application "Safari"
                set pageState to (do JavaScript "document.readyState" in document 1)
            end tell
            if pageState is "complete" then
                set didLoad to true
                exit repeat
            end if
        end try
    end repeat
    if didLoad is false then error "page never finished loading"
    delay 6

    tell application "Safari"
        set pageSource to (do JavaScript "document.documentElement.outerHTML" in document 1)
    end tell
    if pageSource is missing value then
        error "Safari returned nothing. Enable Develop > Allow JavaScript from Apple Events."
    end if

    set fileRef to open for access (POSIX file outPath) with write permission
    set eof fileRef to 0
    write pageSource to fileRef as «class utf8»
    close access fileRef
    return "ok"
end run
'''


def git_push(season):
    """
    Commit and push, but only what the rebuild touched.

    Deliberately narrow: `git add` names the two files a run can legitimately
    change. A blanket `git add -A` at 4am would sweep up whatever else happens to
    be sitting in the folder, which is how a stray file ends up published.

    Authentication is whatever git already has -- set up an SSH key once and this
    needs no secrets of its own. Nothing here reads or stores a credential.
    """
    stamp = time.strftime("%Y-%m-%d")
    status = subprocess.run(["git", "status", "--porcelain", "index.html", "overlay.csv"],
                            cwd=HERE, capture_output=True, text=True)
    if not status.stdout.strip():
        print("  nothing changed, nothing to push")
        return True

    for cmd in (["git", "add", "index.html", "overlay.csv"],
                ["git", "commit", "-m", "Data refresh {}".format(stamp)],
                ["git", "push"]):
        r = subprocess.run(cmd, cwd=HERE, capture_output=True, text=True)
        if r.returncode != 0:
            print("  {} failed:\n{}".format(" ".join(cmd[:2]), (r.stderr or r.stdout).strip()))
            return False
    print("  pushed {}".format(stamp))
    return True


def notify(title, msg):
    """Banner so a 4am run leaves some trace other than a log file."""
    try:
        subprocess.run(["osascript", "-e",
                        'display notification "{}" with title "{}"'.format(
                            msg.replace('"', "'"), title.replace('"', "'"))],
                       capture_output=True, timeout=10)
    except Exception:
        pass


def run(cmd, label):
    print("\n\033[1m{}\033[0m".format(label))
    r = subprocess.run(cmd, cwd=HERE)
    if r.returncode != 0:
        if "--notify" in sys.argv:
            notify("MLB lookup", "{} failed".format(label))
        sys.exit("\n{} failed (exit {}). Stopping.".format(label, r.returncode))
    return r.returncode


def fetch():
    os.makedirs(FG_DIR, exist_ok=True)
    script = os.path.join(FG_DIR, "_grab.applescript")
    with open(script, "w", encoding="utf-8") as fh:
        fh.write(APPLESCRIPT)

    for name, url in PAGES.items():
        out = os.path.join(FG_DIR, name)
        print("\n\033[1mFetching {}\033[0m".format(name))
        t0 = time.time()
        r = subprocess.run(["osascript", script, url, out],
                           capture_output=True, text=True)
        if r.returncode != 0:
            msg = (r.stderr or "").strip()
            if "Apple Events" in msg or "not allowed" in msg.lower():
                sys.exit("\nSafari would not run JavaScript.\n"
                         "  Safari > Settings > Advanced > Show features for web developers\n"
                         "  then Develop > Allow JavaScript from Apple Events\n\n" + msg)
            sys.exit("\nFetch failed: " + msg)
        size = os.path.getsize(out) if os.path.exists(out) else 0
        if size < 500000:
            sys.exit("\n{} is only {:,} bytes -- the table had not rendered yet.\n"
                     "Raise the delay in APPLESCRIPT and try again.".format(name, size))
        print("  saved {:,} bytes in {:.0f}s".format(size, time.time() - t0))

    # Safari was pulled to the front to load the pages; put it back so a
    # scheduled run does not leave it sitting on top of everything.
    subprocess.run(["osascript", "-e", 'tell application "System Events" to '
                    'set visible of process "Safari" to false'],
                   capture_output=True)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--skip-fetch", action="store_true")
    ap.add_argument("--fetch-only", action="store_true")
    ap.add_argument("--season", type=int, default=2026)
    ap.add_argument("--push", action="store_true",
                    help="commit and push after a clean run (needs git auth already set up)")
    ap.add_argument("--notify", action="store_true",
                    help="post a macOS notification at the end (for scheduled runs)")
    args = ap.parse_args()

    if not args.skip_fetch:
        fetch()
    if args.fetch_only:
        return 0

    bat = os.path.join(FG_DIR, "batters.html")
    pit = os.path.join(FG_DIR, "pitchers.html")
    for p in (bat, pit):
        if not os.path.exists(p):
            sys.exit("{} missing. Run without --skip-fetch.".format(p))

    py = sys.executable
    run([py, "refresh.py", "--season", str(args.season)], "Baseball Reference / StatsAPI / Chadwick")
    run([py, "merge_fangraphs.py", bat, pit, "--season", str(args.season)], "FanGraphs merge")

    print("\n\033[1mValidation\033[0m")
    bad = subprocess.run([py, "validate.py", "--season", str(args.season)], cwd=HERE).returncode
    if bad:
        # A failed check means a wrong number, which is worse than a stale page.
        if args.notify:
            notify("MLB lookup", "Validation FAILED - page not rebuilt")
        sys.exit("\nValidation failed. index.html left untouched -- fix before publishing.")

    run([py, "render.py", "--season", str(args.season)], "Render")

    if args.push:
        print("\n\033[1mPublish\033[0m")
        if git_push(args.season):
            print("\n\033[1mDone.\033[0m Live.")
            if args.notify:
                notify("MLB lookup", "Rebuilt and published.")
            return 0
        if args.notify:
            notify("MLB lookup", "Rebuilt OK but the push failed")
        return 1

    print("\n\033[1mDone.\033[0m Review index.html, then commit and push.")
    if args.notify:
        notify("MLB lookup", "Rebuilt and validated. Ready to push.")
    return 0


if __name__ == "__main__":
    sys.exit(main())

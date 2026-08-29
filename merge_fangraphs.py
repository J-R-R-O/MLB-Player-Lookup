#!/usr/bin/env python3
"""
merge_fangraphs.py -- fold FanGraphs leaderboard exports into the season CSV.

Takes whatever you get from selecting a FanGraphs leaderboard, copying, and
pasting into TextEdit (.rtf) or a plain text file (.txt). The paste keeps the
player-page hyperlinks, so every row carries its FanGraphs id and position
directly -- no name matching required for anything the register already knows.

  python3 merge_fangraphs.py batters.rtf pitchers.rtf
  python3 merge_fangraphs.py --season 2026 --dry-run batters.rtf

Writes back to data/mlb_<season>.csv and emits overlay.csv, a
key_mlbam,key_fangraphs file covering players the Chadwick register has not
picked up yet.

Stdlib only.
"""

import argparse
import csv
import datetime
import json
import os
import re
import sys
from collections import defaultdict

# FanGraphs column header -> our column name. Header driven, so changing which
# columns you select on the leaderboard does not require touching this script;
# anything unrecognised is ignored.
# Columns whose meaning depends on which leaderboard they came from. A two-way
# player appears in both exports, so writing these to one name lets the second
# file silently overwrite the first -- which is how Ohtani ends up with only his
# pitching WAR. Routed to separate columns and recombined in derive().
BY_KIND = {
    "WAR":  {"bat": "fWAR_bat", "pit": "fWAR_pitch"},
    "WPA":  {"bat": "WPA_bat",  "pit": "WPA_pitch"},
    "K%":   {"bat": "K_pct",    "pit": "K_pct_p"},
    "BB%":  {"bat": "BB_pct",   "pit": "BB_pct_p"},
}

PITCH_MARKERS = {"IP", "ERA", "FIP", "xFIP", "HR/9", "LOB%", "SIERA", "GS", "SV"}

# Which fields to read out of a saved leaderboard page.
#
# The page embeds its whole dataset as JSON -- 475 fields per player, far more
# than the columns a free account displays. Rather than keeping a hand-written
# allowlist here (which silently drops any column whose internal id differs from
# its header, as Defense and BaseRunning do), the columns are read from the
# rendered table's data-col-id attributes. That is exactly the set the page put
# on screen: change the columns on the leaderboard and the script follows, and
# it never reaches past what was displayed.
#
# A few ids differ from the header text shown above them.
COL_ID_ALIAS = {
    "Defense": "Def",
    "BaseRunning": "BsR",
    "Position": "Pos",
}
# stored as fractions in the JSON, shown as percentages on the page
JSON_PCT = {"BB%", "K%", "LOB%", "GB%", "FB%", "LD%", "HR/FB", "K-BB%"}
BAT_MARKERS = {"PA", "wRC+", "OPS", "ISO", "Def", "BsR", "wOBA", "BABIP", "AVG", "SB"}


def export_kind(header):
    """'bat' or 'pit', decided by which marker columns the header carries."""
    p = len(PITCH_MARKERS & set(header))
    b = len(BAT_MARKERS & set(header))
    return "pit" if p > b else "bat"


COLMAP = {
    "Def": "Def",
    "BsR": "BsR",
    "ISO": "ISO",
    "HR/9": "HR9",
    "LOB%": "LOB_pct",
    "HR": "HR",
    "wRC+": "wRC_plus",
    "OPS": "OPS",
    # +WPA is NOT WPA. It is the sum of only the positive win-probability
    # swings, one half of the clutch decomposition (WPA = +WPA plus -WPA).
    # Mapping it onto WPA would silently mislabel it, so it gets its own column.
    "+WPA": "WPA_pos",
    "-WPA": "WPA_neg",
    "Clutch": "Clutch",
    "wOBA": "wOBA",
    "xwOBA": "xwOBA",
    "BABIP": "BABIP",
    "ERA": "ERA",
    "FIP": "FIP",
    "xFIP": "xFIP",
    "SIERA": "SIERA",
    "K-BB%": "K_BB_pct",
}

MULTI_TEAM = re.compile(r"^\d+\s*Tms?$", re.I)

# Columns we deliberately do NOT import. We already hold PA and IP from B-Ref;
# FanGraphs' copies are spent slots used to verify the join landed on the right
# player, so they are compared and reported rather than written.
VALIDATE = {"PA": "PA", "IP": "IP"}


# ------------------------------------------------------------------ parsing

def rtf_plain(s):
    """Minimal RTF -> text for a single cell."""
    s = re.sub(r"\{\\\*\\fldinst.*?\}", "", s, flags=re.S)
    s = re.sub(r"\\'([0-9a-fA-F]{2})",
               lambda m: bytes([int(m.group(1), 16)]).decode("cp1252", "replace"), s)
    s = re.sub(r"\\u(-?\d+)\s?\??", lambda m: chr(int(m.group(1)) % 65536), s)
    s = re.sub(r"\\[a-zA-Z]+-?\d*\s?", "", s)
    return s.replace("{", "").replace("}", "").strip()


def parse_saved_page(path):
    """
    Read a leaderboard page saved from the browser.

    The page is a Next.js app that server-renders its dataset into a
    __NEXT_DATA__ script tag, so the numbers are already in the file -- no
    request is made and nothing is scraped out of the rendered table. Each row
    carries xMLBAMID, which is a direct join key: no Chadwick crosswalk and no
    name matching, which is where every join error so far has come from.
    """
    raw = open(path, encoding="utf-8", errors="replace").read()
    m = re.search(r'<script id="__NEXT_DATA__" type="application/json">(.*?)</script>',
                  raw, re.S)
    if not m:
        raise SystemExit(
            "{}: no __NEXT_DATA__ block. Save the page as Web Page, Complete "
            "(or via the AppleScript) rather than as text.".format(path))
    blob = json.loads(m.group(1))

    table = None
    for q in blob["props"]["pageProps"]["dehydratedState"]["queries"]:
        data = q.get("state", {}).get("data", {})
        if isinstance(data, dict) and isinstance(data.get("data"), list) \
                and len(data["data"]) > 50:
            table = data["data"]
            break
    if table is None:
        raise SystemExit("{}: found no leaderboard rows.".format(path))

    # Columns the page actually rendered, in order, deduped: the sticky
    # left-hand column means each header appears twice in the markup.
    ids, seen_id = [], set()
    for cid in re.findall(r'<th[^>]*data-col-id="([^"]+)"', raw):
        if cid not in seen_id:
            seen_id.add(cid)
            ids.append(cid)
    if not ids:
        raise SystemExit("{}: found no column headers.".format(path))

    present, labels = [], []
    for cid in ids:
        if cid in ("Name", "Team"):
            continue
        label = COL_ID_ALIAS.get(cid, cid)
        if cid in table[0]:
            present.append((cid, label))
            labels.append(label)
    kind = export_kind(labels)

    rows = []
    for src in table:
        pos = ""
        mm = re.search(r"position=([A-Za-z0-9%/]+)", src.get("Name") or "")
        if mm:
            pos = mm.group(1).replace("%2F", "/")
        team = re.sub(r"<[^>]+>", "", src.get("Team") or "").strip()

        row = {
            "_fgid": str(src.get("playerid") or "").strip(),
            "_mlbam": str(src.get("xMLBAMID") or "").strip(),
            "_name": (src.get("PlayerName") or "").strip(),
            "_team": team,
            "_pos": pos,
        }
        for cid, label in present:
            v = src.get(cid)
            if v is None or v == "":
                continue
            if label in VALIDATE:
                row["_validate_" + label] = v
                continue
            if label in JSON_PCT and isinstance(v, float) and abs(v) <= 2:
                v = round(v * 100, 1)
            elif isinstance(v, float):
                v = round(v, 3)
            target = BY_KIND[label][kind] if label in BY_KIND else COLMAP.get(label)
            if target:
                row[target] = v
        rows.append(row)

    return ["#", "Name", "Team"] + labels, rows


def parse_export(path):
    """
    Return (header_list, [row_dict]).

    Each row_dict has _fgid, _pos, _name, _team plus one entry per mapped stat.
    """
    # TextEdit saves .rtfd when the pasted content carries an image, which the
    # FanGraphs page does. An .rtfd is a directory bundle, not a file -- the RTF
    # itself lives inside it as TXT.rtf.
    if path.lower().endswith((".html", ".htm")):
        return parse_saved_page(path)

    if os.path.isdir(path):
        inner = os.path.join(path, "TXT.rtf")
        if not os.path.exists(inner):
            cands = [f for f in sorted(os.listdir(path)) if f.lower().endswith(".rtf")]
            if not cands:
                raise SystemExit("{}: bundle contains no .rtf".format(path))
            inner = os.path.join(path, cands[0])
        sys.stderr.write("  ({} -> {})\n".format(os.path.basename(path),
                                                 os.path.basename(inner)))
        path = inner

    raw = open(path, encoding="utf-8", errors="replace").read()

    if "\\rtf" not in raw[:200]:
        raise SystemExit(
            "{}: not an RTF paste. Paste into TextEdit and save as .rtf so the\n"
            "player-page links survive -- a plain .txt loses them and the join\n"
            "falls back to name matching.".format(path))

    # \cellx<number> is a column-position token that starts with the literal
    # string \cell, so it has to go before splitting rows into cells
    raw = re.sub(r"\\cellx\d+", " ", raw)

    header, rows = None, []
    for seg in raw.split("\\row"):
        if "\\cell" not in seg:
            continue
        cells = [c for c in (rtf_plain(x) for x in seg.split("\\cell")[:-1]) if c]
        links = [l for l in re.findall(r'HYPERLINK "([^"]*)"', seg) if "/players/" in l]

        if header is None and not links:
            # the header row is the last chunk of the page-chrome blob
            for i, c in enumerate(cells):
                if c == "Name":
                    header = ["#"] + cells[i:]
                    break
            continue

        if header is None or not links:
            continue

        vals = cells[-len(header):]
        if len(vals) != len(header):
            continue

        m = re.search(r"/players/[^/]*/(\d+)/", links[0])
        p = re.search(r"position=([^\"&]*)", links[0])
        row = {"_fgid": m.group(1) if m else "",
               "_pos": (p.group(1).replace("%2F", "/") if p else "")}
        kind = export_kind(header)
        for h, v in zip(header, vals):
            if h == "Name" and "_name" not in row:
                row["_name"] = v
            elif h == "Team":
                row["_team"] = v
            elif h in VALIDATE:
                row["_validate_" + h] = v
            elif h in BY_KIND:
                row[BY_KIND[h][kind]] = v
            elif h in COLMAP:
                row[COLMAP[h]] = v
        rows.append(row)

    if header is None:
        raise SystemExit("{}: could not find a header row.".format(path))

    # FanGraphs renders each row twice (fixed name column + scrolling body) and
    # both copies are identical, so duplicates have to go. But with Split Teams
    # ticked a traded player legitimately appears once per team, so the key is
    # (id, team) -- deduping on id alone silently drops every stint but the
    # first, which is a wrong number rather than a missing one.
    seen, uniq = set(), []
    for r in rows:
        key = (r["_fgid"], r.get("_team", ""))
        if r["_fgid"] and key not in seen:
            seen.add(key)
            uniq.append(r)
    return header, uniq


# ------------------------------------------------------------------ joining

def norm_name(s):
    s = re.sub(r"[.\u2019']", "", s or "")
    s = re.sub(r"\s+(Jr|Sr|II|III|IV)$", "", s.strip(), flags=re.I)
    try:
        import unicodedata
        s = "".join(c for c in unicodedata.normalize("NFD", s)
                    if unicodedata.category(c) != "Mn")
    except Exception:
        pass
    return re.sub(r"\s+", " ", s).strip().lower()


def fg_innings(v):
    """
    FanGraphs writes innings in baseball notation: 9.1 is nine and one third,
    9.2 is nine and two thirds. B-Ref's flat file gives thirds of an inning as
    IPouts, which refresh.py turns into true decimal. Comparing the two as raw
    floats makes every fractional-inning pitcher look like a mismatch.
    """
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    whole = int(f)
    frac = round((f - whole) * 10)
    if frac == 1:
        return whole + 1.0 / 3.0
    if frac == 2:
        return whole + 2.0 / 3.0
    return float(whole)


def _pct(v):
    """FanGraphs writes rate columns as '9.4 %'. Store the number."""
    if isinstance(v, str) and v.strip().endswith("%"):
        return v.strip()[:-1].strip()
    return v


def merge(season_rows, fg_rows, stats_present, allow_season_totals=False):
    by_fgid = defaultdict(list)
    by_mlbam = defaultdict(list)
    by_name = defaultdict(list)
    for r in season_rows:
        if r.get("fangraphs_id"):
            by_fgid[r["fangraphs_id"]].append(r)
        if r.get("mlbam_id"):
            by_mlbam[str(r["mlbam_id"])].append(r)
        by_name[norm_name(r.get("name"))].append(r)

    matched = name_matched = unmatched = split_needed = 0
    overlay, misses, mismatches = {}, [], []

    # how many stints the export itself lists for each player
    fg_stints = defaultdict(int)
    for f in fg_rows:
        fg_stints[f["_fgid"]] += 1

    for f in fg_rows:
        fg_team = (f.get("_team") or "").strip()
        season_total = bool(MULTI_TEAM.match(fg_team))
        key = norm_name(f.get("_name", ""))

        # MLBAM id first when the export carries one: both sides key on it, so
        # there is nothing to look up and nothing to get wrong.
        cand = by_mlbam.get(f.get("_mlbam") or "\x00", []) or by_fgid.get(f["_fgid"], [])
        via_name = False
        if not cand:
            cand = by_name.get(key, [])
            via_name = True

        if season_total:
            targets = cand
        else:
            exact = [c for c in cand if (c.get("team") or "") == fg_team]
            if exact:
                targets = exact
            elif len(cand) == 1 and fg_stints[f["_fgid"]] == 1:
                # one stint on both sides: tolerate a team-code difference rather
                # than drop the player
                targets = cand
            else:
                # The id matched a player but not this stint -- which happens when
                # our row for this team carries no FanGraphs id. Retry by name
                # constrained to the team. Never fall back to "any stint": writing
                # one club's line onto another is a wrong number, and a wrong
                # number is worse than a reported miss.
                targets = [c for c in by_name.get(key, []) if (c.get("team") or "") == fg_team]
                via_name = bool(targets)

        if not targets:
            unmatched += 1
            misses.append((f.get("_name", "?"), f.get("_team", "?"), f["_fgid"]))
            continue

        # a "2 Tms" line is a season total; our rows are per stint, so applying
        # it to each stint would double count. Flag rather than corrupt.
        if season_total and len(targets) > 1:
            if not allow_season_totals:
                split_needed += 1
                continue
            # Season line onto stint rows. Only defensible if the page then
            # compares it against bWAR_season rather than the stint bWAR, which
            # is what the season_line flag tells the renderer to do.
            for t in targets:
                t["season_line"] = "1"

        # Spent-slot validation: FanGraphs PA/IP against the B-Ref figure.
        # The two snapshots are rarely from the same moment -- B-Ref is fetched
        # live while the FanGraphs export is whenever you last copied it -- so a
        # B-Ref-ahead gap means stale exports, not a bad join. Only FanGraphs
        # being ahead is impossible and therefore suspicious.
        for fg_col, our_col in VALIDATE.items():
            raw = f.get("_validate_" + fg_col)
            if raw in (None, "") or season_total:
                continue
            got = fg_innings(raw) if fg_col == "IP" else None
            if got is None:
                try:
                    got = float(raw)
                except (TypeError, ValueError):
                    continue
            for t in targets:
                have = t.get(our_col, "")
                if have in ("", None):
                    continue
                try:
                    have = float(have)
                except ValueError:
                    continue
                diff = have - got          # positive = B-Ref ahead
                if abs(diff) <= 0.4:
                    continue
                kind = "stale" if diff > 0 else "SUSPECT"
                mismatches.append((f.get("_name", "?"), f.get("_team", "?"),
                                   fg_col, round(got, 2), have, diff, kind))

        for t in targets:
            for col in stats_present:
                if f.get(col, "") != "":
                    t[col] = _pct(f[col])
            if f.get("_pos"):
                t["fg_pos"] = f["_pos"]
            if not t.get("fangraphs_id"):
                t["fangraphs_id"] = f["_fgid"]
                overlay[t["mlbam_id"]] = f["_fgid"]
        matched += 1
        if via_name:
            name_matched += 1

    return dict(matched=matched, name_matched=name_matched, unmatched=unmatched,
                split_needed=split_needed, overlay=overlay, misses=misses,
                mismatches=mismatches)


def _sum(row, *keys):
    """Sum the halves that exist; blank only if none do."""
    vals = []
    for k in keys:
        try:
            vals.append(float(row.get(k, "")))
        except (TypeError, ValueError):
            pass
    return round(sum(vals), 2) if vals else ""


def derive(rows):
    """Recombine two-way halves, then avgWAR."""
    two_way = 0
    for r in rows:
        has_bat = r.get("fWAR_bat", "") != ""
        has_pit = r.get("fWAR_pitch", "") != ""
        # B-Ref's WAR is already batting plus pitching; FanGraphs publishes the
        # two halves on separate leaderboards, so sum them to match.
        if has_bat or has_pit:
            r["fWAR"] = round(float(_sum(r, "fWAR_bat", "fWAR_pitch")), 1)
        if r.get("WPA_bat", "") != "" or r.get("WPA_pitch", "") != "":
            r["WPA"] = _sum(r, "WPA_bat", "WPA_pitch")
        if has_bat and has_pit:
            two_way += 1

    filled = 0
    for r in rows:
        try:
            f, b = float(r.get("fWAR", "")), float(r.get("bWAR", ""))
        except (TypeError, ValueError):
            r["avgWAR"] = r.get("avgWAR", "")
            continue
        if r.get("season_line") == "1":
            try:
                b = float(r.get("bWAR_season", b))
            except (TypeError, ValueError):
                pass
        avg = (f + b) / 2.0
        r["avgWAR"] = round(avg, 1)
        filled += 1
        r["delta_abs"] = round(abs(f - b), 1)
        # WAR/162 stays blank on purpose: the denominator is still undecided
        # (player games vs team games, and pitchers need a different unit).
        # See OPEN_ISSUES.md item 3.
    sys.stderr.write("  {} two-way rows had both fWAR halves summed\n".format(two_way))
    return filled


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("exports", nargs="+", help="FanGraphs .rtf paste files")
    ap.add_argument("--season", type=int, default=2026)
    ap.add_argument("--csv", default=None)
    ap.add_argument("--overlay", default="overlay.csv")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--allow-season-totals", action="store_true",
                    help="apply multi-team season lines to stint rows and mark them; "
                         "ticking Split Teams on the leaderboard is better")
    args = ap.parse_args()

    src = args.csv or os.path.join("data", "mlb_{}.csv".format(args.season))
    with open(src, encoding="utf-8-sig", newline="") as fh:
        reader = csv.DictReader(fh)
        season_rows = list(reader)
        fieldnames = list(reader.fieldnames or [])

    if len(season_rows) < 100:
        sys.stderr.write(
            "WARNING: {} has only {} rows. If you ran test_pipeline.py after\n"
            "refresh.py, the fixtures overwrote your real data. Re-run\n"
            "  python3 refresh.py\n"
            "before merging.\n\n".format(src, len(season_rows)))

    all_overlay, total = {}, 0
    for path in args.exports:
        header, fg_rows = parse_export(path)
        kind = export_kind(header)
        stats = sorted({COLMAP[h] for h in header if h in COLMAP} |
                       {BY_KIND[h][kind] for h in header if h in BY_KIND})
        sys.stderr.write("{}\n  {} players | columns: {}\n".format(
            os.path.basename(path), len(fg_rows), ", ".join(stats) or "(none recognised)"))

        for col in stats + ["fg_pos"]:
            if col not in fieldnames:
                fieldnames.append(col)

        res = merge(season_rows, fg_rows, stats, args.allow_season_totals)
        all_overlay.update(res["overlay"])
        total += res["matched"]

        sys.stderr.write("  matched {} ({} by name, not id)\n".format(
            res["matched"], res["name_matched"]))
        if res["split_needed"]:
            sys.stderr.write(
                "  {} multi-team players SKIPPED -- their line is a season total\n"
                "    and ours are per stint. Re-pull with 'Split Teams' ticked.\n"
                .format(res["split_needed"]))
        if res["mismatches"]:
            stale = [m for m in res["mismatches"] if m[6] == "stale"]
            suspect = [m for m in res["mismatches"] if m[6] == "SUSPECT"]
            if stale:
                worst = max(m[5] for m in stale)
                sys.stderr.write(
                    "  {} rows where B-Ref is ahead of this export (max +{:.1f}).\n"
                    "    Expected: B-Ref was fetched just now, the export is older.\n"
                    "    Re-copy from FanGraphs the same day you refresh to keep\n"
                    "    fWAR and bWAR on the same games.\n".format(len(stale), worst))
            if suspect:
                sys.stderr.write(
                    "  {} rows where FANGRAPHS is ahead of B-Ref -- not possible from\n"
                    "    staleness, so check these for a bad join:\n".format(len(suspect)))
                for n, t, c, a, b, d, _k in suspect[:10]:
                    sys.stderr.write("      {:<24} {:<6} {} fg={} bref={}\n".format(n, t, c, a, b))
        if res["unmatched"]:
            sys.stderr.write("  {} unmatched:\n".format(res["unmatched"]))
            for n, t, i in res["misses"][:15]:
                sys.stderr.write("      {:<26} {:<7} fg {}\n".format(n, t, i))
            if len(res["misses"]) > 15:
                sys.stderr.write("      ... and {} more\n".format(len(res["misses"]) - 15))
        sys.stderr.write("\n")

    for col in ("fWAR", "WPA", "fWAR_bat", "fWAR_pitch", "WPA_bat", "WPA_pitch",
                "avgWAR", "WAR162", "season_line", "delta_abs"):
        if col not in fieldnames:
            fieldnames.append(col)
    filled = derive(season_rows)

    if args.dry_run:
        sys.stderr.write("dry run, nothing written\n")
        return 0

    with open(src, "w", encoding="utf-8-sig", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=fieldnames, extrasaction="ignore")
        w.writeheader()
        for r in season_rows:
            w.writerow({k: ("" if r.get(k) is None else r.get(k)) for k in fieldnames})

    try:
        with open("sources.json", "r", encoding="utf-8") as fh:
            meta = json.load(fh)
    except (OSError, ValueError):
        meta = {}
    meta["fangraphs"] = {
        os.path.basename(p.rstrip("/")):
            datetime.datetime.fromtimestamp(os.path.getmtime(p)).isoformat(timespec="minutes")
        for p in args.exports if os.path.exists(p)
    }
    with open("sources.json", "w", encoding="utf-8") as fh:
        json.dump(meta, fh, indent=2)

    if all_overlay:
        with open(args.overlay, "w", encoding="utf-8", newline="") as fh:
            w = csv.writer(fh)
            w.writerow(["key_mlbam", "key_fangraphs"])
            for k in sorted(all_overlay, key=lambda x: int(x)):
                w.writerow([k, all_overlay[k]])

    sys.stderr.write("Wrote {}\n  {} rows now have both WARs\n".format(src, filled))
    if all_overlay:
        sys.stderr.write("  {} new MLBAM->FanGraphs pairs -> {}\n".format(
            len(all_overlay), args.overlay))
    return 0


if __name__ == "__main__":
    sys.exit(main())

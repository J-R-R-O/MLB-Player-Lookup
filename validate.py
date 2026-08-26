#!/usr/bin/env python3
"""
validate.py -- consistency checks on data/mlb_<season>.csv.

Every build of this project so far has shipped at least one wrong number that was
caught by eye. This exists so the catching is not by eye. Run it after every
refresh + merge and before publishing.

  python3 validate.py
  python3 validate.py --season 2025 --verbose

Exit code 0 if nothing failed, 1 otherwise. WARN lines do not fail the run --
they flag things worth a look that are not necessarily wrong.

Stdlib only.
"""

import argparse
import csv
import os
import sys
from collections import Counter, defaultdict

PASS, WARN, FAIL = "PASS", "WARN", "FAIL"

# Plausible ranges. Deliberately wide -- these catch structural breakage
# (a column shifted, a units change, a bad parse), not unusual players.
# column -> (low, high, which sample column gates it, minimum for a hard failure)
# A rate stat has to be judged against its own denominator: a 483 wRC+ is
# nonsense on 400 plate appearances and completely normal on two.
RANGES = {
    "age":        (16, 50, None, 0),
    "bWAR":       (-5, 15, None, 0),
    "fWAR":       (-5, 15, None, 0),
    "G":          (0, 165, None, 0),
    "G_bat":      (0, 165, None, 0),
    "G_pitch":    (0, 110, None, 0),
    "IP":         (0, 300, None, 0),
    "PA":         (0, 800, None, 0),
    "wRC_plus":   (-100, 400, "PA", 25),
    "OPS_plus":   (-100, 400, "PA", 25),
    "OPS":        (0, 2.5, "PA", 25),
    "ISO":        (0, 1.2, "PA", 25),
    "BB_pct":     (0, 60, "PA", 25),
    "K_pct":      (0, 100, "PA", 25),
    "ERA_plus":   (0, 1000, "IP", 10),
    "ERA":        (0, 100, "IP", 10),
    "FIP":        (-2, 30, "IP", 10),
    "xFIP":       (0, 20, "IP", 10),
    "BB_pct_p":   (0, 60, "IP", 10),
    "K_pct_p":    (0, 100, "IP", 10),
    "LOB_pct":    (0, 110, "IP", 10),
    "HR9":        (0, 15, "IP", 10),
}


class Report:
    def __init__(self, verbose=False):
        self.rows = []
        self.verbose = verbose

    def add(self, level, name, detail="", examples=None):
        self.rows.append((level, name, detail, examples or []))

    def check(self, name, ok, detail="", examples=None, warn_only=False):
        self.add(PASS if ok else (WARN if warn_only else FAIL), name, detail, examples)

    def show(self):
        width = max(len(r[1]) for r in self.rows) + 2
        for level, name, detail, ex in self.rows:
            mark = {PASS: "  ok  ", WARN: " WARN ", FAIL: " FAIL "}[level]
            print("{} {:<{w}} {}".format(mark, name, detail, w=width))
            if ex and (level != PASS or self.verbose):
                for e in ex[:8]:
                    print("        {}".format(e))
                if len(ex) > 8:
                    print("        ... and {} more".format(len(ex) - 8))
        n_fail = sum(1 for r in self.rows if r[0] == FAIL)
        n_warn = sum(1 for r in self.rows if r[0] == WARN)
        print()
        print("{} checks | {} failed | {} warnings".format(len(self.rows), n_fail, n_warn))
        return n_fail


def num(v):
    if v is None or v == "":
        return None
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def close(a, b, tol=0.051):
    return a is not None and b is not None and abs(a - b) <= tol


def run(rows, rep):
    n = len(rows)

    # ---- structure -------------------------------------------------------
    rep.check("row count plausible", 800 <= n <= 2200, "{} rows".format(n))
    players = {r["mlbam_id"] for r in rows}
    rep.check("player count plausible", 700 <= len(players) <= 1800,
              "{} players".format(len(players)))

    dupes = [k for k, c in Counter((r["mlbam_id"], r["team"]) for r in rows).items() if c > 1]
    rep.check("no duplicate player-team rows", not dupes,
              "{} duplicated".format(len(dupes)), ["{} on {}".format(*d) for d in dupes])

    blank = [r["name"] for r in rows if not r.get("name")]
    rep.check("every row has a name", not blank, "{} blank".format(len(blank)))

    # one FanGraphs id must not map to two different people
    fg2mlb = defaultdict(set)
    for r in rows:
        if r.get("fangraphs_id"):
            fg2mlb[r["fangraphs_id"]].add(r["mlbam_id"])
    collide = {k: v for k, v in fg2mlb.items() if len(v) > 1}
    rep.check("FanGraphs ids map 1:1 to players", not collide,
              "{} collide".format(len(collide)),
              ["fg {} -> mlbam {}".format(k, sorted(v)) for k, v in collide.items()])

    # ---- arithmetic ------------------------------------------------------
    bad = []
    for r in rows:
        b, bb, bp = num(r.get("bWAR")), num(r.get("bWAR_bat")), num(r.get("bWAR_pitch"))
        if b is None:
            continue
        if bb is None and bp is None:
            continue
        halves = sum(x for x in (bb, bp) if x is not None)
        if not close(b, halves, 0.11):
            bad.append("{} {}: bWAR {} != bat {} + pitch {}".format(
                r["name"], r["team"], b, bb, bp))
    rep.check("bWAR = bWAR_bat + bWAR_pitch", not bad, "{} mismatched".format(len(bad)), bad)

    bad = []
    for r in rows:
        f, fb, fp = num(r.get("fWAR")), num(r.get("fWAR_bat")), num(r.get("fWAR_pitch"))
        if f is None or (fb is None and fp is None):
            continue
        halves = sum(x for x in (fb, fp) if x is not None)
        if not close(f, halves, 0.11):
            bad.append("{} {}: fWAR {} != bat {} + pitch {}".format(
                r["name"], r["team"], f, fb, fp))
    rep.check("fWAR = fWAR_bat + fWAR_pitch", not bad, "{} mismatched".format(len(bad)), bad)

    bad = []
    for r in rows:
        f, b, a = num(r.get("fWAR")), num(r.get("bWAR")), num(r.get("avgWAR"))
        if None in (f, b, a):
            continue
        if not close(a, (f + b) / 2.0):
            bad.append("{} {}: avgWAR {} != mean({}, {})".format(r["name"], r["team"], a, f, b))
    rep.check("avgWAR = mean(fWAR, bWAR)", not bad, "{} mismatched".format(len(bad)), bad)

    by_player = defaultdict(list)
    for r in rows:
        by_player[r["mlbam_id"]].append(r)
    bad = []
    for pid, rs in by_player.items():
        tot = sum(num(r.get("bWAR")) or 0 for r in rs)
        stated = num(rs[0].get("bWAR_season"))
        # each stint is rounded before it lands in the file, so a 3-stint player
        # can drift by a few hundredths against the unrounded season figure
        if stated is not None and not close(tot, stated, 0.06 * len(rs) + 0.05):
            bad.append("{}: stints sum to {:.1f}, bWAR_season says {}".format(
                rs[0]["name"], tot, stated))
    rep.check("bWAR_season = sum of stints", not bad, "{} mismatched".format(len(bad)), bad)

    bad = []
    for pid, rs in by_player.items():
        stated = int(num(rs[0].get("n_teams")) or 1)
        teams = {r["team"] for r in rs}
        listed = set((rs[0].get("teams_season") or "").split("/")) - {""}
        if stated != len(rs) or (listed and listed != teams):
            bad.append("{}: {} rows, n_teams={}, teams_season={}".format(
                rs[0]["name"], len(rs), stated, rs[0].get("teams_season")))
    rep.check("n_teams and teams_season match the rows", not bad,
              "{} inconsistent".format(len(bad)), bad)

    # ---- ranges ----------------------------------------------------------
    out, out_tiny = [], []
    for col, (lo, hi, gate, minimum) in RANGES.items():
        for r in rows:
            v = num(r.get(col))
            if v is None or lo <= v <= hi:
                continue
            msg = "{} {} {}={} (expected {}..{}".format(r["name"], r["team"], col, v, lo, hi)
            if gate:
                msg += ", on {} {}".format(num(r.get(gate)) or 0, gate)
            msg += ")"
            small = gate is not None and (num(r.get(gate)) or 0) < minimum
            (out_tiny if small else out).append(msg)
    rep.check("values in range (meaningful samples)", not out,
              "{} outside".format(len(out)), out)
    rep.check("values in range (below sample threshold)", not out_tiny,
              "{} outside -- small samples do this legitimately".format(len(out_tiny)),
              out_tiny, warn_only=True)

    bad = [r["name"] for r in rows
           if r.get("age_precise") and not (
               r["age_precise"].count(".") == 1
               and len(r["age_precise"].split(".")[1]) == 2
               and 0 <= int(r["age_precise"].split(".")[1]) <= 11)]
    rep.check("age months are 2 digits, 00-11", not bad, "{} malformed".format(len(bad)), bad)

    # ---- coverage --------------------------------------------------------
    hitters = [r for r in rows if (num(r.get("PA")) or 0) >= 20]
    missing = [r["name"] + " " + r["team"] for r in hitters if not r.get("wRC_plus")]
    rep.check("hitters with 20+ PA have wRC+", not missing,
              "{} of {} missing".format(len(missing), len(hitters)), missing, warn_only=True)

    pitchers = [r for r in rows if (num(r.get("IP")) or 0) >= 5]
    missing = [r["name"] + " " + r["team"] for r in pitchers if not r.get("ERA")]
    rep.check("pitchers with 5+ IP have ERA", not missing,
              "{} of {} missing".format(len(missing), len(pitchers)), missing, warn_only=True)

    both = sum(1 for r in rows if r.get("fWAR") and r.get("bWAR"))
    rep.check("fWAR coverage", both / n >= 0.95,
              "{}/{} rows ({:.1%})".format(both, n, both / n))

    no_pos = sum(1 for r in rows if not r.get("pos") and not r.get("fg_pos"))
    rep.check("every row has a position", not no_pos, "{} missing".format(no_pos),
              warn_only=True)

    two_way = [r for r in rows if r.get("fWAR_bat") and r.get("fWAR_pitch")]
    rep.check("two-way rows present", len(two_way) > 0,
              "{} rows carry both fWAR halves".format(len(two_way)))

    # ---- physical impossibility -----------------------------------------
    # A player cannot bat more than about 7 times or pitch more than 9 innings
    # in a game. Extra innings stretch both, hence the headroom. This is the
    # check that would have caught the G column taking a pitcher's batting games
    # instead of his pitching games.
    bad = []
    for r in rows:
        g, pa = num(r.get("G")), num(r.get("PA"))
        if g and pa and pa / g > 8.0:
            bad.append("{} {}: {} PA in {} G = {:.1f} per game".format(
                r["name"], r["team"], int(pa), int(g), pa / g))
    rep.check("PA per game <= 8", not bad, "{} impossible".format(len(bad)), bad)

    bad = []
    for r in rows:
        g, ip = num(r.get("G")), num(r.get("IP"))
        if g and ip and ip / g > 9.5:
            bad.append("{} {}: {} IP in {} G = {:.1f} per game".format(
                r["name"], r["team"], ip, int(g), ip / g))
    rep.check("IP per game <= 9.5", not bad, "{} impossible".format(len(bad)), bad)

    bad = []
    for r in rows:
        gs, g = num(r.get("GS")), num(r.get("G"))
        if gs and g and gs > g:
            bad.append("{} {}: {} starts in {} games".format(
                r["name"], r["team"], int(gs), int(g)))
    rep.check("games started <= games", not bad, "{} impossible".format(len(bad)), bad)

    bad = []
    for r in rows:
        g, gb, gp = num(r.get("G")), num(r.get("G_bat")), num(r.get("G_pitch"))
        halves = [x for x in (gb, gp) if x is not None]
        if g is not None and halves and abs(g - max(halves)) > 0.5:
            bad.append("{} {}: G {} != max(bat {}, pitch {})".format(
                r["name"], r["team"], g, gb, gp))
    rep.check("G = max(G_bat, G_pitch)", not bad, "{} mismatched".format(len(bad)), bad)

    # ---- global calibration ----------------------------------------------
    # B-Ref sets replacement level so the whole league produces about 1000 WAR
    # over a full season. If the total is far off, something structural is wrong
    # -- rows dropped, rows duplicated, a column misread -- in a way no
    # per-player check would notice.
    tot_b = sum(num(r.get("bWAR")) or 0 for r in rows)
    games = max((num(r.get("G")) or 0) for r in rows) or 162
    frac = min(games / 162.0, 1.0)
    lo, hi = 700 * frac, 1300 * frac
    rep.check("league total bWAR near 1000/season",
              lo <= tot_b <= hi,
              "{:.0f} WAR at {:.0%} of a season (expect {:.0f}-{:.0f})".format(
                  tot_b, frac, lo, hi))

    tot_f = sum(num(r.get("fWAR")) or 0 for r in rows)
    rep.check("league total fWAR near total bWAR",
              abs(tot_f - tot_b) < 0.25 * max(tot_b, 1),
              "fWAR {:.0f} vs bWAR {:.0f}".format(tot_f, tot_b))

    # The two systems disagree by design but measure the same thing. A weak
    # correlation would mean the join is scrambling players, which per-row
    # checks cannot see because every individual value looks fine.
    pairs = [(num(r.get("fWAR")), num(r.get("bWAR"))) for r in rows]
    pairs = [(f, b) for f, b in pairs if f is not None and b is not None]
    if len(pairs) > 50:
        n_p = len(pairs)
        mf = sum(f for f, _ in pairs) / n_p
        mb = sum(b for _, b in pairs) / n_p
        cov = sum((f - mf) * (b - mb) for f, b in pairs)
        sf = sum((f - mf) ** 2 for f, _ in pairs) ** 0.5
        sb = sum((b - mb) ** 2 for _, b in pairs) ** 0.5
        r_corr = cov / (sf * sb) if sf and sb else 0
        rep.check("fWAR and bWAR correlate", r_corr >= 0.75,
                  "r = {:.3f} across {} players".format(r_corr, n_p))

    # ---- ambiguous name joins --------------------------------------------
    # Roughly a fifth of rows join by name because Chadwick lacks the id. That is
    # safe only while the name is unique. Duplicate names in the same season are
    # exactly where a name join silently attaches one player's stats to another.
    name_ids = defaultdict(set)
    for r in rows:
        name_ids[(r.get("name") or "").strip().lower()].add(r["mlbam_id"])
    shared = {k: v for k, v in name_ids.items() if len(v) > 1}
    at_risk = []
    for r in rows:
        nm = (r.get("name") or "").strip().lower()
        if nm in shared and not r.get("fangraphs_id"):
            at_risk.append("{} {} (name shared by {} players, no FanGraphs id)".format(
                r["name"], r["team"], len(shared[nm])))
    rep.check("no name-joined rows with a duplicated name", not at_risk,
              "{} at risk of a wrong join".format(len(at_risk)), at_risk)
    if shared:
        rep.add(PASS, "duplicate names in the league",
                "{} names shared by 2+ players".format(len(shared)),
                sorted("{} ({} players)".format(k.title(), len(v)) for k, v in shared.items()))

    # ---- source freshness ------------------------------------------------
    try:
        import json as _j
        with open("sources.json", encoding="utf-8") as fh:
            meta = _j.load(fh)
        import datetime as _dt
        b = _dt.datetime.fromisoformat(meta["bref"]).date()
        f = min(_dt.datetime.fromisoformat(v).date()
                for v in meta["fangraphs"].values())
        gap = (b - f).days
        rep.check("sources captured within a day of each other", gap <= 1,
                  "B-Ref {}, FanGraphs export {} ({} day gap)".format(b, f, gap),
                  ["fWAR is behind bWAR by {} days of games, which lands in the "
                   "delta column".format(gap)] if gap > 1 else [],
                  warn_only=True)
    except Exception:
        rep.check("sources captured within a day of each other", True,
                  "sources.json not found -- run refresh.py and merge again",
                  warn_only=True)

    # ---- pitcher sanity --------------------------------------------------
    bad = []
    for r in rows:
        era, ip = num(r.get("ERA")), num(r.get("IP"))
        if era is not None and (ip is None or ip == 0):
            bad.append("{} {}: has ERA {} but no IP".format(r["name"], r["team"], era))
    rep.check("no ERA without innings", not bad, "{} rows".format(len(bad)), bad)

    bad = []
    for r in rows:
        wrc, pa = num(r.get("wRC_plus")), num(r.get("PA"))
        if wrc is not None and (pa is None or pa == 0):
            bad.append("{} {}: has wRC+ {} but no PA".format(r["name"], r["team"], wrc))
    rep.check("no wRC+ without plate appearances", not bad, "{} rows".format(len(bad)), bad)

    return by_player


def outliers(rows, k=8):
    """Print the extremes for eyeballing. Not a check -- a prompt to look."""
    def top(key, label, absolute=False, fmt="{:.1f}"):
        vals = [(abs(num(r[key])) if absolute else num(r[key]), r)
                for r in rows if num(r.get(key)) is not None]
        vals.sort(key=lambda x: -x[0])
        print("\n  {}".format(label))
        for v, r in vals[:k]:
            shown = num(r[key])
            print("    {:<26} {:<4} {}".format(r["name"][:25], r["team"], fmt.format(shown)))

    print("\n" + "-" * 60)
    print("Extremes -- worth a glance, not necessarily wrong")

    # The gate separating mop-up duty from real two-way usage is a guess about
    # this distribution. Print it so it can be set from the data.
    np = [(float(r["IP"]), r) for r in rows
          if (r.get("pos") or "") not in ("P", "TWP") and num(r.get("IP"))]
    np.sort(key=lambda x: -x[0])
    if np:
        print("\n  most innings by a non-pitcher (only StatsAPI P and TWP get a "
              "pitching role)")
        for ip, r in np[:8]:
            print("    {:<26} {:<4} {:>6} IP  {:>4} G  pos {}".format(
                r["name"][:25], r["team"], ip, r.get("G", ""), r.get("pos", "")))
    top("delta_abs" if any(r.get("delta_abs") for r in rows) else "fWAR",
        "largest |fWAR - bWAR|", fmt="{:+.1f}")
    top("fWAR", "highest fWAR")
    top("bWAR", "highest bWAR")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--season", type=int, default=2026)
    ap.add_argument("--csv", default=None)
    ap.add_argument("--verbose", action="store_true", help="show examples for passing checks too")
    ap.add_argument("--no-outliers", action="store_true")
    args = ap.parse_args()

    src = args.csv or os.path.join("data", "mlb_{}.csv".format(args.season))
    if not os.path.exists(src):
        sys.exit("{} not found. Run refresh.py first.".format(src))
    with open(src, encoding="utf-8-sig", newline="") as fh:
        rows = list(csv.DictReader(fh))

    print("Validating {} ({} rows)\n".format(src, len(rows)))
    rep = Report(args.verbose)
    run(rows, rep)
    n_fail = rep.show()

    if not args.no_outliers:
        # delta_abs is written by merge_fangraphs; derive it if absent
        for r in rows:
            if not r.get("delta_abs"):
                f, b = num(r.get("fWAR")), num(r.get("bWAR"))
                r["delta_abs"] = "" if None in (f, b) else round(abs(f - b), 1)
        outliers(rows)

    print()
    return 1 if n_fail else 0


if __name__ == "__main__":
    sys.exit(main())

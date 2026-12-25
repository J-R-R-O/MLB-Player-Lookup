#!/usr/bin/env python3
"""
render.py -- turn data/mlb_<season>.csv into a single self-contained index.html.

No frameworks, no webfonts, no external requests.

  python3 render.py
  python3 render.py --season 2025 --out public/index.html
  python3 render.py --no-shade        # plain table, no distribution colouring
"""

import argparse
import csv
import datetime
import html
import os
import re
from collections import defaultdict

BREF_URL = "https://www.baseball-reference.com/players/{initial}/{id}.shtml"
FG_URL = "https://www.fangraphs.com/statss.aspx?playerid={id}"
SAVANT_URL = "https://baseballsavant.mlb.com/savant-player/{id}"

# Tail cuts for shading. Percentiles rather than standard deviations: WAR, IP and
# PA are all right skewed with a heavy pile near zero, so "2 sd from the mean"
# lands somewhere different on each column and flags almost nothing on some.
# Percentiles say the same thing everywhere -- this is the top/bottom n%.
CUT_OUTER, CUT_INNER = 3.0, 12.0

# Distributions are computed within a bucket, never across. A reliever's 65 games
# and a starter's 31 are not the same fact.
BUCKETS = ("bat", "sp", "rp")

# columns compared by absolute value rather than signed value
ABS_COLS = {"delta"}

# StatsAPI position codes that mean "this person pitches for a living".
# TWP is its two-way designation -- Ohtani carries it, which is a cleaner signal
# than any innings threshold could be.
PITCHING_POS = {"P", "TWP"}

# Spoken names for each position code, folded into the search index so that
# "catcher", "catch" and "cat" all find catchers. Searching the bare code is
# useless for the one-letter ones -- "c" matches half the league's surnames and
# every Chicago and Cincinnati player. Plurals are spelled out because the match
# is a substring test: "catcher" does not contain "catchers".
POS_WORDS = {
    "C":    "c catcher catchers backstop",
    "1B":   "1b first base firstbase baseman 1st inf infield infielder infielders",
    "2B":   "2b second base secondbase baseman 2nd inf infield infielder infielders middle",
    "3B":   "3b third base thirdbase baseman 3rd hot corner inf infield infielder infielders",
    "SS":   "ss shortstop shortstops short stop inf infield infielder infielders middle",
    "LF":   "lf left field leftfield leftfielder of outfield outfielder outfielders corner",
    "CF":   "cf center field centerfield centerfielder centre of outfield outfielder outfielders up the middle",
    "RF":   "rf right field rightfield rightfielder of outfield outfielder outfielders corner",
    "OF":   "of outfield outfielder outfielders",
    "IF":   "if inf infield infielder infielders utility",
    "DH":   "dh designated hitter hitters",
    "P":    "p pitcher pitchers",
    "SP":   "sp starter starters starting pitcher pitchers rotation",
    "ACE":  "ace aces sp starter starters starting pitcher pitchers rotation number one no1",
    "RP":   "rp reliever relievers relief pitcher pitchers bullpen pen",
    "UTIL": "util utility",
}

# Search vocabulary for teams: nicknames, cities, states, regions, and themes.
# Written per team so each entry reads as one thought.
#
# Atlanta appears without a nickname anywhere on this page. Cleveland changed
# theirs; Atlanta has not. See the footer.
TEAM_WORDS = {
    "ARI": "arizona diamondbacks dbacks d-backs snakes phoenix az southwest desert "
           "animal animals expansion dome retractable bandbox",
    "ATL": "atlanta georgia ga south southeast dixie original16",
    "BAL": "baltimore orioles os birds bird birdie birdies maryland md "
           "animal animals wings flight east coast original16",
    "BOS": "boston red sox redsox bosox massachusetts mass ma new england "
           "northeast east coast original16 fenway bandbox",
    "CHC": "chicago cubs cubbies northside wrigley illinois il midwest great lakes "
           "animal animals original16 bandbox",
    "CHW": "chicago white sox whitesox chisox southside illinois il midwest great lakes "
           "original16",
    "CIN": "cincinnati reds redlegs ohio oh midwest original16 bandbox",
    "CLE": "cleveland guardians ohio oh midwest great lakes original16",
    "COL": "colorado rockies denver co mountain west expansion coors bandbox",
    "DET": "detroit tigers michigan mi midwest great lakes animal animals original16",
    "HOU": "houston astros texas tx south southwest flight space dome retractable",
    "KCR": "kansas city royals kc missouri mo kansas ks midwest",
    "LAA": "los angeles angels anaheim la california ca west coast socal wings flight",
    "LAD": "los angeles dodgers la california ca west coast socal original16 "
           "pitcher park pitchers park",
    "MIA": "miami marlins florida fl south southeast expansion dome retractable "
           "animal animals pitcher park pitchers park",
    "MIL": "milwaukee brewers brew crew wisconsin wi midwest great lakes "
           "dome retractable",
    "MIN": "minnesota twins minneapolis st paul mn midwest great lakes original16",
    "NYM": "new york mets queens ny northeast new england east coast expansion pitcher park pitchers park",
    "NYY": "new york yankees bronx bombers pinstripes ny northeast new england east coast original16 "
           "bandbox",
    "ATH": "athletics as a's oakland sacramento sac las vegas vegas nevada nv "
           "california ca bay area bay west coast original16",
    "OAK": "athletics as a's oakland sacramento sac las vegas vegas nevada nv "
           "california ca bay area bay west coast original16",
    "PHI": "philadelphia phillies phils pennsylvania pa northeast east coast new england "
           "original16 bandbox",
    "PIT": "pittsburgh pirates bucs buccos pennsylvania pa midwest original16 "
           "pitcher park pitchers park",
    "SDP": "san diego padres friars california ca west coast socal expansion "
           "pitcher park pitchers park",
    "SEA": "seattle mariners ms washington wa pacific northwest pnw west coast expansion "
           "dome retractable pitcher park pitchers park",
    "SFG": "san francisco giants sf sanfran frisco the city california ca bay area bay "
           "west coast norcal original16 pitcher park pitchers park",
    "STL": "st louis saint louis cardinals cards redbirds birds bird birdie birdies "
           "missouri mo illinois il midwest animal animals wings flight original16",
    "TBR": "tampa bay rays devil rays florida fl south southeast expansion "
           "animal animals wings dome",
    "TEX": "texas rangers arlington dallas fort worth tx south southwest "
           "dome retractable bandbox",
    "TOR": "toronto blue jays bluejays bj jays birds bird birdie birdies ontario canada cn "
           "canadian great lakes northeast new england animal animals wings flight "
           "dome retractable",
    "WSN": "washington nationals nats dc district columbia northeast east coast "
           "expansion",
}

DIVISIONS = {
    "ALE": ["BAL", "BOS", "NYY", "TBR", "TOR"],
    "ALC": ["CHW", "CLE", "DET", "KCR", "MIN"],
    "ALW": ["HOU", "LAA", "ATH", "OAK", "SEA", "TEX"],
    "NLE": ["ATL", "MIA", "NYM", "PHI", "WSN"],
    "NLC": ["CHC", "CIN", "MIL", "PIT", "STL"],
    "NLW": ["ARI", "COL", "LAD", "SDP", "SFG"],
}
TEAM_DIV = {t: d for d, ts in DIVISIONS.items() for t in ts}


ACE_TOP_N = 15          # avgWAR rank that qualifies outright
ACE_PCTILE = 15.0       # "top 15%" for innings, ERA and xFIP
ACE_CRITERIA_NEEDED = 2


def mark_aces(rows):
    """
    Flag starters as aces.

    Qualify by clearing any two of: best starter on the team by any of the three
    WAR figures, top 15% of starters in innings, in ERA, or in xFIP. Or outright
    by finishing top 15 among starters in avgWAR.

    Only pure SP are eligible and only they form the comparison pool -- a
    swingman is not an ace, and leaving swingmen in would drag the innings
    distribution down and make the innings test too easy to clear.

    Stints are aggregated per player, so a starter traded in July is measured on
    his season rather than on two half seasons. Innings and WAR add exactly; ERA
    and xFIP are innings-weighted, which is an approximation, but it only ever
    decides which side of a threshold someone falls on.
    """
    sp = [r for r in rows if (r.get("_plabel") or "") == "SP"]
    if len(sp) < 30:
        return 0

    agg = {}
    for r in sp:
        a = agg.setdefault(r["mlbam_id"], {"ip": 0.0, "war": 0.0, "erw": 0.0,
                                           "xfw": 0.0, "eip": 0.0, "xip": 0.0,
                                           "rows": []})
        ip = fnum(r.get("IP")) or 0.0
        a["ip"] += ip
        a["war"] += fnum(r.get("avgWAR")) or 0.0
        if fnum(r.get("ERA")) is not None:
            a["erw"] += fnum(r["ERA"]) * ip
            a["eip"] += ip
        if fnum(r.get("xFIP")) is not None:
            a["xfw"] += fnum(r["xFIP"]) * ip
            a["xip"] += ip
        a["rows"].append(r)
    for a in agg.values():
        a["era"] = a["erw"] / a["eip"] if a["eip"] else None
        a["xfip"] = a["xfw"] / a["xip"] if a["xip"] else None

    ip_cut = pctile(sorted(a["ip"] for a in agg.values()), 100 - ACE_PCTILE)
    eras = sorted(a["era"] for a in agg.values() if a["era"] is not None)
    xfips = sorted(a["xfip"] for a in agg.values() if a["xfip"] is not None)
    era_cut = pctile(eras, ACE_PCTILE) if eras else None
    xfip_cut = pctile(xfips, ACE_PCTILE) if xfips else None

    # best starter on each club, by any of the three WAR figures
    best = set()
    for key in ("avgWAR", "fWAR", "bWAR"):
        by_team = defaultdict(list)
        for r in sp:
            v = fnum(r.get(key))
            if v is not None:
                by_team[r.get("team")].append((v, r["mlbam_id"]))
        for team, vals in by_team.items():
            if vals:
                best.add(max(vals)[1])

    top_war = {pid for pid, _ in sorted(agg.items(), key=lambda kv: -kv[1]["war"])[:ACE_TOP_N]}

    n = 0
    for pid, a in agg.items():
        met = sum([
            pid in best,
            ip_cut is not None and a["ip"] >= ip_cut,
            era_cut is not None and a["era"] is not None and a["era"] <= era_cut,
            xfip_cut is not None and a["xfip"] is not None and a["xfip"] <= xfip_cut,
        ])
        if met >= ACE_CRITERIA_NEEDED or pid in top_war:
            n += 1
            for r in a["rows"]:
                r["_plabel"] = "ACE"
    return n


LEADER_N = 10          # per league, for the Cy Young and RotY groups
CY_MIN_IP = 10.0       # last year's vote-getters drop off below this


def read_awards(path="awards.csv"):
    """Prior-season award voting, by name. Columns: year,award,league,player."""
    out = defaultdict(list)
    try:
        with open(path, encoding="utf-8-sig", newline="") as fh:
            for row in csv.DictReader(fh):
                who = norm_key(row.get("player") or "")
                award = (row.get("award") or "").strip().lower()
                if who and award:
                    out[award].append(who)
    except OSError:
        pass
    return out


def mark_groups(rows):
    """
    Award-shaped search groups.

    Leaders are taken per league rather than league-wide: the ten best pitchers
    in baseball are not the ten a Cy Young ballot chooses from, and in a lopsided
    year that would hand one league most of the list.

    Stints are aggregated so a traded player is ranked on his season.
    """
    awards = read_awards()
    tally = {}
    for r in rows:
        pid = r["mlbam_id"]
        t = tally.setdefault(pid, {"war": 0.0, "ip": 0.0, "pa": 0.0,
                                   "lg": "", "rows": []})
        t["war"] += fnum(r.get("avgWAR")) or 0.0
        t["ip"] += fnum(r.get("IP")) or 0.0
        t["pa"] += fnum(r.get("PA")) or 0.0
        # League straight from the division table: _grp is not built until
        # after this runs, and reading it here left every league blank, which
        # silently emptied the per-league leader lists.
        t["lg"] = t["lg"] or TEAM_DIV.get(r.get("team", ""), "")[:2] or (r.get("lg") or "")
        t["rows"].append(r)

    def top_per_league(pool, n=LEADER_N):
        picked = set()
        for lg in ("AL", "NL"):
            ranked = sorted((p for p in pool if tally[p]["lg"] == lg),
                            key=lambda p: -tally[p]["war"])
            picked.update(ranked[:n])
        return picked

    pitchers = [p for p, t in tally.items()
                if t["ip"] > 0 and any(x.get("_plabel") for x in t["rows"])]
    cy = top_per_league(pitchers)
    # Last year's ballot, for comparison -- but only while they are still
    # pitching. Someone who got votes and then blew out an elbow is not part of
    # this year's conversation.
    prior_cy = set(awards.get("cy", []))
    if prior_cy:
        for pid, t in tally.items():
            if norm_key(t["rows"][0]["name"]) in prior_cy and t["ip"] >= CY_MIN_IP:
                cy.add(pid)

    rookies = [p for p, t in tally.items() if t["rows"][0].get("rookie") == "1"]
    roty = top_per_league(rookies)

    for pid, t in tally.items():
        extra = []
        if pid in cy:
            extra.append("cy cyyoung cy young")
        if t["rows"][0].get("rookie") == "1":
            extra.append("rookie rookies")
        if pid in roty:
            extra.append("roty rookie of the year")
        if t["rows"][0].get("npb") == "1":
            extra.append("npb japan japanese nippon")
        country = (t["rows"][0].get("birth_country") or "").strip()
        if country:
            extra.append(country.lower())
        for r in t["rows"]:
            r["_groups"] = " ".join(extra)
    return len(cy), len(rookies), len(roty)


def read_aliases(path="search_aliases.csv"):
    """
    Hand-added search terms, keyed to a player name.

    For things the data cannot know: that the Rogers brothers are twins, that
    Tyler throws submarine. Columns are term,player,note -- one row per pair, so
    a term can point at several players and a player can collect several terms.
    """
    out = defaultdict(list)
    try:
        with open(path, encoding="utf-8-sig", newline="") as fh:
            for row in csv.DictReader(fh):
                term = (row.get("term") or "").strip()
                who = norm_key(row.get("player") or "")
                if term and who and not term.startswith("#"):
                    out[who].append(term)
    except OSError:
        pass
    return out


def norm_key(s):
    """Fold a name for matching: no accents, no punctuation, lowercase."""
    try:
        import unicodedata
        s = "".join(c for c in unicodedata.normalize("NFD", s)
                    if unicodedata.category(c) != "Mn")
    except Exception:
        pass
    return re.sub(r"[^a-z0-9 ]", "", s.lower()).strip()


def read_overrides(path="positions.csv"):
    """
    Manual position corrections, keyed by MLBAM id or by name.

    Playing time cannot express what a player is. Casey Schmitt is a plus third
    baseman who has barely played third because Chapman is there; the innings say
    LF and 1B. FanGraphs' label has the opposite failure, crediting positions from
    long-past appearances -- which is how Alvarez becomes DH/OF. Neither is
    fixable by a better threshold, so this file wins over both.
    """
    out = {}
    try:
        with open(path, encoding="utf-8-sig", newline="") as fh:
            for row in csv.DictReader(fh):
                key = (row.get("player") or "").strip()
                pos = (row.get("position") or "").strip()
                if key and pos and not key.startswith("#"):
                    out[key.lower()] = pos
    except OSError:
        pass
    return out

# Shortcut views. Each is the set of sort keys visible in that mode; the view
# also filters rows to players who actually did that thing, so a two-way player
# appears under both.
VIEWS = {
    "bat": ["team", "pos", "age", "g", "pa", "fwar", "bwar", "delta", "avg",
            "wrc", "opsp", "ops", "iso", "bbpct", "kpct", "def", "bsr", "wpa"],
    "pit": ["team", "pos", "age", "g", "ip", "fwar", "bwar", "delta", "avg",
            "era", "erap", "fip", "xfip", "kpctp", "bbpctp", "hr9", "lob", "wpa"],
    # A starter is judged on workload and run prevention over long outings, so
    # innings per start earns a slot. A reliever's line is short enough that
    # sequencing dominates it, which is what strand rate measures -- the same
    # number means something different in the two roles.
    "SP":  ["team", "age", "g", "ip", "ipg", "fwar", "bwar", "delta", "avg",
            "era", "erap", "fip", "xfip", "kpctp", "bbpctp", "hr9", "wpa"],
    "RP":  ["team", "age", "g", "ip", "fwar", "bwar", "delta", "avg",
            "era", "erap", "fip", "xfip", "kpctp", "bbpctp", "lob", "hr9", "wpa"],
    "all": ["team", "pos", "age", "g", "pa", "ip", "fwar", "bwar", "delta",
            "avg", "wrc", "opsp", "era", "erap"],
    "rookie": ["team", "pos", "age", "g", "pa", "ip", "fwar", "bwar", "delta",
               "avg", "wrc", "opsp", "era", "erap", "fip"],
}
BUCKET_MIN = {"bat": ("PA", 100), "sp": ("IP", 30), "rp": ("IP", 15)}

# column -> (bucket scope, direction)
#   "hi"      higher is better
#   "lo"      lower is better
#   "neutral" both tails are merely notable; cool/warm tint instead of good/bad
SHADE = {
    "age_precise": (BUCKETS, "neutral"),
    "G":      (BUCKETS, "hi"),
    "PA":     (("bat",), "hi"),
    "IP":     (("sp", "rp"), "hi"),
    "IP_G":   (("sp", "rp"), "hi"),
    "fWAR":   (BUCKETS, "hi"),
    "bWAR":   (BUCKETS, "hi"),
    "avgWAR": (BUCKETS, "hi"),
    "WAR162": (BUCKETS, "hi"),
    # Magnitude is the question ("how much do the two systems disagree"), so the
    # tails are folded together: shading and sorting use |delta|, the cell still
    # shows the sign because which system is higher is worth seeing.
    "delta":  (BUCKETS, "mag"),
    "wRC_plus": (("bat",), "hi"),
    "OPS_plus": (("bat",), "hi"),
    "OPS":      (("bat",), "hi"),
    "OAA":      (("bat",), "hi"),
    "wOBA":     (("bat",), "hi"),
    "xwOBA":    (("bat",), "hi"),
    "BABIP":    (("bat",), "neutral"),
    "WPA_pos":  (BUCKETS, "hi"),
    "Def":      (("bat",), "hi"),
    "BsR":      (("bat",), "hi"),
    "ISO":      (("bat",), "hi"),
    "HR":       (("bat",), "hi"),
    "HR9":      (("sp", "rp"), "lo"),
    "LOB_pct":  (("sp", "rp"), "hi"),
    # a strikeout means opposite things depending on which end of it you are on,
    # so direction is per bucket rather than per column
    "K_pct":    (("bat",), "lo"),
    "BB_pct":   (("bat",), "hi"),
    "K_pct_p":  (("sp", "rp"), "hi"),
    "BB_pct_p": (("sp", "rp"), "lo"),
    "ERA_plus": (("sp", "rp"), "hi"),
    "ERA":      (("sp", "rp"), "lo"),
    "FIP":      (("sp", "rp"), "lo"),
    "xFIP":     (("sp", "rp"), "lo"),
    "WPA":      (BUCKETS, "hi"),
}

# Every possible column in display order.
# key, label, css class, sort key, decimals, always shown
# key, label, css class, sort key, decimals, keep-if-empty, on-by-default
SPEC = [
    ("name",        "Player",  "name",      "name",  None, True,  True),
    ("team",        "Tm",      "tm",        "team",  None, True,  True),
    ("pos_display", "Pos",     "pos",       "pos",   None, True,  True),
    ("age_precise", "Age",     "n",         "age",   None, True,  True),
    ("G",           "G",       "n hide-sm", "g",     0,    True,  True),
    ("PA",          "PA",      "n hide-sm", "pa",    0,    True,  True),
    ("IP",          "IP",      "n hide-sm", "ip",    1,    True,  True),
    ("IP_G",        "IP/G",    "n hide-sm", "ipg",   2,    False, False),
    ("fWAR",        "fWAR",    "n",         "fwar",  1,    True,  True),
    ("bWAR",        "bWAR",    "n",         "bwar",  1,    True,  True),
    ("delta",       "&Delta;", "n",         "delta", 1,    True,  True),
    ("avgWAR",      "avgWAR",  "n",         "avg",   1,    False, True),
    ("WAR162",      "/162",    "n",         "w162",  1,    False, False),
    ("wRC_plus",    "wRC+",    "n",         "wrc",   0,    True,  True),
    ("OPS_plus",    "OPS+",    "n",         "opsp",  0,    True,  True),
    ("OPS",         "OPS",     "n hide-sm", "ops",   3,    False, True),
    ("ISO",         "ISO",     "n hide-sm", "iso",   3,    False, False),
    ("wOBA",        "wOBA",    "n hide-sm", "woba",  3,    False, False),
    ("xwOBA",       "xwOBA",   "n hide-sm", "xwoba", 3,    False, False),
    ("BABIP",       "BABIP",   "n hide-sm", "babip", 3,    False, False),
    ("BB_pct",      "BB%",     "n hide-sm", "bbpct", 1,    False, False),
    ("K_pct",       "K%",      "n hide-sm", "kpct",  1,    False, False),
    ("K_pct_p",     "K%&#8202;p", "n hide-sm", "kpctp", 1,  False, False),
    ("BB_pct_p",    "BB%&#8202;p","n hide-sm", "bbpctp",1,  False, False),
    ("Def",         "Def",     "n hide-sm", "def",   1,    False, False),
    ("BsR",         "BsR",     "n hide-sm", "bsr",   1,    False, False),
    ("HR",          "HR",      "n hide-sm", "hr",    0,    False, False),
    ("ERA",         "ERA",     "n hide-sm", "era",   2,    False, True),
    ("ERA_plus",    "ERA+",    "n hide-sm", "erap",  0,    True,  True),
    ("FIP",         "FIP",     "n hide-sm", "fip",   2,    False, True),
    ("xFIP",        "xFIP",    "n hide-sm", "xfip",  2,    False, True),
    ("HR9",         "HR/9",    "n hide-sm", "hr9",   2,    False, False),
    ("LOB_pct",     "LOB%",    "n hide-sm", "lob",   1,    False, False),
    ("WPA",         "WPA",     "n hide-sm", "wpa",   2,    False, True),
    ("WPA_pos",     "+WPA",    "n hide-sm", "wpap",  2,    False, False),
    ("OAA",         "OAA",     "n hide-sm", "oaa",   0,    False, False),
]

CSS = """
:root {
  --paper:#f6f7f6; --panel:#ffffff; --ink:#16191c; --muted:#6d777d;
  --rule:#dfe3e1; --rule-strong:#c3cbc7;
  --teal:#0f5f5c; --teal-soft:#e6efee; --amber:#8a6000; --amber-soft:#faf3e2;
  --g2:#c2e5c9; --g1:#e4f3e6; --r2:#f5cbc4; --r1:#fbe7e2;
  --cool:#d6e7f3; --cool1:#ecf4f9; --warm:#f0e2cd; --warm1:#f8f2e8;
  --pos:#1c6b3f; --neg:#9c2f24;
}
* { box-sizing:border-box; }
html { -webkit-text-size-adjust:100%; scroll-behavior:smooth; }
body { margin:0; background:var(--paper); color:var(--ink);
  font:15px/1.45 ui-sans-serif,-apple-system,"Segoe UI",Roboto,Helvetica,Arial,sans-serif; }
.num, td.n, th.n, td.tm {
  font-family:ui-monospace,SFMono-Regular,"SF Mono",Menlo,Consolas,monospace;
  font-variant-numeric:tabular-nums; font-feature-settings:"tnum" 1; }

header { position:sticky; top:0; z-index:30; background:var(--panel);
  border-bottom:1px solid var(--rule-strong); }
.bar { max-width:1320px; margin:0 auto; padding:14px 18px 12px; }
.titlerow { display:flex; align-items:baseline; gap:12px; flex-wrap:wrap; }
h1 { margin:0; font-size:19px; font-weight:650; letter-spacing:-.015em; }
h1 .season { color:var(--teal); font-weight:700; }
.about { font-size:12.5px; color:var(--teal); text-decoration:none;
  border-bottom:1px solid var(--teal); padding-bottom:1px; }
.about:hover { background:var(--teal-soft); }
.credit { margin-left:auto; text-align:right; font-size:11.5px; line-height:1.35;
  color:var(--muted); white-space:nowrap; }
.credit strong { display:block; font-weight:600; color:var(--ink); letter-spacing:-.005em; }
.credit a { color:var(--teal); text-decoration:none;
  border-bottom:1px solid var(--teal-soft); }
.credit a:hover { border-bottom-color:var(--teal); }
@media (max-width:820px) {
  .credit { margin-left:0; text-align:left; white-space:normal; flex-basis:100%; }
}
.sub { margin:3px 0 0; font-size:12.5px; color:var(--muted); }
.controls { display:flex; gap:10px; align-items:center; margin-top:11px; flex-wrap:wrap; }
#q { flex:1 1 240px; min-width:0; padding:8px 11px; font-size:15px;
  border:1px solid var(--rule-strong); border-radius:6px; background:var(--paper); color:var(--ink); }
#q:focus { outline:2px solid var(--teal); outline-offset:1px; border-color:var(--teal); }
.count { font-size:12.5px; color:var(--muted); white-space:nowrap; }
.views { display:flex; gap:0; margin-top:11px; border:1px solid var(--rule-strong);
  border-radius:8px; overflow:hidden; }
.views button { flex:1; font:inherit; font-size:14px; font-weight:550; padding:11px 8px;
  cursor:pointer; background:var(--panel); color:var(--muted); border:none;
  border-right:1px solid var(--rule-strong); }
.views button:last-child { border-right:none; }
.views button:hover { background:var(--teal-soft); color:var(--teal); }
.views button[aria-pressed="true"] { background:var(--teal); color:#fff; }
.views button:focus-visible { outline:2px solid var(--teal); outline-offset:-3px; }
.chips { display:flex; gap:5px; flex-wrap:wrap; margin-top:8px; align-items:center; }
.chips button { font:inherit; font-size:12px; padding:4px 10px; cursor:pointer;
  background:var(--panel); color:var(--muted); border:1px solid var(--rule-strong);
  border-radius:20px; }
.chips button:hover { border-color:var(--teal); color:var(--teal); }
.chips button[aria-pressed="true"] { background:var(--teal); border-color:var(--teal); color:#fff; }
.chips button:focus-visible { outline:2px solid var(--teal); outline-offset:2px; }
.chips .div { opacity:.55; margin:0 2px; }
#roles[hidden] { display:none; }
#roles { margin-top:6px; }
#roles .lbl { font-size:11px; text-transform:uppercase; letter-spacing:.05em;
  color:var(--muted); margin-right:3px; }
.colbtn { font:inherit; font-size:12.5px; padding:7px 11px; cursor:pointer; color:var(--teal);
  background:var(--teal-soft); border:1px solid var(--teal); border-radius:6px; white-space:nowrap; }
.colbtn:hover { background:var(--teal); color:#fff; }
.colbtn:focus-visible { outline:2px solid var(--teal); outline-offset:2px; }
#cols[hidden] { display:none; }
#cols { margin-top:10px; padding:11px 13px; background:var(--paper);
  border:1px solid var(--rule-strong); border-radius:7px;
  display:grid; grid-template-columns:repeat(auto-fill,minmax(112px,1fr)); gap:5px 14px; }
#cols label { display:flex; align-items:center; gap:6px; font-size:12.5px; cursor:pointer;
  color:var(--ink); }
#cols input { accent-color:var(--teal); margin:0; }
#cols .act { grid-column:1/-1; display:flex; gap:14px; padding-top:7px; margin-top:3px;
  border-top:1px solid var(--rule); }
#cols .act button { font:inherit; font-size:12px; background:none; border:none; padding:0;
  color:var(--teal); cursor:pointer; text-decoration:underline; }
.hint { font-size:12px; color:var(--muted); }
.try { display:flex; gap:5px; align-items:center; flex-wrap:wrap; margin-top:7px;
  font-size:12px; color:var(--muted); }
.try button { font:inherit; font-size:12px; padding:2px 8px; cursor:pointer; color:var(--teal);
  background:none; border:1px dashed var(--rule-strong); border-radius:4px; }
.try button:hover { border-color:var(--teal); border-style:solid; }
#empty { margin:28px 0; font-size:14px; color:var(--muted); }
#empty[hidden] { display:none; }
#empty button { font:inherit; color:var(--teal); background:none; border:none; padding:0;
  cursor:pointer; text-decoration:underline; }
kbd { font:11px/1 ui-monospace,monospace; border:1px solid var(--rule-strong);
  border-bottom-width:2px; border-radius:3px; padding:2px 4px; background:var(--paper); }

main { max-width:1320px; margin:0 auto; padding:0 18px 60px; }
table { width:100%; border-collapse:collapse; }
thead th { position:sticky; top:var(--head-h,96px); z-index:20; background:var(--paper);
  font-size:11px; font-weight:650; text-transform:uppercase; letter-spacing:.05em;
  color:var(--muted); text-align:left; padding:9px 7px 7px;
  border-bottom:1px solid var(--rule-strong); cursor:pointer; user-select:none; white-space:nowrap; }
thead th.n { text-align:right; }
thead th[aria-sort="ascending"]::after { content:" \\2191"; color:var(--teal); }
thead th[aria-sort="descending"]::after { content:" \\2193"; color:var(--teal); }
thead th:focus-visible { outline:2px solid var(--teal); outline-offset:-2px; }

tr.team th { position:sticky; top:calc(var(--head-h,96px) + 30px); z-index:10;
  background:var(--teal-soft); color:var(--teal); font-size:12px; font-weight:700;
  letter-spacing:.04em; text-transform:uppercase; text-align:left; padding:6px 8px;
  border-top:1px solid var(--rule-strong); border-bottom:1px solid var(--rule); }
tr.team th .tally { float:right; font-weight:500; opacity:.72; letter-spacing:0; }

tbody td { padding:5px 7px; border-bottom:1px solid var(--rule); white-space:nowrap; }
tbody td.n { text-align:right; }
tbody td.tm { font-size:12.5px; color:var(--muted); letter-spacing:.02em; }
tbody tr.p:hover td { background:rgba(15,95,92,.07); }
td.name a { color:var(--ink); text-decoration:none; border-bottom:1px solid var(--rule-strong); }
td.name a:hover { border-bottom-color:var(--teal); color:var(--teal); }
td.name .multi { font-size:10.5px; color:var(--muted); margin-left:5px; letter-spacing:.03em; }
td.pos { color:var(--muted); font-size:12.5px; }
td.n a { color:inherit; text-decoration:none; border-bottom:1px dotted var(--rule-strong); }
td.n a:hover { border-bottom-style:solid; border-bottom-color:var(--teal); }

td.todo { background:var(--amber-soft); }
td.todo a { color:var(--amber); border-bottom:1px dotted var(--amber); }
td.delta.up { color:var(--pos); } td.delta.down { color:var(--neg); }
td.delta.flat { color:var(--rule-strong); }

/* distribution shading -- only the tails are tinted, the middle stays clean */
td.s-hi2 { background:var(--g2); } td.s-hi1 { background:var(--g1); }
td.s-lo2 { background:var(--r2); } td.s-lo1 { background:var(--r1); }
td.s-n2  { background:var(--cool); } td.s-n1 { background:var(--cool1); }
td.s-p2  { background:var(--warm); } td.s-p1 { background:var(--warm1); }

footer { border-top:1px solid var(--rule-strong); background:var(--panel); padding:26px 18px 44px; }
.foot { max-width:1320px; margin:0 auto; font-size:13.5px; color:var(--muted); }
.foot h2 { font-size:13px; text-transform:uppercase; letter-spacing:.05em; color:var(--ink); margin:0 0 8px; }
.foot h2 + p, .foot .key + p { margin-top:0; }
.foot h2:not(:first-child) { margin-top:22px; }
.foot p { margin:0 0 12px; max-width:66ch; line-height:1.55; }
.foot a { color:var(--teal); }
.foot .links { display:flex; gap:16px; flex-wrap:wrap; margin:0 0 18px; padding:0; list-style:none; }
.key { display:flex; gap:5px; align-items:center; flex-wrap:wrap; margin:0 0 12px; font-size:12.5px; }
.key .sw { display:inline-block; width:24px; height:14px; border:1px solid var(--rule-strong); }
.key .sep { margin:0 7px; opacity:.5; }
.tip { display:flex; gap:20px; align-items:flex-start; flex-wrap:wrap; margin-bottom:6px; }
.tip img { width:112px; height:112px; border:1px solid var(--rule-strong); border-radius:8px;
  background:#fff; padding:5px; flex:none; }
.tip p { margin-bottom:9px; }
.reveal { font:inherit; font-size:13.5px; padding:6px 12px; cursor:pointer;
  color:var(--teal); background:var(--teal-soft); border:1px solid var(--teal); border-radius:5px; }
.reveal:hover { background:var(--teal); color:#fff; }
.reveal:focus-visible { outline:2px solid var(--teal); outline-offset:2px; }
a.revealed { font-family:ui-monospace,SFMono-Regular,Menlo,monospace; font-size:13.5px;
  color:var(--teal); background:var(--teal-soft); padding:6px 12px; border-radius:5px;
  text-decoration:none; border:1px solid var(--teal); }

@media (max-width:820px) {
  .hide-sm { display:none; }
  /* The table scrolls sideways inside main rather than scrolling the whole
     page. Scrolling the page instead drags the table out from under the
     masthead, which is sticky-top and so never moves horizontally.
     Cost of this choice: overflow-x forces overflow-y to compute to auto, so
     the column headers can no longer be sticky on mobile. Keeping the player
     name pinned matters more than keeping the headers pinned -- you can infer
     a column, you cannot infer whose row you are reading. */
  main { padding:0 0 40px; max-width:none; overflow-x:auto; }
  /* width:max-content only. min-width:100% used to force the table out to the
     full viewport, and with few columns showing, all that slack landed in the
     name cell -- a narrow table with a huge blank name column. Letting it size
     to its content leaves empty space to the right instead, which is correct. */
  table { width:max-content; }
  thead th, tr.team th { position:static; }
  /* the name header still pins horizontally so it stays over its column, but
     top:auto stops it inheriting the vertical offset and floating mid-table */
  thead th.name { position:sticky; left:0; top:auto; z-index:6; background:var(--paper); }
  tr.team th { background:var(--teal-soft); }
  .bar { padding:9px 11px 9px; }
  h1 { font-size:16px; }
  .sub { display:none; }
  .credit { font-size:10.5px; margin-top:2px; }
  .credit strong { display:inline; }
  .about { font-size:11.5px; }
  .views { margin-top:8px; }
  /* one swipeable row each instead of three wrapped rows of chips, which ate
     a third of a phone screen under a sticky header */
  .chips, .try { flex-wrap:nowrap; overflow-x:auto; scrollbar-width:none;
    -webkit-overflow-scrolling:touch; }
  .chips::-webkit-scrollbar, .try::-webkit-scrollbar { display:none; }
  .chips button, .try button { flex:none; }
  .try .hint { display:none; }
  #empty { padding:0 11px; }
  .views button { font-size:12.5px; padding:7px 4px; line-height:1.2; }
  .controls { margin-top:7px; gap:7px; }
  #q { padding:7px 9px; font-size:16px; flex-basis:150px; }   /* 16px stops iOS zooming on focus */
  .chips { margin-top:6px; }
  .try { margin-top:6px; }
  .colbtn { padding:6px 9px; font-size:12px; }
  body { font-size:13.5px; }
  tbody td, thead th { padding:4px 6px; }

  /* Scrolling right must not take the name with it. Without this you end up
     staring at a row of numbers with no idea whose they are. */
  td.name, th.name {
    position:sticky; left:0; z-index:5;
    background:var(--paper);
    box-shadow:1px 0 0 var(--rule-strong);
    max-width:132px; overflow:hidden; text-overflow:ellipsis;
  }
  thead th.name { z-index:22; }
  tbody tr.p:hover td.name { background:#eef1f0; }
  td.name .multi { display:none; }
  tr.team th { padding-left:11px; }
}
@media (max-width:820px) and (prefers-reduced-motion:no-preference) {
  main { -webkit-overflow-scrolling:touch; }
}
@media (prefers-reduced-motion:reduce) { html { scroll-behavior:auto; } * { transition:none !important; } }
"""

JS = """
const COLIDX = __IDX__;
const ABSCOLS = __ABS__;
const rows = Array.from(document.querySelectorAll('tbody tr.p'));
const teamRows = Array.from(document.querySelectorAll('tbody tr.team'));
const q = document.getElementById('q');
const count = document.getElementById('count');
const TOTAL = rows.length;

function norm(s){ return s.normalize('NFD').replace(/[\\u0300-\\u036f]/g,'').toLowerCase(); }
// padded with spaces so short terms can be matched as whole words
rows.forEach(r => r.dataset.hay = ' ' + norm(r.dataset.search).replace(/\\s+/g,' ') + ' ');

// Terms of three characters or fewer match whole words only. As substrings they
// are useless: "il" sits inside dozens of names and "kc" turns up in Miami.
// Longer terms stay substrings so "catch" still finds catchers.
function hasTerm(hay, t){
  return t.length <= 3 ? hay.indexOf(' ' + t + ' ') !== -1 : hay.indexOf(t) !== -1;
}

let roleFilter = null, grpFilter = '', proleFilter = '';
function filter(){
  // Commas mean AND: "NL, twin" is both, not either. Splitting on comma rather
  // than space keeps multi-word terms whole -- "great lakes" and "rookie of the
  // year" have to survive as phrases.
  const terms = q.value.split(',').map(t => norm(t.trim())).filter(Boolean);
  const term = terms.join(',');
  let shown = 0;
  rows.forEach(r => {
    const hit = (!terms.length || terms.every(t => hasTerm(r.dataset.hay, t))) &&
                (!roleFilter || r.dataset.roles.includes(roleFilter)) &&
                (!grpFilter || r.dataset.grp.split(' ').includes(grpFilter)) &&
                (!proleFilter || r.dataset.roles.split(' ').includes(proleFilter));
    r.hidden = !hit; if (hit) shown++; });
  teamRows.forEach(tr => {
    let n = 0, el = tr.nextElementSibling;
    while (el && !el.classList.contains('team')) {
      if (el.classList.contains('p') && !el.hidden) n++;
      el = el.nextElementSibling;
    }
    tr.hidden = n === 0;
    // the tally follows the filter: "4 of 59" is what you are looking at
    const tally = tr.querySelector('.tally');
    if (tally) {
      if (!tally.dataset.total) tally.dataset.total = tally.textContent;
      const all = parseInt(tally.dataset.total, 10);
      tally.textContent = n === all ? tally.dataset.total : n + ' of ' + all;
    }
  });
  count.textContent = (term || roleFilter || grpFilter || proleFilter)
    ? shown + ' of ' + TOTAL : TOTAL + ' players';
  document.getElementById('empty').hidden = shown !== 0;
  syncURL();
}
q.addEventListener('input', filter);
document.addEventListener('keydown', e => {
  if (e.key === '/' && document.activeElement !== q) { e.preventDefault(); q.focus(); q.select(); }
  if (e.key === 'Escape' && document.activeElement === q) { q.value=''; filter(); q.blur(); }
});

const tbody = document.querySelector('tbody');
const grouped = Array.from(tbody.children);
let sortCol = null, sortDir = 0;
document.querySelectorAll('thead th[data-key]').forEach(th => {
  th.tabIndex = 0;
  const go = () => {
    const key = th.dataset.key;
    if (sortCol === key) { sortDir = sortDir === -1 ? 1 : (sortDir === 1 ? 0 : -1); }
    else { sortCol = key; sortDir = th.dataset.type === 'text' ? 1 : -1; }
    document.querySelectorAll('thead th').forEach(o => o.removeAttribute('aria-sort'));
    if (sortDir === 0){ sortCol = null; tbody.replaceChildren(...grouped); filter(); return; }
    th.setAttribute('aria-sort', sortDir === 1 ? 'ascending' : 'descending');
    const numeric = th.dataset.type !== 'text';
    const ci = COLIDX[key];
    const useAbs = ABSCOLS.includes(key);
    const val = r => {
      const t = r.children[ci].textContent.trim();
      if (!numeric) return t;
      if (t === '') return null;
      const n = parseFloat(t);              // handles ".929", "+2.4", "27.05"
      if (isNaN(n)) return null;            // placeholder cells sink
      return useAbs ? Math.abs(n) : n;
    };
    const sorted = rows.slice().sort((a,b) => {
      const x = val(a), y = val(b);
      if (numeric){
        if (x === null && y === null) return 0;
        if (x === null) return 1;
        if (y === null) return -1;
        return (x - y) * sortDir;
      }
      return x.localeCompare(y) * sortDir;
    });
    teamRows.forEach(t => t.hidden = true);
    tbody.replaceChildren(...sorted);
  };
  th.addEventListener('click', go);
  th.addEventListener('keydown', e => { if (e.key === 'Enter' || e.key === ' '){ e.preventDefault(); go(); }});
});

const contactBtn = document.getElementById('reveal');
if (contactBtn) {
  contactBtn.addEventListener('click', () => {
    const a = document.createElement('a');
    const addr = String.fromCharCode.apply(null, __CONTACT__);
    a.href = 'ma' + 'ilto:' + addr;
    a.textContent = addr;
    a.className = 'revealed';
    contactBtn.replaceWith(a); a.focus();
  });
}

const head = document.querySelector('header');
const setH = () => document.documentElement.style.setProperty('--head-h', head.offsetHeight + 'px');
setH();

// ---- column visibility -------------------------------------------------
// One stylesheet rule per hidden column beats touching 1,400 rows of cells.
const DEFAULT_OFF = __OFF__;
const styleEl = document.createElement('style');
document.head.appendChild(styleEl);
const panel = document.getElementById('cols');
const colBtn = document.getElementById('colbtn');
const boxes = Array.from(panel.querySelectorAll('input[data-col]'));

function applyCols(){
  const hidden = boxes.filter(b => !b.checked).map(b => '.c-' + b.dataset.col);
  styleEl.textContent = hidden.length ? hidden.join(',') + '{display:none}' : '';
  try { localStorage.setItem('mlbcols', JSON.stringify(
    boxes.filter(b => !b.checked).map(b => b.dataset.col))); } catch(e){}
  setH();
}
function setBoxes(list){ boxes.forEach(b => b.checked = !list.includes(b.dataset.col)); }

let start = DEFAULT_OFF;
try { const saved = JSON.parse(localStorage.getItem('mlbcols')); if (Array.isArray(saved)) start = saved; } catch(e){}
setBoxes(start);

boxes.forEach(b => b.addEventListener('change', applyCols));
panel.querySelectorAll('button[data-all]').forEach(btn => {
  btn.addEventListener('click', () => {
    const m = btn.dataset.all;
    if (m === '1') boxes.forEach(b => b.checked = true);
    else if (m === '0') setBoxes(boxes.map(b => b.dataset.col).filter(c =>
      !['team','pos','age','fwar','bwar','delta'].includes(c)));
    else setBoxes(DEFAULT_OFF);
    applyCols();
  });
});
const grpBtns = Array.from(document.querySelectorAll('.chips button[data-grp]'));
grpBtns.forEach(b => b.addEventListener('click', () => {
  grpFilter = b.dataset.grp;
  grpBtns.forEach(o => o.setAttribute('aria-pressed', String(o === b)));
  try { localStorage.setItem('mlbgrp', grpFilter); } catch(e){}
  filter();
}));
try {
  const g = localStorage.getItem('mlbgrp');
  if (g) { const hit = grpBtns.find(b => b.dataset.grp === g); if (hit) hit.click(); }
} catch(e){}

const VIEWS = __VIEWS__;
const viewBtns = Array.from(document.querySelectorAll('.views button'));
const roleBar = document.getElementById('roles');
const proleBtns = Array.from(roleBar.querySelectorAll('button'));
proleBtns.forEach(b => b.addEventListener('click', () => {
  proleFilter = b.dataset.prole;
  proleBtns.forEach(o => o.setAttribute('aria-pressed', String(o === b)));
  // starters and relievers want different columns; "all pitchers" goes back
  // to the shared set
  const preset = VIEWS[proleFilter] || VIEWS['pit'];
  boxes.forEach(x => x.checked = preset.includes(x.dataset.col));
  applyCols();
  filter();
}));

function setView(v){
  roleFilter = (v === 'all') ? null : v;
  roleBar.hidden = (v !== 'pit');
  if (v !== 'pit') {
    proleFilter = '';
    proleBtns.forEach(o => o.setAttribute('aria-pressed', String(o.dataset.prole === '')));
  }
  const want = VIEWS[v];
  boxes.forEach(b => b.checked = want.includes(b.dataset.col));
  viewBtns.forEach(b => b.setAttribute('aria-pressed', String(b.dataset.view === v)));
  try { localStorage.setItem('mlbview', v); } catch(e){}
  applyCols();
  filter();
}
viewBtns.forEach(b => b.addEventListener('click', () => setView(b.dataset.view)));

colBtn.addEventListener('click', () => {
  const open = panel.hidden;
  panel.hidden = !open;
  colBtn.setAttribute('aria-expanded', String(open));
  setH();
});

window.addEventListener('resize', setH);
let startView = null;
try { startView = localStorage.getItem('mlbview'); } catch(e){}

// ---- shareable state ---------------------------------------------------
// ?q=rookie%2C+NL&view=pit&grp=NLW -- so a filtered table can be linked to.
// A link wins over whatever this browser last had saved.
var urlReady = false;   // var: filter() can run before this line does
function syncURL(){
  if (!urlReady) return;
  const p = new URLSearchParams();
  if (q.value.trim()) p.set('q', q.value.trim());
  const v = viewBtns.find(b => b.getAttribute('aria-pressed') === 'true');
  if (v && v.dataset.view !== 'all') p.set('view', v.dataset.view);
  if (grpFilter) p.set('grp', grpFilter);
  if (proleFilter) p.set('role', proleFilter);
  const s = p.toString();
  history.replaceState(null, '', s ? '?' + s : location.pathname);
}
const params = new URLSearchParams(location.search);
const linkView = params.get('view');
if (linkView && VIEWS[linkView]) startView = linkView;
if (startView && VIEWS[startView]) setView(startView);
else { applyCols(); filter(); }
if (params.has('grp')) { const hit = grpBtns.find(b => b.dataset.grp === params.get('grp')); if (hit) hit.click(); }
if (params.has('role') && startView === 'pit') { const hit = proleBtns.find(b => b.dataset.prole === params.get('role')); if (hit) hit.click(); }
if (params.has('q')) { q.value = params.get('q'); }
urlReady = true;
filter();

document.querySelectorAll('.try button').forEach(b => b.addEventListener('click', () => {
  q.value = b.textContent; filter(); q.focus();
}));
document.getElementById('clear').addEventListener('click', () => {
  q.value = '';
  setView('all');
  const all = grpBtns.find(b => b.dataset.grp === ''); if (all) all.click();
  filter(); q.focus();
});
"""


# ------------------------------------------------------------------ helpers

VENMO = "https://venmo.com/u/JRROh"

# Hover text for column headings. Short on purpose: the footer has the detail.
HEAD_TIPS = {
    "age_precise": "Age today, years.months (26.04 = 26 years 4 months)",
    "G": "Games, batting or pitching, whichever is more",
    "IP_G": "Innings per appearance",
    "fWAR": "FanGraphs WAR. Click a value for the player's FanGraphs page",
    "bWAR": "Baseball Reference WAR. Click a value for the player's B-Ref page",
    "delta": "fWAR minus bWAR. Sorts by size of the gap, either direction",
    "avgWAR": "Average of fWAR and bWAR",
    "WAR162": "avgWAR per 162 team games",
    "wRC_plus": "Weighted runs created, park and league adjusted. 100 is average",
    "OPS_plus": "OPS, park and league adjusted. 100 is average",
    "ISO": "Isolated power: SLG minus AVG",
    "BB_pct": "Walk rate as a hitter",
    "K_pct": "Strikeout rate as a hitter",
    "K_pct_p": "Strikeout rate as a pitcher",
    "BB_pct_p": "Walk rate as a pitcher",
    "Def": "FanGraphs defensive runs, position adjusted",
    "BsR": "FanGraphs baserunning runs",
    "ERA_plus": "ERA, park and league adjusted. 100 is average, higher is better",
    "FIP": "Fielding independent pitching: Ks, walks, HR",
    "xFIP": "FIP with a league-average home run rate",
    "HR9": "Home runs allowed per nine innings",
    "LOB_pct": "Strand rate",
    "WPA": "Win probability added",
    "WPA_pos": "Positive win probability added only",
    "OAA": "Outs above average (Statcast). Click for Savant",
}


def freshness(path="sources.json"):
    """
    How far the FanGraphs export lags the B-Ref pull.

    They are captured at different moments by design -- B-Ref is fetched live,
    the FanGraphs export is whenever it was last copied by hand. A one-day gap
    means a starter's fWAR is missing a start his bWAR already counts, which
    shows up in the delta column as a difference that is about timing rather
    than about methodology. Worth stating on the page.
    """
    import json as _j
    try:
        with open(path, encoding="utf-8") as fh:
            meta = _j.load(fh)
    except (OSError, ValueError):
        return "", 0
    bref = meta.get("bref")
    fg = sorted((meta.get("fangraphs") or {}).values())
    if not bref or not fg:
        return "", 0
    try:
        b = datetime.datetime.fromisoformat(bref)
        f = datetime.datetime.fromisoformat(fg[0])
    except ValueError:
        return "", 0
    days = (b.date() - f.date()).days
    if b.date() >= datetime.date(b.year, 10, 1):
        # The regular season is over and war_daily only carries regular-season
        # games, so the gap between the two pulls no longer means anything.
        return "Final {} regular-season numbers, pulled {}.".format(
            b.year, b.strftime("%b %-d")), 0
    if days <= 0:
        return "Both sources pulled {}.".format(b.strftime("%b %-d"), ), 0
    return ("Baseball Reference figures are current to {}; FanGraphs figures "
            "(fWAR, wRC+, ERA, FIP and the rest) are from an export taken {}, "
            "so they are {} day{} behind. Expect the delta column to carry a "
            "little of that timing gap for anyone who has played since."
            ).format(b.strftime("%b %-d"), f.strftime("%b %-d"),
                     days, "" if days == 1 else "s"), days


def read_qr(path="venmo_qr.png"):
    """Inline the Venmo QR if the file is there, so the page stays one file."""
    try:
        import base64
        with open(path, "rb") as fh:
            return "data:image/png;base64," + base64.b64encode(fh.read()).decode()
    except OSError:
        return ""


def read_contact(path="contact.txt"):
    """Contact address lives in a gitignored file so it never enters the repo."""
    try:
        with open(path, encoding="utf-8") as fh:
            addr = fh.read().strip()
    except OSError:
        return "[]", False
    if not addr or "@" not in addr:
        return "[]", False
    return "[" + ",".join(str(ord(c)) for c in addr) + "]", True


def fnum(v):
    if v is None or v == "":
        return None
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def fmt(v, dec=None):
    if v is None or v == "":
        return ""
    if dec is None:
        return html.escape(str(v))
    f = fnum(v)
    if f is None:
        return html.escape(str(v))
    out = "{:.{d}f}".format(f, d=dec)
    if out.startswith("-") and float(out) == 0:
        out = out[1:]                       # "-0.0" is rounding noise, not a sign
    # baseball convention: rate stats bounded by 1 lose the leading zero
    if dec == 3 and out.startswith(("0.", "-0.")):
        out = out.replace("0.", ".", 1)
    return out


def pctile(sorted_vals, p):
    """Linear-interpolated percentile; sorted_vals ascending."""
    if not sorted_vals:
        return None
    if len(sorted_vals) == 1:
        return sorted_vals[0]
    k = (len(sorted_vals) - 1) * (p / 100.0)
    lo = int(k)
    hi = min(lo + 1, len(sorted_vals) - 1)
    return sorted_vals[lo] + (sorted_vals[hi] - sorted_vals[lo]) * (k - lo)


def bucket_of(row):
    """
    Which distribution a row is shaded against: bat / sp / rp.

    Keyed to the same classification the Pos column displays, so a player never
    reads "RP" while being coloured against starters. Swingmen shade with
    starters, since they have to fall in one distribution even though they show
    up under both filters.
    """
    if (row.get("pos") or "") != "P":
        return "bat"
    return "rp" if (row.get("_plabel") or "") == "RP" else "sp"


def qualifies(row, bucket):
    col, minimum = BUCKET_MIN[bucket]
    return (fnum(row.get(col)) or 0) >= minimum


def build_cuts(rows):
    """
    Percentile cutoffs per (column, bucket).

    Distributions are built only from players clearing a playing-time bar, so a
    September callup with four plate appearances does not drag the reference
    points around. Shading is then applied to everyone, including him.
    """
    cuts = {}
    for key, (scopes, _direction) in SHADE.items():
        for b in scopes:
            vals = []
            for r in rows:
                if bucket_of(r) != b or not qualifies(r, b):
                    continue
                v = fnum(r.get(key))
                if v is not None:
                    vals.append(abs(v) if key in ABS_COLS else v)
            if len(vals) < 25:          # too thin to say anything about tails
                continue
            vals.sort()
            cuts[(key, b)] = (pctile(vals, CUT_OUTER), pctile(vals, CUT_INNER),
                              pctile(vals, 100 - CUT_INNER), pctile(vals, 100 - CUT_OUTER))
    return cuts


def shade_class(key, row, cuts):
    if key not in SHADE:
        return ""
    v = fnum(row.get(key))
    if v is None:
        return ""
    if key in ABS_COLS:
        v = abs(v)
    c = cuts.get((key, bucket_of(row)))
    if not c:
        return ""
    lo2, lo1, hi1, hi2 = c
    direction = SHADE[key][1]
    if isinstance(direction, dict):
        direction = direction.get(bucket_of(row), "hi")
    if direction == "mag":
        return " s-p2" if v >= hi2 else (" s-p1" if v >= hi1 else "")
    if direction == "neutral":
        if v >= hi2:
            return " s-p2"
        if v >= hi1:
            return " s-p1"
        if v <= lo2:
            return " s-n2"
        if v <= lo1:
            return " s-n1"
        return ""
    good_high = direction == "hi"
    if v >= hi2:
        return " s-hi2" if good_high else " s-lo2"
    if v >= hi1:
        return " s-hi1" if good_high else " s-lo1"
    if v <= lo2:
        return " s-lo2" if good_high else " s-hi2"
    if v <= lo1:
        return " s-lo1" if good_high else " s-hi1"
    return ""


SHADE_KEY = """
  <div class="key"><strong style="color:var(--ink)">Shading</strong>
    <span class="sep">&middot;</span>
    <span class="sw" style="background:var(--g1)"></span><span class="sw" style="background:var(--g2)"></span>
    top {inner:g}% / {outer:g}%
    <span class="sep">&middot;</span>
    <span class="sw" style="background:var(--r1)"></span><span class="sw" style="background:var(--r2)"></span>
    bottom {inner:g}% / {outer:g}%
    <span class="sep">&middot;</span>
    <span class="sw" style="background:var(--cool)"></span> young / low
    <span class="sw" style="background:var(--warm)"></span> old / high
  </div>
  <p>Green is good and red is bad. Blue and tan mark the ends of columns where
     neither end is better &mdash; age, and the gap between the two WARs.</p>
  <p>Each group is measured against itself. Hitters, starters and relievers get
     separate cutoffs, so a reliever's 65 games aren't held up against a
     starter's 31. The cutoffs are percentiles rather than standard deviations,
     because WAR and innings pile up near zero and trail off, and a fixed
     deviation from the mean lands somewhere different on every column. Players
     under 100 PA or 30 innings don't help set the cutoffs, but they are coloured
     against them.</p>
""".format(inner=CUT_INNER, outer=CUT_OUTER)


# ------------------------------------------------------------------ render

def render(rows, season, out_path, shade=True):
    generated = datetime.datetime.now().strftime("%b %-d, %Y at %-I:%M %p")
    codes, have_contact = read_contact()
    fresh_note, fresh_days = freshness()
    qr_src = read_qr()
    qr_html = ('<a href="{v}" target="_blank" rel="noopener">'
               '<img src="{q}" alt="Venmo QR code" width="112" height="112"></a>'
               ).format(v=VENMO, q=qr_src) if qr_src else ""

    # FanGraphs' player-page URLs carry a multi-position label (DH/OF, 2B/3B/SS)
    # which is strictly better than the StatsAPI single primary position.
    # Innings per appearance separates the three pitcher roles more honestly than
    # a start count does: an opener racks up "starts" of one inning, and a
    # swingman's start share swings wildly with roster need. What a pitcher is
    # asked to do in an outing is the stable signal.
    for r in rows:
        g, ip = fnum(r.get("G")), fnum(r.get("IP"))
        r["IP_G"] = round(ip / g, 2) if g and ip else ""
        r["_prole"] = ""      # filter tags; "SP RP" puts a swingman in both lists
        r["_plabel"] = ""     # what the Pos column shows
        if not ip:
            continue
        # A position player who threw a mop-up inning is not a reliever. Rather
        # than guess an innings threshold, use the roster designation: StatsAPI
        # marks genuine two-way players TWP. Everyone else with innings is a
        # catcher finishing a blowout -- the leaders top out around 8 IP, which
        # no sane threshold separates from a part-time two-way player anyway.
        if (r.get("pos") or "") not in PITCHING_POS:
            continue
        per = ip / g if g else 0
        share = (fnum(r.get("GS")) or 0) / g if g else 0
        # Two signals, each carrying what the other cannot. Innings per
        # appearance gives the shape of the usage; the start share gives whether
        # starting is part of the job at all. Alone, IP/appearance calls a
        # multi-inning reliever a swingman, and start share calls an opener a
        # starter -- an opener is announced first and throws one inning.
        #
        # The middle is overlap rather than a third role: these pitchers get both
        # tags, so they appear under Starters and under Relievers.
        if share >= 0.8 and per >= 3.5:
            r["_prole"], r["_plabel"] = "SP", "SP"
        elif share <= 0.05:
            r["_prole"], r["_plabel"] = "RP", "RP"
        else:
            r["_prole"], r["_plabel"] = "SP RP", "SP/RP"

    n_ace = mark_aces(rows)
    n_cy, n_rook, n_roty = mark_groups(rows)
    overrides = read_overrides()
    aliases = read_aliases()
    seen_alias = set()
    n_over = 0
    for r in rows:
        key_id = str(r.get("mlbam_id", "")).strip().lower()
        key_nm = (r.get("name") or "").strip().lower()
        if key_id in overrides or key_nm in overrides:
            r["pos_display"] = overrides.get(key_id) or overrides[key_nm]
            n_over += 1
        else:
            base = r.get("fg_pos") or r.get("pos") or ""
            lab = r.get("_plabel") or ""
            if lab and base in ("P", ""):
                base = lab
            elif lab:
                # Two-way: keep the bat position and add one pitching role.
                # "DH/SP/RP" is too much for a table cell, so the compound
                # swing label collapses to whichever end it leans.
                base = "{}/{}".format(base, "SP" if "SP" in lab else "RP")
            r["pos_display"] = base
    if overrides:
        print("  {} position overrides applied from positions.csv".format(n_over))
    if n_ace:
        print("  {} starters flagged ACE".format(n_ace))
    print("  {} rookies | {} in the Cy Young group | {} in the RotY group".format(
        n_rook, n_cy, n_roty))

    # A row is a hitter, a pitcher, or both. Ohtani is both and shows up in
    # either view rather than being forced into one.
    for r in rows:
        roles = []
        if (fnum(r.get("PA")) or 0) > 0 or r.get("wRC_plus") not in ("", None):
            roles.append("bat")
        if (fnum(r.get("IP")) or 0) > 0 or r.get("ERA") not in ("", None):
            roles.append("pit")
        if r.get("_prole"):
            roles.extend(r["_prole"].split())
        if r.get("rookie") == "1":
            roles.append("rookie")
        r["_roles"] = " ".join(roles) or "bat"
        # League is derived from the division rather than read from the lg
        # column, so the two can never disagree and a blank lg cannot silently
        # empty out the AL/NL chips.
        div = TEAM_DIV.get(r.get("team", ""), "")
        lg = div[:2] if div else (r.get("lg") or "")
        long_lg = "american league" if lg == "AL" else ("national league" if lg == "NL" else "")
        long_div = {"E": "east", "C": "central", "W": "west"}.get(div[2:], "")
        r["_grp"] = "{} {}".format(lg, div).strip()
        r["_grpwords"] = " ".join(x for x in (lg, div, long_lg,
                                              "{} {}".format(lg, long_div) if long_div else "",
                                              "{} {}".format(long_lg, long_div) if long_div else "")
                                  if x)

    # derived so it can be sorted and shaded like any other column
    for r in rows:
        f, b = fnum(r.get("fWAR")), fnum(r.get("bWAR"))
        r["delta"] = "" if (f is None or b is None) else round(f - b, 1)

    # a column appears only if something is in it, so the page does not fill
    # with empty placeholders before the FanGraphs export lands
    cols = [c for c in SPEC if c[5] or any(r.get(c[0]) not in ("", None) for r in rows)]
    cuts = build_cuts(rows) if shade else {}
    ncols = len(cols)

    body, current_team, team_rows = [], None, []

    def flush():
        if current_team is None:
            return
        n = len(team_rows)
        body.append('<tr class="team"><th colspan="{}">{}<span class="tally">{} {}</span></th></tr>'
                    .format(ncols, html.escape(current_team), n, "player" if n == 1 else "players"))
        body.extend(team_rows)

    for r in rows:
        if r["team_name"] != current_team:
            flush()
            current_team, team_rows = r["team_name"], []

        bbref_id = r.get("bbref_id", "")
        fg_id = r.get("fangraphs_id", "")
        cells = []

        for key, _lab, cls, sk, dec, _keep, _on in cols:
            sc = shade_class(key, r, cuts) if shade else ""

            if key == "name":
                inner = html.escape(r["name"])
                if bbref_id:
                    inner = '<a href="{}" target="_blank" rel="noopener">{}</a>'.format(
                        BREF_URL.format(initial=bbref_id[0], id=bbref_id), inner)
                if int(fnum(r.get("n_teams")) or 1) > 1:
                    inner += '<span class="multi">{}</span>'.format(
                        html.escape(r.get("teams_season", "")))

            elif key == "fWAR":
                val = r.get("fWAR")
                if val not in ("", None):
                    inner = fmt(val, 1)
                    if fg_id:
                        inner = '<a href="{}" target="_blank" rel="noopener">{}</a>'.format(
                            FG_URL.format(id=fg_id), inner)
                elif fg_id:
                    cls, sc = cls + " todo", ""
                    inner = ('<a href="{}" target="_blank" rel="noopener" '
                             'title="Look up on FanGraphs">FG&#8599;</a>').format(
                                 FG_URL.format(id=fg_id))
                else:
                    cls, sc, inner = cls + " todo", "", "&mdash;"

            elif key == "bWAR":
                inner = fmt(r.get("bWAR"), 1)
                if bbref_id and inner:
                    inner = '<a href="{}" target="_blank" rel="noopener">{}</a>'.format(
                        BREF_URL.format(initial=bbref_id[0], id=bbref_id), inner)

            elif key == "OAA":
                inner = fmt(r.get("OAA"), 0)
                if inner and r.get("mlbam_id"):
                    inner = '<a href="{}" target="_blank" rel="noopener">{}</a>'.format(
                        SAVANT_URL.format(id=r["mlbam_id"]), inner)

            elif key == "delta":
                d = fnum(r.get("delta"))
                if d is None:
                    cls, inner = cls + " delta flat", "&middot;"
                else:
                    cls += " delta " + ("up" if d > 0.05 else ("down" if d < -0.05 else "flat"))
                    inner = "{:+.1f}".format(d) if abs(d) >= 0.05 else "0.0"

            else:
                # a pitcher's 0 PA and a hitter's blank IP are the same fact;
                # print neither rather than a misleading zero
                inner = "" if (key in ("PA", "IP", "GS") and (fnum(r.get(key)) or 0) == 0) \
                    else fmt(r.get(key), dec)

            cells.append('<td class="{} c-{}{}">{}</td>'.format(cls, sk, sc, inner))

        # index the displayed position, not the StatsAPI one, so multi-position
        # labels and the SP/RP split are searchable too
        shown_pos = r.get("pos_display") or r.get("pos") or ""
        # Index the StatsAPI position as well as the displayed one. FanGraphs
        # calls every outfielder OF, so without this "center" and "right" match
        # nobody even though StatsAPI knows which is which.
        pos_codes = set(t.strip() for t in shown_pos.split("/"))
        pos_codes.update(t.strip() for t in (r.get("pos") or "").split("/"))
        pos_terms = " ".join(POS_WORDS.get(c, "") for c in sorted(pos_codes))
        key = norm_key(r["name"])
        extra = aliases.get(key, [])
        if extra:
            seen_alias.add(key)
        search = " ".join([r["name"], r.get("team", ""), shown_pos,
                           r.get("team_name", ""), pos_terms,
                           TEAM_WORDS.get(r.get("team", ""), ""),
                           r.get("_grpwords", ""), r.get("_groups", ""), " ".join(extra)])
        team_rows.append(
            '<tr class="p" data-search="{s}" data-roles="{roles}" data-grp="{grp}">{c}</tr>'.format(
                s=html.escape(search, quote=True), roles=r["_roles"],
                grp=html.escape(r["_grp"], quote=True), c="".join(cells)))
    flush()

    head_html = "".join(
        '<th class="{cls} c-{sk}"{k}{tip}>{lab}</th>'.format(
            cls=cls, sk=sk, lab=lab,
            tip=(' title="{}"'.format(html.escape(HEAD_TIPS[key], quote=True))
                 if key in HEAD_TIPS else ""),
            k=(' data-key="{}" data-type="{}"'.format(sk, "text" if key in ("name", "team", "pos_display") else "num")
               if sk else ""))
        for key, lab, cls, sk, _d, _k, _o in cols)

    # toggle panel; anything off by default starts hidden
    off = [c[3] for c in cols if not c[6]]
    toggles = "".join(
        '<label><input type="checkbox" data-col="{sk}"{chk}> {lab}</label>'.format(
            sk=sk, lab=lab, chk="" if sk in off else " checked")
        for key, lab, cls, sk, _d, _k, _o in cols if sk and key != "name")
    import json as _json
    off_json = _json.dumps(off)
    live = {c[3] for c in cols}
    views_json = _json.dumps({k: [x for x in v if x in live] for k, v in VIEWS.items()})
    idx_json = _json.dumps({c[3]: i for i, c in enumerate(cols) if c[3]})
    abs_json = _json.dumps([c[3] for c in cols if c[0] in ABS_COLS])

    contact_block = (
        '<button id="reveal" class="reveal" type="button">Show contact address</button>'
        '<span class="hint" style="margin-left:9px">or DM '
        '<a href="https://twitter.com/BaseballPoli" target="_blank" rel="noopener">@BaseballPoli</a>'
        '</span>') if have_contact else (
        '<span style="color:var(--amber)">No contact address configured. '
        'Put one line in contact.txt and re-run render.py.</span>')

    have_fg = any(r.get("fWAR") for r in rows)
    final = fresh_note.startswith("Final")
    note = ("Final regular-season numbers." if final and have_fg else
            "Updated from Baseball Reference and FanGraphs." if have_fg else
            "bWAR, OPS+ and ERA+ are live. fWAR and wRC+ are not loaded yet.")

    doc = """<!doctype html>
<html lang="en"><head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta name="robots" content="noindex">
<title>{season} MLB player lookup</title>
<style>{css}</style>
</head><body>
<header><div class="bar">
  <div class="titlerow">
    <h1><span class="season">{season}</span> MLB player lookup</h1>
    <a class="about" href="#about">About this data &amp; sources &darr;</a>
    <div class="credit">
      <strong>Made by John Owens</strong>
      for baseball nerd usage only &middot;
      <a href="https://twitter.com/BaseballPoli" target="_blank" rel="noopener">@BaseballPoli</a>
    </div>
  </div>
  <p class="sub">Everyone who appeared in a {season} game, by team. {note}</p>
  <div class="views" role="group" aria-label="Player type">
    <button type="button" data-view="bat" aria-pressed="false">Position players</button>
    <button type="button" data-view="pit" aria-pressed="false">Pitchers</button>
    <button type="button" data-view="rookie" aria-pressed="false">Rookies</button>
    <button type="button" data-view="all" aria-pressed="true">All players</button>
  </div>
  <div class="chips" role="group" aria-label="League and division">
    <button type="button" data-grp="" aria-pressed="true">All</button>
    <button type="button" data-grp="AL">AL</button>
    <button type="button" data-grp="NL">NL</button>
    <span class="div">|</span>
    <button type="button" data-grp="ALE">AL East</button>
    <button type="button" data-grp="ALC">AL Central</button>
    <button type="button" data-grp="ALW">AL West</button>
    <button type="button" data-grp="NLE">NL East</button>
    <button type="button" data-grp="NLC">NL Central</button>
    <button type="button" data-grp="NLW">NL West</button>
  </div>
  <div class="chips" id="roles" role="group" aria-label="Pitcher role" hidden>
    <span class="lbl">Role</span>
    <button type="button" data-prole="" aria-pressed="true">All pitchers</button>
    <button type="button" data-prole="SP">Starters</button>
    <button type="button" data-prole="RP">Relievers</button>
  </div>
  <div class="controls">
    <input id="q" type="search" placeholder="Name, team, or position" autocomplete="off" spellcheck="false" aria-label="Search players">
    <span class="count" id="count">&nbsp;</span>
    <button class="colbtn" id="colbtn" type="button" aria-expanded="false" aria-controls="cols">Columns</button>
    <span class="hint hide-sm"><kbd>/</kbd> to search &middot; click a heading to sort</span>
  </div>
  <div class="try" aria-label="Example searches">Try
    <button type="button">rookie, NL</button>
    <button type="button">cy young</button>
    <button type="button">catcher, AL West</button>
    <button type="button">great lakes</button>
    <button type="button">npb</button>
    <span class="hint">&middot; commas mean AND</span>
  </div>
  <div id="cols" hidden>{toggles}<div class="act">
    <button type="button" data-all="1">Show all</button>
    <button type="button" data-all="0">Hide all stats</button>
    <button type="button" data-all="d">Reset</button>
  </div></div>
</div></header>
<main>
<p id="empty" hidden>No players match. <button type="button" id="clear">Clear search and filters</button></p>
<table>
<thead><tr>{head}</tr></thead>
<tbody>
{body}
</tbody>
</table>
</main>
<footer><div class="foot" id="about">
  <h2>Reading the colours</h2>
  {shadekey}
  <h2>Sources</h2>
  {freshnote}
  <p>bWAR, OPS+ and ERA+ come from <strong>Baseball Reference</strong>. Player names
     and bWAR figures link back to their pages. Go
     <a href="https://www.baseball-reference.com/" target="_blank" rel="noopener">subscribe</a>.</p>
  <p>fWAR, wRC+, ERA, FIP and the rest come from <strong>FanGraphs</strong>, which is
     where I do most of my work anyway. The fWAR column links to each player's page
     &mdash; use it, and
     <a href="https://www.fangraphs.com/memberships" target="_blank" rel="noopener">become a member</a>.
     None of this exists without them.</p>
  <p>Positions and birth dates come from the MLB Stats API. The player ID crosswalk is
     the <a href="https://github.com/chadwickbureau/register" target="_blank" rel="noopener">Chadwick Bureau register</a>.</p>
  <p>Age is years and months, with months zero padded: 25.01 is twenty-five years and
     one month, 25.11 is eleven months. It is age today, not the June 30 age B-Ref and
     FanGraphs list, so summer birthdays read a year higher here.</p>
  <p>One row per player per team. A traded player shows up under both clubs with what
     he did for each, not his season line.</p>
  <p>Rookie status is worked out from career totals before this season &mdash; under 130
     plate appearances and under 50 innings. MLB's actual rule counts at-bats rather than plate
     appearances and adds a 45-day active roster clause, neither of which is in any feed
     I have, so a few September callups from last year will be on the wrong side of it.</p>
  <p>The Cy Young group is the ten pitchers in each league with the most avgWAR, plus
     everyone who got a Cy Young vote last season and has thrown at least ten innings
     this one. Rookie of the Year is the ten rookies in each league with the most
     avgWAR.</p>
  <h2>About Atlanta</h2>
  <p>You will not find the Atlanta club's nickname anywhere on this page, and searching
     for it returns nothing. Cleveland changed theirs. Atlanta should too. Until they do,
     they are Atlanta here.</p>
  <ul class="links">
    <li><a href="https://blogs.fangraphs.com/" target="_blank" rel="noopener">FanGraphs &rarr;</a></li>
    <li><a href="https://www.fangraphs.com/leaders/major-league" target="_blank" rel="noopener">FanGraphs leaderboards &rarr;</a></li>
    <li><a href="https://www.baseball-reference.com/leagues/MLB-leaders.shtml" target="_blank" rel="noopener">B-Ref leaders &rarr;</a></li>
  </ul>
  <h2>Tell me I'm wrong</h2>
  <p>I want the feedback. Corrections first &mdash; if a number looks off or a player is
     listed at the wrong position, tell me and I'll fix it. Criticism of the method is
     just as welcome: the ace criteria in particular are a first pass and I already know
     they let a few people through. Feature requests, arguments, praise if you're feeling
     generous. Email is the best way to reach me.</p>

  <h2>Tip jar</h2>
  <div class="tip">
    <div>
      <p>If this saves you some tab-switching, you can
         <a href="{venmo}" target="_blank" rel="noopener"><strong>send a few dollars on Venmo</strong></a>.
         Where it goes, in order: subscriptions to the tools this is built on, then coffee
         while I work on silly baseball nerd projects, and then
         <strong>half of whatever is left goes to FanGraphs</strong>. They do the hard part.</p>
      <p style="margin-bottom:0">Nobody owes me anything. The page is free and stays free.</p>
    </div>
    {qr}
  </div>

  <h2>If you'd rather I didn't</h2>
  <p>To FanGraphs and Baseball Reference: this is a personal lookup tool, built because
     I got tired of opening four tabs. I respect your work too much to republish it
     against your wishes. If you'd prefer this come down, just let me know and I will
     take it offline as soon as I see the email. And if your email gets lost in my inbox
     accidentally, you can also DM me on Twitter or use Google to find my phone number.</p>
  <p>{contact}</p>
  <p>Built {generated}. Not affiliated with MLB, FanGraphs, or Baseball Reference.</p>
</div></footer>
<script>{js}</script>
</body></html>
""".format(season=season, css=CSS, js=JS.replace("__CONTACT__", codes).replace("__OFF__", off_json).replace("__VIEWS__", views_json)
                       .replace("__IDX__", idx_json).replace("__ABS__", abs_json), head=head_html,
           body="\n".join(body), generated=generated, note=note,
           contact=contact_block, shadekey=SHADE_KEY if shade else "",
           freshnote=('<p style="color:var(--amber)">{}</p>'.format(fresh_note)
                      if fresh_days else ('<p>{}</p>'.format(fresh_note) if fresh_note else '')),
           toggles=toggles, venmo=VENMO, qr=qr_html)

    missed = sorted(set(aliases) - seen_alias)
    if missed:
        print("  WARN {} alias name(s) matched nobody: {}".format(
            len(missed), ", ".join(missed)))
    elif aliases:
        print("  {} search aliases applied".format(sum(len(v) for v in aliases.values())))

    os.makedirs(os.path.dirname(out_path) or ".", exist_ok=True)
    with open(out_path, "w", encoding="utf-8") as fh:
        fh.write(doc)
    return len(rows), len(cols)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--season", type=int, default=2026)
    ap.add_argument("--csv", default=None)
    ap.add_argument("--out", default="index.html")
    ap.add_argument("--no-shade", action="store_true")
    args = ap.parse_args()

    src = args.csv or os.path.join("data", "mlb_{}.csv".format(args.season))
    with open(src, encoding="utf-8-sig", newline="") as fh:
        rows = list(csv.DictReader(fh))

    n, c = render(rows, args.season, args.out, shade=not args.no_shade)
    print("Wrote {} ({} rows, {} columns)".format(args.out, n, c))


if __name__ == "__main__":
    main()

#!/usr/bin/env python3
"""
refresh.py -- build a one-row-per-player-team season table for quick lookups.

Sources
  Baseball Reference  war_daily_bat.txt / war_daily_pitch.txt   bWAR, OPS+, ERA+, age, team
  MLB StatsAPI        /api/v1/sports/1/players                  primary position
  Chadwick Bureau     register/data/people-*.csv                MLBAM <-> FanGraphs id crosswalk

fWAR and wRC+ are emitted as empty columns for now. See merge_fangraphs() at the
bottom for where a FanGraphs member CSV export drops in later.

Stdlib only. No pip install.

  python3 refresh.py                 # fetch everything, write data/mlb_2026.csv
  python3 refresh.py --season 2025
  python3 refresh.py --cache         # reuse downloads in .cache/ if present
"""

import argparse
import csv
import datetime
import gzip
import io
import json
import os
import sys
import urllib.error
import urllib.request
from collections import defaultdict

SEASON_DEFAULT = 2026

BREF_BAT = "https://www.baseball-reference.com/data/war_daily_bat.txt"
BREF_PITCH = "https://www.baseball-reference.com/data/war_daily_pitch.txt"
STATSAPI = "https://statsapi.mlb.com/api/v1/sports/1/players?season={season}"
CHADWICK = ("https://raw.githubusercontent.com/chadwickbureau/register/"
            "master/data/people-{shard}.csv")
CHADWICK_SHARDS = "0123456789abcdef"

UA = "mlbtable/0.1 (personal lookup table)"

# B-Ref team codes -> display names. Unknown codes fall through as the raw code,
# which is the correct failure mode: a new/renamed franchise shows up visibly
# rather than silently vanishing.
TEAMS = {
    "ARI": "Arizona Diamondbacks", "ATL": "Atlanta",
    "BAL": "Baltimore Orioles", "BOS": "Boston Red Sox",
    "CHC": "Chicago Cubs", "CHW": "Chicago White Sox",
    "CIN": "Cincinnati Reds", "CLE": "Cleveland Guardians",
    "COL": "Colorado Rockies", "DET": "Detroit Tigers",
    "HOU": "Houston Astros", "KCR": "Kansas City Royals",
    "LAA": "Los Angeles Angels", "LAD": "Los Angeles Dodgers",
    "MIA": "Miami Marlins", "MIL": "Milwaukee Brewers",
    "MIN": "Minnesota Twins", "NYM": "New York Mets",
    "NYY": "New York Yankees", "ATH": "Athletics", "OAK": "Oakland Athletics",
    "PHI": "Philadelphia Phillies", "PIT": "Pittsburgh Pirates",
    "SDP": "San Diego Padres", "SEA": "Seattle Mariners",
    "SFG": "San Francisco Giants", "STL": "St. Louis Cardinals",
    "TBR": "Tampa Bay Rays", "TEX": "Texas Rangers",
    "TOR": "Toronto Blue Jays", "WSN": "Washington Nationals",
}

# Rows B-Ref may emit as a pre-combined multi-team line. Dropped so that summing
# stints does not double count. Detected defensively -- if B-Ref never emits
# these, the filter is a no-op.
COMBINED_CODES = {"TOT", "2TM", "3TM", "4TM", "5TM"}


# ---------------------------------------------------------------- fetching

def fetch(url, cache_path=None, use_cache=False):
    """GET a URL as text. Optionally read/write a gzipped local cache."""
    if use_cache and cache_path and os.path.exists(cache_path):
        sys.stderr.write("  cache  {}\n".format(os.path.basename(cache_path)))
        with gzip.open(cache_path, "rt", encoding="utf-8") as fh:
            return fh.read()

    sys.stderr.write("  fetch  {}\n".format(url.split("?")[0]))
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    try:
        with urllib.request.urlopen(req, timeout=120) as resp:
            raw = resp.read()
    except urllib.error.URLError as e:
        # python.org builds of Python ship without root certificates until
        # "Install Certificates.command" is run, so every HTTPS fetch fails on a
        # fresh Mac. macOS's own curl uses the system keychain, so hand it off.
        if "CERTIFICATE_VERIFY_FAILED" not in str(e):
            raise
        import subprocess
        sys.stderr.write("         (Python has no SSL certificates; using curl)\n")
        raw = subprocess.run(["/usr/bin/curl", "-fsSL", "--max-time", "300",
                              "-A", UA, url], check=True, capture_output=True).stdout
    text = raw.decode("utf-8", errors="replace")

    if cache_path:
        os.makedirs(os.path.dirname(cache_path), exist_ok=True)
        with gzip.open(cache_path, "wt", encoding="utf-8") as fh:
            fh.write(text)
    return text


def num(value, cast=float):
    """B-Ref writes NULL for missing. Empty strings show up too."""
    if value is None:
        return None
    v = value.strip()
    if v == "" or v.upper() == "NULL":
        return None
    try:
        return cast(v)
    except ValueError:
        return None


# ---------------------------------------------------------------- B-Ref

def load_war(text, season, kind, prior=None):
    """
    Stream a war_daily file, keeping only the requested season.

    Returns {(mlbam, team, stint): row_dict}. One row per player-team-stint,
    which is how B-Ref stores it -- a traded player has two rows.

    If `prior` is given, career totals from every season before this one are
    accumulated into it on the same pass. The file already carries every year
    back to 1871 and we were throwing all of it away; rookie eligibility is
    defined by exactly those totals.
    """
    out = {}
    reader = csv.DictReader(io.StringIO(text))
    for r in reader:
        yr = num(r.get("year_ID"), int)
        if prior is not None and yr is not None and yr < season:
            mid = num(r.get("mlb_ID"), int)
            if mid is not None:
                acc = prior.setdefault(mid, {"PA": 0, "IPouts": 0})
                if kind == "bat":
                    acc["PA"] += num(r.get("PA"), int) or 0
                else:
                    acc["IPouts"] += num(r.get("IPouts"), int) or 0
        if yr != season:
            continue
        team = (r.get("team_ID") or "").strip()
        if team in COMBINED_CODES:
            continue
        mlbam = num(r.get("mlb_ID"), int)
        if mlbam is None:
            continue
        games = num(r.get("G"), int) or 0
        if games < 1:
            continue

        stint = num(r.get("stint_ID"), int) or 1
        rec = {
            "name": (r.get("name_common") or "").strip(),
            "bbref_id": (r.get("player_ID") or "").strip(),
            "age": num(r.get("age"), int),
            "team": team,
            "lg": (r.get("lg_ID") or "").strip(),
            "G": games,
            "WAR": num(r.get("WAR")),
        }
        if kind == "bat":
            rec["PA"] = num(r.get("PA"), int) or 0
            rec["OPS_plus"] = num(r.get("OPS_plus"))
            rec["is_pitcher"] = (r.get("pitcher") or "").strip().upper() == "Y"
        else:
            outs = num(r.get("IPouts"), int) or 0
            rec["IP"] = round(outs / 3.0, 1)
            rec["GS"] = num(r.get("GS"), int) or 0
            rec["ERA_plus"] = num(r.get("ERA_plus"))
        out[(mlbam, team, stint)] = rec
    return out


# ---------------------------------------------------------------- StatsAPI

def load_people(season, cache_dir, use_cache):
    """MLBAM id -> {pos, birth}. birth is an ISO date string or None."""
    text = fetch(STATSAPI.format(season=season),
                 os.path.join(cache_dir, "statsapi_{}.json.gz".format(season)),
                 use_cache)
    data = json.loads(text)
    people = {}
    for p in data.get("people", []):
        pid = p.get("id")
        if pid is None:
            continue
        people[int(pid)] = {
            "pos": (p.get("primaryPosition") or {}).get("abbreviation") or "",
            "birth": p.get("birthDate") or None,
            "country": (p.get("birthCountry") or "").strip(),
        }
    return people


def precise_age(birth_iso, asof):
    """
    Whole years plus whole months, formatted YY.MM with the months zero padded.

    Zero padding is deliberate. Writing eleven months as 25.11 and one month as
    25.1 collides with ten months (25.10 -> 25.1 under any float round trip), so
    months are always two digits: 25.01, 25.10, 25.11. That also makes the value
    sort correctly when read as a float.

    This is age on the date the data was pulled, which is NOT the same as the
    "baseball age" B-Ref and FanGraphs display (age as of June 30). The integer
    B-Ref age is kept in its own column so nothing is lost.
    """
    if not birth_iso:
        return None
    try:
        b = datetime.date.fromisoformat(birth_iso[:10])
    except ValueError:
        return None
    years = asof.year - b.year
    months = asof.month - b.month
    if asof.day < b.day:
        months -= 1
    if months < 0:
        years -= 1
        months += 12
    if years < 0 or years > 70:
        return None
    return "{}.{:02d}".format(years, months)


# ---------------------------------------------------------------- Chadwick

def load_fangraphs_ids(cache_dir, use_cache):
    """
    MLBAM id -> (FanGraphs id, played in NPB).

    The register carries key_npb alongside the other ids, so Japanese
    professional service comes free. KBO, CPBL and Serie Nacional have no
    equivalent column and would need a hand-kept list.
    """
    ids, npb = {}, set()
    for shard in CHADWICK_SHARDS:
        text = fetch(CHADWICK.format(shard=shard),
                     os.path.join(cache_dir, "chadwick_{}.csv.gz".format(shard)),
                     use_cache)
        for r in csv.DictReader(io.StringIO(text)):
            mlbam = num(r.get("key_mlbam"), int)
            if mlbam is None:
                continue
            fg = (r.get("key_fangraphs") or "").strip()
            if fg and fg.upper() != "NULL":
                ids[mlbam] = fg
            n = (r.get("key_npb") or "").strip()
            if n and n.upper() != "NULL":
                npb.add(mlbam)
    return ids, npb


# ---------------------------------------------------------------- assembly

def build(season, cache_dir, use_cache):
    sys.stderr.write("Baseball Reference\n")
    prior = {}
    bat = load_war(fetch(BREF_BAT, os.path.join(cache_dir, "war_bat.txt.gz"),
                         use_cache), season, "bat", prior)
    pitch = load_war(fetch(BREF_PITCH, os.path.join(cache_dir, "war_pitch.txt.gz"),
                           use_cache), season, "pitch", prior)

    sys.stderr.write("MLB StatsAPI\n")
    try:
        people = load_people(season, cache_dir, use_cache)
    except Exception as exc:
        sys.stderr.write("  WARN StatsAPI unavailable ({}); Pos and age-months blank\n".format(exc))
        people = {}
    asof = datetime.date.today()

    sys.stderr.write("Chadwick Bureau\n")
    try:
        fg_ids, npb_ids = load_fangraphs_ids(cache_dir, use_cache)
    except Exception as exc:
        sys.stderr.write("  WARN crosswalk unavailable ({}); no FG links\n".format(exc))
        fg_ids, npb_ids = {}, set()

    # Union of every player-team-stint appearing in either file. A pitcher who
    # batted appears in both; B-Ref's total WAR is batting + pitching, so the
    # two halves are summed rather than treated as alternatives.
    keys = set(bat) | set(pitch)

    season_war = defaultdict(float)
    season_stints = defaultdict(set)
    for (mlbam, team, stint) in keys:
        b = bat.get((mlbam, team, stint), {})
        p = pitch.get((mlbam, team, stint), {})
        season_war[mlbam] += (b.get("WAR") or 0.0) + (p.get("WAR") or 0.0)
        season_stints[mlbam].add(team)

    rows = []
    for (mlbam, team, stint) in keys:
        b = bat.get((mlbam, team, stint), {})
        p = pitch.get((mlbam, team, stint), {})
        base = b or p

        war_bat = b.get("WAR")
        war_pitch = p.get("WAR")
        war = (war_bat or 0.0) + (war_pitch or 0.0)

        teams_this_season = sorted(season_stints[mlbam])
        rows.append({
            "mlbam_id": mlbam,
            "name": base.get("name", ""),
            "team": team,
            "team_name": TEAMS.get(team, team),
            "lg": base.get("lg", ""),
            "pos": people.get(mlbam, {}).get("pos", ""),
            "age": base.get("age"),
            "age_precise": precise_age(people.get(mlbam, {}).get("birth"), asof),
            # Pitchers appear in war_daily_bat too, so a pitcher who took one
            # plate appearance has a batting G of 1 alongside a pitching G of 20+.
            # Preferring the batting row made that 1 the displayed value. Both
            # halves are kept; the larger is the one anybody means by "games".
            "G": max(b.get("G") or 0, p.get("G") or 0),
            "G_bat": b.get("G") or None,
            "G_pitch": p.get("G") or None,
            "PA": b.get("PA") or 0,
            "IP": p.get("IP"),
            "GS": p.get("GS"),
            # placeholders, populated later from a FanGraphs member export
            "fWAR": "",
            "wRC_plus": "",
            "ERA": "",
            "FIP": "",
            "xFIP": "",
            "OPS": "",
            "WPA": "",
            "OAA": "",          # Baseball Savant, separate fetch
            "avgWAR": "",       # mean of fWAR and bWAR
            "WAR162": "",       # avgWAR scaled to a full season, see README
            "bWAR": round(war, 1),
            "bWAR_bat": None if war_bat is None else round(war_bat, 1),
            "bWAR_pitch": None if war_pitch is None else round(war_pitch, 1),
            "bWAR_season": round(season_war[mlbam], 1),
            "OPS_plus": None if b.get("OPS_plus") is None else round(b["OPS_plus"]),
            "ERA_plus": None if p.get("ERA_plus") is None else round(p["ERA_plus"]),
            "n_teams": len(teams_this_season),
            "teams_season": "/".join(teams_this_season),
            "bbref_id": base.get("bbref_id", ""),
            "fangraphs_id": fg_ids.get(mlbam, ""),
            "birth_country": people.get(mlbam, {}).get("country", ""),
            "npb": "1" if mlbam in npb_ids else "",
            # MLB's rookie rule: under 130 career at-bats or 50 innings before
            # this season, plus under 45 pre-September active roster days. The
            # roster-days clause is not in any feed here, so a handful of
            # September callups from last year will be wrong either way.
            # Plate appearances stand in for at-bats -- the file has no AB
            # column -- which makes the bar slightly stricter than the rule.
            "rookie": "1" if (prior.get(mlbam, {}).get("PA", 0) < 130
                              and prior.get(mlbam, {}).get("IPouts", 0) < 150) else "",
        })

    rows.sort(key=lambda r: (r["team_name"], r["name"]))
    return rows


COLUMNS = ["mlbam_id", "name", "team", "team_name", "lg", "pos",
           "age", "age_precise", "G", "G_bat", "G_pitch", "PA", "IP", "GS",
           "fWAR", "bWAR", "avgWAR", "WAR162", "wRC_plus", "OPS_plus",
           "OPS", "ERA", "ERA_plus", "FIP", "xFIP", "WPA", "OAA",
           "bWAR_bat", "bWAR_pitch", "bWAR_season", "n_teams", "teams_season",
           "bbref_id", "fangraphs_id", "birth_country", "npb", "rookie"]


def write_csv(rows, path):
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    # utf-8-sig so accented names survive a round trip through Excel
    with open(path, "w", encoding="utf-8-sig", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=COLUMNS, extrasaction="ignore")
        w.writeheader()
        for r in rows:
            w.writerow({k: ("" if r.get(k) is None else r.get(k)) for k in COLUMNS})


def merge_fangraphs(rows, export_path):
    """
    Fill fWAR and wRC+ from a FanGraphs member CSV export.

    Not wired up yet. The export carries a FanGraphs playerid column; join it
    against the fangraphs_id already on each row, then set r["fWAR"] and
    r["wRC_plus"]. Left here so the column contract is fixed now and the later
    change is one function body rather than a reshape.
    """
    raise NotImplementedError("pending FanGraphs export path")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--season", type=int, default=SEASON_DEFAULT)
    ap.add_argument("--out", default=None)
    ap.add_argument("--cache", action="store_true",
                    help="reuse previously downloaded files in .cache/")
    ap.add_argument("--cache-dir", default=".cache")
    args = ap.parse_args()

    out = args.out or os.path.join("data", "mlb_{}.csv".format(args.season))
    rows = build(args.season, args.cache_dir, args.cache)

    if not rows:
        sys.stderr.write("\nNo rows for {}. If the season has not started, or "
                         "B-Ref has not yet posted it, this is expected.\n".format(args.season))
        return 1

    write_csv(rows, out)

    # Note when B-Ref was pulled, so the page can say how far the FanGraphs
    # export lags behind it. Two sources captured at different moments is the
    # normal state of this pipeline, not an error -- but it should be visible.
    try:
        with open("sources.json", "r", encoding="utf-8") as fh:
            meta = json.load(fh)
    except (OSError, ValueError):
        meta = {}
    meta["bref"] = datetime.datetime.now().isoformat(timespec="minutes")
    meta["season"] = args.season
    with open("sources.json", "w", encoding="utf-8") as fh:
        json.dump(meta, fh, indent=2)
    players = len({r["mlbam_id"] for r in rows})
    multi = len({r["mlbam_id"] for r in rows if r["n_teams"] > 1})
    no_pos = sum(1 for r in rows if not r["pos"])
    no_fg = sum(1 for r in rows if not r["fangraphs_id"])

    sys.stderr.write(
        "\nWrote {}\n  {} rows / {} players\n  {} played for more than one team\n"
        "  {} rows missing position\n  {} rows missing FanGraphs id\n".format(
            out, len(rows), players, multi, no_pos, no_fg))
    return 0


if __name__ == "__main__":
    sys.exit(main())

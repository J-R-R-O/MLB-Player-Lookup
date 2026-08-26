#!/usr/bin/env python3
"""
Fixture test for the join logic. B-Ref and StatsAPI are unreachable from this
sandbox, so fetch() is stubbed with hand-built files in the real column layout.
Chadwick is left live because raw.githubusercontent.com is reachable.

Cases covered:
  - a plain hitter
  - a pitcher whose (negative) batting line must be added to his pitching WAR
  - a two-way player appearing in both files
  - a traded player: two stints, per-stint rows plus a correct season total
  - NULL handling in OPS_plus / ERA_plus
  - a prior-season row that must be filtered out
  - a 0-game row that must be filtered out
  - a pre-combined multi-team row that must not double count
"""
import csv
import io
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import refresh

BAT_COLS = ("name_common,age,mlb_ID,player_ID,year_ID,team_ID,stint_ID,lg_ID,PA,G,Inn,"
            "runs_bat,runs_br,runs_dp,runs_field,runs_infield,runs_outfield,runs_catcher,"
            "runs_good_plays,runs_defense,runs_position,runs_position_p,runs_replacement,"
            "runs_above_rep,runs_above_avg,runs_above_avg_off,runs_above_avg_def,WAA,WAA_off,"
            "WAA_def,WAR,WAR_def,WAR_off,WAR_rep,salary,pitcher,teamRpG,oppRpG,oppRpPA_rep,"
            "oppRpG_rep,pyth_exponent,pyth_exponent_rep,waa_win_perc,waa_win_perc_off,"
            "waa_win_perc_def,waa_win_perc_rep,OPS_plus,TOB_lg,TB_lg").split(",")

PITCH_COLS = ("name_common,age,mlb_ID,player_ID,year_ID,team_ID,stint_ID,lg_ID,G,GS,IPouts,"
              "IPouts_start,IPouts_relief,RA,xRA,xRA_sprp_adj,xRA_extras_adj,xRA_def_pitcher,"
              "PPF,PPF_custom,xRA_final,BIP,BIP_perc,RS_def_total,runs_above_avg,"
              "runs_above_avg_adj,runs_above_rep,RpO_replacement,GR_leverage_index_avg,WAR,"
              "salary,teamRpG,oppRpG,pyth_exponent,waa_win_perc,WAA,WAA_adj,oppRpG_rep,"
              "pyth_exponent_rep,waa_win_perc_rep,WAR_rep,ERA_plus,ER_lg").split(",")


def row(cols, **kw):
    r = {c: "NULL" for c in cols}
    r.update({k: str(v) for k, v in kw.items()})
    return r


def to_csv(cols, rows):
    buf = io.StringIO()
    w = csv.DictWriter(buf, fieldnames=cols)
    w.writeheader()
    for r in rows:
        w.writerow(r)
    return buf.getvalue()


BAT = to_csv(BAT_COLS, [
    # plain hitter
    row(BAT_COLS, name_common="Heliot Ramos", age=26, mlb_ID=671218, player_ID="ramoshe01",
        year_ID=2026, team_ID="SFG", stint_ID=1, lg_ID="NL", PA=520, G=131, WAR=3.4,
        OPS_plus=124, pitcher="N"),
    # pitcher's batting line: small negative, must be ADDED to pitching WAR
    row(BAT_COLS, name_common="Logan Webb", age=29, mlb_ID=657277, player_ID="webblo01",
        year_ID=2026, team_ID="SFG", stint_ID=1, lg_ID="NL", PA=6, G=31, WAR=-0.2,
        OPS_plus="NULL", pitcher="Y"),
    # two-way
    row(BAT_COLS, name_common="Shohei Ohtani", age=31, mlb_ID=660271, player_ID="ohtansh01",
        year_ID=2026, team_ID="LAD", stint_ID=1, lg_ID="NL", PA=600, G=145, WAR=6.1,
        OPS_plus=168, pitcher="Y"),
    # traded: two stints
    row(BAT_COLS, name_common="Traded Guy", age=28, mlb_ID=999001, player_ID="tradeg01",
        year_ID=2026, team_ID="MIA", stint_ID=1, lg_ID="NL", PA=300, G=75, WAR=1.2,
        OPS_plus=105, pitcher="N"),
    row(BAT_COLS, name_common="Traded Guy", age=28, mlb_ID=999001, player_ID="tradeg01",
        year_ID=2026, team_ID="NYY", stint_ID=2, lg_ID="AL", PA=200, G=48, WAR=0.9,
        OPS_plus=118, pitcher="N"),
    # pre-combined row that must be dropped
    row(BAT_COLS, name_common="Traded Guy", age=28, mlb_ID=999001, player_ID="tradeg01",
        year_ID=2026, team_ID="TOT", stint_ID=3, lg_ID="NL", PA=500, G=123, WAR=2.1,
        OPS_plus=110, pitcher="N"),
    # wrong season
    row(BAT_COLS, name_common="Old Season", age=30, mlb_ID=999002, player_ID="oldsea01",
        year_ID=2025, team_ID="SFG", stint_ID=1, lg_ID="NL", PA=400, G=100, WAR=2.0,
        OPS_plus=99, pitcher="N"),
    # zero games
    row(BAT_COLS, name_common="Never Played", age=24, mlb_ID=999003, player_ID="nevepl01",
        year_ID=2026, team_ID="SFG", stint_ID=1, lg_ID="NL", PA=0, G=0, WAR=0.0,
        OPS_plus="NULL", pitcher="N"),
])

PITCH = to_csv(PITCH_COLS, [
    row(PITCH_COLS, name_common="Logan Webb", age=29, mlb_ID=657277, player_ID="webblo01",
        year_ID=2026, team_ID="SFG", stint_ID=1, lg_ID="NL", G=31, GS=31, IPouts=600,
        WAR=4.6, ERA_plus=128.4567),
    row(PITCH_COLS, name_common="Shohei Ohtani", age=31, mlb_ID=660271, player_ID="ohtansh01",
        year_ID=2026, team_ID="LAD", stint_ID=1, lg_ID="NL", G=22, GS=22, IPouts=360,
        WAR=2.8, ERA_plus=139.0),
    # reliever with no batting line at all
    row(PITCH_COLS, name_common="Camilo Doval", age=28, mlb_ID=666808, player_ID="dovalca01",
        year_ID=2026, team_ID="SFG", stint_ID=1, lg_ID="NL", G=64, GS=0, IPouts=189,
        WAR=1.1, ERA_plus="NULL"),
])

STATSAPI = {
    "people": [
        {"id": 671218, "primaryPosition": {"abbreviation": "LF"}},
        {"id": 657277, "primaryPosition": {"abbreviation": "P"}},
        {"id": 660271, "primaryPosition": {"abbreviation": "DH"}},
        {"id": 666808, "primaryPosition": {"abbreviation": "P"}},
        # 999001 deliberately absent -> position must come back blank, not crash
    ]
}

import json as _json
_real_fetch = refresh.fetch


def stub(url, cache_path=None, use_cache=False):
    if "war_daily_bat" in url:
        return BAT
    if "war_daily_pitch" in url:
        return PITCH
    if "statsapi" in url:
        return _json.dumps(STATSAPI)
    return _real_fetch(url, cache_path, use_cache)   # Chadwick stays live


refresh.fetch = stub

fails = []


def check(label, got, want):
    ok = got == want
    print("  {} {:<52} got={!r}".format("PASS" if ok else "FAIL", label, got))
    if not ok:
        fails.append("{}: got {!r} want {!r}".format(label, got, want))


print("Building from fixtures (Chadwick fetched live)...\n")
rows = refresh.build(2026, ".cache", use_cache=True)
by = {(r["name"], r["team"]): r for r in rows}

print("\nAssertions")
check("row count", len(rows), 6)
check("Ramos bWAR", by[("Heliot Ramos", "SFG")]["bWAR"], 3.4)
check("Ramos OPS+", by[("Heliot Ramos", "SFG")]["OPS_plus"], 124)
check("Ramos position", by[("Heliot Ramos", "SFG")]["pos"], "LF")
check("Webb bWAR = 4.6 pitch + -0.2 bat", by[("Logan Webb", "SFG")]["bWAR"], 4.4)
check("Webb ERA+ rounded", by[("Logan Webb", "SFG")]["ERA_plus"], 128)
check("Webb IP from 600 outs", by[("Logan Webb", "SFG")]["IP"], 200.0)
check("Webb OPS+ NULL -> blank", by[("Logan Webb", "SFG")]["OPS_plus"], None)
check("Ohtani two-way bWAR", by[("Shohei Ohtani", "LAD")]["bWAR"], 8.9)
check("Ohtani bat half", by[("Shohei Ohtani", "LAD")]["bWAR_bat"], 6.1)
check("Ohtani pitch half", by[("Shohei Ohtani", "LAD")]["bWAR_pitch"], 2.8)
check("Doval ERA+ NULL -> blank", by[("Camilo Doval", "SFG")]["ERA_plus"], None)
check("Doval has no bat row", by[("Camilo Doval", "SFG")]["bWAR_bat"], None)
check("Traded MIA stint", by[("Traded Guy", "MIA")]["bWAR"], 1.2)
check("Traded NYY stint", by[("Traded Guy", "NYY")]["bWAR"], 0.9)
check("Traded season total (TOT row excluded)", by[("Traded Guy", "MIA")]["bWAR_season"], 2.1)
check("Traded n_teams", by[("Traded Guy", "MIA")]["n_teams"], 2)
check("Traded teams string", by[("Traded Guy", "MIA")]["teams_season"], "MIA/NYY")
check("missing position -> blank", by[("Traded Guy", "MIA")]["pos"], "")
check("2025 row excluded", ("Old Season", "SFG") in by, False)
check("0-game row excluded", ("Never Played", "SFG") in by, False)
check("fWAR placeholder empty", by[("Heliot Ramos", "SFG")]["fWAR"], "")

fg = by[("Heliot Ramos", "SFG")]["fangraphs_id"]
print("\n  Chadwick crosswalk (live): Ramos fangraphs_id = {!r}".format(fg or "(not found)"))

refresh.write_csv(rows, "data/mlb_2026.csv")
print("  wrote data/mlb_2026.csv")

print("\n{}".format("ALL PASS" if not fails else "FAILURES:\n  " + "\n  ".join(fails)))
sys.exit(1 if fails else 0)

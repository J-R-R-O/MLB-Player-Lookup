# MLB player lookup

Every player who has appeared in a game this season, by team, with both WARs
side by side. Python 3, stdlib only, no pip install.

## Weekly refresh

```
python3 refresh.py                                  # B-Ref + StatsAPI + Chadwick
python3 merge_fangraphs.py batters.rtf pitchers.rtf # FanGraphs exports
python3 render.py                                   # -> index.html
```

`refresh.py --cache` reuses downloads in `.cache/` while iterating.

## Getting the FanGraphs exports

Free tier allows 10 stat columns. Select the leaderboard table, copy, paste into
TextEdit, **save as .rtf** — the paste keeps the player-page hyperlinks, which
carry each player's FanGraphs id and position. A plain .txt loses them and the
join falls back to name matching.

On the leaderboard, before copying:

- **Split Teams** ticked — otherwise traded players come through as one `2 Tms`
  season line, which cannot be applied to per-stint rows without double counting.
  It resets itself every time the leaderboard regenerates, so re-check it before
  each copy, not once per session.
- **Min PA / IP** set to 1, not Qualified.
- Sort by Name so files stay comparable week to week.

Batters: `WAR, wRC+, PA, OPS, WPA, BB%, K%, Def, BsR, ISO`
Pitchers: `WAR, IP, ERA, FIP, xFIP, WPA, K%, BB%, HR/9, LOB%`

PA and IP are not imported — they are compared against the B-Ref figures and any
disagreement is reported, since that is the signal a join landed on the wrong
player.

## Columns

`bWAR` is the stint value: batting WAR plus pitching WAR, so a two-way player and
a pitcher who hit are both handled. `bWAR_season` sums stints. Rate stats are
never recombined across stints — OPS+ and wRC+ are ratios to league, so
PA-weighting two stint values approximates rather than recomputes.

Age is years and whole months as of the data pull, months zero padded: `25.01` is
one month, `25.11` is eleven. That is current age, not the June 30 baseball age.

FanGraphs publishes batting and pitching WAR on separate leaderboards, so `fWAR`
is the sum of `fWAR_bat` and `fWAR_pitch` — matching how B-Ref already reports a
single figure. `WPA` sums the same way. `K%` and `BB%` cannot be summed (a
strikeout means opposite things depending which end of it you are on), so the
pitching versions live in `K_pct_p` and `BB_pct_p`.

`Pos` prefers FanGraphs' multi-position label (`DH/OF`, `2B/3B/SS`) when present,
falling back to the StatsAPI primary position.

## Shading

Percentile tails within a player's own group — position players, starters
(10+ GS) and relievers each get their own distribution. Percentiles rather than
standard deviations because WAR, IP and PA are right skewed. Green good, red bad,
cool/warm for columns where neither tail is better (age, delta, BABIP). K% and
BB% flip direction by group, since a strikeout means opposite things depending
which end of it you are on.

`--no-shade` renders the plain table.

## Views

Three buttons at the top switch between **Position players**, **Pitchers**, and
**All players**. Each sets both a row filter and a column preset. A two-way
player appears under both, since the filter keys off whether the row actually has
plate appearances or innings rather than a single primary position.

The chosen view persists in localStorage. Presets are defined in `VIEWS` near the
top of `render.py` if you want to change which columns each one shows.

## Column toggles

The **Columns** button opens a checkbox panel. Choices persist in localStorage.
Columns that are entirely empty never render at all.

## Position overrides

`positions.csv` — columns `player,position,note`. `player` matches an MLBAM id or
a name; `position` is written verbatim into the Pos column and beats both
FanGraphs and StatsAPI. For players whose innings do not describe what they are.

## Validating

```
python3 validate.py
```

Roughly 29 consistency checks: arithmetic identities (both WARs equal the sum of
their halves, avgWAR is the mean, season totals equal the sum of stints),
structural checks (no duplicate player-team rows, FanGraphs ids map 1:1),
physical impossibility (PA per game, IP per game, starts not exceeding
appearances), range checks gated on each stat's own denominator, and coverage, plus three global ones that no per-row check can catch: league
total bWAR against B-Ref's ~1000-per-season calibration, fWAR total against bWAR
total, and the correlation between the two WARs. A scrambled join leaves every
individual value looking fine while the correlation collapses.

Exits non-zero on failure. Run it after every merge and before publishing.

## A note on freshness

FanGraphs updates at end of day. An export copied in the morning holds yesterday's
games; one copied in the evening holds today's. Copying in the evening costs
nothing and saves roughly a day of lag. `sources.json` records both capture times
and the page states the gap when it exceeds a day — but it reads file
modification time, so it knows when you saved the file, not what is inside it.

## Testing

```
python3 test_pipeline.py
```

22 assertions on fixtures: two-way players, traded players, NULL handling,
season filtering, combined-row exclusion. Writes to /tmp, not `data/`.

## Known gaps

- B-Ref flat files may lag the site by a day. Spot-check before trusting a
  same-day number.
- Chadwick lags on recent debuts and on NPB/KBO imports. `merge_fangraphs.py`
  writes `overlay.csv` with the pairs it discovers.
- OAA and WAR162 columns exist but are not populated. See OPEN_ISSUES.md.

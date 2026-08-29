# MLB player lookup

Every player who has appeared in a game this season, by team, with both WARs
side by side. Python 3, stdlib only, no pip install.

## Daily refresh

```
python3 daily.py
```

That drives Safari to the two leaderboard pages, saves each one's HTML into
`fg/`, then runs refresh, merge, validate and render in order. If validation
fails it stops before rendering, so a bad number never reaches `index.html`.

`--skip-fetch` reuses the pages already in `fg/`; `--fetch-only` just grabs them.

Requires once: Safari > Settings > Advanced > "Show features for web developers",
then Develop > "Allow JavaScript from Apple Events".

To run it on a schedule, point launchd at it. Aim for early morning rather than
2am — west coast games can end past 1am Eastern and FanGraphs updates after that.

### How the FanGraphs pages are read

The leaderboard is a Next.js app that server-renders its dataset into a
`__NEXT_DATA__` script tag, so a saved page already contains the numbers. No
request is constructed and nothing is scraped out of the rendered table.

Each row carries `xMLBAMID`, which both sides key on — so the join is exact and
there is no name matching at all. That removed the ~220 name-based joins the RTF
path needed, which was where every join error so far came from.

The embedded payload holds 475 fields per player, far more than the columns a
free account displays, so the script reads the rendered table's `data-col-id`
attributes and takes only those fields. Change the columns on the leaderboard and
the script follows; it never reaches past what was on screen. A few internal ids
differ from their header text (`Defense` is shown as `Def`, `BaseRunning` as
`BsR`) and are mapped in `COL_ID_ALIAS`.

`merge_fangraphs.py` still reads `.rtf` and `.rtfd` pastes if you ever need to
fall back to copying by hand.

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

### Pitcher roles

Inside the Pitchers view, a second chip row splits **Starters / Relievers**,
each with its own column preset — innings per appearance for starters, strand
rate for relievers. The Pos column shows `SP`, `RP` or `SP/RP` in place of a
bare `P`.

Classification uses two signals because neither works alone. Innings per
appearance gives the shape of the usage; the start share gives whether starting
is part of the job at all. On its own, IP/appearance calls a multi-inning
reliever a swingman, and start share calls an opener a starter.

    start share >= 0.8 and >= 3.5 IP per appearance -> SP
    start share <= 0.05                             -> RP
    otherwise                                       -> SP/RP

`SP/RP` is not a third role, it is overlap: those pitchers carry both tags and
appear under Starters and under Relievers. For shading they fall in with
starters, since a row has to sit in one distribution.

Roles are only assigned to StatsAPI positions `P` and `TWP` — the latter being
its two-way designation, which Ohtani carries. That is a cleaner signal than an
innings threshold: catchers finishing blowouts reach 8 IP in a season, which no
sensible cutoff separates from a part-time two-way player. Two-way players keep
their bat position and gain one pitching role (`DH/SP`).

## Search

Matches name, team abbreviation, team name, and position — including spoken
position names, so `catcher`, `catch` and `cat` all find catchers. Searching the
bare code does not work for the one-letter positions: `c` matches half the
league's surnames and every Chicago and Cincinnati player. Vocabulary lives in
`POS_WORDS` in `render.py`.

Multi-position players match on every position they carry, so a `C/1B` appears
under both catcher and first base. Groups merge: `inf` finds 1B, 2B, 3B and SS;
`outfield` finds LF, CF, RF and OF. Both the displayed position and the StatsAPI
one are indexed, because FanGraphs calls every outfielder `OF` while StatsAPI
knows which corner — without the second source, `center` would match nobody.

`search_aliases.csv` adds hand-written terms for things the data cannot know —
that the Rogers brothers are twins, that Tyler throws submarine. Columns are
`term,player,note`, one row per pair, so a term can point at several players and
a player can collect several terms. A name matching nobody prints a warning at
render time rather than failing quietly.

### Aces

Starters showing `ACE` in the Pos column cleared either two of four tests, or the
outright one:

- best starter on their club by avgWAR, fWAR or bWAR
- top 15% of starters in innings
- top 15% of starters in ERA
- top 15% of starters in xFIP
- **outright:** top 15 among starters in avgWAR

Only pure `SP` are eligible and only they form the comparison pool — a swingman
is not an ace, and leaving swingmen in the pool would drag the innings
distribution down and make that test too easy to clear. Stints are aggregated, so
a starter traded in July is judged on his season rather than two half seasons.

Note that best-on-team and top-15%-innings both contain no quality requirement,
so a durable innings-eater on a weak staff clears the bar on those two alone.
That matches the colloquial "staff leader" sense of the word. To make it mean
quality instead, raise `ACE_CRITERIA_NEEDED` to 3 or require a rate criterion —
the constants sit at the top of `render.py`.

Aces keep the `SP` filter tag, so the Starters chip still includes them, and
searching `starter` or `rotation` still finds them.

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

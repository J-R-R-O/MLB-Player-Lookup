# Open issues

Things wanted but not built, with what each actually needs.

---

## 0. Position accuracy

Two failure modes, opposite directions, and neither is fixable by a better threshold.

**FanGraphs over-credits.** Its `?position=` label appears to draw on a window
wider than the current season, so Alvarez reads `DH/OF` on zero outfield innings
this year. A player who has not played a position in two years should not be
listed there.

**Playing time under-credits.** Casey Schmitt is a plus defensive third baseman
who has barely played third because Chapman is there. The innings say LF and 1B,
which describes where the roster forced him, not what he is. No innings-based
rule recovers `3B/IF/OF` from that record.

`positions.csv` handles the second case and is live now — one row per player,
keyed by name or MLBAM id, and it beats every other source. Expect on the order
of a dozen leaguewide.

The first case wants real data. MLB StatsAPI has fielding innings by position at
`/api/v1/people/{id}/stats?stats=season&group=fielding&season=YYYY`, returning one
entry per position played. Your 9-innings-in-two-years rule maps onto it directly:
pull the current and prior season, keep any position clearing 9 innings, order by
innings descending. The catch is that it is one call per player — about 1,400 per
refresh — so it needs a cache keyed on player and season, since a player's
position history only changes when he plays somewhere new. The bulk
`/api/v1/stats?stats=season&group=fielding&sportId=1` endpoint may return the same
split in one call and is worth checking first.

Note your own caveat holds: in April the rule under-credits everyone, because a
utility player has not yet rotated through his positions. Reaching back two full
seasons mostly covers it. `positions.csv` covers the rest.

## 1. Multi-position tags (OF, IF, and secondary positions)

**Want:** Casey Schmitt reads `3B, 2B, LF, OF, IF` rather than a single primary
position. `OF` for corner guys who move around and for centre fielders who slide
to a corner; `IF` for utility middle infielders.

**Status:** partly solved. FanGraphs' labels already give `DH/OF`, `2B/3B/SS` and
similar for 190 of 705 hitters, and `positions.csv` overrides them where wrong.
The `OF` and `IF` rollups below are still unbuilt.

**Data path.** MLB StatsAPI has per-position fielding appearances at
`/api/v1/people/{id}/stats?stats=season&group=fielding&season=2026`, which
returns one entry per position with games played there. That is one call per
player, so ~1,400 calls per refresh — slow but not prohibitive, and cacheable
since it only changes when someone plays a new spot. B-Ref's flat files do not
carry it.

**The undecided part is the thresholds, not the fetch.** Roughly:

- What earns a listed position? A games count (5+?), a share of games (10%+?),
  or innings? Games is noisy for late-inning defensive replacements; innings is
  better but a bigger fetch.
- What earns the `OF` rollup? Two or more distinct outfield spots? Or one spot
  plus any appearance elsewhere in the outfield?
- Same question for `IF`. Does 1B count toward it, given it is a different
  defensive skill from 2B/SS/3B? A 3B/1B guy is arguably not a middle infield
  utility type.
- Ordering. Most games first, or defensive-spectrum order?
- Cap. Schmitt's five tags is already long for a table cell. Truncate at three
  plus a tooltip?

Worth deciding on paper first, since the thresholds are the whole substance.

---

## 2. Baseball Savant: Outs Above Average

**Want:** OAA column, linking to each player's Savant page.

**Status:** column and link already wired in `render.py`. Only the fetch is missing.

Savant publishes a CSV leaderboard endpoint
(`baseballsavant.mlb.com/leaderboard/outs_above_average` with `csv=true`), which
is MLB-operated and the most permissive of the sources here. Add a loader in
`refresh.py` keyed on MLBAM id and populate `OAA`. Untested — Savant was not
reachable from the environment this was written in, so treat the exact parameter
names as needing a look at the network tab first.

Caveat worth knowing: OAA is fielding-only and undefined for pitchers,
catchers get a separate framing/blocking treatment, and DH-heavy players will be
blank. So the column will be sparse by nature, not by error.

---

## 3. WAR/162 denominator

**Want:** average of fWAR and bWAR, extrapolated to a full season.

**Status:** columns exist (`avgWAR`, `WAR162`), computation not written, because
the denominator is a real choice and not an obvious one.

- **Player games.** `WAR x (162 / G)`. A rate: what this player is worth per full
  season of playing time. Normalises part-timers, which is usually the point.
  Explodes on small samples — three games and 0.3 WAR reads as 16.2.
- **Team games.** `WAR x (162 / team games played)`. A pace: where this player
  finishes if he keeps going. Stable, but a platoon bat and an everyday player
  are not put on comparable footing, which defeats the purpose.

Player games is the standard reading and probably what you want, with a minimum
(20 G? 50 PA?) below which the cell stays blank.

**Pitchers are a separate problem.** WAR per 162 *games* is meaningless when a
reliever appears in 65 and a starter in 31. The pitcher analogue is per 200 IP
(starters) or per 65 appearances (relievers), which means the column holds two
different units under one heading. Options: split into two columns, use IP-based
scaling for all pitchers, or leave pitchers blank. Undecided.

---

## 4. Stats arriving with the FanGraphs export

`ERA`, `FIP`, `xFIP`, `OPS`, `WPA`, `wRC+` and `fWAR` are all standard columns on
the FanGraphs leaderboards, so one export fills all of them at once. Columns are
already in the schema and the renderer hides any column that is entirely empty,
so they will appear on their own once populated.

Note that ERA and OPS are *not* recoverable from the B-Ref flat files — those
carry runs allowed and league context but not player earned runs, hits, or
extra-base hits. So there is no B-Ref-only shortcut for this group.

---

## 5. Chadwick contributions

The register is generated from the Chadwick Bureau's own pipeline, so hand edits
to the CSVs in a fork get overwritten whenever they regenerate. That makes
fork-and-edit a poor fit for sharing new-player FanGraphs ids.

A supplemental overlay is more robust and more useful to others: publish a small
`overlay.csv` of `key_mlbam,key_fangraphs` pairs you have verified, which
`refresh.py` applies after loading the register. Anyone using pybaseball or the
register directly can apply the same overlay without depending on a fork staying
in sync. Verify the Bureau's current contribution policy before assuming PRs are
unwelcome — worth an email rather than an inference.

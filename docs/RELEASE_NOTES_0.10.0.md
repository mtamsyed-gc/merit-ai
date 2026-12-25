# Merit AI 0.10.0 (25 December 2026)

Phase P7: monitoring after release, the quarterly publication window, and the champion and challenger log. Synthetic
data only; no model is released.

## New
- **Monitoring** (`meritai/monitor.py`, launcher 22). Once M1, M2 and M3 are released on a snapshot of the whole pool
  they are the champion, and every later snapshot is held against them. Monitoring reads; it fits nothing.
  - It tests only what the champion has not seen: later months, months that have developed since, new cedants. Months
    not yet developed are in, and each reading shows their share.
  - **Actual against expected** by segment and calendar quarter. Only whole quarters are judged; a part of a quarter is
    shown and not judged. Trigger: the two latest judged quarters both outside 0.90 to 1.10. Action: recalibrate.
  - **Factor mix**: the population stability index of each factor of M2. Trigger: above 0.25. Action: review, and
    refit if actual against expected also moved.
  - **Trend**: the new months against the last 12 fitted months, as a yearly rate. Trigger: more than 3 points a year
    from M1's projection. Action: refit M1.
  - **New cedants**: their share of the life-years. Trigger: above 20%. Action: re-run G5.3 before use.
  - **Annual recalibration** (D-10): due until the end of April, a ticket from 1 May (at once where last year's was
    missed).
  - **Nothing is left out quietly.** A reading that could not be judged is a line "not tested" with its reason, and the
    report counts them: no trigger is not the same as all clear. Cost of a benefit group the champion does not hold,
    life-years on a level M2 does not know and claims with no exposure row are listed with their size.
- **Review tickets** (launcher 23). Each trigger opens one ticket with the plan's action, in
  `<pool>\monitoring\tickets.csv`. A named person closes it with what was done. Every reading is kept in `log.csv`.
- **Champion and challenger.** M1, M2 and M3 fitted on a later snapshot are the challenger. On the next snapshot both
  predict the months neither has seen, and the log keeps each one's actual against expected and error. A new version
  is released only after one such cycle: at least three months, enough visits to judge, of the version's files as they
  stand (a model fitted again needs a new cycle), run with the monitoring spec signed.
- **Publication window** (`meritai/refresh.py`, launcher 24). At each quarter: a new benchmark version if the new
  snapshot adds 10% of life-years or a cedant's valuation moved on; otherwise the published version is carried
  forward. One version per quarter, labelled by the quarter.
- **Publishing is held to the window** (launcher 09): once a version is published, another snapshot is published only
  after a window that says "new version", and under the quarter's label. A first version needs no window.
- The page's card "Refresh and monitoring" lists the three launchers.

## Shown on made-up data
- A clean refresh of the demonstration pool (M1, M2 and M3 released on its first snapshot, six more months, nothing planted): both new quarters inside the band (A/E 0.967 and 0.996), no factor's mix moved (largest index 0.0023), realised trend +0.57 points a year from projected against +/- 2.17 by chance alone, the cedant that joined after the fit 8.4% of the life-years. No trigger, no ticket; the same run again writes the same files.
- A planted 15% on the level: both quarters outside (A/E 1.112 and 1.145), trigger "Recalibrate". It reads as trend too (+21.18 points a year), as the spec says a change of level does: A/E and Trend fire, PSI and new cedants do not. This is asserted, not passed over.
- A planted 12 points a year of trend from the last fitted month on: the reading stands +7.99 points above projected, against the 6.33 it is built to show of the 12 (the change is half a year old on average) and +/- 1.43 by chance; trigger "Refit M1" and no other. The level drifts out with it (A/E 0.986, 1.044, 1.081, 1.109): a watch.
- A planted mix (one network tier five times as large): PSI 0.4008 on that factor and no other; A/E stays inside (0.976, 1.025); the ticket says review.
- New cedants: with the limit set under their share the trigger fires and the ticket says "Re-run G5.3 before use". A reading back inside its limit leaves the ticket open; a named person closes it once.
- Part quarters are shown and not judged; two part quarters 15% up fire nothing and read "not tested" with the reason; a part quarter after two whole quarters outside does not reset the count.
- What the readings leave out (a benefit group the champion does not hold, a level M2 does not know) is listed with its size. A segment with only a new cedant's history gives a line "not tested".
- Annual recalibration: due until the end of April, a ticket from 1 May; with last year's never done the ticket is opened at once.
- Champion and challenger: on frames with the answer known, a champion 10% low against a challenger with the planted rates is named (A/E 1.142 against 1.028). On the pool: a challenger that has seen the snapshot waits for the next; one cycle of six months, nothing planted, gives champion 1.000 and challenger 1.017 (errors 8.4% and 9.1%). A release is refused before the cycle, after a cycle run with the spec unsigned, after a refit, and on lines too short or too thin; after a signed cycle it is allowed and the champion moves.
- Publication: a first version needs no window; once one is published another snapshot is not published before its window says "new version" (the publish step itself refuses), and then under the quarter's label; one version per quarter.
- The three commands, run in the test: `monitor` (exit 3 with a trigger), `ticket-close` (0, then 2), `window` (0); an as-of date after today is refused (2).

## Independent review
A fresh agent read the change against the plan: 19 findings, one high. The high one: the rule that a new version runs
one cycle beside the old one could be passed without a real cycle. Fixed, with the others that were wrong in the code
(part quarters counted as quarters, readings left out without a word, base tables read unchecked, publishing not held
to the window). Six are recorded for the owner instead: see HANDOVER.md, "Independent review of 0.10.0".

## Known limits
- Every rule of how a trigger is measured is a proposal (spec MON 0.1, **not signed**).
- The trend reading compares two periods, mid-point to mid-point. A trend that changes on the last fitted month shows
  at about 40% of its yearly rate after 6 months and about 55% after 12, so the plan's 3 points then fires only at
  about 8 and 5.5 points a year. A change of level reads as trend too: both tickets then open.
- A single benefit group's trend beyond the limit is a watch, not a ticket.
- A refresh of one or two months judges nothing: it has no whole quarter.
- The client prediction does not read tickets: nothing stops a prediction while a "before use" ticket is open.
- A client's prior (the pool less the client) is neither monitored nor held to the cycle.
- Monitoring stops when the large-claim cap in force is not the one the champion was fitted at.
- The retention model M6 is not built: Merit's runs hold no rate-change history.
- Monitoring cannot be shown from a launcher on made-up data, because a champion must be released and no spec is
  signed. It is shown in `tests/test_monitor.py`, which runs the commands behind the launchers.

## Changed
- `control/models.json` is MD-1.11: the block `monitoring`.
- `meritai/bench.py` `publish`: the hold above. A pool with one published version publishes as before.
- `meritai/modeldata.py` `frames(immature=True)` and `meritai/modeldemo.py` `build(absent=, later=)`: for
  monitoring and its tests. The demonstration pools and every model table are unchanged from 0.9.1.
- `ui/meritai/function_map.json` is MF-1.7.

## For the owner
Questions Q147 to Q167 in HANDOVER.md ("P7"), and the spec MON 0.1 to sign.

# Merit AI 0.8.0 (25 December 2026)

Phase P6, second part: model M5, large claims. Synthetic data only; no model is released.

## New
- **Model M5, large loss and tail** (`meritai/m5.py`). It answers what sits above a retention, for excess of loss and
  stop loss.
  - It reads the developed cost of each claimant in each UW year (all benefits together), on full-use runs and on UW
    years that are closed. Lines that name no claimant and years still running are counted and left out.
  - **Threshold.** The mean-excess table shows, at each candidate threshold, the claimants above it and their mean cost
    above it. The model takes the lowest candidate from which a generalised Pareto tail agrees with the table at every
    higher candidate. A candidate with nothing higher to test it against is taken only if it is the lowest of all;
    otherwise the market is not fitted. The owner can set the threshold instead; the table still shows what the rule
    would have said.
  - **Tail.** A generalised Pareto fitted by maximum likelihood, one per market. The fit is held to scipy's in
    `tests/test_m5.py`, and it is solved so that the same claimants give the same figures on every machine.
  - **Frequency.** Claimants above the threshold per 1,000 life-years, for the market and each segment, each with its
    exact range. A segment with under 1% of the market's life-years takes the market's rate.
  - **Retentions.** For AED 250,000 to 2,000,000 and for the large-claim cap: claimants above it per 1,000 life-years,
    their mean cost above it, the cost above it per life-year, with a 90% range from 1,000 resamples.
  - A market needs 50 claimant-years above its threshold (the plan's minimum); otherwise it is listed as not fitted.
- **Gates G4 and G5 read for a tail** (`meritai/checks/m5c.py`): the planted threshold, shape and cost are found (G4.1);
  the fit is at its best point, the threshold rule read again and every count the base tables' (G4.2); the fitted mean
  cost above the threshold inside the sampling range of the actual one (G4.3); the owner reviews the mean-excess table
  and the threshold (G4.4); how wide the ranges are (G4.6); the latest closed year held out (G5.1); fitted against
  actual mean cost above several thresholds, each cedant's and each UW year's claimants, and the quantile plot (G5.2);
  each cedant predicted from the others (G5.3).
- **A third demonstration pool** with made-up large claimants (2,000,000 life-years). Launcher 19 now shows M5
  on it after M1 to M4. Launchers 14 to 18 take the model name M5.

## Shown on made-up data
- On 50,000,000 made-up life-years the planted threshold of AED 250,000 is found, the shape at 0.461 (planted 0.455), and
  the cost above three retentions within 2.9% of the planted one.
- Demonstration pool: 1,806 claimant-years above AED 250,000 in three closed UW years; 1.204 per 1,000 life-years; the
  fitted mean cost above the threshold within 1.7% of the actual one. Cost above AED 500,000 per life-year: 98.3, range
  81.6 to 118.0 (actual 94.5).
- The held-out year came in 5% above the expectation: just outside the plan's band and inside the range chance gives
  the year, which is a Flag for the reviewer to sign. Fitted against actual within 0.90 to 1.10 at all 13 credible
  levels, and the fitted quantile inside the range of the actual one at 5 of 5 points. Fitted a second time for the
  review, every file came out identical.
- With 6% a year put on every cost, the held-out year stood at 1.25 of the expected: the model does not index.

## Known limits
- Costs are as developed: no trend and no indexation to a common year. Policy limits are not modelled.
- One tail per market; the segments differ in how often a claimant passes the threshold, not in how far.
- The ranges are wide on anything but a large pool; gate G4.6 flags it for the owner.
- A held-out year of large claims moves by chance: outside the plan's 5% band and inside the year's range, G5.1 is a
  Flag for the reviewer; outside the range it stops, and a tail that is right is still stopped up to one time in ten.
- Per claimant only: no aggregate stop loss and no range for a layer. At 50 claimant-years the cost above a high
  retention is unstable. Claim lines that name no claimant are in no claimant-year (their share of cost is shown).
- The threshold rule turns a true threshold down more often when the tail is very heavy, and was not tried on claims
  that run smoothly into the tail: the owner's look at the table is part of the method.
- **The client prediction does not read M5 yet**: its large-loss load is still 0. That is the next step.
- The first demonstration pool names no claimant, so M5 is not shown on it.

## Changed
- `control/models.json` is version MD-1.8: the spec of M5 (MS-M5 0.1, **not signed**) and the third demonstration pool.
- The model tables of M1 and M4 are unchanged from 0.7.0. One sentence of M3's spec and one of the client
  prediction's now name M5, so they are MS-M3 0.2 and CA 0.2 (**not signed**): M3's tables hold the same figures and
  name the new versions.
- **A Gini is written to six decimals** (`common.gini_decimals`; spec MS-M2 0.5, **not signed**). The laptop run of
  0.7.0 passed (16 of 16 suites, the demonstration, 24 of 25 files identical to the cloud's); the one file that
  differed, `m2_lift.csv`, did so in the tenth digit of one Gini, which turns on the order of cells whose rates agree to
  eleven digits. M2's other figures are unchanged; its tables name the new spec version.
- `ui/meritai/function_map.json` is MF-1.5.

## Independent review
A fresh reader, given the task, the plan's sections and the change and not how it was built, made twelve findings; none
in the estimator's arithmetic, which it held against scipy on 336 samples. Fixed: the held-out year (a Flag, not a
pass, and the range drawn again by the gate), G5.2 (the quantile plot is read; nothing judged is a Flag), the threshold
rule (an untested candidate), G4.2 and G4.3 (worked again from the cells), the share of cost with no claimant, more
tests. Recorded for the owner: the rest (HANDOVER.md, "Independent review of 0.8.0").

## For the owner
Questions Q124 to Q139 in HANDOVER.md ("P6: model M5"). The spec of M5 waits for a signature like the others.

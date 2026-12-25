# Merit AI 0.7.0 (25 December 2026)

Phase P6, first part: model M4, reserve ranges. Synthetic data only; no model is released.

## New
- **Model M4, reserve ranges** (`meritai/m4.py`). For every triangle of the pool (reported claims by incurred month and
  reporting lag, per TPA and benefit group and for all benefits together, one per cedant and one pooled) it gives the
  reserve by the chain ladder and a 90% range around it.
  - Two measures of the uncertainty, both written in-house (D-8): Mack's standard error and the over-dispersed Poisson
    bootstrap (1,000 resamples, a recorded seed). The range the gate tests is the bootstrap's; Mack's is shown beside it.
  - Both are held to the published figures of the Taylor and Ashe triangle: reserve 18,680,856, Mack's standard error
    2,447,095, scale 52,601 (`tests/test_m4.py`).
  - A triangle is fitted when 12 incurred months hold an amount and every link ratio is observed; otherwise it is listed
    as not fitted. Full-use runs only: the claim lines of a restricted run are counted and left out.
  - A triangle with recoveries (a link ratio below 1) and one with empty months are fitted as the published method
    says; where it leaves a choice, the choice is in the spec (`method.choices`) and waits for the owner.
- **Back-test and gate check G5.6.** Each triangle is cut back to four earlier months, fitted as it stood then, and its
  range is set against what was reported since. G5.6 asks that 80% to 97% of those run-offs fall inside the range.
  With it, every one of the 48 checks of the seven gates is built.
- **Gates G4 and G5 read for a triangle** (`meritai/checks/m4c.py`): the planted reporting pattern is found (G4.1); every
  triangle is complete (G4.2) and ties to the base tables (G4.3); the owner reviews the pattern (G4.4); actual against
  predicted run-off overall (G5.1) and per benefit group (G5.2); a cedant predicted from the others' pattern (G5.3).
- **A second demonstration pool** with planted reporting delays (two made-up TPAs, 200,000 life-years). Launcher 19 now
  shows M4 on it after M1 to M3. Launcher 14 fits M4 on a pool (model name M4).

## Shown on made-up data
- The planted reporting pattern of five TPAs is found at every lag within 0.3 points (tolerance: 1 point).
- 56 triangles fitted. 203 of 224 past run-offs (90.6%) inside the 90% range; Mack's range held 206.
- Actual against predicted run-off, pooled: 1.018 over 8 back-tests. A cedant predicted from the others: error 5.3% of the run-off.
- Fitted a second time for the review, every file came out identical.

## Known limits
- On made-up data the range held 86.6% to 90.6% of run-offs, against the 90% it is named for (Q106).
- Gate check G5.3 is a low bar for a triangle as built (a cedant predicted from the others must beat "no run-off at
  all"). Closer comparisons are shown beside it; which one becomes the rule is the owner's (Q113).
- Four back-test cuts need 43 months of history (Q110).
- A month is taken as complete at lag 12. The pooled triangle stops at the earliest valuation month among its cedants.
- No client output carries a reserve range yet: M4's tables and card are internal.
- Model M5 (large loss and tail) and the large-loss load of the client prediction are not built.

## Changed
- `control/models.json` is version MD-1.7: the spec of M4 (MS-M4 0.1, **not signed**) and the second demonstration pool.
- `ui/meritai/function_map.json` is MF-1.4 (the card "Reserve ranges and large claims" lists its launchers). Launchers 15
  to 18 offer M4. The page no longer calls the models and the client prediction planned.
- The first demonstration pool and the tables of M1, M2 and M3 are unchanged from 0.6.2.

## Reviewed
An independent review (a fresh reader given the task, the plan's sections and the change, not how it was built) made
sixteen findings. Fixed before this release: restricted runs kept out, triangles with recoveries, the scale of a thin
triangle (which had made the range too narrow), exact cells, Mack's level, what G5.2 and G5.6 count, the page and
launchers 15 to 18. Recorded for the owner: the rest (HANDOVER.md, "Independent review of 0.7.0").

## For the owner
Questions Q106 to Q123 in HANDOVER.md ("P6: model M4"). The spec of M4 waits for a signature like the others.

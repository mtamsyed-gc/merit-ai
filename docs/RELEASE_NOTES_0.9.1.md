# Merit AI 0.9.1 (25 December 2026)

A correction to model M5 (large loss and tail), found by the laptop run of 0.8.0. Synthetic data only; no model is
released.

## What the laptop found
- Version 0.8.0 on the laptop: the self-test and the model demonstration passed, and 16 of 17 test suites.
- The suite of M5 failed one check: the fitted tail of two of its four reference samples differed from the stored
  figures in the eighth digit (limit: the ninth).
- 28 of the 33 tables of the demonstration were byte-identical to the cloud's; the five that hold figures of M5's
  fitted tail were not. The shape of the tail was 0.4305394953 on the laptop and 0.4305395071 in the cloud.
- The difference is about one part in 100 million: nothing a price would show. It breaks the rule that the same
  inputs give the same files on every machine.

## Cause
The tail is fitted by maximum likelihood. The fit looked for the top of the likelihood by comparing its values. A
likelihood is flat at its top, so such a search can place the top to about eight digits only; the digits after that
depend on the machine's arithmetic. The tables print ten.

## Changed
- **M5's fit ends where the slope of the likelihood is nil.** The search on the value still finds the top; the point
  next to it where the slope crosses zero is then solved to the last digits (`meritai/m5.py`, `_root`). The same sample
  in another money unit, which sends the search down another path, now gives the same shape to 13 digits or more (before: 8).
- The spec of M5 is **MS-M5 0.2** for it (`control/models.json`, MD-1.10; **not signed**). The method is the same
  maximum likelihood; only where the search stops has changed.
- M5's figures move in the eighth digit or later: on the demonstration pool the shape is 0.4305394991 (0.8.0:
  0.4305395071) and the cost above the threshold per life-year 238.4105897 (0.8.0: 238.4105911). No gate result
  changes.
- The tables of M1 to M4 are untouched.
- `tests/test_m5.py`: the stored reference figures are those of the new fit and are held to eleven digits (before:
  nine); a new check fits each reference sample in three other money units and holds the result to eleven digits.
- `tests/run_all.py` prints every failed check of a failing suite in full, before the tail of its output (on the laptop
  the tail had cut the failed check off).

## The demonstration's M5 tables now (first 12 characters of sha256)
m5_exposure 07fdce06a62e, m5_fit 9e16863d456e, m5_frequency 9e9e87b9f1f1, m5_holdout ad7faa821879, m5_mean_excess 1b07a7eeb9ba, m5_notes 56f25fbe8a2f, m5_quantiles 42ab7cb4af81, m5_retentions 962f8c759ab0

## Known limits
- Not yet confirmed on the laptop: laptop run 12 compares these hashes.
- The client prediction's large-loss load (0.9.0) reads M5's figure, so a load moves with it, in the eighth digit.

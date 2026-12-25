# Merit AI 0.9.0 (25 December 2026)

Phase P6, third part: the client prediction takes its large-loss load from model M5. Synthetic data only; no model is
released.

## New
- **The large-loss load.** The client prediction leaves the cost above the large-claim cap out of the client's own
  experience (it is too volatile to blend). From this version that cost comes back as a pool figure: model M5's cost
  above the cap per life-year, for the client's segment, times the life-years of the client's experience window.
  - It is read only from an M5 that is **released** on the prior snapshot (the pool without the client).
  - It is added as M5 gives it: no trend, no client adjustment, and the range of the result is not widened for it.
  - Where no M5 is released there, or the released one holds no tail for the client's market, the load is 0 and the
    result table (`large_loss_why`), the text and the manifest say why. The headline then says "capped"; with the load
    in it, it no longer does.
  - A released M5 with a tail for the market and no line at today's cap was fitted at another cap: no prediction.
  - It is the cost above the cap of all benefit groups together. The list of policyholders carries no load.
- **Gate G6 holds the load to M5.** G6.2 and G6.3 hold M5 to release, review date and "fitted without the client" like
  M1 to M3. G6.5 reads M5 again and works the load out again on the window's life-years, which it adds up again from the
  client's base tables, and holds the source and the reason given. G6.7 holds the life-years behind M5's figure to the
  disclosure class. A prediction made before M5 was released stops at G6.5 until it is run again.
- `prediction.csv` has three more columns, `large_loss_per_ly`, `large_loss_basis` and `large_loss_why`.

## Shown on made-up data
- A pool of 600,000 life-years with large claimants, M1, M2, M3 and M5 released on the prior snapshot: one client takes
  a load of AED 3,333,199 (119.45 per life-year x 27,904 life-years); gate G6 passes with its usual Flag at G6.6.
- With and without the load, the pool expectation, the client adjustment and the width of the range are the same.

## Known limits
- The load is at the cost level of M5's closed years: M5 carries no trend.
- The model demonstration (launcher 19) runs no client prediction: the load is shown in `tests/test_load.py`.
- No real client.

## Changed
- `control/models.json` is MD-1.9: the spec of the client prediction is CA 0.3 (**not signed**), with the rule of the
  load under `client.large_loss`.
- `control/pack.json` is PK-1.2: the pack says whether its figure holds the allowance for cost above the cap, and no
  longer labels the figure "capped".
- `control/gates.json` is GR-1.2: the plain text of G6.5 and G6.7 says what they now hold.
- `ui/meritai/function_map.json` is MF-1.6.
- The model tables of M1 to M5 are unchanged from 0.8.0.

## Independent review
A fresh reader, given the task, the plan's sections and the change and not how it was built, made nine findings. Two
had to be fixed before release: the headline and the pack still called the figure "capped" with the load in it, and a
released M5 that gave no figure for a segment was described with words that were not true. Also fixed: the gate now
adds the client's life-years up again, holds the source and the reason of the load, and holds M5's figure to the
disclosure class. Recorded for the owner: what the load covers, its trend and its range (HANDOVER.md, "Independent
review of 0.9.0").

## For the owner
Questions Q140 to Q146 in HANDOVER.md ("P6: the large-loss load in the client prediction").

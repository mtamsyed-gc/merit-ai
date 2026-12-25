# Merit AI 0.6.2 (24 December 2026)

One decision of the owner, built into the relativity model (M2). Synthetic data only; no model is released.

## Decided by the owner (24 December, 23:41 Dubai): "Keep newborns separate"
- **Newborns (age band 00-01) are their own age band** in every benefit group. They are never merged with ages 02-18:
  not by the rule that merges a level under 1% of members, and not by the test that merges neighbouring bands that do
  not differ. No thin neighbour is merged into them either.
- **Gate G4.2** no longer holds the newborn band to 1% of exposure and says so in its finding. A thin newborn band
  shows a wide range instead, which gate G4.6 flags.
- The 1% rule stands for every other level.
- Why: on the made-up pool newborns were 0.9% of members, were merged with ages 02-18, and cost 2.5 times what the
  merged band expected (gate G5.2 flagged it at every fit).

## Shown on the made-up pool (full-size model demonstration, passed)
- The newborn band is 0.9% of members. Its cost relativity is found at 2.01 to 2.07 by benefit group (planted: 2.0).
- On the held-out year the newborn band's actual cost is 1.02 times what the model expected (it was 2.49 while merged).
- Gate G5.2 passes with no Flag: all 31 levels with enough data are within 0.90 to 1.10.
- Cedants left out of the fit: error 0.115 against 0.129 for the one-way tables (0.116 before); Gini 0.2699 against
  0.2551 one-way (0.2642 before).
- M1's tables are byte-identical to 0.6.1. M3's change because M3 reads M2.

## Changed
- `control/models.json` is version MD-1.6: `M2.thin_levels.kept_apart` (decided). The spec of M2 is 0.4 (not signed).
- The model demonstration's M2 tables differ from 0.6.1 for this reason; M1's and the data pool are unchanged.

## For the owner
Question Q105 is decided. Q90 to Q104 stand as in the notes of 0.6.1.

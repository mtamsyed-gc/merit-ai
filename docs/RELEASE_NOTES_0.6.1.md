# Merit AI 0.6.1 (24 December 2026)

Phase P5 on synthetic data, the last piece: a client's prediction as a section of its client pack, with gate G7 on it
(SPEC Stream 7 step 6: "prediction with interval and decomposition"). No real run has been loaded, and no model is
released: the specs in force are not signed, so on a real pool no pack can carry a prediction yet. The rules this
release adds are Claude's reading of the plan, marked proposed in `control/pack.json` ("prediction") and listed for the
owner in `HANDOVER.md` ("P5, the prediction in the pack").

## New
- **A Prediction sheet in the client pack** (`launchers\10_Client_pack.cmd`, `py run.py pack --scenario <name>`). The
  launcher asks for the scenario of a prediction (launcher 21); Enter builds the pack as before, with no prediction.
  When a scenario is named, the workbook gets a sheet after the benchmarks with, per segment: the expected capped claims
  of the target period with the 90% range, the pool expectation, the trend, the client adjustment, Z, the large-loss
  load (nil until M5), the projected premium, the rate change, the expected loss ratio with its range, the share of the
  client's members the models do not cover well, and the client's cost in benefit groups that are not in the result.
  Under them, in the pack's own wording: the models used, what the range means, the trend and rate used, anything
  typed for the scenario, and what the prediction does not include.
- **Two sentences in the narrative** for the prediction: the expected claims with the range, and the loss ratio.
- **When a pack takes a prediction in.** Only when the spec of the client run is signed, the prediction was made under
  the signed spec and under the spec version and control files now in force, it is this client's on the snapshot of
  the published benchmarks, and its gate G6 passed with every Flag signed. Otherwise the pack is not built and the
  reason is said.
- **Gate G7 holds the prediction too.**
  - G7.1: every figure of the sheet equals `prediction.csv`; the files of the prediction are the ones the pack was built
    on; gate G6 is run again on the prediction as it stands; and no model behind it may be past its review date on the
    day G7 runs. A model withdrawn, changed or past its review date, a Flag whose sign-off is not given, or a
    prediction made again, stops the pack. The G7 report lists what G6 said this time and who signed its Flags.
  - G7.2: every figure of the sheet carries the client's confidence badge (from Z) and its basis.
  - G7.3: the numbers of the two new sentences are figures of the pack.
  - G7.4: the disclosure check of the client run (G6.7) is applied again; no other cedant is named on the sheet.
  - G7.5: the review by a second actuary covers the workbook with the sheet; the reviewer is neither the pack's
    preparer nor the prediction's.
- **The sign-off file is asked for again** by launchers 10 and 11 when a pack carries a prediction, because gate G6 is
  run again and its signed Flags (a Z above 0.9, a mix outside the model's domain) must still be signed.
- **The pack's manifest** names the prediction it carries: scenario, prior snapshot, model versions, the hash of the
  prediction's manifest and of each of its files.
- **The demonstration pool** (`launchers\19_Model_demonstration.cmd`) now also holds the columns the benchmark step
  reads (one made-up TPA, provider types, one region) and the month maturity table, so one made-up pool can carry
  published benchmarks, released models, a prediction and a pack. Its snapshot ID and the hashes of the model files
  differ from 0.6.0 for that reason; the fitted figures do not.

## Decided by the owner (24 December, 22:31 Dubai)
- **Client cost in benefit groups the models do not cover** (Q84): gate G6.4 now raises a Flag for the client actuary
  when it is above 2% of the client's cost and stops above 10%. The share is still printed. The check works the
  client's whole cost out again from its base tables, so the share cannot rest on a figure the run wrote down wrongly.
  Cost with no exposure behind it counts in the share as well, and the message says so.
- **The weight of a client's own experience** (Q69): kept as built. A Z above 0.9 stays a Flag for the client actuary;
  a second K, measured between cedants, comes once the real pool has enough cedants.

## The same files on every machine
The laptop run of 0.6.0 gave 15 of 22 model files with the cloud's bytes and 7 without. The causes are fixed:
- **A level with members and no visit at all** (men in Maternity, an age band that never used a benefit) has no finite
  frequency estimate. Its cells are now left out of the frequency fit, every other level keeps its estimate, and the
  level is written as nil and named in the fit table. Before, its estimate ran toward minus infinity and stopped at a
  different place on each machine, and the model's dispersion was wrong. Such a level is never the one the others are
  measured against; in M2's table it reads "no visits", and a client's members on it are expected to cost nil in that
  benefit.
- **A cedant with members and no visit in a benefit** is left out of the average cedant level that a new cedant or a
  client is given. Counted in, it would have taken that expectation towards nil.
- **A fit the data do not pin down** (a combination of levels with members and no visit) now says "did not converge"
  in every fit, the refits of the holdouts and the bootstrap included.
- **The reported fit is carried to where its estimates stand still** before statsmodels takes it over.
- **statsmodels and the in-house solution must agree within 1e-08.** The fit table says that they do, no longer by how
  much. If they do not, the model counts as not fitted and gate G4.2 stops.
- Coefficients and their standard errors are written to 8 decimals; "claims without exposure" is added exactly.
- The specs of M1 and M2 are 0.3 for these rules (not signed).
Every CSV table of M1 and M2 then has the same bytes in a run that imitates the laptop's processor. The two files of
fitted cells (`m1_cells.parquet`, `m2_cells.parquet`) agree to 9 significant digits across machines, not to the byte.
M1's Maternity trend range is wider than in 0.6.0, because its dispersion was understated there.

## Brought back in line with the plan
An actuarial read of the code against the plan found two places where the code did not do what the plan says.
- **Large-claim cap (decision D-7: after development).** The cap was worked out on a claimant's reported cost and
  applied to developed cost, so a claimant could stand above AED 500,000 once developed. It is now worked out on
  developed cost: no claimant and policy year is above the level. The level is not yet indexed by year (question Q104).
- **A factor with more than 10% unmapped values (gate G2.3: excluded from models).** The gate reported the exclusion
  and no model applied it. Now the data every model and the client run read carry that cedant's rows as "Unmapped" on
  that factor, so its values are not read; the factor stays for the other cedants (the reading is question Q103). The
  model and prediction manifests list each such cedant and factor.
Both change the model data of a pool that has such claimants or such a factor. The demonstration pool has neither.

## A correction to the notes of 0.5.0
Those notes said that on the total cost of a cedant left out of the fit the one-way tables come closer than M2. That is
not settled: on this release's demonstration pool (another draw) M2 is the nearer, 0.116 against 0.129. The two are
close and both miss by the cedant's own level. What gate G5.4 judges, the ranking, is in M2's favour on both pools.

## Second independent review
A fresh reviewer read the fitting fix and the new limits of G6.4 against the plan: one high finding (the cedant with no
visit, above), four medium and five lesser. All are fixed or recorded in `HANDOVER.md`, with tests.

## Changed
- `control/models.json` is version MD-1.5 (the estimator rules, the demonstration pool's benchmark columns).
- `control/pack.json` is version PK-1.1 (the "prediction" block). The sheets and wording of a pack without a
  prediction are unchanged, byte for byte.
- `py run.py pack` and `py run.py review` take `--signoffs`.

## For the owner
Questions Q90 to Q105 in `HANDOVER.md`. New with this release's last changes: Q101 (a cedant with members and no claim
in a benefit), Q102 (when a fit counts as not pinned down), Q103 (how a factor is excluded), Q104 (the cap and the
trend) and Q105 (newborns are merged with ages 02-18 by the 1% rule although they cost about 2.5 times as much on the
made-up pool: keep them as their own band?).

## Not in this release
- The pack as PDF, the Power BI report, the manual (P3 leftovers).
- The large-loss load (model M5, phase P6): the sheet shows it as nil and says so.
- A pilot renewal on real data (P5's exit in the plan): needs the owner.

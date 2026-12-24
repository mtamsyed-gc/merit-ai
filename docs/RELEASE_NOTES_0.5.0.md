# Merit AI 0.5.0 (24 December 2026)

Phase P4 on synthetic data: the first two models, with gates G4 and G5. No real run has been loaded yet, no model has
been fitted on real data, and no model is released: the specs in force are not signed.

## Recorded from the owner's reply of 24 December
He wrote "Proceed as per your recommendations" in answer to the list of what waited on him. That one line is read as
follows; it is Claude's reading of a short reply, and he is asked to confirm it in his own words before any real run:
- **Match rate (D-2):** recorded as decided, as built (`pool.json` PO-1.4). This was the one point with an explicit
  recommendation in the list.
- **Benchmark readings** the plan left open (HANDOVER Q32 to Q52): recorded as decided, as built (`bench.json` BN-1.1).
  A manifest no longer lists them as proposed. Still open: the plausibility ranges of G3.7, the pack's wording, the
  rules not applied.
- **Model specs:** version 0.1 recorded as accepted. Version 0.2 carries what the build and its independent review
  changed since, and waits for his yes.

## New
- **M1, trend and projection** (`launchers\14_Fit_model.cmd`, `py run.py model M1`). Per market segment, for all benefits
  and for each benefit group: the yearly trend in visits, in cost per visit and in cost per member with the mix of
  members held fixed, each with a 90% range; month-of-year factors; the cost per member per month projected from the
  latest 12 developed months to a target period.
- **M2, relativities** (`py run.py model M2`). Per benefit group, a frequency and a severity model on age band, gender,
  network tier, regulator, policy type, group size, nationality group and relation, with the cedant and time as
  controls. Thin levels are merged, neighbouring age bands or group sizes that do not differ are grouped, a factor that does not help on
  the held-out year is dropped. Network tiers are never merged on a test: a thin tier falls back to its roll-up
  (Top, Mid, Basic), as D-1 has it. Each relativity has a 90% range from 200 bootstrap resamples. Under 20,000 life-years
  or five full-use cedants it is not fitted and says so.
- **Proof on planted data first.** Each fit also runs on a made-up sample whose trend, seasons and relativities are
  known, and gate G4.1 stops the model if it does not find them.
- **Gate G4** (six checks) and **gate G5** (the five checks written for M1 and M2): planted effects found, converged,
  fitted totals equal actual and tie to the base tables, shape for the owner to read, gaps to the one-way tables,
  width of the ranges; then the year the model never saw, each credible level, each cedant left out of the fit, and
  whether the model beats today's method.
- **Model card and inventory.** Each version has a card (purpose, prohibited uses, data, method, limitations, results,
  owner and next review) and a row in `<pool>\models\inventory.csv`.
- **Independent review** (`launchers\16_Review_model.cmd`): the model is fitted a second time from the same snapshot;
  the review is recorded only if every file comes out identical, and the reviewer is neither the fitter nor the
  model's owner.
- **Release and withdrawal** (`launchers\17_Release_model.cmd`, `18_Withdraw_model.cmd`): a release needs the signed
  spec, both gates, the reviewed files, G4's Flags signed by the model's owner and G5's by the reviewer. A released
  version is frozen (running its gates again writes nothing); a withdrawn one keeps its files.
- **Model demonstration** (`launchers\19_Model_demonstration.cmd`, about ten minutes): both models on a made-up pool of
  six cedants with planted effects, through both gates, the review and the refused release.

## What to know
- The estimator: the reported fit is by statsmodels; the many repeat fits use Merit AI's own routine, which the tests
  hold to statsmodels' result.
- The demonstration pool is not built from Merit runs. A pool of M2's size built through the whole chain has not been
  run: it is a volume run, made on request.
- The page lists the new launchers but does not yet show the models or gates G3 to G7.
- Every text file is written with the same line endings on every machine (found on the laptop run of 0.4.0).

- M2 against today's one-way tables, on the made-up pool: it ranks better on the next year of the same cedants and on
  cedants left out of the fit (gate G5.4 judges both). On the total cost of a cedant left out, the one-way tables come
  closer (9% off against 12%): both miss by the cedant's own level. That figure is shown in G5.3 and not judged; whether
  it should be is a question for the owner.
- M2's validation is kinder than on data never seen: which levels are merged and which factors stay was settled with
  the held-out year and cedants in sight; only the figures are estimated without them. The card says so.
- A group with a cell that has visits and no positive cost gets no cost model, and says why: what to do with such a
  cell is a question for the owner.
- No fit was repeated in R (D-8). The files for it are written; the check is made by a person.
- Names at the launchers (fitter, owner, reviewer, signer) are typed and compared, not proven.
- An independent review of this release found one high and thirteen lesser points; each is fixed or recorded in
  HANDOVER ("Independent review of P4").

## Tests
- `py tests/run_all.py`: ALL PASS, 15 of 15 suites (1,051 s in the cloud), on the code as released, after the review's
  fixes. New suite `test_models`; fail-on-purpose cases for G4.1 to G4.6, G5.1 to G5.4 and G5.7 in `test_gate_cases`.
- `py run.py model-demo`: MODEL DEMONSTRATION PASSED (about ten minutes in the cloud).
- Laptop run 7 (HANDOVER.md): self-test, model demonstration, launchers, page and 15 of 15 suites passed on the laptop.
  One of seven files compared was not byte-identical to the cloud's (two Gini figures, in the 8th and 9th digit): fixed
  after that run, to be confirmed at the next.

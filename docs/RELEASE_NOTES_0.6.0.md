# Merit AI 0.6.0 (24 December 2026)

Phase P5 on synthetic data: the third model (M3, the credibility blend), the client prediction (Stream 6) and gate G6.
No real run has been loaded yet, no model has been fitted on real data, and no model is released: the specs in force
are not signed. Every rule this release adds is Claude's reading of the plan, marked proposed in `control/models.json`
and listed for the owner in `HANDOVER.md` ("P5").

## New
- **M3, credibility blend** (`launchers\14_Fit_model.cmd` with M3, `py run.py model M3`). Per market segment, each
  policyholder's own capped developed cost is set against what the pool expects for its mix of members (M2's
  relativities and M1's trend and seasons, read from the M1 and M2 of the same snapshot). One K is estimated from all
  policyholders (Buhlmann-Straub); Z = life-years / (life-years + K); the blended ratio is Z x own + 1 - Z. K has a 90%
  range from 200 resamples of policyholders.
- **Expected loss ratio watch list** (`m3_watch.csv`): every policyholder with its Z, confidence badge, expected cost,
  earned premium at the expiring rate, expected loss ratio and its 90% range, highest first.
- **M3 in gates G4 and G5**, and the new check **G5.5**: on the year the model never saw, the blend must come closer
  than the pool expectation alone and closer than the policyholder's own experience alone. If it does not, the model
  stops.
- **Order of release.** M3 is fitted only where M1 and M2 are fitted, is released only after both, and names in its
  manifest the versions and the hash of every table it read. M1 or M2 cannot be withdrawn while a released M3 is read
  from it.
- **The pool without a client** (`launchers\20_Client_prior_snapshot.cmd`, `py run.py client-prior`): a snapshot that
  leaves one client's submissions out. The models fitted, reviewed and released on it are that client's prior. It is
  never taken for the pool's latest snapshot.
- **Client prediction** (`launchers\21_Client_prediction.cmd`, `py run.py client-predict`). For one client: the pool
  expectation on its latest 12 developed months of members, moved to the 12 months of the target period by M1's
  trend; the client adjustment (Z with M3's released K, against the client's own experience); the result with a 90%
  range; and, where the base tables hold premium, the expected loss ratio at a typed rate change. It reads released
  models and fits nothing. Written to `<pool>\client\<snapshot>\<client>\prediction\<scenario>`: the result by segment,
  the client's policyholders, the client's mix against the model's domain, a printed summary and a manifest.
- **Scenarios.** A typed trend (in place of M1's), rate change or start month needs a scenario name: it gets its own
  folder and its own line in `scenario_log.csv`, and a name stands for one set of inputs. The run with nothing typed is
  the base scenario. The released models are never changed. A typed as-of date for the review dates is printed with
  the overrides.
- **Gate G6** (eight checks) on every prediction: the client's data passed G1 and G2; every model used is released and
  inside its review date; the prior holds no submission of the client; the client's mix is inside the model's domain
  (a Flag for the client actuary when more than 10% of it is outside); pool expectation x client adjustment + load equals the result exactly;
  Z follows from the client's size and the released K (a Z above 0.9 is a Flag for the client actuary); no other
  cedant appears and the prior meets the disclosure class; the range, snapshots, versions, overrides and what is not
  included are printed. A prediction that did not pass has a file `NOT_FOR_USE.txt` beside it.
- **Checked again, not taken on trust.** G5.5 works the three errors out again from the scored policyholders
  (`m3_scored.csv`); G6.2 holds every model file against the released one and the cap against the models'; G6.4 holds
  the client's mix against M2's released tables.
- **Model demonstration** (`launchers\19_Model_demonstration.cmd`, now about a quarter of an hour): all three models.
  The made-up pool now has 200 policyholders per cedant of very different sizes, each with its own planted level, and
  an earned premium.

## Fixed
- `m2_lift.csv` differed between the cloud and the laptop in the 8th digit of one figure (laptop run of 0.5.0): a
  ranking was decided by the last bits of a number. Ranks are now taken on figures rounded to 12 significant digits.

## What to know
- **Not in the result, and said on every output:** the load for cost above the large-claim cap (it comes from M5,
  phase P6: the load is 0); the blend of a thin client's development with the pool's (developed months only); the file
  for Merit's PNLR (D-6: only by a Merit change request).
- **Benefit groups the models do not cover** (a group M2 did not fit, lines with no benefit group) are not in the
  result while the premium is whole. The summary prints the client's cost in them and its share: the loss ratio is low
  by about that share. Whether a share above some level should stop the prediction is a question for the owner.
- **Not built:** the prediction is not yet a section of the client pack, so gate G7 has not run on a prediction; the
  cap override (the released models are fitted at one cap); a prediction for a client that is not in the pool.
- The spec of the client run (CA 0.1) is not signed: every prediction says so.
- With M2's minimum of five cedants, a pool member's prior (the pool without it) needs six full-use cedants.
- **Z for a client.** K is estimated between policyholders (D-3). Against it a whole cedant is very large, so its Z is
  close to 1 and its own experience carries the result. Gate G6.6 flags every Z above 0.9; what "a small client" is
  remains the owner's rule to set.
- **One set of models per client.** The prior may hold nothing of the client, so each client that is a pool member
  needs M1, M2 and M3 fitted, reviewed and released on the pool without it.
- The range of the prediction covers the spread of the client's own result. The uncertainty of the models themselves
  is not inside it.
- The page lists the new launchers. A step that takes a cedant's ID is not run from the page.

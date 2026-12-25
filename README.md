# Merit AI

Pooled UAE medical benchmarks and predictive models, built on the standard tables Merit produces for each
client run. Merit AI only reads Merit's outputs; it never changes Merit.

- **What and why:** [Project Brief](https://claude.ai/artifact/E7LLAKRdSzRxNtkRJ9yC1v)
- **How, step by step, with every gate and decision:** [Implementation Path](https://claude.ai/artifact/CXpt27kyqoqk3K3cqjFDgj), exported here as `SPEC.md`
- **Where the build is:** `HANDOVER.md`

## How to run (Windows, after installing the packages)

1. Install once, in a normal PowerShell window: `py -m pip install --user -r requirements.txt`
2. Double-click `launchers\00_Self_test.cmd`. It runs the nine steps below on made-up data and should end with
   `SELF-TEST PASSED`.
3. Double-click `launchers\01_Run_tests.cmd` to run every test. It should end with `ALL PASS`.

4. Double-click `launchers\06_Merit_AI_page.cmd` for the page: the pool, its seven gates, where the benchmarks, models, client outputs and monitoring stand, and the steps in one browser window,
   laid out as Merit's page. Press Enter at the question to see the demonstration pool (guide: `docs/MERIT_AI_PAGE.md`).

## What the self-test does, in plain terms

| Step | What happens | Why it matters |
| --- | --- | --- |
| 1 Control files | Reads the gate list, thresholds, network tier map, disclosure rules and the pool control, and checks they are complete and consistent | Every number a gate uses comes from these files, so a wrong file would silently change every result |
| 2 Merit contract | Checks the stored copy of Merit's table list is exactly the version Merit AI was built for | Merit AI must read only what Merit promises to write |
| 3 Synthetic pool | Writes six fictitious insurers as if each had run Merit, with effects planted on purpose (network, age, region, trend, large claims, insurer and group differences, match rates) | Models will later have to find these known answers before they touch real data |
| 4 Ingest and gate G1 | For each insurer: writes the anonymised submission (pool ID instead of the name, keyed tokens instead of member and policy keys, age instead of date of birth, months instead of dates, no free text), runs the ingest checks and loads it into a test pool | Only runs that reconcile, with every identifier removed, may enter the pool |
| 5 Snapshot | Lists the submissions now in the pool with their file fingerprints | Every later figure names the snapshot it was built on |
| 6 Base tables and gate G2 | Builds the two analysis tables (exposure by member-month, claims by line) in the pool's vocabulary and runs the comparability checks for each insurer | Two TPAs' names for the same thing are made one before any statistic is computed |
| 7 Gate reports | Writes `out\selftest_reports\G1_selftest.xlsx` and `G2_selftest.xlsx` | The report a reviewer reads: one row per check, its result, what it means and what to do |
| 8 Benchmarks and gate G3 | Signs every Flag as a made-up person, builds the benchmark tables (cells with their credibility, market trend, development factors, provider index), runs the seven release checks and publishes the version | The first figures a client may see. A thin cell takes the value of a wider level, named beside it; a cell that too few cedants stand behind is not shown to a client |
| 9 Client pack and gate G7 | Positions the first insurer against the published benchmarks, writes its pack (a workbook), has a made-up second actuary review it and runs the five release checks | What the market would have paid for exactly this membership (actual / expected), with a badge and a basis on every figure |

Expected: five insurers are **accepted** with G1 at **PASS** and show **FLAG** on G2; one of the five is loaded as
**restricted**, and one insurer is **rejected** at G1.3, as planted. Gate G3 then shows two signed Flags and gate G7
passes once the review is recorded. On a real pool a person reviews and signs each Flag; the self-test signs them
itself only to show the chain to its end. The last lines say whether the pack could give the mix-adjusted ratio: on a
small made-up pool one cedant can hold more than half of the claims, and then no market rate by member attribute may be
shown to a client.

- The match rate (check G1.3) is the share of the claims Merit read in scope that it linked to a member, by number of
  claim lines and by payer share, for the whole run. Both at 95% or more: full use. One of them under 95% and neither
  under 85%: the run is loaded as "restricted" and feeds level benchmarks only, never a model that reads member
  attributes. Either under 85%: rejected. The owner confirmed the rule on 24 December 2026.
- The restricted insurer is planted at 91% and the rejected one at 82%. Merit itself writes its match-rate Stop on both
  runs (it does so under 95%); Merit AI leaves that one code to check G1.3.
- The Flag at G2 is G2.6: in a small pool most insurers hold more than half of some cells. A Flag is for a person to
  review and sign, it is never an error.

The synthetic runs carry Merit's contract version stamp (contract IP5-0: Merit v13.0.0 or later, tables as
Parquet files; runs stamped IP4-15, IP4-14 or IP4-13, with their CSV files, are let in with a note).

## Loading a real Merit run (GC laptop only)

| Step | Launcher | What you need |
| --- | --- | --- |
| Find the runs under a folder | `07_Find_Merit_runs.cmd` | The folder to search, for example a network folder. Lists each run with its valuation date and contract version. Read-only: nothing is changed or written |
| Register the cedant once | `02_Add_cedant.cmd` | The key file's path (kept outside this folder and outside the pool folder) and the cedant's name exactly as Merit's master cedant name. Prints the pool ID |
| Try a run without loading it | `03_Check_run.cmd` | The run's `04_Outputs` folder, the pool ID, the key file, the pool folder, the run's basis file |
| Load the run | `04_Ingest_run.cmd` | The same, and your name as approver |
| Snapshot, base tables, gate G2 | `05_Snapshot_and_base.cmd` | The pool folder, and the sign-off file once Flags have been signed |

## Benchmarks and a client pack

| Step | Launcher | What you need |
| --- | --- | --- |
| Sign a Flag | `12_Sign_a_flag.cmd` | The step that raised the Flag prints what to type: check, subject, fingerprint. Your name, your role for that gate and a reason. Then run the step again with the sign-off file |
| Benchmarks and gate G3 | `08_Build_benchmarks.cmd` | The pool folder and the sign-off file. Every cedant must have passed G2 (Flags signed). Writes `<pool>\bench\<snapshot>` |
| Publish the version | `09_Publish_benchmarks.cmd` | The pool folder and a label such as 2026Q2. Only a version that passed G3 is published. A published version is kept as it is: it cannot be built again. Once one is published, another snapshot is published only after launcher 24 recorded "new version" for it, under the quarter's label |
| Withdraw a published version | `13_Withdraw_benchmarks.cmd` | The pool folder, the snapshot ID and a reason. Needed before a published version is built again, for example after a rule changed. Its files are kept; packs built on it are built again |
| Client pack and gate G7 | `10_Client_pack.cmd` | The pool folder, the client's pool ID, your name. Writes the workbook to `<pool>\client\<snapshot>\<pool ID>\pack`. To carry a prediction (launcher 21) as its own sheet, type its scenario name and give the sign-off file of its gate G6: it is taken in only when the spec of the client run is signed and G6 passed, and G6 is run again here and at the review |
| Second actuary's review | `11_Review_pack.cmd` | The pool folder, the pool ID, the reviewer's name (not the preparer's). The pack is released when G7 passes. Never edit the workbook or the narrative by hand: a file that is not the one the build wrote stops the gate. Review last and send straight after |

Every rule the plan does not state is in `control/bench.json`. The owner confirmed them as built on 24 December 2026;
a new one is marked `proposed` and written to each manifest. The pack's wording (`control/pack.json`) is still a draft
and its cover says so. Both lists are in `HANDOVER.md`.

The **basis file** is a small text file saying on what basis the run's figures are. Every line is needed (gate G2.2):

```json
{"premium_vat": "excluded", "premium_fees": "included", "claims_amount": "payer_share",
 "claims_pre_adjudication": "excluded", "fronted_business": "none"}
```

Allowed values are in `control/pool.json` under `basis`. Nothing is converted between bases yet: the pool's
standard basis is one of the open decisions in `HANDOVER.md`.

What leaves a Merit run is exactly the list in `control/pool.json` (`tables`); the reasons for what stays behind are
under `dropped`. A text value is kept only when it is on a closed list (`vocabulary`); any other value leaves as an
`Unlisted-...` token and is counted in the submission manifest, so read those counts first on a new cedant. Every rule there marked `proposed` or `open` is waiting for the owner.

## Models M1, M2 and M3
- **M1, trend and projection.** The market's yearly trend in visits and in cost per visit with the mix of members held
  fixed, the month-of-year pattern, and the cost per member projected to a target period with a 90% range.
- **M2, relativities.** What each rating factor does to cost when the others are held fixed, per benefit group, with a
  90% range per figure. It needs 20,000 life-years from five full-use cedants; under that it says "not fitted".
- **M3, credibility blend.** Each policyholder's own cost against what the pool expects for its mix of members (M2's
  relativities, M1's trend), blended by its size: Z = life-years / (life-years + K). It gives the watch list of expected
  loss ratios. It is read from the M1 and M2 of the same snapshot, so it is fitted after them and released after them.
- All three are specified in `control/models.json`. Version 0.1 of the specs is recorded as accepted on the owner's reply of
  24 December; the versions in force (0.3 for M1, 0.5 for M2) carry what the build, its reviews and the laptop runs changed
  and were signed by the owner on 25 December 2026 ("Proceed m1 and m2": `control/models.json`, `sign_off`). The spec
  of M3 (MS-M3 0.2) and the spec of the client prediction (CA 0.3) were signed the same day ("I sign off on
  everything"). A spec that is not signed is a draft: its outputs are stamped "spec not signed". A signed spec
  lets a model be fitted on the pool; a release still needs gates G4 and G5 passed, every Flag signed, and the
  independent review.

| Step | Launcher | It asks for |
| --- | --- | --- |
| Fit a model and run gates G4 and G5 | `14_Fit_model.cmd` | The pool folder, M1, M2, M3, M4 or M5, your name, the model owner, a risk rating, the next review date, the sign-off file |
| Run the gates again after a Flag was signed (`12_Sign_a_flag.cmd`) | `15_Model_gates_again.cmd` | The pool folder, the model, the sign-off file. Nothing is fitted |
| Independent review | `16_Review_model.cmd` | The reviewer's name (not the fitter's and not the model owner's). The model is fitted a second time and every file must come out identical |
| Release | `17_Release_model.cmd` | Refused until the spec is signed, both gates pass, the files are as reviewed, G4's Flags are signed by the model owner named at the fit and G5's by the reviewer |
| Withdraw a version | `18_Withdraw_model.cmd` | The snapshot ID and the reason. The files are kept |
| See the models on made-up data | `19_Model_demonstration.cmd` | Nothing. About twenty minutes |

## Model M4, reserve ranges
- **What it answers.** How uncertain the claims not yet reported are: for each triangle the reserve and a 90% range
  around it, per cedant and pooled, by TPA and benefit group and for all benefits together.
- **How.** The chain ladder the benchmark step already uses, with two measures of its uncertainty: Mack's standard error
  and the over-dispersed Poisson bootstrap (1,000 resamples, a recorded seed). Both are held to the published figures of
  a textbook triangle in `tests/test_m4.py`. A triangle needs 12 incurred months with an amount.
- **How it is tested.** Each triangle is cut back to four earlier months, fitted as it stood then, and the range it gave
  is set against what was reported since. Gate G5.6 asks that 80% to 97% of those past run-offs fall inside the range.
- **It reads no other model** and is fitted with launcher `14` (model M4), reviewed and released like the others. Its
  spec (MS-M4 0.1 in `control/models.json`) was signed by the owner on 25 December 2026; nothing is released on a real pool.
- **What enters.** Full-use runs only; reported amounts as they are, not cut at the large-claim cap. A triangle with
  recoveries (a link ratio below 1) is fitted like any other.
- On made-up data 86.6% to 90.6% of past run-offs fell inside the range, against the 90% it is named for.
  The questions for the owner are in HANDOVER.md, Q106 to Q123.

## Model M5, large claims
- **What it answers.** What sits above a retention, for excess of loss and stop loss: how often one claimant's cost of a
  year passes a threshold, and how far above it the cost goes.
- **What it reads.** The developed cost of each claimant in each UW year of a full-use run, all benefits together, on UW
  years that are closed. Claim lines that name no claimant, and years still running, are counted and left out.
- **How.** The mean-excess table gives, at each candidate threshold, the claimants above it and their mean cost above
  it. The model takes the lowest threshold from which a generalised Pareto tail agrees with that table, fits the tail
  there by maximum likelihood (held to scipy's fit in `tests/test_m5.py`), and counts claimants above the threshold per
  1,000 life-years for the market and each segment. A market needs 50 claimant-years above its threshold.
- **What it gives.** For each retention of the list and for the large-claim cap: claimants above it per 1,000
  life-years, their mean cost above it and the cost above it per life-year, with 90% ranges; the fitted tail against the
  actual one at several costs; each cedant's claimants against what the others' rates give.
- **It reads no other model** and is fitted with launcher `14` (model M5), reviewed and released like the others. Its
  spec (MS-M5 0.2 in `control/models.json`) was signed by the owner on 25 December 2026; nothing is released on a real pool.
- **Gates.** A held-out year outside the plan's 5% band and inside the range chance gives the year is a Flag for the
  reviewer to sign, not a pass. The share of cost on claim lines that name no claimant is shown to the owner at G4.4.
- **Not in it:** trend or indexation of the cost, policy limits, a tail per segment, an aggregate stop loss, a range
  for a layer. Questions for the owner: HANDOVER.md, "P6: model M5".
- **Where it is used.** The client prediction takes its large-loss load from an M5 released on the pool without the
  client: M5's cost above the large-claim cap per life-year, for the client's segment, times the client's life-years.

A model's files are in `<pool>\models\<snapshot ID>\<model>`: its tables (CSV), `model_card.md`, `G4.xlsx`, `G5.xlsx`,
and the report of the planted-effects test. `<pool>\models\inventory.csv` lists every version with its owner, risk
rating, next review date and gate outcomes. G4's Flags are signed in the role "Model owner", G5's in the role
"Independent reviewer".

The demonstration pool is not a pool of Merit runs: it is the planted effects written straight into base tables, large
enough (2,000,000 life-years, 200 policyholders per cedant) for the checks to show the method and not the noise. It says
so in its manifest.

## A client's prediction
A prediction for one client reads released models and fits nothing. The models may hold nothing of the client, so they
are fitted on the pool without it.

| Step | Launcher | It asks for |
| --- | --- | --- |
| 1. Take the pool without the client | `20_Client_prior_snapshot.cmd` | The pool folder and the client's pool ID. It prints the new snapshot ID |
| 2. Fit, review and release M1, M2 and M3 on that snapshot | `14` to `17`, each with that snapshot ID | As for any model |
| 3. Make the prediction | `21_Client_prediction.cmd` | The pool folder, the client's pool ID, the snapshot ID of step 1, your name. Optional: a scenario name, a start month, a rate change, a trend in place of M1's |

The result is in `<pool>\client\<snapshot ID of the whole pool>\<pool ID>\prediction\<scenario>`: `prediction.md` (the summary to read
first), `prediction.csv` (the result, its range and every component), the client's policyholders, the client's mix
against the model's domain, and the report of gate G6. A typed trend, rate change or start month needs a scenario name and gets its own folder; a
name stands for one set of inputs. `scenario_log.csv` beside the scenarios lists every run. A prediction whose gate G6
did not pass has a file `NOT_FOR_USE.txt` beside it.

The large-loss load (the cost above the large-claim cap) is in the result where M5 is released on the prior snapshot; where it is not, the load is 0 and the result says so.

What the result does not hold, and says so: the
blend of thin development, a file for Merit's PNLR, and any benefit group the models do not cover (the summary gives the
client's cost in them; the premium is whole, so the loss ratio is low by that share). A client must be in the pool to be
predicted. With M2's minimum of five cedants, a pool member's prior needs six full-use cedants in the pool. Every rule of the client run is a proposal waiting for the
owner (`control/models.json`, `client`).

## Explaining a model to a client
`docs/explain/` holds one page per model (M1 to M5): what it answers, how to read its figure, how sure it is, what it
does not say and the questions a client asks. Drafts for the owner to correct; no model is released.

## Monitoring, the publication window and recalibration
Once M1, M2 and M3 are released on a snapshot of the whole pool, they are the **champion**. Every later snapshot is
held against them.

| Step | Launcher | What it does |
| --- | --- | --- |
| Monitor a new snapshot | `22_Monitoring.cmd` | Reads the champion and the new snapshot's base tables; fits nothing |
| Close a review ticket | `23_Close_review_ticket.cmd` | A named person records what was done |
| The quarter's publication window | `24_Publication_window.cmd` | New benchmark version, or the published one carried forward (D-10) |

- **What is tested.** Only what the champion has not seen: later months, months that have developed since, new cedants.
  Months not yet developed are in, and each reading says what share they are.
- **Four triggers, each with the plan's limit** (`control/thresholds.json`, `monitoring`): actual against expected by
  segment outside 0.90 to 1.10 for two quarters (whole quarters only); a factor's mix moved by more than 0.25 on the
  stability index; realised trend more than 3 points a year from projected; cedants the champion did not know above 20%
  of the life-years. A fifth, from D-10: the year's recalibration not finished by the end of April.
- **"No trigger" is not "all clear".** A reading that could not be judged is a line "not tested" with its reason, and
  the report counts them. What the readings leave out (a benefit group the champion does not hold, a level M2 does not
  know) is listed with its size in `monitor_notes.csv`.
- **A trigger opens a review ticket** in `<pool>\monitoring\tickets.csv`, with the plan's action. Nothing closes by
  itself.
- **Champion and challenger.** M1, M2 and M3 fitted on a later snapshot are the challenger. On the next snapshot both
  predict what neither has seen, and `champion_challenger_log.csv` keeps each one's actual against expected and error.
  A challenger is released only after one such cycle (at least three months, enough visits to judge, of its files as
  they stand, run with the monitoring spec signed); the decision to release it is the owner's.
- **Publishing is held to the window.** Once a benchmark version is published, launcher 09 publishes another snapshot
  only after launcher 24 recorded "new version" for it, and under the quarter's label. One version per quarter.
- **Not built:** the retention model M6 (Merit's runs hold no rate-change history). A model demonstration of monitoring
  from a launcher (a champion must be released, and no spec is signed): it is shown in `tests/test_monitor.py`.

Every rule of how the triggers are read is a proposal waiting for the owner (`control/models.json`, `monitoring`;
HANDOVER.md, "P7").

## Reading a gate report

| Status | Meaning | What you do |
| --- | --- | --- |
| PASS | The check passed | Nothing |
| STOP | A Stop check failed; the stream halts | Fix the cause and re-run. A Stop can never be signed off |
| FLAG | A Flag check failed | Review it; continue only after the named signer records a sign-off and a reason |
| INFO / AUTO | Recorded for the reader, or handled automatically | Nothing |
| NOT_BUILT | The check belongs to a later build phase | Nothing yet; the gate is not complete until it is built |

## Folder map

| Folder | Holds |
| --- | --- |
| `control/` | Gate register (48 checks), thresholds, network tier map and other pool vocabulary, disclosure rules, pool control (what leaves a run, the basis, proposed and open rules) |
| `contract/` | Pinned copy of Merit's output contract and its fingerprint |
| `meritai/` | The code: contract reader, control loader, synthetic generator, gate engine, checks, run finder, submission export, pool store, base tables |
| `synth/` | The planted effects of the synthetic pool (`plant.json`) |
| `ui/` | The page: Merit's page kit (`kit/`, copied unchanged) and Merit AI's own content and colours (`meritai/`) |
| `launchers/` | Numbered double-click launchers |
| `tests/` | The test suite |
| `out/` | Created when you run anything; never committed |

## Data rule

This repository holds code, settings and made-up data only. Real pool data lives only on the GC laptop and is
never committed here.

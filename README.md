# Merit AI

Pooled UAE medical benchmarks and predictive models, built on the standard tables Merit produces for each
client run. Merit AI only reads Merit's outputs; it never changes Merit.

- **What and why:** [Project Brief](https://claude.ai/artifact/E7LLAKRdSzRxNtkRJ9yC1v)
- **How, step by step, with every gate and decision:** [Implementation Path](https://claude.ai/artifact/CXpt27kyqoqk3K3cqjFDgj), exported here as `SPEC.md`
- **Where the build is:** `HANDOVER.md`

## How to run (Windows, after installing the packages)

1. Install once, in a normal PowerShell window: `py -m pip install --user -r requirements.txt`
2. Double-click `launchers\00_Self_test.cmd`. It runs the seven steps below on made-up data and should end with
   `SELF-TEST PASSED`.
3. Double-click `launchers\01_Run_tests.cmd` to run every test. It should end with `ALL PASS`.

4. Double-click `launchers\06_Merit_AI_page.cmd` for the page: the pool, its checks and the steps in one browser window,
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

Expected: five insurers are **accepted** with G1 at **PASS** and show **FLAG** on G2; one of the five is loaded as
**restricted**, and one insurer is **rejected** at G1.3, as planted.

- The match rate (check G1.3) is the share of the claims Merit read in scope that it linked to a member, by number of
  claim lines and by payer share, for the whole run. Both at 95% or more: full use. One of them under 95% and neither
  under 85%: the run is loaded as "restricted" and feeds level benchmarks only, never a model that reads member
  attributes. Either under 85%: rejected. The rule is in use as proposed; the owner has still to confirm it in words.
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
| Snapshot, base tables, gate G2 | `05_Snapshot_and_base.cmd` | The pool folder |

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

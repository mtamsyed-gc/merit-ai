# Merit AI 0.3.0 (24 December 2026)

Gate G1 is complete: the claims match rate is checked. Synthetic data only. No real run has been loaded yet.

## New
- **Check G1.3, the claims match rate.** The rate is the share of the claims Merit read in scope that it linked to a
  member (out-of-cover lines count as linked), measured two ways, by number of claim lines and by payer share, on the whole
  run with every TPA added up.
  - Both at 95% or more: the run is used fully.
  - One of them under 95% and neither under 85%: the run is loaded as **restricted** and feeds level benchmarks only, never
    a model that reads member attributes.
  - Either under 85%: the run is rejected.
  - A TPA that is under 95% on its own is named in the result; it does not change the band of the run.
  - The run is also stopped when the reconciliation does not add up (more lines linked than received, a TPA listed
    twice, a figure missing) or when nothing was received above zero.
  - The columns of the rate are a setting (`control/pool.json`, `g1_3`), not code.
- **The restricted mark travels with the run:** the ingest register (new column `use`), the snapshot, the pool views
  (`data_use` on every row) and the base manifest (`data_use`) carry it, so that the later streams can leave such a run
  out of member-attribute models. No later stream exists yet, so nothing enforces it yet.
- **Find Merit runs** (`launchers\07_Find_Merit_runs.cmd`, `py run.py runs FOLDER`): lists the Merit runs under a folder,
  for example a network folder, each with its valuation date and contract version. It reads only the run manifests and
  writes nothing. You still paste the path of the run you choose into launcher 03 or 04.
- The page shows the use of each run in the ingest register and has a card for launcher 07.

## Changed
- **Government-funded schemes are included in the pool** (owner, 24 December 2026). No row is excluded on that ground,
  which is also what earlier releases did, since no field was named to mark one.
- Merit's own match-rate finding (E-CL-MATCHRATE, written under 95%) no longer stops a run at check G1.2: check G1.3 now
  decides. Merit's finding for under 50% (E-CL-MATCHLOW) is still a Stop at G1.2.
- One case stays a Stop, now at G1.3: Merit wrote its match-rate finding for a TPA whose two rates here are both at 95% or
  more. Merit also tests the payer share without regard to sign, which its reconciliation does not report, so this check
  cannot explain the finding. Whether that should be a Flag to sign instead is a question for the owner (HANDOVER Q31).
- Launchers 03 and 04 no longer ask for, or pass, the "incomplete" label: every check of gates G1 and G2 is built. They
  and launcher 07 accept a path pasted with its quotes.
- A pool register written by an earlier release gains the `use` column the first time this release loads a run into
  that pool; its earlier rows are kept, with no use recorded, and the snapshot ID of submissions loaded before this
  release does not change.

## Self-test
Five made-up insurers are loaded (one of them restricted, planted at 91%) and one is rejected at G1.3 (planted at 82%).
Before, both were rejected at G1.2.

## Basis of the match-rate rule
The plan's first wording (matched over in-scope claims, less pre-inception, out-of-cover and reversals) cannot be
calculated from what Merit writes: its claims reconciliation has no reversals column and no out-of-cover amount. The
simpler rule above was Claude's proposal of 24 December 2026. The owner then said to proceed with the build; his message
does not name the rule, so it is **in use as proposed, not recorded as decided**, until he confirms it in words. It is a
tracked suggestion in the plan document. Three smaller readings inside the check are also his to confirm (HANDOVER Q28,
Q29, Q31).

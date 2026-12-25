# Merit AI 0.10.1 (25 December 2026)

The page shows the whole chain. Until now it showed the pool up to the base tables (gates G1 and G2) and listed the
later steps as launchers. No figure, rule or gate changed; synthetic data only.

## New on the page (MA-1.1)
- **Where they stand** (section "Benchmarks and models"): one card that reads what the later steps wrote.
  - Benchmarks: the version published now, each snapshot's benchmarks with gate G3, and the publication windows.
  - Models: the inventory (version, spec, status, G4, G5, released, next review, withdrawn) and each model card.
  - Client outputs: each client's pack with gate G7 and its wording status, and each prediction with gate G6.
  - Monitoring: the latest snapshot monitored, how many triggers fired, how many readings could not be tested, the
    open review tickets and the champion and challenger log.
- **Gates G3 to G7** (section "Checks"): the same grid as G1 and G2, check by check, with every Stop or Flag in
  words, what to do, who signs, and the report to open. G3 shows the latest snapshot with benchmarks; G4 and G5 each
  model in the inventory; G6 each prediction; G7 each pack.
- **The chain** on the Overview now carries the state of the benchmarks, the models, the client outputs and
  monitoring. The cards of the launchers show the same state.
- An open review ticket shows as a Flag. A monitoring run with readings it could not test shows as "readings not
  tested", not as passed: no trigger is not the same as all clear.

## How it is done
- `ui/meritai/meritai_plugin.py`: `later()` and the route `/api/plugin/later`; `/api/plugin/gate` takes G1 to G7.
  They read the pool's registers, manifests and gate reports. The page still computes nothing and holds no
  threshold: a state is the outcome a step recorded.
- The page asks for the detail again only when a register, manifest or gate report of a later step has changed.
- Nothing new is run from the page. The later steps stay in their launchers, which ask for names and the sign-off
  file. The page writes nothing into the pool.

## Tests
- `tests/test_selftest.py`, `tests/test_load.py` and `tests/test_monitor.py` each end by reading their own pool as
  the page does, and hold what the page is given to what the steps wrote (benchmarks, G3, the pack and G7;
  predictions and G6; the inventory, G4, G5, the tickets, the cycle log and the windows).
- `tests/test_ui.py`: the new cards have their entries, a pool with nothing built says so, a gate that does not exist
  is refused.

## Limits
- A sign-off made after a step ran shows once the step is run again with the sign-off file (as for G2).
- The page shows the latest twelve monitoring runs, publication windows, models and client outputs per gate grid.
- Not on the page: charts of the readings, the Power BI report, the manual.

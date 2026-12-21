# Merit AI 0.2.1 (20 December 2026)

One fix to 0.2.0. Synthetic data only. P2 is still not closed: see HANDOVER.md "P2".

## Fixed
- **Base tables are byte-identical from build to build on a many-core laptop.** Every DuckDB connection in `meritai/`
  now opens through `contract.connect()`, on one thread. Before, DuckDB's parallel SUM of doubles added in the order its
  threads finished, so the last digit of a total in `comparability.csv` could move between two builds of the same
  snapshot (seen on the owner's laptop, 12 logical CPUs: 2 distinct contents in 12 builds; never seen on the 2-CPU
  cloud machine). With the fix: 1 content in 12 builds. No figure changes beyond that last digit; no rule changes.

## Not changed
- Speed on real volumes is not measured. One thread is the safe setting (Merit's headline workbook uses the same
  rule); whether row-wise steps such as the export may use more threads is an owner question (HANDOVER Q26).

# Merit AI 0.2.2 (24 December 2026)

Merit AI reads runs of current Merit again. Synthetic data only. P2 is still not closed: see HANDOVER.md "P2".

## Fixed
- **Runs of Merit v13.0.0 and later are read.** Since v13.0.0 (contract IP5-0) Merit stores every table of a run once, as
  a Parquet file with typed columns. Merit AI still looked for CSV files for the reconciliation, exceptions and manifest
  tables and refused every such run. Each table is now found by its name: the Parquet file first, else the CSV file.
- The pinned contract is IP5-0 (from Merit v13.11.0). Tables, columns, types and meanings equal IP4-15; only the way
  the files are stored differs.

## Still accepted
- Runs stamped IP4-13, IP4-14 and IP4-15 (Merit v8.0.9 to v12.x, CSV files) pass check G1.1 with a note. For IP4-15 this
  is a default in use, for the owner to confirm (HANDOVER Q27).

## Changed for testing
- The synthetic runs are written the way Merit v13 writes them (Parquet, typed columns, the premium reconciliation with
  one column per measure). Their values are unchanged.
- New suite `test_merit_run`: runs Merit itself on its own made-up demo client and takes the result through the export and
  gate G1. It needs an ete-dashboard folder next to this one and is skipped without it. It fails when Merit's contract
  moves past the pinned one.

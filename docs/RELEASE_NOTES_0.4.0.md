# Merit AI 0.4.0 (24 December 2026)

Phase P3 on synthetic data: the benchmark layer and the first client pack, with gates G3 and G7. No real run has been
loaded yet, and nothing here has been shown to a client.

## New
- **Benchmark tables** (`launchers\08_Build_benchmarks.cmd`, `py run.py bench`), written to `<pool>\bench\<snapshot>`:
  - **Cells.** Frequency per 1,000 life-years, severity, burning cost per life-year, PMPM, the two loss ratios, premium
    per life-year, and by benefit utilisation and cost per visit. By each of the ten dimensions on its own, by three
    two-way cuts, and by the rating cells used to position a client.
  - **Credibility.** Each cell has Z from its visits and the spread of its visit costs (D-3). Published value =
    Z x the cell + (1 - Z) x the level above. Under 0.3 the cell takes the value of the level above, named beside it.
  - **Cuts by benefit, provider type or diagnosis** are parts of the total, so they are never mixed with it: such a cell
    shows its own value, or nothing when it is too thin.
  - **Disclosure.** A figure may be shown to a client only when its level meets the class of its measure (D-4). A cell
    that does not is still used internally. A cedant counts for a cell when it has life-years in it and, in a cut by
    benefit, provider type or diagnosis, also claims; no cedant may hold more than the class allows of the cell's
    life-years, claims or visits.
  - **Intervals.** 90%: Poisson for frequency, bootstrap for severity with a recorded seed.
  - **Market trend** by benefit and by provider type: frequency, severity and PMPM per year, with the mix held fixed and
    month-of-year factors. A rate whose interval is wider than 10 points is labelled indicative.
  - **Development factors** by TPA and benefit from the pool's own triangles, with the spread across cedants.
  - **Provider index**: each provider's cost per visit against its peers. Internal only.
- **Gate G3**, seven checks. Two of them raise a Flag on every small pool: cells driven by one cedant (G3.4), and the
  plausibility ranges, which the owner has not set yet (G3.7).
- **Publishing** (`launchers\09_Publish_benchmarks.cmd`): a version that passed G3, every Flag signed, is entered in the
  register with its label and the fingerprint of its manifest. A published version cannot be built again in place, nor
  can the base tables under it. The next version is compared with it (G3.5).
- **Withdrawing** (`launchers\13_Withdraw_benchmarks.cmd`, `py run.py withdraw`): when a rule changes or a fault is found,
  the published version is marked withdrawn in the register, with the reason, and its files are kept. The snapshot is then
  built and published again. A pack is not built on benchmarks whose rules or release differ from the ones in force, and
  a pack of a withdrawn issue no longer passes G7.
- **Client position and pack** (`launchers\10_Client_pack.cmd`, `py run.py pack`): what the market would have paid for
  the client's own membership (actual / expected, with its interval), the raw comparison beside it, the split by member
  attribute, and the market benchmarks the client may see. One workbook from a fixed template, with the list of its
  figures and a short narrative.
  - Where the client is itself the majority of a level, the level is shown without the client's own data if the rest
    still meets its class, else the level above.
  - Beside the client's ratio stands the ratio of the pool's own full-use runs on the same rates. The rates are not
    rebalanced, so the pool does not read exactly 1.00 against them; the client's figure is read against the pool's.
  - The badge beside a market figure is that of the level the figure is taken from.
  - A restricted client gets its totals and no split by member attribute.
- **Gate G7**, five checks on the finished workbook: every number ties to an output table, carries a badge and a basis,
  the narrative quotes only figures of the pack, the disclosure rule is applied again from the per-cedant table, and a
  second actuary has signed (`launchers\11_Review_pack.cmd`). A pack is never edited by hand: a workbook, figure list or
  narrative that is not the file the build wrote stops the gate. Review last, and send the pack straight after.
- **Signing a Flag** has a launcher (`12_Sign_a_flag.cmd`). The step that raises a Flag prints what to type.
- The self-test runs the whole chain to a released pack (nine steps).

## Changed
- A restricted run (D-2) now has its effect: it enters only the views that name no member attribute (the total and the
  cuts by benefit, provider type and diagnosis), no level of a view by member attribute, and not the trend index.
- The benchmarks are built only when every cedant has passed gate G2, Flags signed. Launcher 05 asks for the sign-off file.
- `thresholds.json` TH-1.6: a tolerance for G3.1 and the (empty) ranges of G3.7. New control files `bench.json` BN-1.0
  and `pack.json` PK-1.0. Page function map MF-1.2.

## Not in this release
- The trend is not in the client pack: it has no confidence badge rule yet.
- The pack is a workbook; no PDF. The narrative is a fixed template, not a LenAI summary.
- The internal Power BI report, the user manual and the model cards of Stream 7.
- Benchmarks cannot yet be run from the page: the launchers ask for the sign-off file and for names.

## For the owner
Twenty rules of this release are Claude's readings where the plan is silent, and the pack's wording is a draft. They are
listed in `HANDOVER.md` under "P3" (Q32 to Q52). The ones that change figures most: which months and lines count, how a
cell rolls up, what the disclosure numbers are counted on, what "level benchmarks only" means for a restricted run, the
order of the rating dimensions, and whether the rating rates are rebalanced.

An independent review of this release found three faults that every check had passed: figures by benefit mixed with the
total, one cedant's claims shown as the market's in a cut by benefit, and a pack releasable on benchmarks that had not
passed G3. All three are fixed and each has a test that plants it. A second review of the fixes found no such fault;
its further points are fixed or recorded in `HANDOVER.md`.

On a small pool the disclosure rule bites hard: in the smallest test pool one cedant holds just over half of the claims
of the full-use runs, so no figure by member attribute may be shown to a client and the pack gives no mix-adjusted ratio
(at the self-test's usual size it does). That is the rule working as read (HANDOVER Q48), and it is the owner's to confirm.

## Tests
On the laptop (t-surface, 24 Dec, `Documents\20261224_v12`): self-test passed, the benchmark commands behaved as written
above, 14 of 14 suites passed, the page came up. The tables had the same bytes as on the build machine. One manifest did
not, because Windows wrote it with its own line endings: every text file is now written the same way on any machine.

`py tests\run_all.py`: 14 suites. New: `test_bench`, `test_pack`; `test_gate_cases` has planted failures for the twelve
new checks.

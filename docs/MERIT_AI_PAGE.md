# The Merit AI page

The page shows a pool in one browser window: which submissions are in it, whether they passed their gates, and what to do
next. It is laid out as the Merit page and works the same way. Merit is navy and teal. Merit AI is violet.

## Start the page

1. Double-click `launchers\06_Merit_AI_page.cmd`.
2. Press Enter to see the demonstration pool, or paste the full path of a real pool folder.
3. Use the browser tab that opens, usually `http://127.0.0.1:8768/`. Keep the black window open while you use the page.

The demonstration pool is empty until the self-test has run. Open **Self-test** and press **Run the self-test**.

If port 8768 is taken, the page starts on another port. The black window prints the address to use.

## What is on it

| Section | Shows |
| --- | --- |
| Overview | The pool folder, where the pool stands, the chain and the current or last run |
| Submissions | How to register a cedant, check a run and load it, and the ingest register |
| Base tables | The buttons for the snapshot and the base tables, with their state |
| Checks | Gates G1 and G2 as a grid of checks by cedant, each finding in words, the comparability tables and all 48 checks. Gates G3 to G7 in the same grid, read from the report each step wrote: G3 for the latest snapshot with benchmarks, G4 and G5 for each model, G6 for each prediction, G7 for each client pack |
| Benchmarks and models | "Where they stand": the benchmark version published now and the publication windows, the model inventory with each model card, every client pack and prediction, the latest monitoring run with its open review tickets and the champion and challenger log. Then the launchers of the benchmarks and the client pack (08 to 13) of the models (14 to 19, reserve ranges and large claims included) of the client prediction (20, 21) and of monitoring and the publication window (22 to 24), which run in their own windows |
| Rules and versions | The rules still open or proposed, and the versions in use |
| Self-test | The self-test and the full test suite, on made-up data |
| Help | Guides, glossary and index |

**All functions**, at the top, lists everything with what it is for and whether it can run now. **Ctrl+K** searches the
page. The **?** of a card explains the card. **Dark theme** changes the colours for this browser.

## What it does not do

- It does not find, register, check or load a run. Those steps need a cedant's name, the key file or folder names that
  can hold a cedant's name, so they stay in launchers 07, 02, 03 and 04, and no name reaches the page's logs.
- It runs none of the steps after the base tables (benchmarks, models, client outputs, monitoring): it shows what
  they wrote. They ask for names and the sign-off file, so they stay in launchers 08 to 24.
- It does not sign a Flag or read a sign-off file. Use `py run.py signoff` and `py run.py base --signoffs`.
- It writes nothing into the pool itself. The snapshot and base table buttons start the same commands as launcher 05.
  The page's own logs are in `out\ui_state` of the Merit AI folder.
- It is open to this computer only and makes no connection to the internet.

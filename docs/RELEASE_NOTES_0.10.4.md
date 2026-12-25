# Merit AI 0.10.4 (25 December 2026)

The owner's signature on the five specs that were still drafts: M3 (credibility blend), M4 (reserve ranges), M5 (large
loss and tail), the client prediction and monitoring. With 0.10.3, all seven specs are signed.

## What changed
- `control/models.json` (MD-1.13): `signed_by` / `signed_on` of M3 (MS-M3 0.2), M4 (MS-M4 0.1), M5 (MS-M5 0.2), `client`
  (CA 0.3) and `monitoring` (MON 0.1) are filled, and `sign_off.records` holds the owner's words of 25 December 2026,
  13:12 Dubai ("I sign off on everything") with how they were read. No rule, threshold or figure of any spec changed.
- Outputs no longer carry "(spec not signed)": model manifests, tables and cards, the client prediction, monitoring
  runs. Their figures are the same; the files differ in that stamp.
- The model demonstration now releases all five models on its made-up pools.
- A monitoring cycle now counts toward the release of a challenger, and a client pack may carry a prediction, once the
  other conditions hold (released models, gates passed, Flags signed).
- Tests: `tests/helpers.py` `draft_specs()` starts each model suite from drafts in memory, so the suites show the
  unsigned road and the signed one whatever the control file holds; `tests/test_control.py` holds every signature to
  a record of the owner's words that names the version in force.

## What the signatures do and do not do
- They let each model be fitted on the real pool. A release still needs gates G4 and G5 passed, every Flag signed by
  the model owner and the reviewer, and the independent review (D-9); a prediction still needs gate G6, a pack gate G7.
- They do not settle the owner questions on rules marked `proposed` inside the specs: those stay open, and a change to
  one makes a new spec version that needs a new signature.
- They are not read as a merge of the pull request or as decisions on what stands outside the specs (the benchmark
  ranges of G3.7, the pack's wording, the pool's standard basis, the value lists, the network ladder, the plan's
  tracked suggestions).

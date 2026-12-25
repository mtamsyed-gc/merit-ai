# Merit AI 0.10.3 (25 December 2026)

The owner's signature on the specs of M1 (trend and projection) and M2 (multivariate relativities).

## What changed
- `control/models.json` (MD-1.12): `signed_by` / `signed_on` of M1 (MS-M1 0.3) and M2 (MS-M2 0.5) are filled, and
  `sign_off.records` holds the owner's words of 25 December 2026, 10:16 Dubai ("Proceed m1 and m2") with how they were
  read. No rule, threshold or figure of either spec changed.
- Outputs of M1 and M2 no longer carry "(spec not signed)" in their spec stamp: manifest, tables and card. Their figures
  are the same; the files differ in that stamp, so their hashes differ from 0.10.2's.
- The model demonstration now releases M1 and M2 on its made-up pool (gates passed, Flags signed by made-up people,
  reviewed) and says so. M3, M4 and M5 are still refused there: their specs are drafts.
- `tests/test_control.py`: a spec is signed only where a record of the owner's words names its version in force, so a
  spec that changes cannot keep an old signature. `tests/test_models.py` walks the unsigned road on a spec unsigned in
  memory.

## What the signature does and does not do
- It lets M1 and M2 be fitted on the real pool and, once gates G4 and G5 pass with every Flag signed and the
  independent review is recorded, be released.
- It does not release anything, does not sign M3, M4, M5, the client prediction or monitoring, and does not settle the
  owner questions on rules marked `proposed` inside the two specs: those stay open, and a change to one makes a new
  spec version that needs a new signature.
- The client prediction and the watch list still need M3 and the client spec (CA 0.3) signed.

# Merit AI 0.2.0 (20 December 2026)

P2 Pool v1, built as far as SPEC and the decided items reach. Synthetic data only. Not closed: see HANDOVER.md "P2".

## New
- Contract pin IP4-15 (Merit v11.6.0 onwards); runs stamped IP4-14 or IP4-13 are accepted with a note.
- Submission export: a Merit run becomes an anonymised, tagged submission (`control/pool.json` lists what leaves a run).
- Pool store: check, ingest, ingest register, snapshots, views.
- Gate G1: G1.2, G1.5, G1.6, G1.7, G1.8 built; G1.4 now runs on the submission with the allow-list. G1.3 not built.
- Stream 2 base tables and gate G2 (G2.1 to G2.7), with the comparability profile, the dominance table and the basis register.
- Commands `keys-init`, `keys-add`, `check`, `ingest`, `snapshot`, `base`; launchers 02 to 05; the self-test runs the whole chain.

## Changed
- The self-test has seven steps and expects two of the six fictitious cedants to be held back at G1 (planted low match rate).
- The synthetic pack carries Merit's match-rate Stop where a TPA is under 95%, Merit's method wording and a declared basis.
- `python run.py gate ...` is replaced by `check` (G1) and `base` (G2).

## Not in this release
- G1.3 (match rate): the rate is not defined on the columns Merit writes (HANDOVER R2).
- Any conversion between declared bases; data tiers; the exclusion of government-funded schemes; pool lists for the
  factors that have none.

## After the independent review of 20 December
- No text column leaves a run unchecked: closed lists and shapes in `control/pool.json` `vocabulary`; other values leave as
  `Unlisted-...` tokens and are counted.
- Maturity from the factor Merit applied; months with no factor, a missing factor or an unknown method wording are not mature.
- Gate G2 stands between the pool and the base tables (`build_gated`): a cedant G2 stops is left out.
- Pool store hardening: pool ID and key file location checked first, raw error text withheld, one gate report per attempt,
  snapshots verified on load.

## Before use on real data
The owner's decisions in HANDOVER.md "P2", a laptop run, and an independent review.

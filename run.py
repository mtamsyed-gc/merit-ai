"""Merit AI command line. Launchers in launchers/ call this as `py run.py <command>`.

Commands
  selftest [--scale S]            control files, contract pin, synthetic pack, then the whole chain on it: ingest
                                  (gate G1), snapshot, base tables (G2), benchmarks (G3), a client pack (G7)
  synth --out DIR [--scale S] [--seed N] [--stamp-contract]
                                  write a synthetic pool pack (fictitious cedants as Merit run folders)
  contract RUN_DIR                schema check of one Merit run folder against the pinned contract
  keys-init --keys FILE           create the pool's key file (pool ID <-> cedant name, hashing secrets)
  keys-add --keys FILE --name NAME [--alias NAME ...]
                                  register a cedant: prints its pool ID
  runs ROOT [--depth N]           list the Merit runs found under a folder (read-only; nothing is written)
  check RUN_DIR --pool-id P --keys FILE --pool DIR [--basis FILE] [--signoffs FILE] [--allow-incomplete]
                                  export a Merit run to the pool's staging folder and run gate G1; nothing is loaded
  ingest RUN_DIR --pool-id P --keys FILE --pool DIR --approved-by NAME [--basis FILE] [--signoffs FILE]
         [--allow-incomplete]     the same, and load the submission if G1 passes; always writes the ingest register
  snapshot --pool DIR             write the snapshot of the pool's live submissions
  base --pool DIR [--snapshot ID] [--signoffs FILE]
                                  build the analysis base tables of a snapshot and run gate G2 for every cedant
  signoff CHECK SUBJECT FINGERPRINT SIGNER ROLE REASON --signoffs FILE
                                  record a sign-off for one Flag finding (fingerprint from the gate report)
  bench --pool DIR [--snapshot ID] [--signoffs FILE]
                                  build the benchmark tables of a snapshot from its base tables and run gate G3
  publish --pool DIR [--snapshot ID] [--label TEXT]
                                  enter a benchmark version that passed G3 in the register (for example 2026Q2)
  pack --pool DIR --pool-id P --prepared-by NAME [--client-name NAME] [--snapshot ID]
                                  position one cedant against the published benchmarks, write its client pack
                                  (a workbook) and run gate G7
  review --pool DIR --pool-id P --reviewer NAME [--snapshot ID]
                                  record the second actuary's review of that pack and run gate G7 again
  model MODEL --pool DIR --fitted-by NAME [--owner NAME] [--risk-rating High|Medium|Low] [--next-review YYYY-MM-DD]
        [--target YYYY-MM] [--target-months N] [--snapshot ID] [--signoffs FILE]
                                  fit model M1 (trend and projection), M2 (relativities), M3 (expected loss ratio by
                                  policyholder), M4 (reserve ranges) or M5 (large loss and tail) on a snapshot's base
                                  tables, write its tables,
                                  its card and its inventory entry, and run gates G4 and G5
  model-gate MODEL --pool DIR [--snapshot ID] [--signoffs FILE]
                                  run gates G4 and G5 again on the model as fitted (after a Flag was signed); no fit
  model-review MODEL --pool DIR --reviewer NAME [--snapshot ID] [--signoffs FILE]
                                  the independent reviewer's sign-off: fits the model again, compares every file,
                                  records the review and runs the gates again
  model-release MODEL --pool DIR [--snapshot ID] [--signoffs FILE]
                                  release the model version: spec signed, G4 and G5 passed, files as reviewed
  model-withdraw MODEL --pool DIR --snapshot ID --reason TEXT
                                  mark a model version withdrawn in the inventory; its files are kept
  model-demo [--out DIR]          write the models' demonstration pool (planted effects, six made-up cedants), fit M1,
                                  M2 and M3 on it, M4 on a second, smaller pool with planted reporting delays
                                  (DIR_reserves) and M5 on a third with planted large claimants (DIR_large), sign
                                  every Flag as a made-up person, review each model
  monitor --pool DIR --run-by NAME [--snapshot ID] [--as-of YYYY-MM-DD]
                                  monitoring of the released models (the champion) on a later snapshot: actual against
                                  expected, factor mix, trend, new cedants; writes the readings, opens a review ticket
                                  for each trigger and keeps the champion and challenger log. Fits nothing
  ticket-close TICKET --pool DIR --closed-by NAME --resolution TEXT
                                  close a review ticket of the monitoring, with what was done
  window --pool DIR --decided-by NAME [--snapshot ID] [--as-of YYYY-MM-DD]
                                  the quarterly publication window (D-10): new benchmark version, or the published
                                  one carried forward. Records the decision; publishes nothing
  page [--pool DIR] [--port N] [--no-browser]
                                  open the Merit AI page in the browser on a pool folder (default: the self-test's
                                  demonstration pool); this computer only, stops when the window is closed

Every check of the seven gates is built. --allow-incomplete is kept for a gate that has a check still to build: it lets a
run through as "PASS (incomplete)", and the register, the snapshot and the base manifest carry that label.
A run whose claims match rate falls in the middle band of D-2 (thresholds.json G1.3) is loaded as "restricted"
(check G1.3): the register, the snapshot and the base manifest carry it, and it feeds level benchmarks only.
"""
import csv
import argparse
import json
import shutil
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

_missing = []
for _m in ("duckdb", "pyarrow", "pandas", "numpy", "openpyxl", "xlsxwriter", "scipy", "statsmodels"):
    try:
        __import__(_m)
    except ImportError:
        _missing.append(_m)
if _missing:
    print(f"Python {sys.version.split()[0]} at {sys.executable} is missing: {', '.join(_missing)}.")
    print("Install once in a normal PowerShell window:  py -m pip install --user -r requirements.txt")
    sys.exit(5)

from meritai import VERSION, base, bench, client, contract, control, discover, export, gates, modeldata, modeldemo, models, pool, synth  # noqa: E402
from meritai import monitor, refresh  # noqa: E402
from meritai import pack as client_pack  # noqa: E402
from meritai.checks.g1 import match_band  # noqa: E402

OUT = HERE / "out"


def say(msg=""):
    print(msg, flush=True)


def _show(g):
    for x in g.results:
        say(f"      {x.check_id:6s} {x.status + (' (signed)' if x.signed else ''):10s} {x.message}")
        if x.status == "FLAG" and not x.signed:
            say(f"             to sign: check {x.check_id}, subject {g.subject}, fingerprint {x.fingerprint()}")


def _sign_all(runs, path, role, who="Self Test"):
    """Self-test only: sign every Flag of these gate runs as a made-up person, so the chain can be shown to its end."""
    for r in runs:
        for x in r.results:
            if x.status == "FLAG" and not x.signed:
                gates.add_signoff(path, x.check_id, r.subject, x.fingerprint(), who, role,
                                  "self-test on made-up data", date="2026-01-01")
    return gates.load_signoffs(path)


def cmd_selftest(a):
    say(f"Merit AI {VERSION} self-test (Python {sys.version.split()[0]}); synthetic data only")
    say("1/9 Control files ...")
    errs = control.validate()
    if errs:
        for e in errs:
            say(f"   STOP {e}")
        return 2
    say(f"    OK: {len(control.checks())} gate checks registered, {len(gates.built())} built "
        f"({', '.join(gates.built())})")
    say("2/9 Pinned Merit contract ...")
    pin, _ = contract.load_pin()
    say(f"    OK: contract {pin['version']} (hash verified)")
    say("3/9 Synthetic pool pack ...")
    pack = OUT / "selftest_pack"
    if pack.exists():
        shutil.rmtree(pack)
    truth = synth.generate(pack, scale=a.scale, progress=lambda m: say("   " + m), overwrite=True)
    say(f"    OK: {len(truth['cedants'])} fictitious cedants in {pack}")
    say("4/9 Ingest: export, anonymise and gate G1 for each cedant's Merit run ...")
    pl, keys = OUT / "selftest_pool", OUT / "selftest_keys.json"
    if pl.exists():
        shutil.rmtree(pl)
    keys.unlink(missing_ok=True)
    export.init_keys(keys, provider_secret="5e1f" * 16)                 # fixed test secrets: the self-test repeats exactly
    g1, bad, held, restricted = [], [], [], []
    for i, code in enumerate(sorted(truth["cedants"]), 1):
        pid = export.add_cedant(keys, truth["cedants"][code]["name"], secret=f"{i:02x}" * 32)
        basis = json.loads((pack / code / "basis.json").read_text(encoding="utf-8"))
        r = pool.ingest(pack / code / "04_Outputs", pl, pid, keys, basis=basis, approved_by="self-test",
                        ingest_time="2026-01-01T00:00:00Z")
        # the band each made-up cedant must land in, from the generator's own record of what it drew (truth.json),
        # not from the recon the check reads
        tc = truth["cedants"][code]
        drawn = match_band(tc["lines_matched"] / tc["lines_reported"], tc["amount_matched"] / tc["amount_reported"])
        th = control.threshold("G1.3")
        note = ""
        if drawn == "reject":
            if r["decision"] == "rejected" and r["reason_codes"] == ["G1.3"]:
                held.append(code)
                note = f"  <- as planted: under {th['restricted_min']:.0%} of its claims are linked to a member (check G1.3)"
            else:
                bad.append(code)
        elif r["decision"] != "accepted" or r.get("use") != drawn:
            bad.append(code)
        elif drawn == "restricted":
            restricted.append(code)
            note = (f"  <- as planted: {th['restricted_min']:.0%} to {th['full_min']:.0%} linked, loaded as restricted "
                    f"({control.load('pool')['g1_3']['uses']['restricted']})")
        say(f"    {code} -> {pid}: {r['decision']}  ({r['gate'].outcome if r['gate'] else r['reason']}){note}")
        if r["gate"]:
            g1.append(r["gate"])
    say("5/9 Pool snapshot ...")
    if bad:
        say(f"SELF-TEST FAILED: {len(bad)} cedant(s) with an unexpected G1 decision ({', '.join(bad)})")
        gates.write_report(g1, OUT / "selftest_reports", "G1_selftest")
        return 1
    snap = pool.snapshot(pl, created="2026-01-01T00:00:00Z")
    say(f"    {snap['snapshot_id']}: {len(snap['submissions'])} submissions, {len(snap['current'])} cedants")
    say("6/9 Base tables and gate G2 for each cedant ...")
    man, out, g2 = base.build_gated(pl, snap["snapshot_id"])
    say(f"    exposure {man['rows']['exposure']:,} member-months, claims {man['rows']['claims']:,} lines")
    for r in g2:
        say(f"    {r.subject}: {r.outcome}  " + ", ".join(f"{x.check_id} {x.status}" for x in r.results
                                                           if x.status not in ("PASS", "INFO")))
    say("7/9 Gate reports ...")
    xl, _ = gates.write_report(g1, OUT / "selftest_reports", "G1_selftest")
    xl2, _ = gates.write_report(g2, OUT / "selftest_reports", "G2_selftest")
    say(f"    {xl}")
    say(f"    {xl2}")
    stops = [r.subject for r in g2 if r.outcome == "STOP"]
    if stops:
        say(f"SELF-TEST FAILED: {len(stops)} cedant(s) stopped at G2 ({', '.join(stops)})")
        return 1
    say("8/9 Benchmarks and gate G3 (every Flag signed by a made-up person, as a pool owner and a lead actuary would) ...")
    so = OUT / "selftest_signoffs.json"
    so.unlink(missing_ok=True)
    man, out, g2 = base.build_gated(pl, snap["snapshot_id"], signoffs=_sign_all(g2, so, "Pool owner"))
    bm, bout, g3 = bench.build_gated(pl, snap["snapshot_id"])
    bm, bout, g3 = bench.build_gated(pl, snap["snapshot_id"], signoffs=_sign_all([g3], so, "Lead actuary"))
    _show(g3)
    if g3.outcome != "PASS":
        say(f"SELF-TEST FAILED: gate G3 is {g3.outcome}")
        return 1
    row = bench.publish(pl, snap["snapshot_id"], label="self-test", published="2026-01-01T00:00:00Z")
    say(f"    published as '{row['label']}': {bm['rows']['cube']:,} cells, {bm['rows']['trend']} trend rates, in {bout}")
    say("9/9 Client pack and gate G7 for the first cedant ...")
    client = sorted(snap["current"])[0]
    pk, pout, g7 = client_pack.build(pl, client, prepared_by="Self Test")
    waiting = [x.check_id for x in g7.results if x.status == "STOP"]
    pk, pout, g7 = client_pack.review(pl, client, "Self Test Reviewer", date="2026-01-01")
    _show(g7)
    gates.write_report([g3, g7], OUT / "selftest_reports", "G3_G7_selftest")
    if waiting != ["G7.5"] or g7.outcome != "PASS":
        say(f"SELF-TEST FAILED: gate G7 before the review stopped at {waiting}, after it is {g7.outcome}")
        return 1
    say(f"    {pout / pk['workbook']}")
    with open(pout.parent / "position.csv", newline="", encoding="utf-8") as f:
        for p in csv.DictReader(f):
            say(f"    {p['segment']}: actual / expected on the client's own mix "
                + (f"{float(p['a_e']):.2f}" if p["a_e"] else "not given: on this small made-up pool one cedant holds more "
                   "than half of the claims, so no market rate by member attribute may be shown to a client")
                + (f"; client / market before mix {float(p['raw_ratio']):.2f}" if p["raw_ratio"] else ""))
    say("    Models M1 and M2 have their own demonstration, on a larger made-up pool: launchers\\19_Model_demonstration.cmd")
    say(f"SELF-TEST PASSED ({len(snap['current'])} cedants in the pool, {len(restricted)} of them restricted, {len(held)} "
        f"held back at G1 as planted; benchmarks published and one client pack released, every Flag signed by a "
        f"made-up person: on a real pool a person reviews each one)")
    return 0


def cmd_synth(a):
    t = synth.generate(Path(a.out), seed=a.seed, scale=a.scale, stamp_contract=a.stamp_contract,
                       overwrite=a.overwrite)
    say(f"{len(t['cedants'])} cedants written to {a.out}")
    return 0


def cmd_contract(a):
    issues = contract.check_schema(a.run_dir)
    for i in issues:
        say(f"{i['kind']:15s} {i['table']} {i['column']} {i['count']} {i['example']}")
    hard = [i for i in issues if i["kind"] != "extra_column"]
    say("OK" if not hard else f"{len(hard)} problem(s)")
    return 1 if hard else 0


def _basis(path):
    return json.loads(Path(path).read_text(encoding="utf-8")) if path else None


def cmd_keys_init(a):
    export.init_keys(a.keys)
    say(f"key file written: {a.keys}. Keep it outside the repository and the pool folder; access is restricted.")
    return 0


def cmd_keys_add(a):
    say(f"registered as {export.add_cedant(a.keys, a.name, aliases=a.alias or [])}")
    return 0


def cmd_check(a):
    summary, g, why = pool.check(a.run_dir, a.pool, a.pool_id, a.keys, _basis(a.basis),
                                 gates.load_signoffs(a.signoffs), a.allow_incomplete)
    if summary is None:
        say(f"NOT EXPORTED: {why}")
        return 1
    xl, _ = gates.write_report([g], Path(a.pool) / "gate_reports" / f"_check_{a.pool_id}", "G1")
    _show(g)
    say(f"G1 {summary['submission_id']}: {g.outcome}   report: {xl}   (nothing was loaded)")
    return {"PASS": 0, "FLAG": 3, "INCOMPLETE": 4, "STOP": 1}[g.outcome.split(" ")[0]]


def cmd_ingest(a):
    try:
        r = pool.ingest(a.run_dir, a.pool, a.pool_id, a.keys, _basis(a.basis), a.approved_by,
                        gates.load_signoffs(a.signoffs), a.allow_incomplete)
    except pool.PoolError as e:
        say(f"{a.pool_id}: NOT LOADED  {e}")
        return 1
    if r["gate"]:
        _show(r["gate"])
    say(f"{a.pool_id}: {r['decision'].upper()}" + (f"  ({'; '.join(r['reason_codes'])})" if r["reason_codes"] else "")
        + (f"  {r['reason']}" if r["reason"] else "")
        + (f"  RESTRICTED (check G1.3): {control.load('pool')['g1_3']['uses']['restricted']}"
           if r.get("use") == "restricted" else ""))
    return 0 if r["decision"] == "accepted" else 1


def cmd_runs(a):
    given = a.root.strip().strip('"').strip()     # a path pasted with its quotes, or cut by a closing backslash
    if len(given) == 2 and given[1] == ":":       # a drive letter alone means its top folder
        given += "\\"
    root = Path(given)
    if not given or not root.is_dir():
        say(f"There is no folder {given or '(nothing was typed)'}. Give the full path of a folder that holds Merit runs.")
        return 2
    enc = getattr(sys.stdout, "encoding", None) or "utf-8"

    def show(msg):                                # a folder name the console cannot show must not end the list
        print(msg.encode(enc, "replace").decode(enc), flush=True)
    show(f"Looking for Merit runs under {root} (at most {a.depth} folders deep; nothing is changed or written) ...")
    found, st = discover.find_runs(root, a.depth, progress=lambda m: show("  " + m))
    for i, r in enumerate(found, 1):
        show(f"{i:3d}. {r['path']}")
        show(f"     valuation {r['valuation_date'] or 'not stated'}; contract {r['contract_version'] or 'not read'}"
            + (f" ({r['note']})" if r["note"] else ""))
    show(f"{len(found)} Merit run(s) found in {st['folders']:,} folder(s)"
        + (f"; {st['unreadable']} folder(s) could not be opened" if st["unreadable"] else "")
        + (f"; stopped after {discover.MAX_FOLDERS:,} folders: search a smaller folder" if st["cut_short"] else ""))
    if found:
        show("To try one: launchers\\03_Check_run.cmd, and paste its path when asked for the run outputs folder.")
    return 0


def cmd_snapshot(a):
    snap = pool.snapshot(a.pool)
    say(f"snapshot {snap['snapshot_id']}: {len(snap['submissions'])} submissions, {len(snap['current'])} cedants"
        + ("  (holds submissions whose gate G1 is incomplete)" if snap["incomplete_gate"] else ""))
    return 0


def cmd_base(a):
    man, out, runs = base.build_gated(a.pool, a.snapshot, gates.load_signoffs(a.signoffs))
    xl = out / "G2.xlsx"
    if man["left_out"]:
        say(f"  left out of the base tables (stopped at G2): {', '.join(man['left_out'])}")
    say(f"  rules in use that are only proposed: {len(man.get('proposed_rules_in_use', []))}; see base_manifest.json")
    for r in runs:
        say(f"  {r.subject}: {r.outcome}")
        _show(r)
    say(f"base tables of snapshot {man['snapshot_id']}: {out}   G2 report: {xl}")
    worst = {"STOP": 1, "FLAG": 3}
    return max([worst.get(r.outcome.split(" ")[0], 0) for r in runs] or [0])


def _outcome(run):
    return {"PASS": 0, "FLAG": 3}.get(run.outcome, 1)          # anything that is not a plain PASS or a Flag to sign: 1


def cmd_bench(a):
    try:
        bm, out, run = bench.build_gated(a.pool, a.snapshot, gates.load_signoffs(a.signoffs), progress=lambda m: say("   " + m))
    except (bench.BenchError, pool.PoolError) as e:
        say(f"Not built: {e}")
        return 2
    say(f"  rules in use that are only proposed: {len(bm['proposed_rules_in_use'])}; see bench_manifest.json")
    say(f"  {run.subject}: {run.outcome}")
    _show(run)
    say(f"benchmarks of snapshot {bm['snapshot_id']}: {out}   G3 report: {out / 'G3.xlsx'}")
    if run.outcome == "PASS":
        say("Next: publish this version (launcher 09), then build a client pack (launcher 10).")
    return _outcome(run)


def cmd_publish(a):
    try:
        row = bench.publish(a.pool, a.snapshot, label=a.label or "")
    except (bench.BenchError, pool.PoolError) as e:
        say(f"Not published: {e}")
        return 2
    say(f"published: benchmarks of snapshot {row['snapshot_id']}" + (f" as {row['label']}" if row["label"] else ""))
    return 0


def cmd_withdraw(a):
    try:
        row, kept = bench.withdraw(a.pool, a.snapshot, a.reason)
    except (bench.BenchError, pool.PoolError) as e:
        say(f"Not withdrawn: {e}")
        return 2
    say(f"withdrawn: benchmarks of snapshot {row['snapshot_id']}" + (f" ({row['label']})" if row["label"] else "")
        + f". Kept in {kept}. Packs built on it no longer pass gate G7; the snapshot can be built and published again.")
    return 0


def cmd_pack(a):
    try:
        man, out, run = client_pack.build(a.pool, a.pool_id, a.snapshot, prepared_by=a.prepared_by, client_name=a.client_name or "",
                                          scenario=a.scenario or None, signoffs=gates.load_signoffs(a.signoffs))
    except (bench.BenchError, pool.PoolError) as e:
        say(f"Not built: {e}")
        return 2
    say(f"  {run.subject}: {run.outcome}")
    _show(run)
    say(f"client pack: {out / man['workbook']}   G7 report: {out / 'G7.xlsx'}")
    if man.get("prediction"):
        say(f"  It carries the prediction of scenario {man['prediction']['scenario']} (prior snapshot {man['prediction']['prior_snapshot']}).")
    if man["wording"] != "decided":
        say("  The pack's wording is a draft that the owner has not approved; its cover says so.")
    return _outcome(run)


def cmd_review(a):
    try:
        man, out, run = client_pack.review(a.pool, a.pool_id, a.reviewer, a.snapshot, signoffs=gates.load_signoffs(a.signoffs))
    except (bench.BenchError, pool.PoolError) as e:
        say(f"Not recorded: {e}")
        return 2
    say(f"  {run.subject}: {run.outcome}")
    _show(run)
    say(f"client pack: {out / man['workbook']}")
    return _outcome(run)


def _model_exit(mm, runs):
    got = [models.outcome(r, mm["model"]) for r in runs]
    if "STOP" in got:
        return 1
    return 0 if all(x == "PASS" for x in got) else 3


def _model_say(mm, out, runs):
    for run in runs:
        say(f"  gate {run.gate} for {run.subject}: {models.outcome(run, mm['model'])}")
        _show(run)
    if not mm["spec_signed"]:
        say("  " + modeldata.spec()["texts"]["not_signed"].format(spec=mm["spec_version"]))
    say(f"model {mm['model_version']}: {out}   card: {out / models.CARD}   reports: G4.xlsx, G5.xlsx")


def cmd_model(a):
    try:
        tgt = (a.target, a.target_months or modeldata.spec("M1")["projection"]["default_target_months"]) if a.target else None
        mm, out, runs = models.build_gated(a.pool, a.model, a.snapshot, fitted_by=a.fitted_by, target=tgt,
                                           signoffs=gates.load_signoffs(a.signoffs), progress=lambda m: say("   " + m),
                                           owner=a.owner or "", risk_rating=a.risk_rating or "", next_review=a.next_review or "")
    except (models.ModelError, pool.PoolError, ValueError) as e:
        say(f"Not fitted: {e}")
        return 2
    _model_say(mm, out, runs)
    say("Next: the model owner signs the G4 Flags and the reviewer the G5 Flags (launcher 12; then launcher 15 runs the "
        "gates again), then the independent review (launcher 16) and the release (launcher 17).")
    return _model_exit(mm, runs)


def cmd_model_gate(a):
    try:
        mm, out, runs = models.gate(a.pool, a.model, a.snapshot, gates.load_signoffs(a.signoffs))
    except (models.ModelError, pool.PoolError) as e:
        say(f"Not run: {e}")
        return 2
    _model_say(mm, out, runs)
    if models.released(a.pool, a.model, mm["snapshot_id"]):
        say("  this version is released and frozen: the gates were run again and nothing was written")
    return _model_exit(mm, runs)


def cmd_model_review(a):
    try:
        mm, out, runs = models.review(a.pool, a.model, a.reviewer, a.snapshot, gates.load_signoffs(a.signoffs),
                                      progress=lambda m: say("   " + m))
    except (models.ModelError, pool.PoolError) as e:
        say(f"Not recorded: {e}")
        return 2
    say("  fitted again from the same snapshot: every file identical")
    _model_say(mm, out, runs)
    return _model_exit(mm, runs)


def cmd_model_release(a):
    try:
        row = models.release(a.pool, a.model, a.snapshot, gates.load_signoffs(a.signoffs))
    except (models.ModelError, pool.PoolError) as e:
        say(f"Not released: {e}")
        return 2
    say(f"released: {row['version']} (owner {row['owner']}, risk rating {row['risk_rating']}, next review {row['next_review']})")
    return 0


def cmd_model_withdraw(a):
    try:
        row = models.withdraw(a.pool, a.model, a.reason, a.snapshot)
    except (models.ModelError, pool.PoolError) as e:
        say(f"Not withdrawn: {e}")
        return 2
    say(f"withdrawn: {row['version']}. Its files are kept under models/{row['snapshot_id']}/withdrawn; the model can be fitted again.")
    return 0


def cmd_model_demo(a):
    """The exits of P4 and P5 on synthetic data: each model through gates G4 and G5 on a pool with planted effects."""
    D = modeldata.spec()["demonstration"]
    pl = Path(a.out) if a.out else OUT / "model_demo_pool"
    say(f"Merit AI {VERSION} model demonstration; synthetic data only")
    N = len(models.BUILT) + 2
    R = D["reserves"]
    pr = pl.parent / (pl.name + "_reserves")
    pg = pl.parent / (pl.name + "_large")
    say(f"1/{N} Demonstration pool: {D['life_years']:,} life-years, six made-up cedants, planted trend, seasons, relativities "
        f"and a level of its own for each policyholder ...")
    for d in (pl, pr, pg):
        if d.exists() and any(d.iterdir()):
            if not modeldemo.is_demo(d):
                say(f"   {d} holds something that is not a demonstration pool: give an empty folder. Nothing was deleted.")
                return 2
            shutil.rmtree(d)
    sid, truth = modeldemo.build(pl)
    say(f"    snapshot {sid} in {pl}")
    rsid, _t = modeldemo.build(pr, reserves=True)
    say(f"    for M4, a second pool of {R['life_years']:,} life-years with planted reporting delays, two made-up TPAs: "
        f"snapshot {rsid} in {pr}")
    gsid, _t = modeldemo.build(pg, large=True)
    LL = synth.load_plant()["large_loss"]
    say(f"    for M5, a third pool of {D['large']['life_years']:,} life-years with made-up claimants: {LL['rate_per_1000_ly']} per "
        f"1,000 life-years above AED {LL['threshold']:,} with a Pareto tail (alpha {LL['pareto_alpha']}): snapshot {gsid} in {pg}")
    say(f"    planted: visits {truth['frequency_pa']:+.1%} a year, cost per visit {truth['severity_pa']:+.1%} a year, "
        f"spread between policyholders {truth['policyholder_spread']:.1%}")
    failed = []
    for i, M in enumerate(models.BUILT, 2):
        S = modeldata.spec(M)
        pool_m, sid_m = {"M4": (pr, rsid), "M5": (pg, gsid)}.get(M, (pl, sid))
        so = pool_m / "demo_signoffs.json"
        say(f"{i}/{N} {M} {S['name']}: fit, gates G4 and G5, every Flag signed by a made-up person, independent review ...")
        mm, out, runs = models.build_gated(pool_m, M, sid_m, fitted_by="Self Test", progress=lambda m: say("      " + m),
                                           owner="Self Test Owner", risk_rating="Medium", next_review="2027-04-30")
        stops = [x.check_id for r in runs for x in r.results if x.status == "STOP"]
        _sign_all([runs[0]], so, control.load("gates")["gates"]["G4"]["signer"], "Self Test Owner")
        _sign_all([runs[1]], so, control.load("gates")["gates"]["G5"]["signer"], "Self Test Reviewer")
        mm, out, runs = models.review(pool_m, M, "Self Test Reviewer", sid_m, gates.load_signoffs(so), date="2026-01-01",
                                      progress=lambda m: None)
        say("    fitted again for the review: every file identical")
        for run in runs:
            say(f"    gate {run.gate}: {models.outcome(run, M)}")
            _show(run)
        if stops != ["G5.7"] or (mm["g4"], mm["g5"]) != ("PASS", "PASS"):
            failed.append(f"{M}: before the review stopped at {stops}, after it G4 {mm['g4']}, G5 {mm['g5']}")
        say(f"    card: {out / models.CARD}")
        try:
            models.release(pool_m, M, sid_m, gates.load_signoffs(so), released="2026-01-01T00:00:00Z")
            if not models.signed(M):
                failed.append(f"{M}: released although its spec is not signed")
            else:
                say(f"    release: recorded on this made-up pool. Spec {S['spec_version']} is signed by the owner.")
        except models.ModelError as e:
            say(f"    release: refused, as it must be. {e}")
    say(f"{N}/{N} Summary ...")
    if failed:
        say("MODEL DEMONSTRATION FAILED: " + "; ".join(failed))
        return 1
    say("MODEL DEMONSTRATION PASSED (every model found the planted effects, passed gates G4 and G5 on the pool and came "
        "out identical when fitted again; every Flag was signed by a made-up person: on a real pool the model owner and "
        "the independent reviewer read each one)")
    return 0


def cmd_client_prior(a):
    """The pool without one client: a snapshot that leaves it out, with its base tables and gate G2 (Stream 6 step 2)."""
    try:
        snap = pool.snapshot(a.pool, without=[a.pool_id])
    except pool.PoolError as e:
        say(f"Not taken: {e}")
        return 2
    say(f"snapshot {snap['snapshot_id']} without {a.pool_id}: {len(snap['submissions'])} submissions, {len(snap['current'])} cedants")
    a.snapshot = snap["snapshot_id"]
    rc = cmd_base(a)
    say(f"Next: fit, review and release M1, M2 and M3 on snapshot {snap['snapshot_id']} (launchers 14 to 17, giving this snapshot ID), "
        f"then the client prediction (launcher 21).")
    return rc


def cmd_client_predict(a):
    try:
        man, out, run = client.predict(a.pool, a.pool_id, a.prior_snapshot, a.client_snapshot, prepared_by=a.prepared_by,
                                       scenario=a.scenario or "base", target_start=a.target or None, rate_change=a.rate_change or 0.0,
                                       trend=a.trend, as_of=a.as_of, signoffs=gates.load_signoffs(a.signoffs),
                                       progress=lambda m: say("   " + m))
    except (client.ClientError, models.ModelError, pool.PoolError) as e:
        say(f"Not predicted: {e}")
        return 2
    say(f"  gate G6 for {run.subject}: {run.outcome}")
    _show(run)
    say(f"prediction: {out / 'prediction.md'}   tables: prediction.csv, prediction_policyholders.csv   G6 report: {out / 'G6.xlsx'}")
    say("  " + modeldata.spec()["client"]["large_loss"]["rule"])
    return _outcome(run)


def _not_later(as_of):
    """A launcher's as-of date is today or earlier (a date ahead would let a run pick its quarter). '' when it is fine."""
    import datetime as dt
    today = dt.date.today().isoformat()
    try:
        late = bool(str(as_of or "").strip()) and dt.date.fromisoformat(str(as_of).strip()).isoformat() > today
    except ValueError:
        return ""                                  # not a date: the step itself says so
    return monitor.spec()["texts"]["future"].format(as_of=str(as_of).strip(), today=today) if late else ""


def cmd_monitor(a):
    try:
        if _not_later(a.as_of):
            raise monitor.MonitorError(_not_later(a.as_of))
        man, out = monitor.run(a.pool, a.snapshot, as_of=a.as_of, run_by=a.run_by, progress=say)
    except (monitor.MonitorError, models.ModelError, pool.PoolError) as e:
        say(f"Not monitored: {e}")
        return 2
    T = monitor.spec()["texts"]
    say(f"monitoring of snapshot {man['snapshot_id']} against the champion of snapshot {man['champion_snapshot']}, as of {man['as_of']}")
    for r in monitor._rows(out / "monitor_triggers.csv"):
        seg = " / ".join(x for x in (r["market"], r["segment"]) if x)
        say(f"  {r['status']:10s} {r['trigger']}{' ' + r['subject'] if r['subject'] else ''}{' (' + seg + ')' if seg else ''}: "
            f"{r['reading'] or '-'} against {r['limit'] or '-'}" + (f". Action: {r['action']}" if r["action"] else "")
            + (f". {r['note']}" if r["note"] else ""))
    if man["tickets_opened"]:
        say(f"review ticket(s) opened: {', '.join(man['tickets_opened'])} ({Path(a.pool) / 'monitoring' / 'tickets.csv'})")
    say(f"champion and challenger: {man['challenger_note'] or T['cycle_written'].format(**man['cycle'])}")
    if not man["triggers"]["fired"]:
        say(T["none_fired"])
    if man["not_tested"]:
        say(T["some_not_tested"].format(n=man["not_tested"]))
    if man["snapshots_not_monitored"]:
        say(T["not_monitored"].format(snapshots=", ".join(man["snapshots_not_monitored"])))
    say(f"report: {out / 'monitoring.md'}")
    say("  " + T["prohibited"])
    return 3 if man["triggers"]["fired"] else 0


def cmd_ticket_close(a):
    try:
        row = monitor.close_ticket(a.pool, a.ticket, a.closed_by, a.resolution)
    except monitor.MonitorError as e:
        say(f"Not closed: {e}")
        return 2
    say(f"closed: {row['ticket']} ({row['trigger']}{' ' + row['subject'] if row['subject'] else ''}) by {row['closed_by']}: {row['resolution']}")
    return 0


def cmd_window(a):
    try:
        if _not_later(a.as_of):
            raise refresh.RefreshError(_not_later(a.as_of))
        row = refresh.window(a.pool, a.decided_by, as_of=a.as_of, snapshot_id=a.snapshot)
    except (refresh.RefreshError, pool.PoolError) as e:
        say(f"Not recorded: {e}")
        return 2
    say(refresh.words(row))
    return 0


def cmd_signoff(a):
    try:
        gates.add_signoff(a.signoffs, a.check, a.subject, a.fingerprint, a.signer, a.role, a.reason)
    except ValueError as e:
        say(f"Not recorded: {e}")
        return 2
    say(f"signed {a.check} for {a.subject} by {a.signer}")
    return 0


def cmd_page(a):
    if a.pool and not Path(a.pool).is_dir():
        say(f"There is no folder {a.pool}. Give the full path of the pool folder, or none for the demonstration pool.")
        return 2
    sys.path.insert(0, str(HERE / "ui" / "meritai"))
    import serve
    serve.serve(a.pool, serve.PORT if a.port is None else a.port, not a.no_browser)
    return 0


def main(argv=None):
    p = argparse.ArgumentParser(prog="run.py", description="Merit AI")
    sub = p.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("selftest")
    s.add_argument("--scale", type=float, default=0.05)
    s = sub.add_parser("synth")
    s.add_argument("--out", required=True)
    s.add_argument("--scale", type=float, default=0.1)
    s.add_argument("--seed", type=int, default=None)
    s.add_argument("--no-stamp", dest="stamp_contract", action="store_false",
                   help="write manifests without contract_version, as Merit before v7.3.2")
    s.add_argument("--overwrite", action="store_true", help="replace a non-empty output folder")
    s = sub.add_parser("contract")
    s.add_argument("run_dir")
    s = sub.add_parser("keys-init")
    s.add_argument("--keys", required=True)
    s = sub.add_parser("keys-add")
    s.add_argument("--keys", required=True)
    s.add_argument("--name", required=True)
    s.add_argument("--alias", action="append")
    s = sub.add_parser("runs")
    s.add_argument("root")
    s.add_argument("--depth", type=int, default=6)
    for name in ("check", "ingest"):
        s = sub.add_parser(name)
        s.add_argument("run_dir")
        s.add_argument("--pool-id", required=True)
        s.add_argument("--keys", required=True)
        s.add_argument("--pool", required=True)
        s.add_argument("--basis")
        s.add_argument("--signoffs")
        s.add_argument("--allow-incomplete", action="store_true")
        if name == "ingest":
            s.add_argument("--approved-by", required=True)
    s = sub.add_parser("snapshot")
    s.add_argument("--pool", required=True)
    s = sub.add_parser("base")
    s.add_argument("--pool", required=True)
    s.add_argument("--snapshot")
    s.add_argument("--signoffs")
    s = sub.add_parser("signoff")
    for x in ("check", "subject", "fingerprint", "signer", "role", "reason"):
        s.add_argument(x)
    s.add_argument("--signoffs", required=True)
    s = sub.add_parser("bench")
    s.add_argument("--pool", required=True)
    s.add_argument("--snapshot")
    s.add_argument("--signoffs")
    s = sub.add_parser("publish")
    s.add_argument("--pool", required=True)
    s.add_argument("--snapshot")
    s.add_argument("--label")
    s = sub.add_parser("withdraw")
    s.add_argument("--pool", required=True)
    s.add_argument("--snapshot", required=True)
    s.add_argument("--reason", required=True)
    s = sub.add_parser("pack")
    s.add_argument("--pool", required=True)
    s.add_argument("--pool-id", required=True)
    s.add_argument("--prepared-by", required=True)
    s.add_argument("--client-name")
    s.add_argument("--snapshot")
    s.add_argument("--scenario")
    s.add_argument("--signoffs")
    s = sub.add_parser("review")
    s.add_argument("--pool", required=True)
    s.add_argument("--pool-id", required=True)
    s.add_argument("--reviewer", required=True)
    s.add_argument("--snapshot")
    s.add_argument("--signoffs")
    for name in ("model", "model-gate", "model-review", "model-release", "model-withdraw"):
        s = sub.add_parser(name)
        s.add_argument("model")
        s.add_argument("--pool", required=True)
        s.add_argument("--snapshot", required=name == "model-withdraw")
        if name == "model-withdraw":
            s.add_argument("--reason", required=True)
        else:
            s.add_argument("--signoffs")
        if name == "model":
            s.add_argument("--fitted-by", required=True)
            s.add_argument("--owner")
            s.add_argument("--risk-rating")
            s.add_argument("--next-review")
            s.add_argument("--target")
            s.add_argument("--target-months", type=int)
        if name == "model-review":
            s.add_argument("--reviewer", required=True)
    s = sub.add_parser("model-demo")
    s.add_argument("--out")
    s = sub.add_parser("client-prior")
    s.add_argument("pool_id")
    s.add_argument("--pool", required=True)
    s.add_argument("--signoffs")
    s = sub.add_parser("client-predict")
    s.add_argument("pool_id")
    s.add_argument("--pool", required=True)
    s.add_argument("--prior-snapshot", required=True)
    s.add_argument("--client-snapshot")
    s.add_argument("--prepared-by", required=True)
    s.add_argument("--scenario")
    s.add_argument("--target")
    s.add_argument("--rate-change", type=float)
    s.add_argument("--trend", type=float)
    s.add_argument("--as-of")
    s.add_argument("--signoffs")
    s = sub.add_parser("monitor")
    s.add_argument("--pool", required=True)
    s.add_argument("--run-by", required=True)
    s.add_argument("--snapshot")
    s.add_argument("--as-of")
    s = sub.add_parser("ticket-close")
    s.add_argument("ticket")
    s.add_argument("--pool", required=True)
    s.add_argument("--closed-by", required=True)
    s.add_argument("--resolution", required=True)
    s = sub.add_parser("window")
    s.add_argument("--pool", required=True)
    s.add_argument("--decided-by", required=True)
    s.add_argument("--snapshot")
    s.add_argument("--as-of")
    s = sub.add_parser("page")
    s.add_argument("--pool")
    s.add_argument("--port", type=int, default=None)
    s.add_argument("--no-browser", action="store_true")
    a = p.parse_args(argv)
    return {"selftest": cmd_selftest, "synth": cmd_synth, "contract": cmd_contract, "keys-init": cmd_keys_init,
            "keys-add": cmd_keys_add, "runs": cmd_runs, "check": cmd_check, "ingest": cmd_ingest, "snapshot": cmd_snapshot,
            "base": cmd_base, "signoff": cmd_signoff, "page": cmd_page, "bench": cmd_bench, "publish": cmd_publish, "withdraw": cmd_withdraw,
            "pack": cmd_pack, "review": cmd_review, "model": cmd_model, "model-gate": cmd_model_gate,
            "model-review": cmd_model_review, "model-release": cmd_model_release, "model-withdraw": cmd_model_withdraw,
            "model-demo": cmd_model_demo, "client-prior": cmd_client_prior, "client-predict": cmd_client_predict,
            "monitor": cmd_monitor, "ticket-close": cmd_ticket_close, "window": cmd_window}[a.cmd](a)


if __name__ == "__main__":
    sys.exit(main())

"""Merit AI command line. Launchers in launchers/ call this as `py run.py <command>`.

Commands
  selftest [--scale S]            control files, contract pin, synthetic pack, then the whole P2 chain on it: ingest
                                  (gate G1), snapshot, base tables, gate G2, gate reports
  synth --out DIR [--scale S] [--seed N] [--stamp-contract]
                                  write a synthetic pool pack (fictitious cedants as Merit run folders)
  contract RUN_DIR                schema check of one Merit run folder against the pinned contract
  keys-init --keys FILE           create the pool's key file (pool ID <-> cedant name, hashing secrets)
  keys-add --keys FILE --name NAME [--alias NAME ...]
                                  register a cedant: prints its pool ID
  check RUN_DIR --pool-id P --keys FILE --pool DIR [--basis FILE] [--signoffs FILE] [--allow-incomplete]
                                  export a Merit run to the pool's staging folder and run gate G1; nothing is loaded
  ingest RUN_DIR --pool-id P --keys FILE --pool DIR --approved-by NAME [--basis FILE] [--signoffs FILE]
         [--allow-incomplete]     the same, and load the submission if G1 passes; always writes the ingest register
  snapshot --pool DIR             write the snapshot of the pool's live submissions
  base --pool DIR [--snapshot ID] [--signoffs FILE]
                                  build the analysis base tables of a snapshot and run gate G2 for every cedant
  signoff CHECK SUBJECT FINGERPRINT SIGNER ROLE REASON --signoffs FILE
                                  record a sign-off for one Flag finding (fingerprint from the gate report)
  page [--pool DIR] [--port N] [--no-browser]
                                  open the Merit AI page in the browser on a pool folder (default: the self-test's
                                  demonstration pool); this computer only, stops when the window is closed

G1 cannot pass while G1.3 (match rate) is not built (HANDOVER R2): --allow-incomplete lets a run through as
"PASS (incomplete)", and the register, the snapshot and the base manifest carry that label.
"""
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

from meritai import VERSION, base, contract, control, export, gates, pool, synth  # noqa: E402

OUT = HERE / "out"


def say(msg=""):
    print(msg, flush=True)


def _show(g):
    for x in g.results:
        say(f"      {x.check_id:6s} {x.status + (' (signed)' if x.signed else ''):10s} {x.message}")


def cmd_selftest(a):
    say(f"Merit AI {VERSION} self-test (Python {sys.version.split()[0]}); synthetic data only")
    say("1/7 Control files ...")
    errs = control.validate()
    if errs:
        for e in errs:
            say(f"   STOP {e}")
        return 2
    say(f"    OK: {len(control.checks())} gate checks registered, {len(gates.built())} built "
        f"({', '.join(gates.built())})")
    say("2/7 Pinned Merit contract ...")
    pin, _ = contract.load_pin()
    say(f"    OK: contract {pin['version']} (hash verified)")
    say("3/7 Synthetic pool pack ...")
    pack = OUT / "selftest_pack"
    if pack.exists():
        shutil.rmtree(pack)
    truth = synth.generate(pack, scale=a.scale, progress=lambda m: say("   " + m), overwrite=True)
    say(f"    OK: {len(truth['cedants'])} fictitious cedants in {pack}")
    say("4/7 Ingest: export, anonymise and gate G1 for each cedant's Merit run ...")
    pl, keys = OUT / "selftest_pool", OUT / "selftest_keys.json"
    if pl.exists():
        shutil.rmtree(pl)
    keys.unlink(missing_ok=True)
    export.init_keys(keys, provider_secret="5e1f" * 16)                 # fixed test secrets: the self-test repeats exactly
    g1, bad, held = [], [], []
    for i, code in enumerate(sorted(truth["cedants"]), 1):
        pid = export.add_cedant(keys, truth["cedants"][code]["name"], secret=f"{i:02x}" * 32)
        basis = json.loads((pack / code / "basis.json").read_text(encoding="utf-8"))
        r = pool.ingest(pack / code / "04_Outputs", pl, pid, keys, basis=basis, approved_by="self-test",
                        allow_incomplete=True, ingest_time="2026-01-01T00:00:00Z")
        merit_stop = "E-CL-MATCHRATE" in (pack / code / "04_Outputs" / "csv" / "exceptions_claims.csv").read_text(
            encoding="utf-8")
        note = ""
        if r["decision"] != "accepted":
            if merit_stop and r["reason_codes"] == ["G1.2"]:
                held.append(code)
                note = "  <- as planted: Merit's match-rate Stop stands until G1.3 is built"
            else:
                bad.append(code)
        elif merit_stop:
            bad.append(code)
        say(f"    {code} -> {pid}: {r['decision']}  ({r['gate'].outcome if r['gate'] else r['reason']}){note}")
        if r["gate"]:
            g1.append(r["gate"])
    say("5/7 Pool snapshot ...")
    if bad:
        say(f"SELF-TEST FAILED: {len(bad)} cedant(s) with an unexpected G1 decision ({', '.join(bad)})")
        gates.write_report(g1, OUT / "selftest_reports", "G1_selftest")
        return 1
    snap = pool.snapshot(pl, created="2026-01-01T00:00:00Z")
    say(f"    {snap['snapshot_id']}: {len(snap['submissions'])} submissions, {len(snap['current'])} cedants")
    say("6/7 Base tables and gate G2 for each cedant ...")
    man, out, g2 = base.build_gated(pl, snap["snapshot_id"])
    say(f"    exposure {man['rows']['exposure']:,} member-months, claims {man['rows']['claims']:,} lines")
    for r in g2:
        say(f"    {r.subject}: {r.outcome}  " + ", ".join(f"{x.check_id} {x.status}" for x in r.results
                                                           if x.status not in ("PASS", "INFO")))
    say("7/7 Gate reports ...")
    xl, _ = gates.write_report(g1, OUT / "selftest_reports", "G1_selftest")
    xl2, _ = gates.write_report(g2, OUT / "selftest_reports", "G2_selftest")
    say(f"    {xl}")
    say(f"    {xl2}")
    stops = [r.subject for r in g2 if r.outcome == "STOP"]
    if stops:
        say(f"SELF-TEST FAILED: {len(stops)} cedant(s) stopped at G2 ({', '.join(stops)})")
        return 1
    say(f"SELF-TEST PASSED ({len(snap['current'])} cedants in the pool, {len(held)} held back at G1 as planted; G1 is "
        f"'incomplete' until G1.3 is built; Flags at G2 are for a person to review)")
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
    r = pool.ingest(a.run_dir, a.pool, a.pool_id, a.keys, _basis(a.basis), a.approved_by,
                    gates.load_signoffs(a.signoffs), a.allow_incomplete)
    if r["gate"]:
        _show(r["gate"])
    say(f"{a.pool_id}: {r['decision'].upper()}" + (f"  ({'; '.join(r['reason_codes'])})" if r["reason_codes"] else "")
        + (f"  {r['reason']}" if r["reason"] else ""))
    return 0 if r["decision"] == "accepted" else 1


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


def cmd_signoff(a):
    gates.add_signoff(a.signoffs, a.check, a.subject, a.fingerprint, a.signer, a.role, a.reason)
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
    s = sub.add_parser("page")
    s.add_argument("--pool")
    s.add_argument("--port", type=int, default=None)
    s.add_argument("--no-browser", action="store_true")
    a = p.parse_args(argv)
    return {"selftest": cmd_selftest, "synth": cmd_synth, "contract": cmd_contract, "keys-init": cmd_keys_init,
            "keys-add": cmd_keys_add, "check": cmd_check, "ingest": cmd_ingest, "snapshot": cmd_snapshot,
            "base": cmd_base, "signoff": cmd_signoff, "page": cmd_page}[a.cmd](a)


if __name__ == "__main__":
    sys.exit(main())

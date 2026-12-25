"""Shared test helpers (plain Python; no test framework)."""
import atexit
import shutil
import sys
import tempfile
from functools import lru_cache
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from meritai import synth  # noqa: E402

FAILS = []
_TMP = []


def tmpdir(prefix):
    d = Path(tempfile.mkdtemp(prefix=prefix))
    _TMP.append(d)
    return d


@atexit.register
def _cleanup():
    for d in _TMP:
        shutil.rmtree(d, ignore_errors=True)


def ok(cond, msg):
    if cond:
        print(f"  ok   {msg}")
    else:
        print(f"  FAIL {msg}")
        FAILS.append(msg)


def done(name):
    if FAILS:
        print(f"{name}: {len(FAILS)} failure(s)")
        sys.exit(1)
    print(f"{name}: all passed")


@lru_cache(maxsize=None)
def pack(scale=0.03, seed=None, stamp=True):
    """A synthetic pack in a temporary folder (cached per process)."""
    d = tmpdir("meritai_pack_")
    truth = synth.generate(d, seed=seed, scale=scale, stamp_contract=stamp, progress=lambda m: None)
    return d, truth


def copy_run(pack_dir, code="C01"):
    """A writable copy of one cedant's Merit run folder (04_Outputs)."""
    d = tmpdir("meritai_run_")
    shutil.copytree(Path(pack_dir) / code / "04_Outputs", d / "04_Outputs")
    return d / "04_Outputs"


def page(pool_dir):
    """What the Merit AI page is given of a pool after the base tables: (later, gate), read as the page's server reads
    them (ui/meritai/meritai_plugin.py). gate(g) returns the subjects of gate g."""
    for p in (ROOT / "ui" / "kit", ROOT / "ui" / "meritai"):
        if str(p) not in sys.path:
            sys.path.insert(0, str(p))
    import serve
    tool = serve.PageTool(ROOT / "ui" / "meritai" / "manifest.json", Path(pool_dir))
    pl = tool.plugin()
    return pl.later(tool), lambda g: pl.api_gate(tool, {"gate": g})["subjects"]


# ---------------------------------------------------------------------------------------------- P2 helpers
BASIS = {"premium_vat": "excluded", "premium_fees": "included", "claims_amount": "payer_share",
         "claims_pre_adjudication": "excluded", "fronted_business": "none"}


def test_keys(truth, extra=None):
    """A key file in a temporary folder: P001.. for the pack's cedants in code order, fixed secrets."""
    import json
    f = tmpdir("meritai_keys_") / "pool_keys.json"
    ced = {f"P{i:03d}": {"name": truth["cedants"][c]["name"], "aliases": [], "secret": f"{i:02x}" * 32}
           for i, c in enumerate(sorted(truth["cedants"]), 1)}
    ced.update(extra or {})
    f.write_text(json.dumps({"version": 1, "provider_secret": "ab" * 32, "cedants": ced}), encoding="utf-8")
    return f


def staged(run, keys, pool_id="P001", pool_dir=None, basis=BASIS):
    """Export a Merit run folder to a pool's staging folder; returns the ctx gate G1 runs on."""
    import shutil
    from meritai import export
    pool_dir = pool_dir or tmpdir("meritai_pool_")
    stage = Path(pool_dir) / "staging" / pool_id
    if stage.exists():
        shutil.rmtree(stage)
    summary = export.export(run, stage, pool_id, keys, basis)
    return {"run_dir": Path(run), "submission_dir": stage, "pool_dir": Path(pool_dir), "submission": summary,
            "allowed_columns": export.allowed_columns(stage)}


def read_table(run, table, columns=None):
    """A table of a Merit run as a pandas frame of text ('' = missing), whichever way it is stored."""
    from meritai import contract as K
    p = K.find_table(run, table)
    con = K.connect()
    try:
        have = K.materialise(con, p)
        have = columns or have
        sel = ", ".join('coalesce(CAST("%s" AS VARCHAR), \'\') AS "%s"' % ((c.replace('"', '""'),) * 2) for c in have)
        return con.execute(f'SELECT {sel} FROM "t" ORDER BY rowid').fetchdf().astype(str)
    finally:
        con.close()


def typed_table(run, table, columns=None):
    """A table of a Merit run as pandas would type it from text (numbers as numbers), for arithmetic in a test."""
    import io
    import pandas as pd
    return pd.read_csv(io.StringIO(read_table(run, table, columns).to_csv(index=False)))


def _refit(values, typ):
    """Text back to a stored type; a column holding one value that is not of the type stays text (a planted fault)."""
    import re
    import pyarrow as pa
    v = [None if x is None or x != x or x == "" else str(x) for x in values]
    text = pa.array(v, type=pa.string())
    if typ is None or pa.types.is_string(typ) or (pa.types.is_integer(typ) and any(
            x is not None and not re.fullmatch(r"-?[0-9]+", x) for x in v)):
        return text
    try:
        return text.cast(typ)
    except pa.ArrowInvalid:
        return text


def edit_table(run, table, fn):
    """Rewrite one table of a run copy through fn(DataFrame) -> DataFrame (all text), stored as it was: a Parquet
    column keeps its type unless the change planted a value that does not fit it."""
    import pyarrow as pa
    import pyarrow.parquet as pq
    from meritai import contract as K
    p = K.find_table(run, table)
    x = fn(read_table(run, table))
    if p.suffix == ".csv":
        x.to_csv(p, index=False)
        return
    types = {f.name: f.type for f in pq.read_schema(p)}
    pq.write_table(pa.table([_refit(x[c].tolist(), types.get(c)) for c in x.columns], names=list(x.columns)), p)


def as_csv(run):
    """Turn a run copy into the layout of Merit before v13 (IP4-x): every table a CSV file in csv/."""
    run = Path(run)
    (run / "csv").mkdir()
    for p in sorted((run / "parquet").glob("*.parquet")):
        read_table(run, p.stem).to_csv(run / "csv" / f"{p.stem}.csv", index=False)
        p.unlink()
    (run / "parquet").rmdir()
    return run


def edit_parquet(path, sql):
    """Rewrite a parquet file as the result of a query on it (the file is table t)."""
    import duckdb
    con = duckdb.connect()
    try:
        con.execute("CREATE TEMP TABLE t AS SELECT * FROM read_parquet(?)", [str(path)])
        con.execute(f"COPY ({sql}) TO '{path}' (FORMAT PARQUET)")
    finally:
        con.close()


def _scale(cols, k):
    def fn(x):
        import pandas as pd
        for c in cols:
            v = pd.to_numeric(x[c], errors="coerce")
            x[c] = (v * k).round(2).map(lambda z: "" if z != z else repr(float(z)))
        return x
    return fn


@lru_cache(maxsize=None)
def variety_pool():
    """A synthetic pool whose six cedants each carry one planted condition for the Stream 2 checks:
    P001 clean (plus an earlier valuation), P002 a basis field not declared, P003 an invalid basis value, gender
    Not Available on 1 life in 8 and a mandatory-basic network, P004 another currency on 3 lives and an unknown
    network on 1 life in 20, P004 also an unknown relation on 1 life in 3; P005 an unknown network on 1 life in 5 and, on its first six ultimates
    rows, two Bornhuetter-Ferguson months, two with no development factor, one with BF on the paid basis only and one
    with a wording Merit does not write; P006 also as a paid-basis TPA (no reported-basis factors); P006 claims
    x 30 and no pharmacy provider type. So that all six enter, the two runs planted with a low match rate report
    another one in their claims recon: P004 exactly 90% linked (restricted, D-2), P006 all linked (and so without
    Merit's match-rate Stop).
    Returns (pool_dir, snapshot, base_dir, key file)."""
    from meritai import base, pool
    d, truth = pack()
    keys = test_keys(truth)
    pl = tmpdir("meritai_vpool_")
    runs = {c: copy_run(d, c) for c in sorted(truth["cedants"])}
    old = copy_run(d, "C01")
    def linked(rate):            # the G2 cases need all six cedants in the pool
        def fn(x):
            n, s = x["claim_lines_in"].astype(float), x["payer_share_in"].astype(float)
            return x.assign(matched_lines=(n * rate).round().map(repr), out_of_cover_lines="0.0",
                            unmatched_lines=(n - (n * rate).round()).map(repr), matched_share=(s * rate).round(2).map(repr))
        return fn
    edit_table(runs["C04"], "recon_claims", linked(0.90))
    edit_table(runs["C06"], "recon_claims", linked(1.0))
    edit_table(runs["C06"], "exceptions_claims", lambda x: x[x["Code"] != "E-CL-MATCHRATE"])   # all linked: Merit writes none
    for f in ("run_manifest_premium", "run_manifest_claims"):
        edit_table(old, f, lambda x: x.assign(Value=x["Value"].where(x["Key"] != "valuation_date", "2025-12-31")))
    every = lambda x, n: (x.index % n == 0)  # noqa: E731
    edit_table(runs["C03"], "dim_life", lambda x: x.assign(
        Gender=x["Gender"].where(~every(x, 8), "Not Available"),
        Network=x["Network"].where(~((x["TPA"] == "AAFIYA") & every(x, 5)), "Apn (Enhanced Ebp)")))
    edit_table(runs["C04"], "dim_life", lambda x: x.assign(
        Currency=x["Currency"].where(x.index >= 3, "SAR"), Network=x["Network"].where(~every(x, 20), "Platinum Plus"),
        Relation=x["Relation"].where(~every(x, 3), "TO BE MAPPED")))
    edit_table(runs["C05"], "dim_life", lambda x: x.assign(Network=x["Network"].where(~every(x, 5), "Mystery Net")))
    edit_table(runs["C05"], "ultimates", lambda x: x.assign(
        Method=x["Method"].where(x.index >= 2, "BF: expected loss ratio x net earned premium (IBNR and IBNP)")
        .where(~x.index.isin([2, 3]), "No factors (CF = 1)")
        .where(x.index != 4, "BF: expected loss ratio x net earned premium (IBNP; IBNR on factors)")
        .where(x.index != 5, "A wording Merit does not write today")))
    # C06 as a paid-basis TPA: Merit's wording for it, and no reported-basis (IBNR) factors in cf_selected
    edit_table(runs["C06"], "ultimates", lambda x: x.assign(
        Method="IBNP-basis ultimate (no reported-date coverage: 03b paid basis)"))
    edit_table(runs["C06"], "cf_selected", lambda x: x[x["Basis"] != "IBNR"])
    edit_table(runs["C06"], "fact_claims", _scale(["Claimed", "Approved", "PayerShare", "Paid", "OS", "UltimateAmount",
                                                 "UltimateAmount_IBNP", "VisitPayerShare"], 30))
    edit_table(runs["C06"], "fact_claims", lambda x: x.assign(
        **{"Provider Type": x["Provider Type"].where(x["Provider Type"] != "Pharmacy", "Clinic / Medical Center")}))
    bases = {"C02": {k: v for k, v in BASIS.items() if k != "premium_fees"}, "C03": {**BASIS, "claims_amount": "net"}}
    jobs = [("P001", old)] + [(f"P{i:03d}", runs[c]) for i, c in enumerate(sorted(runs), 1)]
    for pid, run in jobs:
        code = sorted(runs)[int(pid[1:]) - 1]
        r = pool.ingest(run, pl, pid, keys, basis=bases.get(code, BASIS), approved_by="test",
                        ingest_time="2026-01-01T00:00:00Z")
        assert r["decision"] == "accepted", (pid, r["reason_codes"], r["reason"])
    snap = pool.snapshot(pl, created="2026-01-01T00:00:00Z")
    man, out = base.build(pl, snap["snapshot_id"])
    return pl, snap, out, keys


# ---------------------------------------------------------------------------------------------- P3 helpers
def sign_flags(runs, path, role, who="tester"):
    """Record a sign-off for every Flag of these gate runs (tests only: a person signs each one on a real pool)."""
    from meritai import gates
    for r in runs:
        for x in r.results:
            if x.status == "FLAG" and not x.signed:
                gates.add_signoff(path, x.check_id, r.subject, x.fingerprint(), who, role, "synthetic test",
                                  date="2026-01-01")
    return gates.load_signoffs(path)


@lru_cache(maxsize=None)
def bench_pool():
    """A clean synthetic pool for Stream 3: six cedants, C04 loaded as restricted (90% linked), the others in full,
    every G2 Flag signed, base tables built. Returns (pool_dir, snapshot, base_dir, sign-off file)."""
    from meritai import base, pool
    d, truth = pack()
    keys = test_keys(truth)
    pl = tmpdir("meritai_bpool_")

    def linked(rate):
        def fn(x):
            n, s = x["claim_lines_in"].astype(float), x["payer_share_in"].astype(float)
            return x.assign(matched_lines=(n * rate).round().map(repr), out_of_cover_lines="0.0",
                            unmatched_lines=(n - (n * rate).round()).map(repr), matched_share=(s * rate).round(2).map(repr))
        return fn
    for i, c in enumerate(sorted(truth["cedants"]), 1):
        run = copy_run(d, c)
        if c in ("C04", "C06"):
            edit_table(run, "recon_claims", linked(0.90 if c == "C04" else 1.0))
            edit_table(run, "exceptions_claims", lambda x: x[x["Code"] != "E-CL-MATCHRATE"])
        r = pool.ingest(run, pl, f"P{i:03d}", keys, basis=BASIS, approved_by="tester", ingest_time="2026-01-01T00:00:00Z")
        assert r["decision"] == "accepted", (c, r["reason_codes"])
    snap = pool.snapshot(pl, created="2026-01-01T00:00:00Z")
    so = pl / "signoffs.json"
    _, _, runs = base.build_gated(pl, snap["snapshot_id"])
    man, out, runs = base.build_gated(pl, snap["snapshot_id"], signoffs=sign_flags(runs, so, "Pool owner"))
    assert all(v == "PASS" for v in man["g2"].values()), man["g2"]
    return pl, snap, out, so


def rehash_base(base_dir):
    """After a test changed a base table on purpose: bring the base manifest's file hashes up to date."""
    import json
    from meritai import export
    mf = Path(base_dir) / "base_manifest.json"
    man = json.loads(mf.read_text(encoding="utf-8"))
    man["files"] = {f: export.sha256_file(Path(base_dir) / f) for f in man["files"]}
    mf.write_text(json.dumps(man, indent=1, sort_keys=True) + "\n", encoding="utf-8")


def draft_specs():
    """Every model spec a draft, in memory only. The suites walk the unsigned road first and sign in memory where a
    step needs a signed spec, so what they show does not depend on which specs the owner has signed in
    control/models.json. Returns what the control file holds: {block: (signed_by, signed_on)}."""
    from meritai import control
    was = {}
    for k, v in control.load("models").items():
        if isinstance(v, dict) and "spec_version" in v:
            was[k] = (str(v.get("signed_by", "")).strip(), str(v.get("signed_on", "")).strip())
            v["signed_by"], v["signed_on"] = "", ""
    return was

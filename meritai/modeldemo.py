"""A demonstration pool for the models (the exits of P4 and P5: G4 and G5 shown on synthetic data).

M2 needs 20,000 life-years from five full-use cedants (D-3); the self-test's pool is a hundredth of that, and a pool of
that size built through the whole chain (Merit-shaped runs, ingest, anonymisation) is a volume run. So this module
writes the planted sample of meritai.modeldata straight into a pool folder as base tables: every cedant full-use, every
month developed, each policyholder with its own planted level and size (for M3) and an earned premium. What is not real
about it, and is said in its manifest:
  - a "life" is one line of the sample (a cedant's policyholder, age band, gender ...) carrying many life-years a month;
  - a claim line is a month's visits of such a line for one benefit, so the spread of visit costs is that of monthly
    means and the credibility (Z) of a level is higher than on visit-level data;
  - no claimant is named, so the large-claim cap never bites; no run was ingested: the register rows say so.
The models read it exactly as they read a pool: through the base tables, the snapshot and gate G2's record.
M4 and M5 are each shown on a pool of their own (build(reserves=True), build(large=True)), so that the pool of M1 to M3
stays what it was: the first with a reporting delay planted on the claims, the second with claimants added, the large
ones drawn from the planted Pareto tail."""
import csv
import hashlib
import json
from pathlib import Path

from . import VERSION, bench, control, export, modeldata, pool
from . import contract as K

NOTE = "demonstration pool: the planted sample written as base tables at the models' grain; not built from Merit runs"
BY = "model demonstration"


def is_demo(pool_dir):
    """True only for a folder this module wrote: every base manifest in it carries the demonstration note."""
    mans = sorted(Path(pool_dir).glob("base/*/base_manifest.json"))
    try:
        return bool(mans) and all(json.loads(m.read_text(encoding="utf-8")).get("demonstration") == NOTE for m in mans)
    except (OSError, ValueError):
        return False


def _drift(e, c, later, last0):
    """What a later snapshot plants on the months after last0 (the last month of the first snapshot): 'level' (claim cost
    x this), 'trend' (claim cost x (1 + this) for each year since last0), 'mix' {column, level, times} (the life-years
    of one level of one attribute x times, with its premium and its claims, so that the mix moves and no rate does)."""
    import numpy as np
    e, c = e.copy(), c.copy()
    ne, nc = (e["midx"] > last0).to_numpy(), (c["midx"] > last0).to_numpy()
    f = float(later.get("level", 1.0)) * (1.0 + float(later.get("trend", 0.0))) ** ((c["midx"].to_numpy() - last0) / 12.0)
    c["amount"] = np.where(nc, c["amount"] * f, c["amount"])
    mix = later.get("mix")
    if mix:
        k = float(mix["times"])
        he = ne & (e[mix["column"]] == mix["level"]).to_numpy()
        hc = nc & (c[mix["column"]] == mix["level"]).to_numpy()
        for col in ("ly", "prem"):
            e[col] = np.where(he, e[col] * k, e[col])
        for col in ("cnt", "amount"):
            c[col] = np.where(hc, c[col] * k, c[col])
    return e, c


def build(pool_dir, life_years=None, seed=None, policyholders=None, created="2026-01-01T00:00:00Z", reserves=False,
          large=False, absent=(), later=None):
    """Write the demonstration pool into an empty folder. Returns (snapshot id, planted truth).
    absent: cedants of the plant that are not in the pool (yet). later = {"months": n, ...}: instead of a new pool, the
    next snapshot of a demonstration pool already written with the same life_years, seed and policyholders: the same
    sample design carried n months further (every month drawn again, as a later valuation restates the earlier ones),
    each cedant's submission replacing its earlier one. Its other keys plant what monitoring must find on the new
    months (see _drift) and 'immature_months' marks the latest months as not yet developed. For the monitoring tests.
    reserves=True writes the pool M4 is shown on (spec demonstration.reserves): smaller, the cedants dealt to two
    made-up TPAs, a reporting delay planted on the claims, and only what is reported by the last month in the table.
    large=True writes the pool M5 is shown on (spec demonstration.large): claimants added, each one claim line with a
    made-up token; the large ones are drawn from plant.json large_loss."""
    D = modeldata.spec()["demonstration"]
    if reserves and large:
        raise pool.PoolError("a demonstration pool is written for M4 (reserves) or for M5 (large), not for both")
    R = D["reserves"] if reserves else None
    G = D["large"] if large else None
    life_years = life_years or (R or G or D)["life_years"]
    seed = D["seed"] if seed is None else seed
    policyholders = policyholders or (R or G or D)["policyholders"]
    pool_dir = Path(pool_dir)
    absent = sorted({str(p) for p in absent})
    if later:
        if reserves or large:
            raise pool.PoolError("a later snapshot is written for the first demonstration pool only")
        if not is_demo(pool_dir):
            raise pool.PoolError(f"{pool_dir} is not a demonstration pool: a later snapshot is written into one")
    elif pool_dir.exists() and any(pool_dir.iterdir()):
        raise pool.PoolError(f"{pool_dir} is not empty: the demonstration pool is written into a new folder")
    pl = modeldata.planted()
    n0 = 12 * len(modeldata.synth.load_plant()["dates"]["uw_years"])
    months = n0 + int(later["months"]) if later else None
    e, c, truth = modeldata.sample(life_years * months / n0 if later else life_years, seed, months=months,
                                   policyholders=policyholders, cell_id=True,
                                   policyholder_sigma=pl["policyholder_sigma"], size_sigma=pl["size_sigma"], premium=True)
    if later:
        e, c = _drift(e, c, later, int(e["midx"].min()) + n0 - 1)
    if absent:
        e, c = e[~e["pool_id"].isin(absent)].reset_index(drop=True), c[~c["pool_id"].isin(absent)].reset_index(drop=True)
    tag = f"-L{int(later['months'])}" if later else ""
    was = {r["pool_id"]: r["folder"] for r in pool.live(pool_dir)} if later else {}
    pc = modeldata.spec("M3")["premium"]["column"]
    E = bench.cfg()["experience"]
    last = int(e["midx"].max())
    val = f"{(last + 1) // 12:04d}-{(last + 1) % 12 + 1:02d}-01"          # first day of the month after the last one
    tpa_of = {}
    if R:
        import pandas as pd
        from . import m4, synth
        names = sorted(R["tpas"])
        tpa_of = {pid: names[i % len(names)] for i, pid in enumerate(sorted(e["pool_id"].unique()))}
        pmf = synth.load_plant()["reporting"]["report_lag_pmf"]
        parts = [m4.plant_lags(c[c["pool_id"].map(tpa_of) == t], pmf[R["tpas"][t]], seed + R["seed_offset"] + i)
                 for i, t in enumerate(names)]
        c = pd.concat(parts, ignore_index=True)
        c = c[c["midx"] + c["lag"] <= last].reset_index(drop=True)        # reported later than the last month: not yet known
    if G:
        import numpy as np
        import pandas as pd
        from . import m5, synth
        rng = np.random.default_rng([int(seed), int(G["seed_offset"])])
        ben = synth.load_plant()["large_loss"]["benefit"]
        add = []
        for (pid, w), g in e.groupby(["pool_id", "uwy"], sort=True):       # the claimants of one cedant in one UW year
            body, tail = m5.plant_claimants(float(g["ly"].sum()), int(rng.integers(1 << 31)))
            x = np.concatenate([body, tail])
            at = rng.choice(len(g), size=len(x), p=(g["ly"] / g["ly"].sum()).to_numpy())      # the line and month it falls on
            add.append(pd.DataFrame({"pool_id": pid, "uwy": int(w), "cell": g["cell"].to_numpy()[at], "midx": g["midx"].to_numpy()[at],
                                     "benefit": ben, "cnt": 1.0, "amount": x,
                                     "claimant_token": [f"{pid}-{int(w)}-C{i:07d}" for i in range(len(x))]}))
        c = pd.concat([c[["pool_id", "uwy", "cell", "midx", "benefit", "cnt", "amount"]].assign(claimant_token=None)] + add,
                      ignore_index=True)
        c["claimant_token"] = c["claimant_token"].astype("object")
    subs, regs = [], []
    for pid in sorted(e["pool_id"].unique()):
        sub = f"{pid}-DEMO-{seed}{tag}"
        h = hashlib.sha256(f"{NOTE}|{sub}|{life_years}|{policyholders}|{truth['plant_version']}|"
                           f"{pl['policyholder_sigma']}|{pl['size_sigma']}|premium|benchmark columns"
                           f"{'|reserves|' + json.dumps(R['tpas'], sort_keys=True) + '|' + str(R['seed_offset']) if R else ''}"
                           f"{'|large|' + json.dumps({k: v for k, v in G.items() if k not in ('rule', 'status')}, sort_keys=True) if G else ''}"
                           f"{'|later|' + json.dumps(later, sort_keys=True) if later else ''}"
                           .encode("utf-8")).hexdigest()
        folder = f"{sub}_{h[:8]}"
        subs.append({"submission_id": sub, "folder": folder, "pool_id": pid, "market": D["market"], "valuation_date": val,
                     "hash": h, "files": {}, "gate_outcome": "PASS", "contract_version": NOTE, "path": "", "use": "full"})
        regs.append({"ingest_time": created, "submission_id": sub, "submission_hash": h, "pool_id": pid, "market": D["market"],
                     "valuation_date": val, "contract_version": NOTE, "gate_outcome": "PASS", "decision": "accepted",
                     "reason_codes": "", "reason": NOTE, "approved_by": BY, "replaces": was.get(pid, ""), "folder": folder,
                     "meritai_version": VERSION, "use": "full"})
    body = {"submissions": subs, "current": {s["pool_id"]: s["folder"] for s in subs}}
    sid = "S" + hashlib.sha256(json.dumps(body, sort_keys=True).encode("utf-8")).hexdigest()[:12]
    (pool_dir / "register").mkdir(parents=True, exist_ok=bool(later))
    (pool_dir / "snapshots").mkdir(exist_ok=bool(later))
    for name, cols, rows in (("ingest_register.csv", pool.REGISTER_COLS, regs),
                             ("snapshots.csv", pool.SNAP_COLS, [{"created": created, "snapshot_id": sid,
                                                                 "submissions": len(subs), "cedants": len(subs)}])):
        if later:
            for r in rows:
                pool._append(pool_dir / "register" / name, cols, r)
            continue
        with open(pool_dir / "register" / name, "w", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, fieldnames=cols, lineterminator="\n")
            w.writeheader()
            w.writerows(rows)
    (pool_dir / "snapshots" / f"{sid}.json").write_text(
        json.dumps({"snapshot_id": sid, "incomplete_gate": False, **body}, indent=1, sort_keys=True) + "\n",
        encoding="utf-8", newline="\n")
    base = pool_dir / "base" / sid
    base.mkdir(parents=True)
    fc = modeldata.factor_columns()
    X = D["benchmark_columns"]                # made-up columns the benchmark step reads (spec demonstration.benchmark_columns)
    q = lambda s: "'" + str(s).replace("'", "''") + "'"                                          # noqa: E731
    roll = control.load("crosswalk")["network"]["rollup"]
    rollup = "CASE network_tier_pooled " + " ".join(f"WHEN {q(k)} THEN {q(v)}" for k, v in sorted(roll.items())) + f" ELSE {q(X['network_rollup_other'])} END"
    ptype = "CASE benefit " + " ".join(f"WHEN {q(k)} THEN {q(v)}" for k, v in sorted(X["provider_type"].items())) \
        + f" ELSE {q(X['provider_type_other'])} END"
    mdate = "make_date(CAST(midx // 12 AS INTEGER), CAST(midx % 12 + 1 AS INTEGER), 1)"
    rdate = mdate.replace("midx", "(midx + lag)") if R else mdate          # the month a claim is reported in
    tpa = "CASE pool_id " + " ".join(f"WHEN {q(k)} THEN {q(v)}" for k, v in sorted(tpa_of.items())) + " END" if R else q(X["tpa"])
    ref = last if R else last + 1                                           # the month the lag of a month is counted from
    sub_sql = f"pool_id || '-DEMO-{int(seed)}{tag}'"
    mat = f"(midx <= {last - int(later['immature_months'])})" if later and later.get("immature_months") else "true"
    con = K.connect()
    try:
        con.register("d_e", e)
        con.register("d_c", c)
        con.execute(f"""COPY (SELECT pool_id, {sub_sql} AS submission_id, '{D['market']}' AS market, '{D['segment']}' AS segment,
                                     DATE '{val}' AS valuation_date, CAST(uwy AS BIGINT) AS "UWY", {mdate} AS month,
                                     CAST(cell AS BIGINT) AS "LifeID", policyholder_token, {', '.join(fc)},
                                     ly AS {E['ly']}, prem AS "{pc}", {mat} AS mature,
                                     {tpa} AS "TPA", {rollup} AS network_rollup
                              FROM d_e ORDER BY ALL)
                        TO '{str(base / 'exposure.parquet').replace("'", "''")}' (FORMAT PARQUET, COMPRESSION ZSTD)""")
        con.execute(f"""COPY (SELECT pool_id, {sub_sql} AS submission_id, '{D['market']}' AS market, CAST(uwy AS BIGINT) AS "UWY",
                                     CAST(cell AS BIGINT) AS "LifeID", {'CAST(claimant_token AS VARCHAR)' if G else 'CAST(NULL AS VARCHAR)'} AS claimant_token,
                                     {mdate} AS incurred_month, CAST(1 AS BIGINT) AS in_experience, benefit,
                                     amount AS {E['reported']}, amount AS {E['amount']}, CAST(1 AS BIGINT) AS {E['observed']},
                                     cnt AS {E['count']}, amount / cnt AS visit_payer_share, {mat} AS mature,
                                     {tpa} AS "TPA", {ptype} AS provider_type, {q(X['icd_chapter'])} AS icd_chapter,
                                     {q(X['provider_prefix'])} || lpad(CAST(CAST(cell AS BIGINT) % {int(X['providers'])} AS VARCHAR), 3, '0') AS provider_id,
                                     {q(X['provider_region_group'])} AS provider_region_group, {rdate} AS reported_month
                              FROM d_c ORDER BY ALL)
                        TO '{str(base / 'claims.parquet').replace("'", "''")}' (FORMAT PARQUET, COMPRESSION ZSTD)""")
        con.execute(f"""COPY (SELECT DISTINCT {sub_sql} AS submission_id, pool_id, {tpa} AS "TPA", {mdate} AS month,
                                     CAST({ref} - midx AS BIGINT) AS lag, CAST({float(X['completion_factor'])} AS DOUBLE) AS cf, {q(X['factor_basis'])} AS factor_basis,
                                     false AS assumed, false AS no_factor, false AS unrecognised, {mat} AS mature, {q(X['maturity_reason'])} AS reason
                              FROM d_e ORDER BY ALL)
                        TO '{str(base / 'month_maturity.parquet').replace("'", "''")}' (FORMAT PARQUET, COMPRESSION ZSTD)""")
        n = {t: con.execute(f"SELECT count(*) FROM read_parquet('{str(base / (t + '.parquet')).replace(chr(39), chr(39) * 2)}')").fetchall()[0][0]
             for t in ("exposure", "claims")}
    finally:
        con.close()
    man = {"snapshot_id": sid, "demonstration": NOTE, "meritai_version": VERSION, "incomplete_gate": False,
           "current_submissions": body["current"], "g2": {s["pool_id"]: "PASS" for s in subs},
           "data_use": {s["pool_id"]: "full" for s in subs}, "left_out": [],
           "control": {k: control.load(k)["version"] for k in ("crosswalk", "gates", "pool", "thresholds", "models")},
           "sample": {"life_years": life_years, "seed": seed, "policyholders": policyholders, "plant_version": truth["plant_version"],
                      "policyholder_sigma": pl["policyholder_sigma"], "size_sigma": pl["size_sigma"], "premium": True,
                      **({"report_lags": R["tpas"]} if R else {}), **({"claimants": G["body"]} if G else {}),
                      **({"later": later} if later else {}), **({"absent": absent} if absent else {})},
           "rows": n, "files": {f: export.sha256_file(base / f) for f in ("claims.parquet", "exposure.parquet", "month_maturity.parquet")},
           "benchmark_columns": X["rule"], "proposed_rules_in_use": [], "open_rules": []}
    (base / "base_manifest.json").write_text(json.dumps(man, indent=1, sort_keys=True) + "\n", encoding="utf-8", newline="\n")
    return sid, truth


def leave_out(pool_dir, snapshot_id, pool_id, created="2026-01-01T00:00:00Z"):
    """The demonstration pool without one cedant: a second snapshot with its base tables, as pool.snapshot(without=...)
    and the base step give on a real pool. It is the prior of that cedant's client run (SPEC Stream 6 step 2).
    Returns the snapshot id."""
    pool_dir = Path(pool_dir)
    if not is_demo(pool_dir):
        raise pool.PoolError(f"{pool_dir} is not a demonstration pool")
    snap = pool.load_snapshot(pool_dir, snapshot_id)
    subs = [s for s in snap["submissions"] if s["pool_id"] != pool_id]
    if len(subs) == len(snap["submissions"]) or not subs:
        raise pool.PoolError(f"{pool_id} is not one of several cedants of snapshot {snap['snapshot_id']}")
    body = {"submissions": subs, "current": {p: f for p, f in sorted(snap["current"].items()) if p != pool_id}}
    sid = "S" + hashlib.sha256(json.dumps(body, sort_keys=True).encode("utf-8")).hexdigest()[:12]
    sp = pool_dir / "snapshots" / f"{sid}.json"
    if not sp.exists():
        sp.write_text(json.dumps({"snapshot_id": sid, "incomplete_gate": False, **body, "without": [pool_id]}, indent=1, sort_keys=True)
                      + "\n", encoding="utf-8", newline="\n")
        pool._append(pool_dir / "register" / "snapshots.csv", pool.SNAP_COLS,
                     {"created": created, "snapshot_id": sid, "submissions": len(subs), "cedants": len(body["current"])})
    src, base = pool_dir / "base" / snap["snapshot_id"], pool_dir / "base" / sid
    man = json.loads((src / "base_manifest.json").read_text(encoding="utf-8"))
    base.mkdir(parents=True, exist_ok=True)
    lit = "'" + str(pool_id).replace("'", "''") + "'"
    con = K.connect()
    try:
        n = {}
        for t in ("exposure", "claims", "month_maturity"):
            a, b = (str(x / f"{t}.parquet").replace("'", "''") for x in (src, base))
            con.execute(f"COPY (SELECT * FROM read_parquet('{a}') WHERE pool_id <> {lit} ORDER BY ALL) TO '{b}' (FORMAT PARQUET, COMPRESSION ZSTD)")
            if t != "month_maturity":
                n[t] = con.execute(f"SELECT count(*) FROM read_parquet('{b}')").fetchall()[0][0]
    finally:
        con.close()
    man.update({"snapshot_id": sid, "current_submissions": body["current"], "without": [pool_id], "rows": n,
                "g2": {p: v for p, v in man["g2"].items() if p != pool_id},
                "data_use": {p: v for p, v in man["data_use"].items() if p != pool_id},
                "files": {f: export.sha256_file(base / f) for f in sorted(man["files"])}})
    (base / "base_manifest.json").write_text(json.dumps(man, indent=1, sort_keys=True) + "\n", encoding="utf-8", newline="\n")
    return sid

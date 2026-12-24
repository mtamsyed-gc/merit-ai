"""A demonstration pool for the models (P4 exit: G4 and G5 shown on synthetic data).

M2 needs 20,000 life-years from five full-use cedants (D-3); the self-test's pool is a hundredth of that, and a pool of
that size built through the whole chain (Merit-shaped runs, ingest, anonymisation) is a volume run. So this module
writes the planted sample of meritai.modeldata straight into a pool folder as base tables: every cedant full-use, every
month developed. What is not real about it, and is said in its manifest:
  - a "life" is one line of the sample (a cedant's policyholder, age band, gender ...) carrying many life-years a month;
  - a claim line is a month's visits of such a line for one benefit, so the spread of visit costs is that of monthly
    means and the credibility (Z) of a level is higher than on visit-level data;
  - no claimant is named, so the large-claim cap never bites; no run was ingested: the register rows say so.
The models read it exactly as they read a pool: through the base tables, the snapshot and gate G2's record."""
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


def build(pool_dir, life_years=None, seed=None, policyholders=None, created="2026-01-01T00:00:00Z"):
    """Write the demonstration pool into an empty folder. Returns (snapshot id, planted truth)."""
    D = modeldata.spec()["demonstration"]
    life_years = life_years or D["life_years"]
    seed = D["seed"] if seed is None else seed
    policyholders = policyholders or D["policyholders"]
    pool_dir = Path(pool_dir)
    if pool_dir.exists() and any(pool_dir.iterdir()):
        raise pool.PoolError(f"{pool_dir} is not empty: the demonstration pool is written into a new folder")
    e, c, truth = modeldata.sample(life_years, seed, policyholders=policyholders, cell_id=True)
    E = bench.cfg()["experience"]
    last = int(e["midx"].max())
    val = f"{(last + 1) // 12:04d}-{(last + 1) % 12 + 1:02d}-01"          # first day of the month after the last one
    subs, regs = [], []
    for pid in sorted(e["pool_id"].unique()):
        sub = f"{pid}-DEMO-{seed}"
        h = hashlib.sha256(f"{NOTE}|{sub}|{life_years}|{policyholders}|{truth['plant_version']}".encode("utf-8")).hexdigest()
        folder = f"{sub}_{h[:8]}"
        subs.append({"submission_id": sub, "folder": folder, "pool_id": pid, "market": D["market"], "valuation_date": val,
                     "hash": h, "files": {}, "gate_outcome": "PASS", "contract_version": NOTE, "path": "", "use": "full"})
        regs.append({"ingest_time": created, "submission_id": sub, "submission_hash": h, "pool_id": pid, "market": D["market"],
                     "valuation_date": val, "contract_version": NOTE, "gate_outcome": "PASS", "decision": "accepted",
                     "reason_codes": "", "reason": NOTE, "approved_by": BY, "replaces": "", "folder": folder,
                     "meritai_version": VERSION, "use": "full"})
    body = {"submissions": subs, "current": {s["pool_id"]: s["folder"] for s in subs}}
    sid = "S" + hashlib.sha256(json.dumps(body, sort_keys=True).encode("utf-8")).hexdigest()[:12]
    (pool_dir / "register").mkdir(parents=True)
    (pool_dir / "snapshots").mkdir()
    for name, cols, rows in (("ingest_register.csv", pool.REGISTER_COLS, regs),
                             ("snapshots.csv", pool.SNAP_COLS, [{"created": created, "snapshot_id": sid,
                                                                 "submissions": len(subs), "cedants": len(subs)}])):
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
    mdate = "make_date(CAST(midx // 12 AS INTEGER), CAST(midx % 12 + 1 AS INTEGER), 1)"
    sub_sql = f"pool_id || '-DEMO-{int(seed)}'"
    con = K.connect()
    try:
        con.register("d_e", e)
        con.register("d_c", c)
        con.execute(f"""COPY (SELECT pool_id, {sub_sql} AS submission_id, '{D['market']}' AS market, '{D['segment']}' AS segment,
                                     DATE '{val}' AS valuation_date, CAST(uwy AS BIGINT) AS "UWY", {mdate} AS month,
                                     CAST(cell AS BIGINT) AS "LifeID", policyholder_token, {', '.join(fc)},
                                     ly AS {E['ly']}, true AS mature
                              FROM d_e ORDER BY ALL)
                        TO '{str(base / 'exposure.parquet').replace("'", "''")}' (FORMAT PARQUET, COMPRESSION ZSTD)""")
        con.execute(f"""COPY (SELECT pool_id, {sub_sql} AS submission_id, '{D['market']}' AS market, CAST(uwy AS BIGINT) AS "UWY",
                                     CAST(cell AS BIGINT) AS "LifeID", CAST(NULL AS VARCHAR) AS claimant_token,
                                     {mdate} AS incurred_month, CAST(1 AS BIGINT) AS in_experience, benefit,
                                     amount AS {E['reported']}, amount AS {E['amount']}, CAST(1 AS BIGINT) AS {E['observed']},
                                     cnt AS {E['count']}, amount / cnt AS visit_payer_share, true AS mature
                              FROM d_c ORDER BY ALL)
                        TO '{str(base / 'claims.parquet').replace("'", "''")}' (FORMAT PARQUET, COMPRESSION ZSTD)""")
        n = {t: con.execute(f"SELECT count(*) FROM read_parquet('{str(base / (t + '.parquet')).replace(chr(39), chr(39) * 2)}')").fetchall()[0][0]
             for t in ("exposure", "claims")}
    finally:
        con.close()
    man = {"snapshot_id": sid, "demonstration": NOTE, "meritai_version": VERSION, "incomplete_gate": False,
           "current_submissions": body["current"], "g2": {s["pool_id"]: "PASS" for s in subs},
           "data_use": {s["pool_id"]: "full" for s in subs}, "left_out": [],
           "control": {k: control.load(k)["version"] for k in ("crosswalk", "gates", "pool", "thresholds", "models")},
           "sample": {"life_years": life_years, "seed": seed, "policyholders": policyholders, "plant_version": truth["plant_version"]},
           "rows": n, "files": {f: export.sha256_file(base / f) for f in ("claims.parquet", "exposure.parquet")},
           "proposed_rules_in_use": [], "open_rules": []}
    (base / "base_manifest.json").write_text(json.dumps(man, indent=1, sort_keys=True) + "\n", encoding="utf-8", newline="\n")
    return sid, truth

"""Gate G2 (Comparability), built in P2. Each check looks at one cedant's current submission inside a snapshot and
the base tables built from that snapshot (meritai/base.py).

ctx keys:
  pool_dir   the pool folder
  snapshot   the snapshot (dict, pool.load_snapshot)
  base_dir   <pool>/base/<snapshot id>
  pool_id    the cedant the gate is run for

No result carries a data value of a submission: only pool IDs, factor, measure and table names, shares and counts.
"""
import csv
import math
from pathlib import Path

import duckdb

from .. import contract as K
from .. import control
from ..gates import Result, check, fail_level


def _missing(cid, ctx):
    lack = [k for k in ("pool_dir", "snapshot", "base_dir", "pool_id") if ctx.get(k) is None]
    if lack:
        return Result(cid, "STOP", f"this check runs on a pool snapshot and its base tables; not given: {', '.join(lack)}")
    if ctx["pool_id"] not in ctx["snapshot"]["current"]:
        return Result(cid, "STOP", f"{ctx['pool_id']} has no current submission in snapshot "
                                   f"{ctx['snapshot']['snapshot_id']}")
    return None


def _sub(ctx):
    folder = ctx["snapshot"]["current"][ctx["pool_id"]]
    return next(s for s in ctx["snapshot"]["submissions"] if s["folder"] == folder)


def _dec(col):
    return f"sum(CAST({col} AS DECIMAL(38,10)))"


def _pq(path):
    return "read_parquet('" + str(path).replace("'", "''") + "')"


def _csv(path, pool_id):
    with open(path, newline="", encoding="utf-8") as f:
        return [r for r in csv.DictReader(f) if r["pool_id"] == pool_id]


@check("G2.1")
def g2_1(ctx):
    bad = _missing("G2.1", ctx)
    if bad:
        return bad
    from .. import export
    s, base = _sub(ctx), Path(ctx["base_dir"])
    sub = Path(ctx["pool_dir"]) / s["path"]
    if not sub.exists() or export.folder_hash(sub)[0] != s["hash"]:
        return Result("G2.1", fail_level("G2.1"), "the submission's files changed since the snapshot was taken",
                      value=1, threshold=0)
    pairs = [("member months", "fact_member_month", "exposure",
              [("life-years (gross)", '"EarnedLY_Gross"', '"EarnedLY_Gross"'), ("life-years (net)", '"EarnedLY_Net"', '"EarnedLY_Net"'),
               ("earned premium (gross)", '"EarnedPrem_Gross"', '"EarnedPrem_Gross"'),
               ("earned premium (net)", '"EarnedPrem_Net"', '"EarnedPrem_Net"')]),
             ("claim lines", "fact_claims", "claims",
              [("reported claims", '"PayerShare"', "reported_amount"), ("ultimate claims", '"UltimateAmount"', "ultimate_amount")])]
    diffs, n = [], 0
    con = duckdb.connect()
    try:
        for label, st, bt, ms in pairs:
            a = K.one_row(con.execute(f"SELECT count(*), {', '.join(_dec(x) for _, x, _ in ms)} FROM "
                                      f"{_pq(sub / (st + '.parquet'))}"))
            b = K.one_row(con.execute(f"SELECT count(*), {', '.join(_dec(y) for _, _, y in ms)} FROM "
                                      f"{_pq(base / (bt + '.parquet'))} WHERE pool_id = ?", [ctx["pool_id"]]))
            for name, x, y in zip([label] + [m[0] for m in ms], a, b):
                n += 1
                if x != y:
                    diffs.append({"total": name, "table": bt})
    finally:
        con.close()
    if diffs:
        return Result("G2.1", fail_level("G2.1"), f"{len(diffs)} base-table total(s) differ from the snapshot",
                      value=len(diffs), threshold=0, details=diffs)
    return Result("G2.1", "PASS", f"{n} totals of the base tables (rows, life-years, earned premium, reported and "
                                  f"ultimate claims) equal the snapshot's (to 10 decimals)", value=0, threshold=0)


@check("G2.2")
def g2_2(ctx):
    bad = _missing("G2.2", ctx)
    if bad:
        return bad
    B = control.load("pool")["basis"]
    rows = _csv(Path(ctx["base_dir"]) / "basis_register.csv", ctx["pool_id"])
    if len(rows) != 1:
        return Result("G2.2", fail_level("G2.2"), "the basis register has no single row for this cedant", value=len(rows))
    r = rows[0]
    missing = [f for f in B["fields"] if r[f] == ""]
    invalid = [f for f in B["fields"] if r[f] != "" and r[f] not in B["fields"][f]["values"]]
    problems, details = [], []
    if missing:
        problems.append(f"basis not declared: {', '.join(missing)}")
    if invalid:
        problems.append(f"basis value not one of the allowed ones: {', '.join(invalid)}")
    details += [{"field": f, "problem": "not declared"} for f in missing]
    details += [{"field": f, "problem": "not an allowed value"} for f in invalid]
    cur = B["currency"]
    if cur.get("status") in ("proposed", "decided") and r["all_lives_aed_uae"] != "yes":
        problems.append(f"not every life is {cur['required']} / {cur['country']} (proposed rule, HANDOVER R4)")
        details.append({"field": "currency / country", "problem": "another value present"})
    if problems:
        return Result("G2.2", fail_level("G2.2"), "; ".join(problems), value=len(details), threshold=0, details=details)
    return Result("G2.2", "PASS", f"premium, claims and fronted-business basis declared ({len(B['fields'])} fields); "
                                  f"every life {cur['required']} / {cur['country']}. Nothing is converted: the pool's "
                                  f"standard basis is not set (HANDOVER Q18)", value=0, threshold=0)


def _status_rows(ctx):
    return _csv(Path(ctx["base_dir"]) / "factor_status.csv", ctx["pool_id"])


@check("G2.3")
def g2_3(ctx):
    bad = _missing("G2.3", ctx)
    if bad:
        return bad
    th = control.threshold("G2.3")
    worst = {}
    for r in _status_rows(ctx):
        worst[r["factor"]] = max(worst.get(r["factor"], 0.0), float(r["unmapped_share"]))
    flagged = {f: s for f, s in worst.items() if s > th["pass_max"]}
    excluded = sorted(f for f, s in flagged.items() if s > th["flag_max"])
    details = [{"factor": f, "unmapped_share": round(s, 6),
                "action": "excluded from models" if f in excluded else "flag"} for f, s in sorted(flagged.items())]
    tail = " The closed lists the values are held against are proposed (HANDOVER Q19)."
    if flagged:
        msg = f"unmapped above {th['pass_max']:.0%}: {', '.join(sorted(flagged))}"
        if excluded:
            msg += f"; above {th['flag_max']:.0%}, left out of models for this cedant: {', '.join(excluded)}"
        return Result("G2.3", fail_level("G2.3"), msg + "." + tail, value=round(max(flagged.values()), 6),
                      threshold=th["pass_max"], details=details)
    return Result("G2.3", "PASS", f"unmapped share at most {max(worst.values(), default=0):.2%} on "
                                  f"{len(worst)} factors." + tail, value=round(max(worst.values(), default=0), 6),
                  threshold=th["pass_max"])


@check("G2.4")
def g2_4(ctx):
    bad = _missing("G2.4", ctx)
    if bad:
        return bad
    th = control.threshold("G2.4")
    worst = {}
    for r in _status_rows(ctx):
        worst[r["factor"]] = max(worst.get(r["factor"], 0.0), float(r["not_available_share"]))
    flagged = {f: s for f, s in worst.items() if s > th["flag_above"]}
    if flagged:
        return Result("G2.4", fail_level("G2.4"), f"Not Available above {th['flag_above']:.0%}: "
                                                  f"{', '.join(sorted(flagged))}", value=round(max(flagged.values()), 6),
                      threshold=th["flag_above"],
                      details=[{"factor": f, "not_available_share": round(s, 6)} for f, s in sorted(flagged.items())])
    return Result("G2.4", "PASS", f"Not Available share at most {max(worst.values(), default=0):.2%} over "
                                  f"{len(worst)} factors", value=round(max(worst.values(), default=0), 6),
                  threshold=th["flag_above"])


@check("G2.5")
def g2_5(ctx):
    bad = _missing("G2.5", ctx)
    if bad:
        return bad
    th = control.threshold("G2.5")["robust_z_abs"]
    rows = [r for r in _csv(Path(ctx["base_dir"]) / "comparability.csv", ctx["pool_id"])
            if r["metric"] == "burning_cost_per_ly"]
    if not rows:
        return Result("G2.5", fail_level("G2.5"), "no burning cost could be formed for this cedant (no mature month "
                                                  "with exposure)", value=0, threshold=th)
    zs = {r["group"]: float(r["robust_z"]) for r in rows if r["robust_z"] != ""}
    blank = sorted(r["group"] for r in rows if r["robust_z"] == "")
    if blank:
        return Result("G2.5", fail_level("G2.5"), f"no burning cost could be formed in {', '.join(blank)} (no mature month "
                                                  f"with exposure), so the cedant cannot be compared with the pool there",
                      value=len(blank), threshold=th, details=[{"group": g, "robust_z": None} for g in blank])
    out = {g: z for g, z in zs.items() if abs(z) > th}
    details = [{"group": r["group"], "robust_z": None if r["robust_z"] == "" else round(float(r["robust_z"]), 3)
                if math.isfinite(float(r["robust_z"])) else r["robust_z"], "submissions": int(r["submissions"])} for r in rows]
    if out:
        return Result("G2.5", fail_level("G2.5"), f"burning cost per life-year far from the pool in "
                                                  f"{', '.join(sorted(out))} (robust z beyond {th}); review, never "
                                                  f"dropped automatically", value=len(out), threshold=th, details=details)
    big = max((abs(z) for z in zs.values()), default=0.0)
    return Result("G2.5", "PASS", f"burning cost per life-year within robust z {th} of the pool in {len(zs)} "
                                  f"market x policy type group(s) (largest {big:.2f})", value=round(big, 3), threshold=th,
                  details=details)


@check("G2.6")
def g2_6(ctx):
    bad = _missing("G2.6", ctx)
    if bad:
        return bad
    th = control.threshold("G2.6")["single_cedant_share_max"]
    con = duckdb.connect()
    try:
        cells, mine, ly, tot = K.one_row(con.execute(
            f"SELECT count(*), count(*) FILTER (WHERE top_pool_id = $p AND top_share > {th}), "
            f"sum(cell_ly) FILTER (WHERE top_pool_id = $p AND top_share > {th}), sum(cell_ly) "
            f"FROM {_pq(Path(ctx['base_dir']) / 'dominance.parquet')}", {"p": ctx["pool_id"]}))
    finally:
        con.close()
    share = float(ly or 0) / float(tot) if tot else 0.0
    if mine:
        return Result("G2.6", fail_level("G2.6"), f"{ctx['pool_id']} holds more than {th:.0%} of the exposure in {mine} "
                                                  f"of {cells} cells ({share:.1%} of the pool's life-years); the "
                                                  f"disclosure rule decides what a client may see", value=int(mine),
                      threshold=th, details=[{"cells": int(cells), "dominated": int(mine),
                                              "share_of_pool_life_years": round(share, 6)}])
    return Result("G2.6", "PASS", f"{ctx['pool_id']} holds more than {th:.0%} of no cell ({cells} cells)", value=0,
                  threshold=th)


@check("G2.7")
def g2_7(ctx):
    bad = _missing("G2.7", ctx)
    if bad:
        return bad
    thr = control.threshold("G2.7")["cf_maturity_min"]
    con = duckdb.connect()
    try:
        n, im, a, nf, un = K.one_row(con.execute(
            f"SELECT count(*), count(*) FILTER (WHERE NOT mature), count(*) FILTER (WHERE assumed), "
            f"count(*) FILTER (WHERE no_factor), count(*) FILTER (WHERE unrecognised) "
            f"FROM {_pq(Path(ctx['base_dir']) / 'month_maturity.parquet')} WHERE pool_id = ?", [ctx["pool_id"]]))
        ly, ly_im = K.one_row(con.execute(
            f'SELECT sum("EarnedLY_Gross"), sum("EarnedLY_Gross") FILTER (WHERE NOT mature) '
            f"FROM {_pq(Path(ctx['base_dir']) / 'exposure.parquet')} WHERE pool_id = ?", [ctx["pool_id"]]))
    finally:
        con.close()
    share = float(ly_im or 0) / float(ly) if ly else 0.0
    return Result("G2.7", "INFO", f"{im} of {n} TPA-months are left out of calibration ({share:.1%} of the cedant's "
                                  f"life-years): completion factor below {thr}, or an assumed loss ratio ({a} "
                                  f"TPA-month(s), proposed rule R5). They stay in monitoring, labelled immature"
                                  + (f". Of these, {nf} TPA-month(s) have no development factor from Merit (default in "
                                     f"use, HANDOVER Q21)" if nf else "")
                                  + (f" and {un} have a method wording that is not recognised" if un else ""),
                  value=int(im), threshold=thr)

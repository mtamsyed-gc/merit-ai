"""Gate G3 (Benchmark release), built in P3. Each check reads the benchmark tables of one snapshot
(meritai/bench.py) and, where it can, works the figure out again from the base tables or from the per-cedant table
rather than trusting the column the build wrote.

ctx keys:
  pool_dir      the pool folder
  snapshot      the snapshot (dict, pool.load_snapshot)
  base_dir      <pool>/base/<snapshot id>
  bench_dir     <pool>/bench/<snapshot id>
  previous_dir  the last published version's folder, or None (G3.5)

No result carries a data value of a cedant: only cell names, pool IDs, measures, shares and counts.
"""
import csv
import json
import math
from pathlib import Path

from .. import bench
from .. import contract as K
from .. import control
from ..gates import Result, check, fail_level

SHOW = 20                      # details listed per finding
TIED = bench.SUMS + bench.CRED  # what G3.1 ties to the base tables, per cedant


def _missing(cid, ctx):
    lack = [k for k in ("pool_dir", "snapshot", "base_dir", "bench_dir") if ctx.get(k) is None]
    if lack:
        return Result(cid, "STOP", f"this check runs on the benchmark tables of a snapshot; not given: {', '.join(lack)}")
    d = Path(ctx["bench_dir"])
    gone = [f for f in bench.FILES if not (d / f).exists()]
    if gone:
        return Result(cid, "STOP", f"benchmark table(s) missing: {', '.join(gone)}")
    return None


def _pq(path):
    return "read_parquet('" + str(path).replace("'", "''") + "')"


def _list_id(details):
    """A short fingerprint of a whole list of findings: the sign-off of a Flag covers exactly these cells."""
    import hashlib
    return hashlib.sha256(json.dumps(details, sort_keys=True).encode("utf-8")).hexdigest()[:10]


def _close(a, b, tol):
    a, b = float(a or 0), float(b or 0)
    return abs(a - b) <= tol * max(abs(a), abs(b), 1.0)


def _uses(ctx):
    man = json.loads((Path(ctx["base_dir"]) / "base_manifest.json").read_text(encoding="utf-8"))
    full = control.load("bench")["restricted"]["full"]
    return {p: u == full for p, u in man["data_use"].items()}


@check("G3.1")
def g3_1(ctx):
    bad = _missing("G3.1", ctx)
    if bad:
        return bad
    B = bench.cfg()
    E, nl = B["experience"], B["scope"]["not_linked"]
    tol = control.threshold("G3.1")["rel_tolerance"]
    base, bd = Path(ctx["base_dir"]), Path(ctx["bench_dir"])
    full = _uses(ctx)
    con = K.connect()
    try:
        ex, cl = _pq(base / "exposure.parquet"), _pq(base / "claims.parquet")
        exp = con.execute(f"""SELECT market, segment, pool_id, sum({E['ly']}), sum({E['premium']}) FROM {ex} WHERE mature
                              GROUP BY ALL ORDER BY ALL""").fetchall()
        cap = control.load("thresholds")["large_claim"]["provisional_threshold_aed"]
        cy = B["credibility"]["claimant_year"]
        sev = "CASE WHEN c.count_flag = 1 THEN coalesce(c.visit_payer_share, c.reported_amount) END * coalesce(k.f, 1.0)"
        cla = con.execute(f"""
            WITH l AS (SELECT DISTINCT submission_id, "LifeID", segment FROM {ex}),
            s AS (SELECT submission_id, "TPA", CASE WHEN count(DISTINCT segment) = 1 THEN min(segment) END AS segment
                  FROM {ex} GROUP BY 1, 2),
            k AS (SELECT {', '.join(cy)}, CASE WHEN sum({E['reported']}) > {cap} THEN {cap} / sum({E['reported']}) ELSE 1.0 END AS f
                  FROM {cl} WHERE in_experience = 1 AND claimant_token IS NOT NULL GROUP BY ALL)
            SELECT c.market, coalesce(l.segment, s.segment, '{nl}'), c.pool_id, sum(c.{E['reported']}), sum(c.{E['amount']}),
                   sum(c.{E['count']}), sum(c.{E['observed']}), count({sev}), sum({sev}), sum(({sev}) * ({sev}))
            FROM {cl} c LEFT JOIN l ON l.submission_id = c.submission_id AND l."LifeID" = c."LifeID"
            LEFT JOIN s ON s.submission_id = c.submission_id AND s."TPA" = c."TPA"
            LEFT JOIN k ON {' AND '.join(f'k.{x} = c.{x}' for x in cy)}
            WHERE c.mature AND c.in_experience = 1 GROUP BY ALL ORDER BY ALL""").fetchall()
        cube, ced, ben = _pq(bd / 'cube.parquet'), _pq(bd / 'cell_cedants.parquet'), _pq(bd / 'benchmarks.parquet')
        got = {r[:5]: r[5:] for r in con.execute(f"""
            SELECT c.view, c.level, c.market, c.segment, k.pool_id, {', '.join(f'sum(k.{s})' for s in TIED)}
            FROM {ced} k JOIN {cube} c USING (cell_id) GROUP BY ALL ORDER BY ALL""").fetchall()}
        wrong = 0
        for m, spec in sorted(B["measures"].items()):      # each cell's own value = its sums, as bench.json defines the measure
            num, den = f'c."{spec["num"]}"', f'c."{spec["den"]}"'
            wrong += K.one_row(con.execute(f"""
                SELECT count(*) FROM {ben} b JOIN {cube} c USING (cell_id) WHERE b.measure = '{m}' AND (
                    ({den} > 0) <> (b.own_value IS NOT NULL) OR ({den} > 0 AND abs(b.own_value - {num} / {den} * {float(spec['times'])})
                    > {tol} * greatest(abs(b.own_value), 1)))"""))[0]
        orphan = K.one_row(con.execute(f"""
            SELECT count(*) FROM {cube} c LEFT JOIN {cube} p ON p.cell_id = c.parent_id
            WHERE (c.parent_id <> '' AND (p.cell_id IS NULL OR p.view <> c.view OR p.level <> c.level + 1 OR p.market <> c.market
                                          OR p.segment <> c.segment))
               OR (c.parent_id = '' AND c.level < (SELECT max(level) FROM {cube} x WHERE x.view = c.view))"""))[0]
        sums = ", ".join(f"sum(k.{s}) AS {s}" for s in bench.SUMS + ("visits",))
        near = " OR ".join(f"abs(c.{s} - coalesce(t.{s}, 0)) > {tol} * greatest(abs(c.{s}), abs(coalesce(t.{s}, 0)), 1)"
                           for s in bench.SUMS + ("visits",))
        loose = K.one_row(con.execute(f"""
            WITH t AS (SELECT k.cell_id, {sums} FROM {ced} k GROUP BY 1)
            SELECT (SELECT count(*) FROM {cube} c LEFT JOIN t USING (cell_id) WHERE t.cell_id IS NULL OR {near}),
                   (SELECT count(*) FROM t WHERE cell_id NOT IN (SELECT cell_id FROM {cube})),
                   (SELECT count(*) FROM (SELECT DISTINCT cell_id FROM {ben}) WHERE cell_id NOT IN (SELECT cell_id FROM {cube})),
                   (SELECT count(*) FROM {cube} WHERE cell_id NOT IN (SELECT cell_id FROM {ben}))"""))
        all_e = K.one_row(con.execute(f"SELECT sum({E['ly']}), sum({E['premium']}) FROM {ex}"))
        all_c = K.one_row(con.execute(f"SELECT sum({E['reported']}), sum({E['amount']}), sum({E['count']}) FROM {cl}"))
    finally:
        con.close()
    md, cd = set(bench.member_dims()), set(bench.claim_dims())
    diffs, n = [], 0
    for what, k in zip(("cell(s) of the cube do not equal their cedants' rows added up", "cell(s) of the per-cedant table "
                        "are not in the cube", "cell(s) of the benchmark table are not in the cube",
                        "cell(s) of the cube have no benchmark row"), loose):
        if k:
            diffs.append({"finding": f"{k} {what}"})
    if wrong:
        diffs.append({"finding": f"{wrong} own value(s) of the benchmark table are not the cell's sums divided as the "
                                 f"measure is defined"})
    if orphan:
        diffs.append({"finding": f"{orphan} cell(s) whose level above is missing or is not the next level of the same view"})
    want = {}
    for r in exp:
        want.setdefault((r[0], r[1], r[2]), [0.0] * len(TIED))[0:2] = [float(r[3] or 0), float(r[4] or 0)]
    for r in cla:
        want.setdefault((r[0], r[1], r[2]), [0.0] * len(TIED))[2:] = [float(x or 0) for x in r[3:]]
    views = B["views"]["list"]
    seen = set()
    for view in sorted(views):
        vd = views[view]
        for level, state in enumerate(bench.levels(vd)):
            cols = bench.level_cols(vd, state)
            member = any(d in md for d in vd)      # every level of a view by member attribute: full-use runs only
            claims = any(c and d in cd for d, c in cols)
            for (mk, sg, pid), w in sorted(want.items()):
                if sg == nl or (member and not full.get(pid, False)):
                    continue
                have = got.get((view, level, mk, sg, pid))
                seen.add((view, level, mk, sg, pid))
                for i, name in enumerate(TIED):
                    if claims and i < 2:           # a claims cut repeats its life-years in every cell: no total to tie
                        continue
                    n += 1
                    if not _close(have[i] if have else 0.0, w[i], tol):
                        diffs.append({"view": view, "level": level, "market": mk, "segment": sg, "pool_id": pid, "total": name,
                                      "finding": "differs from the base tables" if have else "not in the cube"})
    extra = sorted(set(got) - seen)
    if extra:
        diffs.append({"finding": f"{len(extra)} group(s) of the cube that the base tables and bench.json do not give",
                      "first": list(extra[0])})
    with open(bd / "tieout.csv", newline="", encoding="utf-8") as f:
        tie = list(csv.DictReader(f))
    for i, name in enumerate(bench.SUMS):
        s = math.fsum(float(r[name]) for r in tie if r[name] != "")
        n += 1
        if not _close(s, (all_e + all_c)[i], tol):
            diffs.append({"table": "tieout.csv", "total": name, "finding": "used + left out differs from the base tables"})
    if diffs:
        return Result("G3.1", fail_level("G3.1"), f"{len(diffs)} benchmark total(s) differ from the base tables",
                      value=len(diffs), threshold=0, details=diffs[:SHOW])
    return Result("G3.1", "PASS", f"{n} totals of the cube (every view and level of bench.json, per cedant; life-years, "
                                  f"premium, reported and developed claims, visit counts, and the sums behind the "
                                  f"credibility) equal the base tables'; every cell equals its cedants' rows added up and "
                                  f"every own value its cell's sums; used plus left out adds up to every row of the base "
                                  f"tables", value=0, threshold=0)


def _cedant_facts(con, bd):
    """{cell_id: {class: (cedants counted, largest share, life-years)}} worked out from the per-cedant table, on the
    bases bench.json 'disclosure_basis' names: this check's own arithmetic, not the build's."""
    R = bench.cfg()["disclosure_basis"]
    bases = sorted({b for v in R["share_on"].values() for b in v})
    kinds = sorted(R["counted_when"])
    sel = ", ".join(f"sum(k.{b}), CASE WHEN sum(k.{b}) > 0 THEN max(k.{b}) WHEN count(*) FILTER (WHERE k.{b} <> 0) > 0 "
                    f"THEN 1e308 END" for b in bases)
    cnt = ", ".join("count(*) FILTER (WHERE " + " AND ".join(f"k.{b} > 0" for b in R["counted_when"][kd]) + ")" for kd in kinds)
    out = {}
    for r in con.execute(f"""SELECT k.cell_id, c.view, c.level, sum(k.ly), {sel}, {cnt}
                             FROM {_pq(bd / 'cell_cedants.parquet')} k JOIN {_pq(bd / 'cube.parquet')} c USING (cell_id)
                             GROUP BY 1, 2, 3 ORDER BY 1""").fetchall():
        cut = bench.cut_kind(r[1], r[2])[0]
        tot = dict(zip(bases, zip(r[4:4 + 2 * len(bases):2], r[5:5 + 2 * len(bases):2])))
        n = dict(zip(kinds, r[4 + 2 * len(bases):]))["claims_cut" if cut else "member_cut"]
        f = {}
        for cls, bs in R["share_on"].items():
            shares = [1.0 if tot[b][1] == 1e308 else float(tot[b][1]) / float(tot[b][0]) for b in bs if tot[b][1] is not None]
            f[cls] = (int(n or 0), max(shares) if shares else None, float(r[3] or 0))
        out[r[0]] = f
    return out


@check("G3.2")
def g3_2(ctx):
    bad = _missing("G3.2", ctx)
    if bad:
        return bad
    bd, base = Path(ctx["bench_dir"]), Path(ctx["base_dir"])
    D, E = control.load("disclosure"), bench.cfg()["experience"]
    A = bench.cfg()["all"]
    con = K.connect()
    try:
        facts = _cedant_facts(con, bd)
        rows = con.execute(f"""SELECT b.cell_id, b.measure, b.class, b.used_cell_id_client, b.client_visible, c.parent_id,
                                      c.cell_id IS NOT NULL, b.value_client
                               FROM {_pq(bd / 'benchmarks.parquet')} b LEFT JOIN {_pq(bd / 'cube.parquet')} c USING (cell_id)
                               ORDER BY 1, 2""").fetchall()
        dev = con.execute(f"""SELECT market, tpa, benefit, bool_or(client_visible),
                                     min(CASE WHEN client_visible THEN cedants_with_factor END)
                              FROM {_pq(bd / 'development.parquet')} GROUP BY ALL ORDER BY ALL""").fetchall()
        tly, tam = {}, {}
        for mk, tpa, pid, ly in con.execute(f"""SELECT market, "TPA", pool_id, sum({E['ly']}) FROM
                                                {_pq(base / 'exposure.parquet')} GROUP BY ALL ORDER BY ALL""").fetchall():
            tly[(mk, tpa, pid)] = float(ly or 0)
        for mk, tpa, ben, pid, amt in con.execute(f"""
                SELECT market, "TPA", benefit, pool_id, sum({bench.cfg()['development']['amount']})
                FROM {_pq(base / 'claims.parquet')} WHERE in_experience = 1 AND incurred_month IS NOT NULL
                GROUP BY ALL ORDER BY ALL""").fetchall():
            for b in (ben, A):
                d = tam.setdefault((mk, tpa, b), {})
                d[pid] = d.get(pid, 0.0) + float(amt or 0)
        prov = K.one_row(con.execute(f"SELECT count(*) FROM {_pq(bd / 'provider_index.parquet')} WHERE client_visible"))[0]
    finally:
        con.close()
    used = {(r[0], r[1]): r[3] for r in rows}
    parent = {r[0]: r[5] for r in rows}
    out, n = [], 0
    for cid, m, cls, u, vis, _, known, val in rows:
        if not known:
            out.append({"cell": cid, "measure": m, "finding": "a benchmark row whose cell is not in the cube"})
            continue
        if not vis:
            continue
        n += 1
        if D["measures"].get(m) != cls:
            out.append({"cell": cid, "measure": m, "finding": "class differs from disclosure.json"})
            continue
        if not u or val is None:
            out.append({"cell": cid, "measure": m, "finding": "marked client-visible without a value or the level it is from"})
            continue
        seen = 0
        while u and seen < 100:                 # the level used, and every level above it up to the segment total
            seen += 1
            f = facts.get(u, {}).get(cls)
            if f is None or not bench.discloses(cls, *f):
                out.append({"cell": cid, "measure": m, "level_used": u, "finding": "does not meet its disclosure class"})
                break
            u = used.get((parent.get(u), m)) if parent.get(u) else None
    cls = D["measures"]["completion_factor"]
    for mk, tpa, ben, vis, least in dev:
        if vis:
            n += 1
            amt = tam.get((mk, tpa, ben), {})
            ly = {p: tly.get((mk, tpa, p), 0.0) for p in amt}
            tot, ta = math.fsum(ly.values()), math.fsum(amt.values())
            share = None if tot <= 0 else max(max(ly.values()) / tot, max(amt.values()) / ta if ta > 0 else 0.0)
            if not bench.discloses(cls, len([p for p in ly if ly[p] > 0 and amt[p] > 0]), share, tot) \
                    or least is None or least < D["classes"][cls]["min_cedants"]:
                out.append({"table": "development", "tpa": tpa, "benefit": ben, "finding": "does not meet its disclosure class"})
    if prov and not bench.cfg()["provider_index"]["client_visible"]:
        out.append({"table": "provider_index", "finding": f"{prov} row(s) marked client-visible; the index is internal"})
    if out:
        return Result("G3.2", fail_level("G3.2"), f"{len(out)} client-visible figure(s) do not meet the disclosure rule",
                      value=len(out), threshold=0, details=out[:SHOW])
    return Result("G3.2", "PASS", f"{n} client-visible figures each meet the disclosure class of their measure, at the "
                                  f"level used and at every level above it (worked out again per cedant: who has "
                                  f"life-years and claims in the cell, and the largest share of either)",
                  value=0, threshold=0)


@check("G3.3")
def g3_3(ctx):
    bad = _missing("G3.3", ctx)
    if bad:
        return bad
    bd = Path(ctx["bench_dir"])
    zmin = control.threshold("G3.3")["z_rollup_below"]
    con = K.connect()
    try:
        nz = K.one_row(con.execute(f"SELECT count(*) FROM {_pq(bd / 'cube.parquet')} WHERE z IS NULL OR z < 0 OR z > 1"))[0]
        zs = con.execute(f"""SELECT c.cell_id, c.z::DOUBLE, sum(k.visits), sum(k.severity_n), sum(k.severity_sum), sum(k.severity_sumsq)
                             FROM {_pq(bd / 'cube.parquet')} c LEFT JOIN {_pq(bd / 'cell_cedants.parquet')} k USING (cell_id)
                             GROUP BY 1, 2 ORDER BY 1""").fetchall()
        rows = con.execute(f"""SELECT b.cell_id, b.measure, c.z, b.z, c.badge, b.badge, c.parent_id, b.rolled_up, b.used_cell_id,
                                      b.used_cell_id_client, b.value, b.value_client
                               FROM {_pq(bd / 'benchmarks.parquet')} b JOIN {_pq(bd / 'cube.parquet')} c USING (cell_id)
                               ORDER BY 1, 2""").fetchall()
    finally:
        con.close()
    out, rolled = [], 0
    tol = control.threshold("G3.1")["rel_tolerance"]
    for cid, z, n, ns, s1, s2 in zs:            # Z worked out again from the cedants' sums (D-3)
        want = bench.credibility(float(n or 0), int(ns or 0), float(s1 or 0), float(s2 or 0))[0]
        if z is None or abs(z - want) > max(tol, 1e-9):
            out.append({"cell": cid, "finding": "credibility is not the one its visits and visit costs give"})
    for cid, m, z, zb, bg, bgb, par, ru, used, usedc, val, valc in rows:
        if z != zb or bg != bgb or bg != bench.badge(z):
            out.append({"cell": cid, "measure": m, "finding": "credibility or badge not as the cube's"})
        elif par and z < zmin and cid in (used, usedc):
            out.append({"cell": cid, "measure": m, "finding": "credibility below the threshold and its own value is used"})
        elif bool(ru) != (bool(used) and used != cid) or (val is None) != (not used) or (valc is None) != (not usedc):
            out.append({"cell": cid, "measure": m, "finding": "the value and the level it is said to be from do not agree"})
        rolled += bool(ru)
    if nz or out:
        return Result("G3.3", "STOP", f"{nz} cell(s) without a credibility between 0 and 1; {len(out)} figure(s) not "
                                      f"shown as the rule says", value=nz + len(out), threshold=0, details=out[:SHOW])
    if rolled:
        return Result("G3.3", fail_level("G3.3"), f"every figure carries its credibility; {rolled:,} of {len(rows):,} "
                                                  f"are taken from a wider level (credibility under {zmin}, no own "
                                                  f"value, or the level above it), named beside the value",
                      value=rolled, threshold=zmin)
    return Result("G3.3", "PASS", f"every one of {len(rows):,} figures carries its credibility; none needed a wider level",
                  value=0, threshold=zmin)


@check("G3.4")
def g3_4(ctx):
    bad = _missing("G3.4", ctx)
    if bad:
        return bad
    bd = Path(ctx["bench_dir"])
    L = bench.cfg()["leave_one_out"]
    m = bench.cfg()["measures"][L["measure"]]
    mx = control.threshold("G3.4")["leave_one_out_change_max"]
    con = K.connect()
    try:
        rows = con.execute(f"""
            WITH own AS (SELECT cell_id FROM {_pq(bd / 'benchmarks.parquet')} WHERE measure = '{L['measure']}' AND used_cell_id = cell_id),
            t AS (SELECT cell_id, sum({m['num']}) AS num, sum({m['den']}) AS den, count(*) AS n
                  FROM {_pq(bd / 'cell_cedants.parquet')} GROUP BY 1)
            SELECT c.cell_id, c.pool_id, abs((t.num - c.{m['num']}) / (t.den - c.{m['den']}) / (t.num / t.den) - 1) AS ch
            FROM {_pq(bd / 'cell_cedants.parquet')} c JOIN t USING (cell_id) JOIN own USING (cell_id)
            WHERE t.n > 1 AND t.den > 0 AND t.num > 0 AND t.den - c.{m['den']} > 0 ORDER BY 1, 2""").fetchall()
        cells = K.one_row(con.execute(f"""SELECT count(*) FROM {_pq(bd / 'benchmarks.parquet')}
                                           WHERE measure = '{L['measure']}' AND used_cell_id = cell_id"""))[0]
    finally:
        con.close()
    worst = {}
    for cid, pid, ch in rows:
        if ch is not None and ch > mx and ch > worst.get(cid, (0, ""))[0]:
            worst[cid] = (float(ch), pid)
    if worst:
        det = [{"cell": c, "without": worst[c][1], "change": round(worst[c][0], 4)}
               for c in sorted(worst, key=lambda c: (-worst[c][0], c))]
        return Result("G3.4", fail_level("G3.4"), f"{len(worst)} of {cells} cells whose own value is used are driven by one "
                                                  f"cedant: leaving it out moves the {L['measure']} by more than {mx:.0%} "
                                                  f"(all listed in the report; list {_list_id(det)})",
                      value=len(worst), threshold=mx, details=det)
    return Result("G3.4", "PASS", f"no cell whose own value is used moves by more than {mx:.0%} when one cedant is left "
                                  f"out ({cells} cells)", value=0, threshold=mx)


@check("G3.5")
def g3_5(ctx):
    bad = _missing("G3.5", ctx)
    if bad:
        return bad
    bd, prev = Path(ctx["bench_dir"]), ctx.get("previous_dir")
    mx = control.threshold("G3.5")["movement_max"]
    if prev is None:
        return Result("G3.5", "PASS", "first version: there is no published version to compare with", value=0, threshold=mx)
    prev = Path(prev)
    if not (prev / "benchmarks.parquet").exists():
        return Result("G3.5", "STOP", "the last published version's benchmark table is missing")
    dims = ", ".join(["view", "level", "market", "segment", "measure"] + bench.all_dims())
    con = K.connect()
    try:
        rows = con.execute(f"""
            SELECT a.cell_id, a.measure, abs(a.value_client / b.value_client - 1) AS ch
            FROM {_pq(bd / 'benchmarks.parquet')} a JOIN {_pq(prev / 'benchmarks.parquet')} b USING ({dims})
            WHERE a.client_visible AND b.client_visible AND b.value_client <> 0 ORDER BY 3 DESC, 1, 2""").fetchall()
    finally:
        con.close()
    moved = [(c, m, float(ch)) for c, m, ch in rows if ch is not None and ch > mx]
    det = [{"cell": c, "measure": m, "change": round(ch, 4)} for c, m, ch in moved]
    if moved:
        return Result("G3.5", fail_level("G3.5"), f"{len(moved)} of {len(rows)} client-visible figures moved more than "
                                                  f"{mx:.0%} since the last published version ({prev.name}; all listed "
                                                  f"in the report; list {_list_id(det)})",
                      value=len(moved), threshold=mx, details=det)
    return Result("G3.5", "PASS", f"none of {len(rows)} client-visible figures moved more than {mx:.0%} since the last "
                                  f"published version ({prev.name})", value=0, threshold=mx)


@check("G3.6")
def g3_6(ctx):
    bad = _missing("G3.6", ctx)
    if bad:
        return bad
    mx, wt = control.threshold("G3.6")["trend_interval_width_max_pts"], control.threshold("G3.6")["width_tolerance_pts"]
    with open(Path(ctx["bench_dir"]) / "trend.csv", newline="", encoding="utf-8") as f:
        rows = list(csv.DictReader(f))
    est = [r for r in rows if r["status"] == "estimated"]
    wrong = []
    for r in est:
        w = (float(r["hi"]) - float(r["lo"])) * 100
        edge = abs(w - mx) <= wt                 # at the limit itself either label is as the rule says
        if (not edge and (w > mx) != (r["label"] == "indicative")) or abs(w - float(r["width_pts"])) > wt \
                or r["label"] not in ("", "indicative"):
            wrong.append({"by": r["by"], "group": r["group"], "component": r["component"]})
    if wrong:
        return Result("G3.6", "STOP", f"{len(wrong)} trend rate(s) not labelled as their interval says", value=len(wrong),
                      threshold=mx, details=wrong[:SHOW])
    ind = len([r for r in est if r["label"] == "indicative"])
    note = f"; {len(rows) - len(est)} not estimated" if len(rows) > len(est) else ""
    if ind:
        return Result("G3.6", fail_level("G3.6"), f"{ind} of {len(est)} trend rates have a 90% interval wider than "
                                                  f"{mx:g} points and are labelled indicative{note}", value=ind, threshold=mx)
    return Result("G3.6", "PASS", f"all {len(est)} trend rates have a 90% interval of {mx:g} points or less{note}",
                  value=0, threshold=mx)


@check("G3.7")
def g3_7(ctx):
    bad = _missing("G3.7", ctx)
    if bad:
        return bad
    ranges = control.threshold("G3.7").get("ranges") or {}
    known = bench.cfg()["measures"]
    if not ranges:
        return Result("G3.7", fail_level("G3.7"), "the owner has set no plausibility range (frequency, severity, loss "
                                                  "ratio): nothing was checked", value=None, threshold=None)
    wrong = sorted(m for m, r in ranges.items() if m not in known or not isinstance(r, list) or len(r) != 2 or r[0] > r[1])
    if wrong:
        return Result("G3.7", "STOP", f"plausibility range(s) not usable: {', '.join(wrong)}")
    con = K.connect()
    try:
        out, n = [], 0
        for m in sorted(ranges):
            lo, hi = ranges[m]
            src = _pq(Path(ctx['bench_dir']) / 'benchmarks.parquet')
            n += K.one_row(con.execute(f"SELECT count(*) FROM {src} WHERE measure = '{m}' AND value IS NOT NULL"))[0]
            vals = con.execute(f"""SELECT cell_id FROM {src} WHERE measure = '{m}' AND (value < {float(lo)} OR value > {float(hi)}
                                   OR value_client < {float(lo)} OR value_client > {float(hi)}) ORDER BY 1""").fetchall()
            out += [{"cell": c[0], "measure": m, "range": [lo, hi]} for c in vals]
    finally:
        con.close()
    if out:
        return Result("G3.7", fail_level("G3.7"), f"{len(out)} of {n} published values lie outside the owner's ranges",
                      value=len(out), threshold=0, details=out[:SHOW])
    return Result("G3.7", "PASS", f"all {n} published values of {', '.join(sorted(ranges))} lie inside the owner's ranges",
                  value=0, threshold=0)

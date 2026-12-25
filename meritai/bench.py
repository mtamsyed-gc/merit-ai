"""Benchmark layer (SPEC Stream 3): market frequency, severity, cost, trend and development by segment, each with
its credibility, built from the base tables of one snapshot.

build() writes to <pool>/bench/<snapshot id>/:
  cube.parquet            one row per cell: life-years, premium, claims, visits, credibility Z, cedants, largest share
  benchmarks.parquet      one row per cell and measure: the cell's own value, the published value, the level it was
                          taken from, whether a client may see it, and the 90% interval where the own value is used
  cell_cedants.parquet    per cell and cedant: its life-years and claims (disclosure, leave-one-out; internal)
  tieout.csv              what was used and what was left out, adding up to the base tables (G3.1)
  trend.csv               annual trend by benefit and provider type: frequency, severity, PMPM, with intervals
  trend_series.parquet    the monthly series behind it (actual and fitted) and the month-of-year factors
  development.parquet     pool completion factors by market x TPA x benefit and lag, with the spread across cedants
  provider_index.parquet  cost per visit of each provider against its peers (internal)
  bench_manifest.json     snapshot, control versions, seed, proposed rules in use, row counts, file hashes

Every rule SPEC does not state is in control/bench.json, marked proposed, and copied into the manifest.
Deterministic: fixed row order, a recorded seed for the bootstrap, model results rounded as the control file says.
"""
import json
import math
import zlib
from pathlib import Path
from statistics import NormalDist

from . import VERSION
from . import contract as K
from . import control, export, pool

FILES = ["cube.parquet", "benchmarks.parquet", "cell_cedants.parquet", "tieout.csv", "trend.csv",
         "trend_series.parquet", "development.parquet", "provider_index.parquet"]
SUMS = ("ly", "premium", "reported", "amount", "count")
CRED = ("visits", "severity_n", "severity_sum", "severity_sumsq")      # per cedant, of the capped visit costs


class BenchError(Exception):
    """A benchmark build that cannot go ahead; the message is safe to show."""


def _lit(s):
    return "'" + str(s).replace("'", "''") + "'"


def _pq(path):
    return "read_parquet('" + str(path).replace("'", "''") + "')"


def cfg():
    return control.load("bench")


def member_dims():
    return list(control.load("pool")["factors"]["exposure"])


def claim_dims():
    return list(control.load("pool")["factors"]["claims"])


def all_dims():
    return member_dims() + claim_dims()


def hierarchy(dim):
    """The columns of a dimension from its finest level upwards (All is above the last)."""
    return list(cfg()["hierarchy"].get(dim, [dim]))


def levels(view_dims):
    """The roll-up chain of a view: a list of states, one index per dimension into its hierarchy (len = All).
    The last dimension listed rolls up first, one step at a time, until every dimension is at All."""
    state = [0] * len(view_dims)
    out = [tuple(state)]
    for j in reversed(range(len(view_dims))):
        while state[j] < len(hierarchy(view_dims[j])):
            state[j] += 1
            out.append(tuple(state))
    return out


def level_cols(view_dims, state):
    """[(dimension, column or None)]: the column each dimension is read from at this level (None = All)."""
    out = []
    for d, s in zip(view_dims, state):
        h = hierarchy(d)
        out.append((d, h[s] if s < len(h) else None))
    return out


def level_name(view_dims, state):
    parts = [c for _, c in level_cols(view_dims, state) if c]
    return " x ".join(parts) if parts else "total"


def cut_kind(view, level):
    """(names a claims attribute, is a part of the level above it) for the cells of one level of a view. A cell is a
    part of the level above when that level drops a claims attribute (bench.json 'claims_cut')."""
    vd = cfg()["views"]["list"][view]
    chain, cd = levels(vd), set(claim_dims())
    now = level_cols(vd, chain[level])
    part = False
    if level + 1 < len(chain):
        part = any(d in cd and a and not b for (d, a), (_, b) in zip(now, level_cols(vd, chain[level + 1])))
    return any(c and d in cd for d, c in now), part


def cell_id(view, lvl, market, segment, key):
    return "|".join([view, str(lvl), market, segment] + [str(k) for k in key])


def n_full(cv2):
    """Full-credibility standard (D-3): ceil((z / k)^2) x (1 + CV^2) = 271 x (1 + CV^2)."""
    c = control.load("thresholds")["credibility"]
    z = NormalDist().inv_cdf((1 + c["p"]) / 2)
    return math.ceil((z / c["k"]) ** 2) * (1 + cv2)


def credibility(n, ns, s1, s2):
    """(Z, CV) of a cell from its visits n and the count, sum and sum of squares of its capped visit costs."""
    if n is None or n < 2 or ns < 2 or s1 <= 0:
        return 0.0, None
    mean = s1 / ns
    var = max((s2 - s1 * s1 / ns) / (ns - 1), 0.0)
    cv2 = var / (mean * mean)
    return min(1.0, math.sqrt(n / n_full(cv2))), math.sqrt(cv2)


def badge(z):
    b = control.load("thresholds")["credibility"]["badges"]
    return "High" if z >= b["high_min"] else "Medium" if z >= b["medium_min"] else "Low"


def discloses(cls, cedants, top_share, ly):
    """True when a cell meets a disclosure class (D-4)."""
    c = control.load("disclosure")["classes"][cls]
    return bool(cedants >= c["min_cedants"] and top_share is not None and top_share <= c["max_single_share"]
                and ly >= c["min_life_years"])


def standing(by, cls, claims_cut):
    """(cedants that stand behind a cell, the largest share any one of them has, life-years) for one disclosure class,
    from the cell's per-cedant sums {pool_id: [SUMS + CRED]} (bench.json 'disclosure_basis')."""
    R = cfg()["disclosure_basis"]
    idx = {n: i for i, n in enumerate(SUMS + CRED)}
    need = R["counted_when"]["claims_cut" if claims_cut else "member_cut"]
    n = sum(1 for p in by if all(by[p][idx[b]] > 0 for b in need))
    top = None
    for b in R["share_on"][cls]:
        tot = math.fsum(by[p][idx[b]] for p in sorted(by))
        if tot > 0:
            s = max(by[p][idx[b]] for p in by) / tot
        elif any(by[p][idx[b]] != 0 for p in by):
            s = 1.0                                   # amounts that cancel out: one cedant's reversal could be all of it
        else:
            continue
        top = s if top is None else max(top, s)
    return n, top, math.fsum(by[p][0] for p in sorted(by))


def measure_value(name, sums):
    m = cfg()["measures"][name]
    num, den = sums.get(m["num"]), sums.get(m["den"])
    if num is None or den is None or den <= 0:
        return None
    return num / den * m["times"]


# ---------------------------------------------------------------------------------------------------- preparation
def _prepare(con, base, man):
    """Temp tables ex (member-months) and cl (claim lines with the member's attributes), both with full_use."""
    B = cfg()
    E, S = B["experience"], B["scope"]
    nl = _lit(S["not_linked"])
    mcols = sorted({c for d in member_dims() for c in hierarchy(d)} | set(B["trend"]["mix"]) - {"pool_id"})
    con.execute("CREATE OR REPLACE TEMP TABLE uses (pool_id VARCHAR, full_use BOOLEAN)")
    for p, u in sorted(man["data_use"].items()):
        con.execute("INSERT INTO uses VALUES (?, ?)", [p, u == B["restricted"]["full"]])
    con.execute(f"CREATE OR REPLACE TEMP TABLE e0 AS SELECT * FROM {_pq(base / 'exposure.parquet')}")
    con.execute(f"CREATE OR REPLACE TEMP TABLE c0 AS SELECT * FROM {_pq(base / 'claims.parquet')}")
    con.execute(f"""CREATE OR REPLACE TEMP TABLE ex AS
        SELECT e.pool_id, e.submission_id, e.market, e.segment, e."TPA" AS tpa, e.month, e.mature, coalesce(u.full_use, false) AS full_use,
               {', '.join('e.' + c for c in mcols)}, e.{E['ly']} AS ly, e.{E['premium']} AS premium
        FROM e0 e LEFT JOIN uses u USING (pool_id)""")
    con.execute(f"""CREATE OR REPLACE TEMP TABLE lives AS
        SELECT submission_id, "LifeID", any_value(segment) AS segment, {', '.join(f'any_value({c}) AS {c}' for c in mcols)}
        FROM e0 GROUP BY 1, 2""")
    con.execute("""CREATE OR REPLACE TEMP TABLE seg1 AS
        SELECT submission_id, "TPA" AS tpa, CASE WHEN count(DISTINCT segment) = 1 THEN min(segment) END AS segment
        FROM e0 GROUP BY 1, 2""")
    cap = control.load("thresholds")["large_claim"]["provisional_threshold_aed"]
    cy = ", ".join(B["credibility"]["claimant_year"])
    con.execute(f"""CREATE OR REPLACE TEMP TABLE capf AS
        SELECT {cy}, CASE WHEN sum({E['reported']}) > {cap} THEN {cap} / sum({E['reported']}) ELSE 1.0 END AS f
        FROM c0 WHERE in_experience = 1 AND claimant_token IS NOT NULL GROUP BY ALL""")
    on = " AND ".join(f"k.{c} = c.{c}" for c in B["credibility"]["claimant_year"])
    con.execute(f"""CREATE OR REPLACE TEMP TABLE cl AS
        SELECT c.pool_id, c.submission_id, c.market, coalesce(l.segment, s.segment, {nl}) AS segment, c."TPA" AS tpa,
               l."LifeID" IS NOT NULL AS linked, coalesce(u.full_use, false) AS full_use,
               {', '.join(f'coalesce(l.{c}, {nl}) AS {c}' for c in mcols)},
               c.benefit, c.provider_type, c.icd_chapter, c.provider_id, c.provider_region_group,
               c.incurred_month, c.reported_month, c.mature, coalesce(c.in_experience, 0) = 1 AS in_exp,
               c.{E['amount']} AS amount, c.{E['count']} AS cnt, c.{E['reported']} AS reported, c.{E['observed']} AS obs,
               CASE WHEN c.count_flag = 1 THEN coalesce(c.visit_payer_share, c.reported_amount) END AS sev,
               coalesce(k.f, 1.0) AS capf
        FROM c0 c
        LEFT JOIN lives l ON l.submission_id = c.submission_id AND l."LifeID" = c."LifeID"
        LEFT JOIN seg1 s ON s.submission_id = c.submission_id AND s.tpa = c."TPA"
        LEFT JOIN capf k ON {on}
        LEFT JOIN uses u ON u.pool_id = c.pool_id""")


def _write(con, out, name, columns, rows, snapshot=None):
    """Write rows (tuples) as <name>.parquet in a fixed order. An output table carries its snapshot on every row."""
    import pandas as pd
    df = pd.DataFrame(rows, columns=columns)
    if snapshot:
        df["snapshot_id"] = pd.Series([snapshot] * len(df), dtype="str")
    con.register("w_df", df)
    target = str(out / f"{name}.parquet").replace("'", "''")
    con.execute(f"COPY (SELECT * FROM w_df ORDER BY ALL) TO '{target}' (FORMAT PARQUET, COMPRESSION ZSTD)")
    con.unregister("w_df")
    return len(rows)


def _sig(x, digits=10):
    """A float rounded to significant digits (model and bootstrap results: the same on every machine)."""
    if x is None or not math.isfinite(x):
        return None
    return float(f"{x:.{digits}g}")


# ----------------------------------------------------------------------------------------------------------- cube
def _hier_maps(con):
    """{(finer column, coarser column): {value: parent value}} for every dimension with a middle level."""
    out = {}
    for d in all_dims():
        h = hierarchy(d)
        for a, b in zip(h, h[1:]):
            tabs = ["ex", "cl"] if d in member_dims() else ["cl"]
            q = " UNION ".join(f"SELECT DISTINCT {a}, {b} FROM {t}" for t in tabs)
            m = {}
            for x, y in con.execute(q + " ORDER BY 1, 2").fetchall():
                if m.setdefault(x, y) != y:
                    raise BenchError(f"{a} value {x} has two parents in {b}")
            out[(a, b)] = m
    return out


def _level_cells(con, view_dims, state):
    """Cells of one level of one view: {(market, segment, key): {'by': {pool_id: [ly, premium, reported, amount, count]},
    'n', 'ns', 's1c', 's2c', 's1', 's2'}}."""
    cols = level_cols(view_dims, state)
    md, cd = set(member_dims()), set(claim_dims())
    msel = [(d, c) for d, c in cols if c and d in md]
    csel = [(d, c) for d, c in cols if c and d in cd]
    pf = " AND full_use" if any(d in md for d in view_dims) else ""     # every level of a view by member attribute
    nl = _lit(cfg()["scope"]["not_linked"])
    A = cfg()["all"]
    cells = {}

    def cell(market, segment, key):
        return cells.setdefault((market, segment, key), {"by": {}, "s1": 0.0, "s2": 0.0, "claims_cut": bool(csel)})

    def key_of(vals):
        return tuple(vals.get(d, A) for d in view_dims)

    expo = {}
    sel = "".join(f", {c} AS {d}" for d, c in msel)
    for r in con.execute(f"SELECT market, segment{sel}, pool_id, sum(ly), sum(premium) FROM ex WHERE mature{pf} "
                         f"GROUP BY ALL ORDER BY ALL").fetchall():
        k = (r[0], r[1], key_of(dict(zip([d for d, _ in msel], r[2:2 + len(msel)]))))
        expo.setdefault(k, {})[r[-3]] = (float(r[-2] or 0), float(r[-1] or 0))
    if not csel:
        for (mk, sg, key), by in expo.items():
            c = cell(mk, sg, key)
            for p, (ly, pr) in by.items():
                c["by"][p] = [ly, pr, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0]
    sel = "".join(f", {c} AS {d}" for d, c in msel + csel)
    q = con.execute(f"""SELECT market, segment{sel}, pool_id, sum(reported), sum(amount), sum(cnt), sum(obs), count(sev),
                               sum(sev * capf), sum(sev * capf * sev * capf), sum(sev), sum(sev * sev)
                        FROM cl WHERE mature AND in_exp AND segment <> {nl}{pf} GROUP BY ALL ORDER BY ALL""").fetchall()
    nk = len(msel) + len(csel)
    for r in q:
        vals = dict(zip([d for d, _ in msel + csel], r[2:2 + nk]))
        key = key_of(vals)
        c = cell(r[0], r[1], key)
        p = r[2 + nk]
        mkey = tuple(v if d in md else A for d, v in zip(view_dims, key))
        if p not in c["by"]:
            ly, pr = expo.get((r[0], r[1], mkey), {}).get(p, (0.0, 0.0))
            c["by"][p] = [ly, pr, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0]
        vals9 = [float(x or 0) for x in r[3 + nk:]]
        b = c["by"][p]
        for i, x in enumerate(vals9[:7]):          # reported, amount, count, visits, n, sum and sum of squares (capped)
            b[2 + i] += x
        s1, s2 = vals9[7], vals9[8]
        c["s1"] += s1
        c["s2"] += s2
    if csel:                                   # the life-years of a claims cut are those of its member part, every cedant's
        for (mk, sg, key), c in cells.items():
            mkey = tuple(v if d in md else A for d, v in zip(view_dims, key))
            for p, (ly, pr) in expo.get((mk, sg, mkey), {}).items():
                c["by"].setdefault(p, [ly, pr, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0])
    return cells


def _finish(c):
    """Totals, credibility, disclosure and leave-one-out of one cell (in place)."""
    D = control.load("disclosure")
    for i, s in enumerate(SUMS + ("n", "ns", "s1c", "s2c")):
        c[s] = math.fsum(c["by"][p][i] for p in sorted(c["by"]))
    c["ns"] = int(c["ns"])
    lys = {p: v[0] for p, v in c["by"].items() if v[0] > 0}
    c["cedants"] = len(lys)
    c["top_pool"] = min((p for p in lys if lys[p] == max(lys.values())), default="")
    c["top_share"] = (max(lys.values()) / c["ly"]) if lys and c["ly"] > 0 else None
    c["z"], c["cv"] = credibility(c["n"], c["ns"], c["s1c"], c["s2c"])
    c["ok"] = {cls: discloses(cls, *standing(c["by"], cls, c["claims_cut"])) for cls in sorted(D["classes"])}
    m = cfg()["measures"][cfg()["leave_one_out"]["measure"]]
    i, j = SUMS.index(m["num"]), SUMS.index(m["den"])
    full = c[m["num"]] / c[m["den"]] if c[m["den"]] > 0 else None
    worst, who = None, ""
    if full:
        for p in sorted(c["by"]):
            den = c[m["den"]] - c["by"][p][j]
            if den > 0 and len(c["by"]) > 1:
                ch = abs((c[m["num"]] - c["by"][p][i]) / den / full - 1)
                if worst is None or ch > worst:
                    worst, who = ch, p
    c["loo"], c["loo_pool"] = worst, who


def _publish(cells, order, parent, classes, apart=frozenset()):
    """Published value of every cell and measure, top level first. Three variants: 'internal' (credibility only) and
    one per disclosure class (credibility and the class's rule). pub[cid][variant] = (values, used cell, visible).
    A cell in apart is a part of the level above it (that level drops a claims attribute), not a rate that can be
    compared with it: it shows its own value or nothing (bench.json 'claims_cut')."""
    zmin = control.threshold("G3.3")["z_rollup_below"]
    names = list(cfg()["measures"])
    pub = {}
    for cid in order:                                   # parents come before their children
        c = cells[cid]
        raw = {m: measure_value(m, c) for m in names}
        c["raw"] = raw
        pub[cid] = {}
        for v in ["internal"] + classes:
            ok = True if v == "internal" else c["ok"][v]
            par = pub.get(parent.get(cid), {}).get(v)
            if par is None:                             # the segment total: nothing above it
                pub[cid][v] = (dict(raw), {m: cid for m in names}, ok)
                continue
            vals, used = {}, {}
            own = c["z"] >= zmin and ok
            if cid in apart:
                for m in names:
                    vals[m] = raw[m] if own else None
                    used[m] = cid if own and raw[m] is not None else ""
                pub[cid][v] = (vals, used, par[2] and own)
                continue
            for m in names:
                if own and raw[m] is not None and par[0][m] is not None:
                    vals[m] = c["z"] * raw[m] + (1 - c["z"]) * par[0][m]
                    used[m] = cid
                elif par[0][m] is None and raw[m] is not None and own:
                    vals[m], used[m] = raw[m], cid
                else:
                    vals[m], used[m] = par[0][m], par[1][m]
            pub[cid][v] = (vals, used, par[2])
    return pub


def _intervals(con, view_dims, state, want):
    """90% intervals of the cells in want ({(market, segment, key): cell}) at one level: {key: {measure: (lo, hi, how)}}."""
    import numpy as np
    from scipy.stats import chi2
    I = cfg()["interval"]
    a = (1 - I["level"]) / 2
    zq = NormalDist().inv_cdf(1 - a)
    out = {k: {} for k in want}
    for k, c in want.items():
        n = c["n"]
        if c["ly"] > 0:
            lo = chi2.ppf(a, 2 * n) / 2 if n > 0 else 0.0
            hi = chi2.ppf(1 - a, 2 * n + 2) / 2
            f = (c["count"] / n) if n > 0 else 1.0
            out[k]["frequency_per_1000_ly"] = (_sig(lo * f / c["ly"] * 1000), _sig(hi * f / c["ly"] * 1000), "Poisson")
    boot = {k: c for k, c in want.items() if c["ns"] >= 2 and c["s1"] > 0 and c["raw"]["severity"] is not None}
    for k, c in boot.items():
        if c["ns"] > I["normal_above_n"]:
            mean = c["s1"] / c["ns"]
            se = math.sqrt(max((c["s2"] - c["s1"] ** 2 / c["ns"]) / (c["ns"] - 1), 0.0) / c["ns"])
            sev = c["raw"]["severity"]
            out[k]["severity"] = (_sig(sev * (mean - zq * se) / mean), _sig(sev * (mean + zq * se) / mean), "normal")
    small = {k for k, c in boot.items() if c["ns"] <= I["normal_above_n"]}
    if small:
        cols = level_cols(view_dims, state)
        md = set(member_dims())
        sel = [(d, c) for d, c in cols if c]
        pf = " AND full_use" if any(d in md for d, _ in sel) else ""
        nl = _lit(cfg()["scope"]["not_linked"])
        A = cfg()["all"]
        s = "".join(f", {c} AS {d}" for d, c in sel)
        vals = {}
        for r in con.execute(f"SELECT market, segment{s}, sev FROM cl WHERE mature AND in_exp AND sev IS NOT NULL "
                             f"AND segment <> {nl}{pf} ORDER BY ALL").fetchall():
            d = dict(zip([x for x, _ in sel], r[2:-1]))
            k = (r[0], r[1], tuple(d.get(x, A) for x in view_dims))
            if k in small:
                vals.setdefault(k, []).append(float(r[-1]))
        for k in sorted(small):
            x = np.sort(np.asarray(vals.get(k, []), dtype="float64"))
            if len(x) < 2 or x.mean() <= 0:
                continue
            # seeded by what the cell holds, not by the view it sits in: the same cell gets the same interval everywhere
            sig = repr((k[0], k[1], sorted((c, v) for (_, c), v in zip(cols, k[2]) if c)))
            rng = np.random.default_rng([I["seed"], zlib.crc32(sig.encode("utf-8"))])
            means = x[rng.integers(0, len(x), size=(I["replicates"], len(x)))].mean(axis=1)
            lo, hi = np.quantile(means, [a, 1 - a])
            sev = want[k]["raw"]["severity"]
            out[k]["severity"] = (_sig(sev * float(lo) / float(x.mean())), _sig(sev * float(hi) / float(x.mean())), "bootstrap")
    for k in out:
        if "severity" in out[k]:
            out[k]["cost_per_visit"] = out[k]["severity"]
    return out


def _cube(con, out, progress):
    B, D = cfg(), control.load("disclosure")
    A = B["all"]
    classes = sorted(D["classes"])
    hmap = _hier_maps(con)
    dims = all_dims()
    balance = {}
    cube_rows, bench_rows, ced_rows = [], [], []
    for view, vd in B["views"]["list"].items():
        chain = levels(vd)
        cells, parent, order, apart = {}, {}, [], set()
        per_level = []
        for li, state in enumerate(chain):
            lc = _level_cells(con, vd, state)
            per_level.append(lc)
            for (mk, sg, key), c in lc.items():
                _finish(c)
                c.update(view=view, level=li, market=mk, segment=sg, key=key)
                cells[cell_id(view, li, mk, sg, key)] = c
        for li, state in enumerate(chain[:-1]):
            now, nxt = level_cols(vd, state), level_cols(vd, chain[li + 1])
            part = cut_kind(view, li)[1]
            for (mk, sg, key) in per_level[li]:
                if part:
                    apart.add(cell_id(view, li, mk, sg, key))
                pk = []
                for (d, a), (_, b), v in zip(now, nxt, key):
                    pk.append(v if a == b else A if b is None else hmap[(a, b)][v])
                pid = cell_id(view, li + 1, mk, sg, tuple(pk))
                if pid not in cells:
                    raise BenchError(f"view {view}: a cell of level {li} has no parent at level {li + 1}")
                parent[cell_id(view, li, mk, sg, key)] = pid
        for li in reversed(range(len(chain))):
            order += sorted(cell_id(view, li, mk, sg, key) for (mk, sg, key) in per_level[li])
        pub = _publish(cells, order, parent, classes, apart)
        if view == B["views"]["rating"]:
            rate = B["positioning"]["rate"]
            for (mk, sg, key) in sorted(per_level[0]):
                c, cid = per_level[0][(mk, sg, key)], cell_id(view, 0, mk, sg, key)
                b = balance.setdefault(f"{mk}|{sg}", {"ly": [], "actual": [], "internal": [], "client": [], "whole": True})
                vi, vc = pub[cid]["internal"][0][rate], pub[cid][D["measures"][rate]]
                b["ly"].append(c["ly"])
                b["actual"].append(c[B["measures"][rate]["num"]])
                b["internal"].append(c["ly"] * (vi or 0.0))
                b["client"].append(c["ly"] * (vc[0][rate] or 0.0))
                b["whole"] &= bool(vc[2] and vc[0][rate] is not None) or c["ly"] <= 0
        top = len(chain) - 1
        iv = {}
        for li, state in enumerate(chain):
            want = {}
            for k, c in per_level[li].items():
                cid = cell_id(view, li, k[0], k[1], k[2])
                if pub[cid]["internal"][1]["burning_cost_per_ly"] == cid or li == top:
                    want[k] = c
            for k, v in _intervals(con, vd, state, want).items():
                iv[cell_id(view, li, k[0], k[1], k[2])] = v
        has_benefit = "benefit" in vd
        for cid in sorted(cells):
            c = cells[cid]
            dv = dict(zip(vd, c["key"]))
            dcols = [dv.get(d, A) for d in dims]
            lname = level_name(vd, chain[c["level"]])
            cube_rows.append((cid, view, c["level"], lname, c["market"], c["segment"], *dcols, parent.get(cid, ""),
                              c["ly"], c["premium"], c["reported"], c["amount"], c["count"], c["n"], c["cv"], c["z"],
                              badge(c["z"]), c["cedants"], c["top_share"], c["top_pool"],
                              *[c["ok"][cls] for cls in classes], c["loo"], c["loo_pool"]))
            for p in sorted(c["by"]):
                ced_rows.append((cid, p, *c["by"][p]))
            for m, spec in B["measures"].items():
                if spec.get("needs") and spec["needs"] not in vd:
                    continue
                cls = D["measures"][m]
                pi, pc = pub[cid]["internal"], pub[cid][cls]
                lo, hi, how = iv.get(cid, {}).get(m, (None, None, ""))
                bench_rows.append((cid, view, c["level"], lname, c["market"], c["segment"], *dcols, m, cls, c["raw"][m],
                                   pi[0][m], pi[1][m], bool(pi[1][m]) and pi[1][m] != cid,
                                   pc[0][m], pc[1][m], bool(pc[2] and pc[0][m] is not None), c["z"], badge(c["z"]),
                                   lo, hi, how))
        if progress:
            progress(f"view {view}: {len(cells):,} cells over {len(chain)} levels")
    okc = [f"ok_{cls}" for cls in classes]
    n1 = _write(con, out, "cube", ["cell_id", "view", "level", "level_name", "market", "segment", *dims, "parent_id",
                                   "ly", "premium", "reported", "amount", "count", "visits", "cv", "z", "badge", "cedants",
                                   "top_share", "top_pool_id", *okc, "loo_change", "loo_pool_id"], cube_rows, snapshot=out.name)
    n2 = _write(con, out, "benchmarks", ["cell_id", "view", "level", "level_name", "market", "segment", *dims, "measure",
                                         "class", "own_value", "value", "used_cell_id", "rolled_up", "value_client",
                                         "used_cell_id_client", "client_visible", "z", "badge", "lo", "hi",
                                         "interval_method"], bench_rows, snapshot=out.name)
    n3 = _write(con, out, "cell_cedants", ["cell_id", "pool_id", *SUMS, *CRED], ced_rows, snapshot=out.name)
    bal = {}
    for k, b in sorted(balance.items()):
        act, ei, ec = math.fsum(b["actual"]), math.fsum(b["internal"]), math.fsum(b["client"])
        bal[k] = {"ly": _sig(math.fsum(b["ly"])), "actual": _sig(act), "expected_internal_rates": _sig(ei),
                  "a_e_internal_rates": _sig(act / ei) if ei > 0 else None,
                  "expected_client_rates": _sig(ec) if b["whole"] else None,
                  "a_e_client_rates": _sig(act / ec) if b["whole"] and ec > 0 else None}
    return {"cube": n1, "benchmarks": n2, "cell_cedants": n3}, hmap, bal


def _tieout(con, out):
    """Used and left out, by market and segment: the parts add up to the base tables."""
    import csv
    nl = _lit(cfg()["scope"]["not_linked"])
    rows = []
    for mk, sg, part, ly, pr in con.execute("""
            SELECT market, segment, CASE WHEN mature THEN 'used' ELSE 'left out: immature month' END, sum(ly), sum(premium)
            FROM ex GROUP BY ALL ORDER BY ALL""").fetchall():
        rows.append([mk, sg, part, "exposure", ly, pr, "", "", ""])
    for mk, sg, part, rep, amt, cnt in con.execute(f"""
            SELECT market, segment, CASE WHEN NOT in_exp THEN 'left out: outside experience'
                                         WHEN NOT mature THEN 'left out: immature month'
                                         WHEN segment = {nl} THEN 'left out: no member and no single segment'
                                         ELSE 'used' END, sum(reported), sum(amount), sum(cnt)
            FROM cl GROUP BY ALL ORDER BY ALL""").fetchall():
        rows.append([mk, sg, part, "claims", "", "", rep, amt, cnt])
    with open(out / "tieout.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f, lineterminator="\n")
        w.writerow(["market", "segment", "part", "table", "ly", "premium", "reported", "amount", "count", "snapshot_id"])
        for r in sorted(rows, key=lambda x: (x[0], x[1], x[3], x[2])):
            w.writerow(["" if x is None else repr(float(x)) if isinstance(x, float) else x for x in r] + [out.name])
    return len(rows)


# ---------------------------------------------------------------------------------------------------------- trend
def _independent(X, tol=1e-8):
    """Indices of the columns of X that are not a combination of the columns before them (a level with no row in
    this group, two attributes that always go together). None when the last column, the time term, is one of them."""
    import numpy as np
    keep, basis = [], []
    for j in range(X.shape[1]):
        v = X[:, j].astype("float64")
        norm = float(np.linalg.norm(v))
        for q in basis:
            v = v - float(q @ v) * q
        r = float(np.linalg.norm(v))
        if norm > 0 and r > tol * norm:
            keep.append(j)
            basis.append(v / r)
    return keep if keep and keep[-1] == X.shape[1] - 1 else None


def _fit_trend(df, mix, months, zq):
    """Annual frequency, severity and PMPM trend of one group. df: one row per mix cell and month with ly, cnt, amount
    and midx (month index). Returns (rows, series, seasonality) or a reason it was not estimated."""
    import numpy as np
    import statsmodels.api as sm
    T = cfg()["trend"]
    if len(months) < T["min_months"]:
        return f"not estimated: {len(months)} developed months, {T['min_months']} needed"
    m0 = min(months)
    cols, names = [np.ones(len(df))], ["const"]
    for f in mix:
        lv = sorted(df[f].astype(str).unique())
        for v in lv[1:]:
            cols.append((df[f].astype(str) == v).to_numpy(dtype="float64"))
            names.append(f"{f}={v}")
    moy = (df["midx"] % 12).to_numpy()
    for k in range(1, 12):
        cols.append((moy == k).astype("float64"))
        names.append(f"moy={k}")
    cols.append(((df["midx"] - m0) / 12.0).to_numpy(dtype="float64"))
    names.append("t")
    X = np.column_stack(cols)
    ly, cnt, amt = (df[c].to_numpy(dtype="float64") for c in ("ly", "cnt", "amount"))
    pos = cnt > 0
    if pos.sum() <= X.shape[1] or cnt.sum() <= 0:
        return "not estimated: too few cells with claims"
    kf, ks = _independent(X), _independent(X[pos])
    if kf is None or ks is None:
        return "not estimated: the months do not separate the trend from the season and the mix"
    import warnings
    try:
        with warnings.catch_warnings(), np.errstate(all="ignore"):
            warnings.simplefilter("ignore")
            fr = sm.GLM(cnt, X[:, kf], family=sm.families.Poisson(), exposure=ly).fit(scale="X2")
            sv = sm.GLM(amt[pos] / cnt[pos], X[pos][:, ks], family=sm.families.Gamma(link=sm.families.links.Log()),
                        var_weights=cnt[pos]).fit(scale="X2")
            bf, sf, bs, ss = float(fr.params[-1]), float(fr.bse[-1]), float(sv.params[-1]), float(sv.bse[-1])
    except Exception as e:                      # a model that cannot be fitted is reported, never guessed
        return f"not estimated: the model could not be fitted ({type(e).__name__})"
    if not (fr.converged and sv.converged and all(math.isfinite(x) for x in (bf, sf, bs, ss))):
        return "not estimated: the model did not settle on a trend"
    rd = T["round"]
    rows = []
    for comp, b, s in (("frequency", bf, sf), ("severity", bs, ss), ("pmpm", bf + bs, math.sqrt(sf * sf + ss * ss))):
        rows.append((comp, round(math.exp(b) - 1, rd), round(math.exp(b - zq * s) - 1, rd), round(math.exp(b + zq * s) - 1, rd)))
    par = dict(zip(kf, (float(x) for x in fr.params)))
    first = len(names) - 12                     # the eleven month-of-year terms sit just before the time term
    g = np.asarray([0.0] + [par.get(first + k, 0.0) for k in range(11)], dtype="float64")
    seas = np.exp(g - g.mean())
    mu = np.asarray(fr.fittedvalues, dtype="float64")
    series = []
    for mi in sorted(months):
        w = (df["midx"] == mi).to_numpy()
        if ly[w].sum() > 0:
            series.append((mi, round(float(cnt[w].sum() / ly[w].sum() * 1000), rd), round(float(mu[w].sum() / ly[w].sum() * 1000), rd),
                           round(float(amt[w].sum() / cnt[w].sum()), 2) if cnt[w].sum() > 0 else None))
    return rows, series, [round(float(x), rd) for x in seas]


def _trend(con, out, progress):
    import csv
    import pandas as pd
    T, I = cfg()["trend"], cfg()["interval"]
    zq = NormalDist().inv_cdf(1 - (1 - I["level"]) / 2)
    wmax = control.threshold("G3.6")["trend_interval_width_max_pts"]
    mix = list(T["mix"])
    midx = "(year({d}) * 12 + month({d}) - 1)"
    msel = ", ".join(mix)
    e = con.execute(f"""SELECT market, segment, {midx.format(d='month')} AS midx, {msel}, sum(ly) AS ly FROM ex
                        WHERE mature AND full_use GROUP BY ALL HAVING sum(ly) > 0 ORDER BY ALL""").fetchdf()
    rows, series = [], []
    keys = ["market", "segment", "midx"] + mix
    for by in ["all"] + list(T["by"]):
        g = "'All'" if by == "all" else by
        c = con.execute(f"""SELECT market, segment, {midx.format(d='incurred_month')} AS midx, {msel}, {g} AS grp,
                                   sum(cnt) AS cnt, sum(amount) AS amount FROM cl
                            WHERE mature AND in_exp AND linked AND full_use GROUP BY ALL ORDER BY ALL""").fetchdf()
        for (mk, sg), es in e.groupby(["market", "segment"], sort=True):
            cs = c[(c["market"] == mk) & (c["segment"] == sg)]
            months = sorted(int(x) for x in es["midx"].unique())
            for grp in sorted(cs["grp"].astype(str).unique()):
                d = es.merge(cs[cs["grp"].astype(str) == grp][keys + ["cnt", "amount"]], on=keys, how="left")
                d[["cnt", "amount"]] = d[["cnt", "amount"]].fillna(0.0)
                d = d.sort_values(keys).reset_index(drop=True)
                res = _fit_trend(d, mix, months, zq)
                if isinstance(res, str):
                    for comp in ("frequency", "severity", "pmpm"):
                        rows.append([mk, sg, by, grp, comp, "", "", "", "", len(months), "", res])
                    continue
                for comp, r, lo, hi in res[0]:
                    w = round((hi - lo) * 100, 4)
                    rows.append([mk, sg, by, grp, comp, r, lo, hi, w, len(months), "indicative" if w > wmax else "", "estimated"])
                for mi, act, fit, sev in res[1]:
                    series.append((mk, sg, by, grp, "month", f"{mi // 12:04d}-{mi % 12 + 1:02d}", act, fit, sev))
                for k, s in enumerate(res[2], 1):
                    series.append((mk, sg, by, grp, "month_of_year", f"{k:02d}", s, None, None))
            if progress:
                progress(f"trend by {by}: {mk} / {sg} done")
    with open(out / "trend.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f, lineterminator="\n")
        w.writerow(["market", "segment", "by", "group", "component", "annual_rate", "lo", "hi", "width_pts", "months",
                    "label", "status", "snapshot_id"])
        for r in sorted(rows, key=lambda x: [str(v) for v in x[:5]]):
            w.writerow(list(r) + [out.name])
    n = _write(con, out, "trend_series", ["market", "segment", "by", "group", "kind", "period", "value", "fitted",
                                          "severity"], series, snapshot=out.name)
    return {"trend": len(rows), "trend_series": n}


# ---------------------------------------------------------------------------------------------------- development
def chain_ladder(tri, max_lag):
    """tri: {incurred index: {lag: incremental amount}}, valuation index v given as tri['v'].
    Returns {lag: (numerator, denominator)} of the link ratio lag -> lag + 1, volume-weighted over the months that
    have reached lag + 1."""
    v = tri["v"]
    out = {}
    for d in range(max_lag):
        num = den = 0.0
        for i in sorted(k for k in tri if k != "v"):
            if i + d + 1 > v:
                continue
            inc = tri[i]
            c0 = math.fsum(a for g, a in inc.items() if g <= d)
            num += c0 + inc.get(d + 1, 0.0)
            den += c0
        out[d] = (num, den)
    return out


def completion(links, max_lag):
    """{lag: completion factor} from {lag: (numerator, denominator)}; None where a later link has no data."""
    cf, prod = {max_lag: 1.0}, 1.0
    for d in reversed(range(max_lag)):
        num, den = links.get(d, (0.0, 0.0))
        if prod is None or den <= 0 or num <= 0:
            prod = None
            cf[d] = None
        else:
            prod *= num / den
            cf[d] = 1.0 / prod
    return cf


def _development(con, out, base):
    V = cfg()["development"]
    D = control.load("disclosure")
    cls = D["measures"]["completion_factor"]
    ml, rd, A = V["max_lag"], V["round"], cfg()["all"]
    midx = "(year({d}) * 12 + month({d}) - 1)"
    val = dict(con.execute(f"""SELECT submission_id, max({midx.format(d='month')} + lag) FROM {_pq(base / 'month_maturity.parquet')}
                               GROUP BY 1 ORDER BY 1""").fetchall())
    tris = {}
    for mk, tpa, ben, pid, sub, i, lag, amt in con.execute(f"""
            SELECT market, tpa, benefit, pool_id, submission_id, {midx.format(d='incurred_month')},
                   least(greatest(coalesce({midx.format(d='reported_month')} - {midx.format(d='incurred_month')}, 0), 0), {ml}),
                   sum(reported) FROM cl WHERE in_exp AND incurred_month IS NOT NULL GROUP BY ALL ORDER BY ALL""").fetchall():
        for b in (ben, A):
            t = tris.setdefault((mk, tpa, b), {}).setdefault(pid, {"v": int(val[sub])})
            t.setdefault(int(i), {})
            t[int(i)][int(lag)] = t[int(i)].get(int(lag), 0.0) + float(amt or 0)
    lys = {}
    for mk, tpa, pid, ly in con.execute("SELECT market, tpa, pool_id, sum(ly) FROM ex GROUP BY ALL ORDER BY ALL").fetchall():
        lys[(mk, tpa, pid)] = float(ly or 0)
    rows = []
    for (mk, tpa, ben) in sorted(tris):
        per = {p: chain_ladder(t, ml) for p, t in sorted(tris[(mk, tpa, ben)].items())}
        pooled = {d: (math.fsum(per[p][d][0] for p in per), math.fsum(per[p][d][1] for p in per)) for d in range(ml)}
        pcf = completion(pooled, ml)
        own = {p: completion(per[p], ml) for p in per}
        ly = {p: lys.get((mk, tpa, p), 0.0) for p in per}
        amt = {p: math.fsum(x for i, row in t.items() if i != "v" for x in row.values())
               for p, t in sorted(tris[(mk, tpa, ben)].items())}
        tot, tam = math.fsum(ly.values()), math.fsum(amt.values())
        share = None if tot <= 0 else max(max(ly.values()) / tot, max(amt.values()) / tam if tam > 0 else 0.0)
        vis = discloses(cls, len([p for p in ly if ly[p] > 0 and amt[p] > 0]), share, tot)
        for d in range(ml + 1):
            vals = [own[p][d] for p in sorted(own) if own[p][d] is not None]
            rows.append((mk, tpa, ben, d, None if pcf[d] is None else round(pcf[d], rd), len(vals),
                         round(min(vals), rd) if vals else None, round(max(vals), rd) if vals else None,
                         len(per), share, tot, bool(vis and pcf[d] is not None and len(vals) >= D["classes"][cls]["min_cedants"])))
    return _write(con, out, "development", ["market", "tpa", "benefit", "lag", "completion_factor", "cedants_with_factor",
                                            "internal_lowest_cedant", "internal_highest_cedant", "cedants", "top_share",
                                            "ly", "client_visible"], rows, snapshot=out.name)


# ------------------------------------------------------------------------------------------------- provider index
def _provider_index(con, out):
    V = cfg()["provider_index"]
    nl = _lit(cfg()["scope"]["not_linked"])
    peer, adj = ", ".join(V["peer"]), ", ".join(V["adjust"])
    q = con.execute(f"""
        WITH v AS (SELECT market, segment, provider_id, {peer}, {adj}, pool_id, sum(cnt) AS cnt, sum(amount) AS amount,
                          sum(obs) AS obs, count(sev) AS ns, sum(sev * capf) AS s1, sum(sev * capf * sev * capf) AS s2
                   FROM cl WHERE mature AND in_exp AND segment <> {nl} AND provider_id IS NOT NULL GROUP BY ALL),
        pa AS (SELECT market, segment, {peer}, {adj}, sum(amount) / nullif(sum(cnt), 0) AS avg FROM v GROUP BY ALL),
        j AS (SELECT v.*, pa.avg FROM v JOIN pa USING (market, segment, {peer}, {adj})),
        pc AS (SELECT market, segment, provider_id, {peer}, pool_id, sum(cnt) AS cnt FROM v GROUP BY ALL)
        SELECT j.market, j.segment, j.provider_id, {', '.join('j.' + c for c in V['peer'])}, sum(j.cnt), sum(j.amount),
               sum(j.cnt * j.avg), sum(j.obs), sum(j.ns), sum(j.s1), sum(j.s2),
               (SELECT count(*) FROM pc WHERE pc.market = j.market AND pc.segment = j.segment AND pc.provider_id = j.provider_id
                    AND pc.provider_type IS NOT DISTINCT FROM j.provider_type
                    AND pc.provider_region_group IS NOT DISTINCT FROM j.provider_region_group AND pc.cnt > 0),
               (SELECT max(pc.cnt) FROM pc WHERE pc.market = j.market AND pc.segment = j.segment AND pc.provider_id = j.provider_id
                    AND pc.provider_type IS NOT DISTINCT FROM j.provider_type
                    AND pc.provider_region_group IS NOT DISTINCT FROM j.provider_region_group)
        FROM j GROUP BY ALL ORDER BY ALL""").fetchall()
    rows = []
    for r in q:
        mk, sg, prov, ptype, reg, cnt, amt, exp, obs, ns, s1, s2, ced, top = r
        cnt, amt, exp = float(cnt or 0), float(amt or 0), float(exp or 0)
        z, _ = credibility(float(obs or 0), int(ns or 0), float(s1 or 0), float(s2 or 0))
        rows.append((mk, sg, prov, ptype, reg, cnt, amt / cnt if cnt > 0 else None, exp / cnt if cnt > 0 else None,
                     amt / exp if exp > 0 else None, z, badge(z), int(ced or 0),
                     float(top) / cnt if cnt > 0 and top is not None else None, bool(V["client_visible"])))
    return _write(con, out, "provider_index", ["market", "segment", "provider_id", "provider_type", "provider_region_group",
                                               "visits", "cost_per_visit", "peer_cost_per_visit", "cost_index", "z",
                                               "badge", "cedants", "top_share", "client_visible"], rows, snapshot=out.name)


# ---------------------------------------------------------------------------------------------------------- build
def proposed_rules():
    """The rules of bench.json that are proposed, by name."""
    return sorted(k for k, v in cfg().items() if isinstance(v, dict) and v.get("status") == "proposed")


def build(pool_dir, snapshot_id=None, progress=None):
    """Build the benchmark tables of a snapshot from its base tables. Returns (manifest, folder).
    The base tables must have passed gate G2 for every cedant in them (a signed Flag passes)."""
    pool_dir = Path(pool_dir)
    snap = pool.load_snapshot(pool_dir, snapshot_id)
    base = pool_dir / "base" / snap["snapshot_id"]
    mf = base / "base_manifest.json"
    if not mf.exists():
        raise BenchError(f"snapshot {snap['snapshot_id']} has no base tables yet: build them first")
    man = json.loads(mf.read_text(encoding="utf-8"))
    g2 = man.get("g2")
    if not isinstance(g2, dict) or not man.get("current_submissions"):
        raise BenchError("the base tables did not go through gate G2: build them with the base step")
    open_ = sorted(p for p in man["current_submissions"] if g2.get(p) != "PASS")
    if open_:
        raise BenchError(f"gate G2 is not passed for {', '.join(open_)}: a Flag needs the pool owner's sign-off before "
                         f"the benchmarks read the base tables")
    for f, h in sorted(man["files"].items()):
        if not (base / f).exists() or export.sha256_file(base / f) != h:
            raise BenchError(f"base table {f} changed since it was built")
    if any(r["snapshot_id"] == snap["snapshot_id"] for r in read_register(pool_dir)):
        raise BenchError(f"the benchmarks of snapshot {snap['snapshot_id']} are published: a published version is kept "
                         f"as it is. New data makes a new snapshot; to build this one again (new rules, a correction), "
                         f"withdraw the published version first")
    out = pool_dir / "bench" / snap["snapshot_id"]
    out.mkdir(parents=True, exist_ok=True)
    for f in FILES + ["bench_manifest.json"]:
        (out / f).unlink(missing_ok=True)
    con = K.connect()
    try:
        _prepare(con, base, man)
        rows, hmap, balance = _cube(con, out, progress)
        rows["tieout"] = _tieout(con, out)
        rows.update(_trend(con, out, progress))
        rows["development"] = _development(con, out, base)
        rows["provider_index"] = _provider_index(con, out)
    finally:
        con.close()
    bm = {"snapshot_id": snap["snapshot_id"], "meritai_version": VERSION, "g3": "not run",
          "base_files": man["files"], "data_use": man["data_use"], "cedants": sorted(man["current_submissions"]),
          "control": {n: control.load(n)["version"] for n in CONTROL},
          "seed": cfg()["interval"]["seed"], "rows": rows, "rating_balance": balance,
          "large_claim_cap": {"aed": control.load("thresholds")["large_claim"]["provisional_threshold_aed"],
                              "status": "provisional (D-7: until the large-claim study sets the level)",
                              "used_for": "the spread of visit costs behind each cell's credibility"},
          "hierarchy_maps": {f"{a}>{b}": m for (a, b), m in sorted(hmap.items())}, "files": {f: export.sha256_file(out / f) for f in FILES},
          "proposed_rules_in_use": [f"bench.{r}" for r in proposed_rules()] + man.get("proposed_rules_in_use", []),
          "open_rules": man.get("open_rules", [])}
    (out / "bench_manifest.json").write_text(json.dumps(bm, indent=1, sort_keys=True) + "\n", encoding="utf-8", newline="\n")
    return bm, out


REGISTER = "register.csv"
REGISTER_COLS = ["published", "snapshot_id", "label", "g3", "meritai_version", "manifest_sha256", "withdrawn", "reason"]
CONTROL = ("bench", "disclosure", "thresholds", "pool", "crosswalk", "gates")


def read_register(pool_dir, live=True):
    """Rows of the register of published versions; with live, without the versions that were withdrawn."""
    import csv
    p = Path(pool_dir) / "bench" / REGISTER
    if not p.exists():
        return []
    with open(p, newline="", encoding="utf-8") as f:
        rows = list(csv.DictReader(f))
    return [r for r in rows if not (r.get("withdrawn") or "")] if live else rows


def _write_register(pool_dir, rows):
    import csv
    with open(Path(pool_dir) / "bench" / REGISTER, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=REGISTER_COLS, lineterminator="\n")
        w.writeheader()
        for r in rows:
            w.writerow({k: r.get(k) or "" for k in REGISTER_COLS})


def published(pool_dir, snapshot_id=None):
    """(register row, manifest, folder) of a published version (the last one published when no snapshot is named).
    Raises unless the version is in the register and not withdrawn, its manifest is the one that was published, gate G3
    is passed, no benchmark file and no base table changed, and the rules and the release are the ones it was built with."""
    reg = read_register(pool_dir)
    if snapshot_id is None:
        if not reg:
            raise BenchError("no benchmark version is published yet")
        snapshot_id = reg[-1]["snapshot_id"]
    row = next((r for r in reg if r["snapshot_id"] == snapshot_id), None)
    if row is None:
        raise BenchError(f"the benchmarks of snapshot {snapshot_id} are not published: a client is positioned "
                         f"against a published version only")
    out = Path(pool_dir) / "bench" / snapshot_id
    mf = out / "bench_manifest.json"
    if not mf.exists() or export.sha256_file(mf) != row.get("manifest_sha256"):
        raise BenchError(f"the benchmarks of snapshot {snapshot_id} are not the ones that were published")
    bm = json.loads(mf.read_text(encoding="utf-8"))
    if bm.get("g3") != "PASS":
        raise BenchError(f"gate G3 of snapshot {snapshot_id} is {bm.get('g3')}: nothing reaches a client without it")
    for f, h in sorted(bm["files"].items()):
        if not (out / f).exists() or export.sha256_file(out / f) != h:
            raise BenchError(f"benchmark file {f} changed since it was published")
    base = Path(pool_dir) / "base" / snapshot_id
    for f, h in sorted(bm["base_files"].items()):
        if not (base / f).exists() or export.sha256_file(base / f) != h:
            raise BenchError(f"base table {f} is not the one the published benchmarks were built on")
    now = {n: control.load(n)["version"] for n in CONTROL}
    moved = sorted(n for n in CONTROL if bm["control"].get(n) != now[n]) + (["release"] if bm["meritai_version"] != VERSION else [])
    if moved:
        raise BenchError(f"the published benchmarks of snapshot {snapshot_id} were built with other rules or another "
                         f"release ({', '.join(moved)}): withdraw that version and build and publish it again")
    return row, bm, out


def withdraw(pool_dir, snapshot_id, reason, when=None):
    """Withdraw a published version (SPEC step 9: kept by version): its register row is marked, never deleted, and its
    folder is kept under bench/withdrawn. The snapshot can then be built and published again, under the rules now in
    force. A pack built on the withdrawn version no longer passes gate G7."""
    import datetime as dt
    import shutil
    pool_dir = Path(pool_dir)
    if not str(reason).strip():
        raise BenchError("withdrawing a version needs a reason")
    rows = read_register(pool_dir, live=False)
    hit = [r for r in rows if r["snapshot_id"] == snapshot_id and not (r.get("withdrawn") or "")]
    if not hit:
        raise BenchError(f"the benchmarks of snapshot {snapshot_id} are not published")
    n = len([r for r in rows if r["snapshot_id"] == snapshot_id and (r.get("withdrawn") or "")]) + 1
    src, keep = pool_dir / "bench" / snapshot_id, pool_dir / "bench" / "withdrawn" / f"{snapshot_id}_{n}"
    hit[0]["withdrawn"] = when or dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    hit[0]["reason"] = " ".join(str(reason).split())
    if src.exists():
        keep.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(src), str(keep))
    _write_register(pool_dir, rows)
    return hit[0], keep


def previous(pool_dir, snapshot_id):
    """Folder of the last published version before this one, or None."""
    rows = [r for r in read_register(pool_dir) if r["snapshot_id"] != snapshot_id]
    return Path(pool_dir) / "bench" / rows[-1]["snapshot_id"] if rows else None


def build_gated(pool_dir, snapshot_id=None, signoffs=None, progress=None):
    """Benchmarks with gate G3 in the way. Returns (manifest, folder, GateRun)."""
    from . import gates
    pool_dir = Path(pool_dir)
    bm, out = build(pool_dir, snapshot_id, progress)
    snap = pool.load_snapshot(pool_dir, bm["snapshot_id"])
    ctx = {"pool_dir": pool_dir, "snapshot": snap, "base_dir": pool_dir / "base" / bm["snapshot_id"], "bench_dir": out,
           "previous_dir": previous(pool_dir, bm["snapshot_id"])}
    run = gates.run_gate("G3", ctx, bm["snapshot_id"], signoffs=signoffs or [])
    bm["g3"] = run.outcome
    (out / "bench_manifest.json").write_text(json.dumps(bm, indent=1, sort_keys=True) + "\n", encoding="utf-8", newline="\n")
    gates.write_report([run], out, "G3")
    return bm, out, run


def publish(pool_dir, snapshot_id=None, label="", published=None):
    """Enter a benchmark version in the register (SPEC step 9: kept by version). Only a version whose gate G3 is
    passed, every Flag signed, and whose files are as built can be published."""
    import datetime as dt
    pool_dir = Path(pool_dir)
    snap = pool.load_snapshot(pool_dir, snapshot_id)
    out = pool_dir / "bench" / snap["snapshot_id"]
    mf = out / "bench_manifest.json"
    if not mf.exists():
        raise BenchError(f"snapshot {snap['snapshot_id']} has no benchmarks yet: build them first")
    bm = json.loads(mf.read_text(encoding="utf-8"))
    if bm.get("g3") != "PASS":
        raise BenchError(f"gate G3 is {bm.get('g3')}: only a version that passes, every Flag signed, is published")
    for f, h in sorted(bm["files"].items()):
        if not (out / f).exists() or export.sha256_file(out / f) != h:
            raise BenchError(f"benchmark file {f} changed since it was built")
    if any(r["snapshot_id"] == snap["snapshot_id"] for r in read_register(pool_dir)):
        raise BenchError(f"the benchmarks of snapshot {snap['snapshot_id']} are already published")
    base = pool_dir / "base" / snap["snapshot_id"]
    for f, h in sorted(bm["base_files"].items()):
        if not (base / f).exists() or export.sha256_file(base / f) != h:
            raise BenchError(f"base table {f} changed since the benchmarks were built")
    from . import refresh                         # D-10: where a version is published, the quarter's window decides
    wait, quarter_label = refresh.held(pool_dir, snap["snapshot_id"], label)
    if wait:
        raise BenchError(wait)
    label = quarter_label or label
    row = {"published": published or dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
           "snapshot_id": snap["snapshot_id"], "label": " ".join(str(label).split()), "g3": bm["g3"], "meritai_version": VERSION,
           "manifest_sha256": export.sha256_file(mf), "withdrawn": "", "reason": ""}
    _write_register(pool_dir, read_register(pool_dir, live=False) + [row])
    return row

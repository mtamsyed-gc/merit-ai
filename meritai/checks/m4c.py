"""Gates G4 and G5 for M4 (reserve ranges), built in P6. Called from the checks of g4.py and g5.py when the model
version under the gate is M4's: a triangle has no factor levels, no held-out UW year and no one-way table, so each
check is read for a triangle as spec M4 'acceptance' says (control/models.json), and says so in its result.

Where it can, a check works its figure out again from the triangle cells, the back-test rows or the base tables.
No result carries a data value of a cedant beyond pool IDs, ratios, counts and the pooled figures."""
import json
import math
from pathlib import Path

from .. import VERSION, bench, control, modeldata, models
from .. import contract as K
from ..gates import Result, fail_level
from .g4 import SHOW, TIE, _pq, _tol, num, rows, table_id

M = "M4"
ROUND = 1e-8            # a figure written to ten significant digits against the same figure added up again


def _A(cid):
    return modeldata.spec(M)["acceptance"][cid]


def _name(r):
    return f"{r['market']} / {r['tpa']} / {r['benefit']} / {r['pool_id'] or 'pooled'}"


def _fits(ctx):
    fr = rows(ctx, "m4_fit")
    return [r for r in fr if r["status"] == "fitted"], [r for r in fr if r["status"] != "fitted"]


def _key(r):
    return (r["market"], r["tpa"], r["benefit"], r["level"], r["pool_id"])


# ------------------------------------------------------------------------------------------------------------ G4.1
def g4_1(ctx):
    import numpy as np
    from .. import m4, synth
    cid = "G4.1"
    A = _A(cid)
    rec = json.loads((Path(ctx["model_dir"]) / models.RECOVERY).read_text(encoding="utf-8"))
    why = []
    if rec.get("model") != M or rec.get("spec_version") != modeldata.spec(M)["spec_version"] or rec.get("meritai_version") != VERSION:
        why.append("the report is of another model, spec or release")
    if rec.get("sample", {}).get("plant_version") != modeldata.planted()["plant_version"]:
        why.append("the sample was drawn from another plant file")
    if rec.get("sample", {}).get("life_years") != A["sample_life_years"] or rec.get("sample", {}).get("policyholders") != A["sample_policyholders"]:
        why.append("the sample is not the size the spec names")
    items = rec.get("items") or []
    if why or not items:
        return Result(cid, fail_level(cid), "; ".join(why) if why else "the report lists no planted effect")
    ml = m4.max_lag()
    want = {}
    for tpa, pmf in sorted(synth.load_plant()["reporting"]["report_lag_pmf"].items()):
        p = np.asarray(pmf, dtype=float)
        cdf = np.minimum(np.concatenate([np.cumsum(p / p.sum()), np.ones(max(ml + 1 - len(p), 0))])[:ml + 1], 1.0)
        for k in range(ml + 1):
            want[(tpa, k)] = float(cdf[k])
    fails, seen, worst = [], set(), 0.0
    for it in items:
        if it.get("kind") == "fit":
            fails.append(f"{it.get('group')}: the sample was not fitted ({it.get('note', '')})")
            seen |= {k for k in want if k[0] == it.get("group")}
            continue
        k = (it.get("group"), it.get("lag"))
        f, p = num(it.get("found")), num(it.get("planted"))
        if k not in want:
            fails.append(f"{k[0]}, lag {k[1]}: not a line of the plant file")
            continue
        seen.add(k)
        if f is None or p is None:
            fails.append(f"{k[0]}, lag {k[1]}: no figure")
        elif abs(p - want[k]) > 1e-5:
            fails.append(f"{k[0]}, lag {k[1]}: the planted value in the report ({p}) is not the plant file's ({round(want[k], 6)})")
        elif abs(f - want[k]) * 100 > A["completion_tolerance_pts"]:
            fails.append(f"{k[0]}: share reported by lag {k[1]} planted {want[k]:.2%}, found {f:.2%}")
        else:
            worst = max(worst, abs(f - want[k]) * 100)
    fails += [f"{t}: no line for lag {k}" for t, k in sorted(set(want) - seen)]
    if fails:
        return Result(cid, fail_level(cid), f"{len(fails)} planted reporting share(s) not recovered within "
                                            f"{A['completion_tolerance_pts']:g} point(s) on the synthetic sample: {'; '.join(fails[:SHOW])}",
                      value=len(fails), details=fails)
    return Result(cid, "PASS", f"the planted reporting pattern of {len({k[0] for k in want})} TPAs was recovered at every lag on a "
                               f"synthetic sample of {rec['sample']['life_years']:,} life-years (largest gap {worst:.2f} points, "
                               f"tolerance {A['completion_tolerance_pts']:g})", value=len(want))


# ------------------------------------------------------------------------------------------------------------ G4.2
def _cells(ctx):
    return _pq(Path(ctx["model_dir"]) / models.CELLS[M])


def g4_2(ctx):
    from .. import m4
    cid = "G4.2"
    ok, no = _fits(ctx)
    mn = control.load("thresholds")["model_minimums"][M]["cohorts_per_triangle"]
    ml, ALL = m4.max_lag(), bench.cfg()["all"]
    man = json.loads((Path(ctx["model_dir"]) / models.MANIFEST).read_text(encoding="utf-8"))
    con = K.connect()
    try:
        months = {tuple(r[:5]): r[5] for r in con.execute(
            f"""SELECT market, tpa, benefit, level, pool_id, count(*) FROM
                (SELECT market, tpa, benefit, level, pool_id, month, sum(incremental) AS s FROM {_cells(ctx)} GROUP BY ALL)
                WHERE s > 0 GROUP BY ALL ORDER BY ALL""").fetchall()}
    finally:
        con.close()
    links = {}
    for r in rows(ctx, "m4_development"):
        if r["link_ratio"] != "" and (num(r["link_ratio"]) or 0) > 0 and (num(r["cohorts"]) or 0) >= 1:
            links[_key(r)] = links.get(_key(r), 0) + 1
    fails = []
    for r in ok:
        k = _key(r)
        if months.get(k, 0) < mn:
            fails.append(f"{_name(r)}: {months.get(k, 0)} month(s) with a reported amount in the triangle, {mn} needed")
        if links.get(k, 0) != ml:
            fails.append(f"{_name(r)}: {links.get(k, 0)} of {ml} link ratios observed")
        if man.get("bootstrap") and r["lo"] == "":
            fails.append(f"{_name(r)}: no range ({r['note'] or 'no reason given'})")
        elif r["lo"] != "" and not (num(r["lo"]) <= (num(r["reserve"]) or 0.0) <= num(r["hi"])):
            fails.append(f"{_name(r)}: the reserve {num(r['reserve']) or 0:,.0f} lies outside its own range "
                         f"({num(r['lo']):,.0f} to {num(r['hi']):,.0f})")
    for mk, tpa in sorted({(r["market"], r["tpa"]) for r in ok + no}):
        if not any(r["market"] == mk and r["tpa"] == tpa and r["benefit"] == ALL and r["level"] == m4.POOL for r in ok):
            fails.append(f"{mk} / {tpa}: the pooled triangle of all benefits together was not fitted")
    note = f"; {len(no)} triangle(s) left out under the spec's minimum" if no else ""
    if fails:
        return Result(cid, fail_level(cid), f"{len(fails)} finding(s): {'; '.join(fails[:SHOW])}{note}", value=len(fails), details=fails)
    return Result(cid, "PASS", f"{len(ok)} triangle(s) fitted, each with {mn} or more months that hold an amount and every one of the "
                               f"{ml} link ratios observed" + ("; a range for each, which holds its reserve" if man.get("bootstrap") else "")
                  + note, value=len(ok))


# ------------------------------------------------------------------------------------------------------------ G4.3
def _base_reported(ctx):
    """{(market, tpa, benefit, pool_id): reported amount} from the base tables with this check's own query: lines in
    experience of the runs in full use (the base manifest's data use), with an incurred month not after their run's
    valuation month; every benefit and all together."""
    E, ALL = bench.cfg()["experience"], bench.cfg()["all"]
    base = Path(ctx["base_dir"])
    use = json.loads((base / "base_manifest.json").read_text(encoding="utf-8"))["data_use"]
    full = {p for p, u in use.items() if u == bench.cfg()["restricted"]["full"]}
    mi = "(year({d}) * 12 + month({d}) - 1)".format
    con = K.connect()
    try:
        q = con.execute(f"""
            WITH v AS (SELECT submission_id, max({mi(d='month')} + lag) AS v FROM {_pq(base / 'month_maturity.parquet')} GROUP BY 1)
            SELECT c.market, c."TPA", c.benefit, c.pool_id, sum(c.{E['reported']})
            FROM {_pq(base / 'claims.parquet')} c JOIN v ON v.submission_id = c.submission_id
            WHERE coalesce(c.in_experience, 0) = 1 AND c.incurred_month IS NOT NULL AND {mi(d='c.incurred_month')} <= v.v
            GROUP BY ALL ORDER BY ALL""").fetchall()
    finally:
        con.close()
    out = {}
    for mk, tpa, ben, pid, amt in q:
        if pid not in full:
            continue
        for b in (ben, ALL):
            out[(mk, tpa, b, pid)] = out.get((mk, tpa, b, pid), 0.0) + float(amt or 0)
    return out


def g4_3(ctx):
    from .. import m4
    cid = "G4.3"
    tol = control.threshold(cid)["balance_tolerance"]
    ok, no = _fits(ctx)
    base = _base_reported(ctx)
    con = K.connect()
    try:
        cells = {tuple(r[:5]): float(r[5] or 0) for r in con.execute(
            f"SELECT market, tpa, benefit, level, pool_id, sum(incremental) FROM {_cells(ctx)} GROUP BY ALL ORDER BY ALL").fetchall()}
    finally:
        con.close()
    fails = []
    for (mk, tpa, ben, pid), amt in sorted(base.items()):
        c = cells.get((mk, tpa, ben, m4.CEDANT, pid))
        if c is None:
            if amt > 0:
                fails.append(f"{mk} / {tpa} / {ben} / {pid}: the base tables hold a reported amount and no triangle was written")
        elif not _tol(c, amt, TIE):
            fails.append(f"{mk} / {tpa} / {ben} / {pid}: the triangle holds {c / amt - 1:+.4%} of the base tables' reported amount"
                         if amt else f"{mk} / {tpa} / {ben} / {pid}: a triangle with no amount in the base tables")
    for k in sorted(k for k in cells if k[3] == m4.CEDANT and (k[0], k[1], k[2], k[4]) not in base):
        fails.append(f"{' / '.join(k[:3])} / {k[4]}: a triangle the base tables do not hold")
    allr = ok + no
    for r in [x for x in allr if x["level"] == m4.POOL]:
        k = (r["market"], r["tpa"], r["benefit"])
        mine = cells.get(k + (m4.POOL, ""), 0.0)
        parts = math.fsum(v for kk, v in base.items() if kk[:3] == k)
        vals = {x["valuation"] for x in allr if x["level"] == m4.CEDANT and (x["market"], x["tpa"], x["benefit"]) == k}
        if mine > parts * (1 + TIE) + TIE:
            fails.append(f"{' / '.join(k)}: the pooled triangle holds more than its cedants' triangles")
        elif len(vals) <= 1 and not _tol(mine, parts, TIE):
            fails.append(f"{' / '.join(k)}: the pooled triangle is not the sum of its cedants' triangles")
    res = {}
    for r in rows(ctx, "m4_cohorts"):
        res.setdefault(_key(r), []).append(num(r["reserve"]) or 0.0)
    worst = 0.0
    for r in ok:
        k = _key(r)
        rep, rv, ult = num(r["reported"]), num(r["reserve"]), num(r["ultimate"])
        if rep is None or rv is None or ult is None:
            fails.append(f"{_name(r)}: a figure is missing")
            continue
        if not _tol(rep, cells.get(k, 0.0), ROUND):
            fails.append(f"{_name(r)}: the reported amount of the fit is not the triangle's")
        if not _tol(rep + rv, ult, ROUND):
            fails.append(f"{_name(r)}: reported + reserve is not the ultimate")
        s = math.fsum(res.get(k, []))
        if abs(s - rv) > tol * max(abs(rv), 1.0):
            fails.append(f"{_name(r)}: the months' reserves add up to {s:,.0f}, the triangle's reserve is {rv:,.0f}")
        elif rv:
            worst = max(worst, abs(s / rv - 1))
    if fails:
        return Result(cid, fail_level(cid), f"{len(fails)} finding(s): {'; '.join(fails[:SHOW])}", value=len(fails), details=fails)
    return Result(cid, "PASS", f"the triangles add up to the base tables' reported amount ({len([k for k in cells if k[3] == m4.CEDANT])} "
                               f"cedant triangles, {len([k for k in cells if k[3] == m4.POOL])} pooled); in {len(ok)} fitted triangle(s) "
                               f"the months' reserves add up to the reserve (largest gap {worst:.4%}, tolerance {tol:.1%}) and "
                               f"reported + reserve is the ultimate")


# ------------------------------------------------------------------------------------------------------------ G4.4
def g4_4(ctx):
    from .. import m4
    cid = "G4.4"
    A, ALL = _A(cid), bench.cfg()["all"]
    ok, _no = _fits(ctx)
    tid = table_id(ctx, "m4_development", ["market", "tpa", "benefit", "level", "pool_id", "lag", "completion"]) + \
        table_id(ctx, "m4_fit", ["market", "tpa", "benefit", "level", "pool_id", "status", "reserve", "lo", "hi"])
    comp = {}
    for r in rows(ctx, "m4_development"):
        comp[_key(r) + (r["lag"],)] = num(r["completion"])
    txt = []
    for r in [x for x in ok if x["level"] == m4.POOL and x["benefit"] == ALL][:SHOW]:
        shares = ", ".join(f"{comp.get(_key(r) + (str(k),), float('nan')):.0%} by lag {k}" for k in A["lags"])
        rep, rv = num(r["reported"]) or 0.0, num(r["reserve"]) or 0.0
        rng = f" ({num(r['lo']):,.0f} to {num(r['hi']):,.0f})" if r["lo"] != "" else ""
        txt.append(f"{r['market']} / {r['tpa']}: reported {shares}; reserve {rv:,.0f}{rng}, {rv / rep if rep else 0:.1%} of the reported amount")
    return Result(cid, fail_level(cid), f"the owner reviews the reporting pattern and the reserve with its range of {len(ok)} "
                                        f"triangle(s) (table {tid}); pooled, all benefits: {'; '.join(txt)}", value=tid)


def not_applicable(cid):
    return Result(cid, "PASS", f"not applicable to M4: {_A(cid)['rule'][len('Not applicable: '):]}")


# ------------------------------------------------------------------------------------------------------------ G5
def _bt(ctx, kind):
    return [r for r in rows(ctx, "m4_backtest") if r["kind"] == kind]


def _ratio(a, p):
    return None if a is None or p is None or p <= 0 else a / p


def g5_1(ctx):
    from .. import m4
    cid = "G5.1"
    T, ALL = control.threshold(cid), bench.cfg()["all"]
    bt = [r for r in _bt(ctx, "out_of_time") if r["level"] == m4.POOL and r["benefit"] == ALL]
    acc, fails, seen = {}, [], []
    for r in bt:
        a, p = num(r["actual"]), num(r["predicted"])
        if a is None or p is None:
            fails.append(f"{r['market']} / {r['tpa']}: the triangle as of {r['as_of']} could not be fitted ({r['note'] or 'no figure'})")
            continue
        t = acc.setdefault(r["market"], [0.0, 0.0, 0])
        t[0] += a
        t[1] += p
        t[2] += 1
    for mk, (a, p, n) in sorted(acc.items()):
        ae = _ratio(a, p)
        if ae is None:
            fails.append(f"{mk}: no run-off was predicted")
        elif not (T["ae_min"] <= ae <= T["ae_max"]):
            fails.append(f"{mk}: actual / predicted run-off {ae:.3f} over {n} back-test(s)")
        else:
            seen.append(f"{mk}: {ae:.3f} over {n} back-test(s)")
    if not bt:
        fails.append("no back-test was run on a pooled triangle of all benefits")
    if fails:
        return Result(cid, fail_level(cid), f"{'; '.join(fails[:SHOW])} (band {T['ae_min']} to {T['ae_max']})", value=len(fails), details=fails)
    return Result(cid, "PASS", "actual / predicted run-off of the pooled triangles of all benefits, as of months the fit was cut "
                               f"back to: {'; '.join(seen[:SHOW])}")


def g5_2(ctx):
    from .. import m4
    cid = "G5.2"
    T, ALL = control.threshold(cid), bench.cfg()["all"]
    acc, thin, unfit = {}, 0, 0
    for r in _bt(ctx, "out_of_time"):
        if r["level"] != m4.POOL or r["benefit"] == ALL:
            continue
        a, p, z = num(r["actual"]), num(r["predicted"]), num(r["z"])
        if a is None or p is None:
            unfit += 1
            continue
        if z is None or z < T["z_min"]:
            thin += 1
            continue
        t = acc.setdefault((r["market"], r["tpa"], r["benefit"]), [0.0, 0.0, 0])
        t[0] += a
        t[1] += p
        t[2] += 1
    out = []
    for k, (a, p, n) in sorted(acc.items()):
        ae = _ratio(a, p)
        if ae is None or not (T["ae_min"] <= ae <= T["ae_max"]):
            out.append(f"{' / '.join(k)}: actual / predicted run-off " + ("not available" if ae is None else f"{ae:.3f}") + f" over {n} back-test(s)")
    note = (f"; {thin} back-test(s) below Z {T['z_min']} left out" if thin else "") + (
        f"; {unfit} cut(s) that could not be fitted left out" if unfit else "")
    if out:
        return Result(cid, fail_level(cid), f"{len(out)} of {len(acc)} pooled benefit triangle(s) outside {T['ae_min']} to {T['ae_max']}: "
                                            f"{'; '.join(out[:SHOW])}{note}", value=len(out), details=out)
    if not acc:
        return Result(cid, "PASS", f"no pooled benefit triangle has a back-test with Z of {T['z_min']} or more: nothing to test{note}", value=0)
    return Result(cid, "PASS", f"actual / predicted run-off within {T['ae_min']} to {T['ae_max']} for each of {len(acc)} pooled benefit "
                               f"triangle(s) with Z of {T['z_min']} or more{note}", value=len(acc))


def g5_3(ctx):
    cid = "G5.3"
    ALL = bench.cfg()["all"]
    acc, skipped = {}, 0
    for r in _bt(ctx, "out_of_cedant"):
        if r["benefit"] != ALL:
            continue
        a, p, own, shr = num(r["actual"]), num(r["predicted"]), num(r["predicted_own"]), num(r["predicted_share"])
        if a is None or p is None:
            skipped += 1
            continue
        t = acc.setdefault(r["market"], [0.0, 0.0, 0.0, 0, set(), 0.0, 0, 0])
        t[0] += abs(a - p)
        t[1] += abs(a)
        t[2] += abs(a - own) if own is not None else 0.0
        t[3] += 1
        t[4].add(r["pool_id"])
        t[5] += abs(a - shr) if shr is not None else 0.0
        t[6] += own is not None
        t[7] += shr is not None
    fails, seen = [], []
    for mk, (err, base, own, n, who, shr, n_own, n_shr) in sorted(acc.items()):
        if err > base * (1 + 1e-12):
            fails.append(f"{mk}: error of the run-off predicted from the other cedants {err:,.0f}, against {base:,.0f} with no run-off at all")
        else:
            side = [f"with the cedant's own pattern {own / base:.1%}" if base and n_own == n else "",
                    f"with the other cedants' run-off as one share of the reported amount {shr / base:.1%}" if base and n_shr == n else ""]
            seen.append(f"{mk}: {len(who)} cedant(s) left out in turn, {n} back-test(s): error {err / base if base else 0:.1%} of the "
                        f"actual run-off (for comparison, not part of the rule: {'; '.join(x for x in side if x) or 'no other figure'})")
    if not acc:
        fails.append("no cedant could be left out: no triangle of all benefits has a second cedant" + (
            f" with a link ratio at every lag ({skipped} back-test(s) without a prediction)" if skipped else ""))
    if fails:
        return Result(cid, fail_level(cid), "; ".join(fails[:SHOW]), value=len(fails), details=fails)
    return Result(cid, "PASS", "the run-off of a cedant predicted with the other cedants' link ratios is not worse than taking the "
                               f"reported amount as final: {'; '.join(seen[:SHOW])}"
                  + (f"; {skipped} back-test(s) without a prediction left out" if skipped else ""))


def g5_6(ctx):
    from .. import m4
    cid = "G5.6"
    T, A = control.threshold(cid), _A(cid)
    lvl = modeldata.spec(M)["range"]["level"]
    if abs(lvl - T["interval"]) > 1e-12:
        return Result(cid, fail_level(cid), f"the model's range is at {lvl:.0%}; the gate is written for the {T['interval']:.0%} range")
    n = inside = mack = wrong = nil = bare = 0
    by = {m4.POOL: [0, 0], m4.CEDANT: [0, 0]}
    for r in _bt(ctx, "out_of_time"):
        a, lo, hi = num(r["actual"]), num(r["lo"]), num(r["hi"])
        if a is None or lo is None or hi is None:
            bare += 1
            continue
        hit = lo <= a <= hi
        if lo == 0 and hi == 0:                 # nothing was expected to run off: no range was put to the test
            wrong += r["inside"] != str(hit)
            nil += 1
            continue
        n += 1
        inside += hit
        by[r["level"]][0] += 1
        by[r["level"]][1] += hit
        wrong += r["inside"] != str(hit)
        ml, mh = num(r["mack_lo"]), num(r["mack_hi"])
        mack += ml is not None and mh is not None and ml <= a <= mh
    if wrong:
        return Result(cid, fail_level(cid), f"{wrong} back-test row(s) say 'inside' or 'outside' against their own figures", value=wrong)
    if n < A["min_backtests"]:
        return Result(cid, fail_level(cid), f"{n} back-test(s) with a range: fewer than the {A['min_backtests']} the spec asks before "
                                            f"coverage is judged", value=n)
    cov = inside / n
    split = "; ".join(f"{k}: {v[1]} of {v[0]}" for k, v in sorted(by.items()) if v[0])
    txt = (f"{inside} of {n} past run-offs ({cov:.1%}) fell inside the predicted {lvl:.0%} range ({split}); Mack's range held "
           f"{mack} of them, for information" + (f"; {bare} back-test(s) without a range left out" if bare else "")
           + (f"; {nil} with nothing expected to run off left out" if nil else ""))
    if not (T["coverage_min"] <= cov <= T["coverage_max"]):
        return Result(cid, fail_level(cid), f"{txt}; the band is {T['coverage_min']:.0%} to {T['coverage_max']:.0%}", value=round(cov, 6))
    return Result(cid, "PASS", f"{txt} (band {T['coverage_min']:.0%} to {T['coverage_max']:.0%})", value=round(cov, 6))

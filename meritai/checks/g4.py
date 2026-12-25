"""Gate G4 (Fit, per model, before validation), built in P4 for M1 and M2, in P5 for M3 and in P6 for M4 and M5 (their
readings of each check are in m4c.py and m5c.py). Each check reads the files of one model
version (meritai/models.py) and, where it can, works the figure out again from the fitted cells or the base tables
rather than trusting the column the build wrote.

ctx keys:
  pool_dir    the pool folder
  snapshot    the snapshot (dict)
  base_dir    <pool>/base/<snapshot id>
  model       'M1' to 'M5'
  model_dir   <pool>/models/<snapshot id>/<model>

No result carries a data value of a cedant: only groups, factor levels, pool IDs, ratios and counts."""
import csv
import hashlib
import json
import math
from pathlib import Path

from .. import VERSION, bench, control, modeldata, models
from .. import contract as K
from ..gates import Result, check, fail_level

SHOW = 12
TIE = 1e-9          # cells against the base tables: the same lines added up in another order, nothing more


def rows(ctx, table):
    with open(Path(ctx["model_dir"]) / f"{table}.csv", newline="", encoding="utf-8") as f:
        return [dict(r) for r in csv.DictReader(f)]


def num(x):
    try:
        v = float(x)
    except (TypeError, ValueError):
        return None
    return v if math.isfinite(v) else None


def missing(cid, ctx):
    lack = [k for k in ("pool_dir", "snapshot", "base_dir", "model", "model_dir") if ctx.get(k) is None]
    if lack:
        return Result(cid, "STOP", f"this check runs on a fitted model version; not given: {', '.join(lack)}")
    if ctx["model"] not in models.BUILT:
        return Result(cid, "STOP", f"model {ctx['model']} is not built in this release")
    d = Path(ctx["model_dir"])
    gone = [f for f in models.files(ctx["model"]) + [models.MANIFEST] if not (d / f).exists()]
    if gone:
        return Result(cid, "STOP", f"model file(s) missing: {', '.join(gone)}")
    return None


def manifest(ctx):
    return json.loads((Path(ctx["model_dir"]) / models.MANIFEST).read_text(encoding="utf-8"))


def _pq(path):
    return "read_parquet('" + str(path).replace("'", "''") + "')"


def _seg(r):
    return f"{r['market']} / {r['segment']}"


def _tol(a, b, tol):
    return a is not None and b is not None and abs(a - b) <= tol * max(abs(b), 1.0)


# ------------------------------------------------------------------------------------------------------------ G4.1
@check("G4.1")
def g4_1(ctx):
    cid = "G4.1"
    bad = missing(cid, ctx)
    if bad:
        return bad
    M = ctx["model"]
    if M == "M4":
        from . import m4c
        return m4c.g4_1(ctx)
    if M == "M5":
        from . import m5c
        return m5c.g4_1(ctx)
    A = modeldata.spec(M)["acceptance"]["G4.1"]
    rec = json.loads((Path(ctx["model_dir"]) / models.RECOVERY).read_text(encoding="utf-8"))
    truth = modeldata.planted()
    why = []
    if rec.get("model") != M or rec.get("spec_version") != modeldata.spec(M)["spec_version"] or rec.get("meritai_version") != VERSION:
        why.append("the report is of another model, spec or release")
    if rec.get("sample", {}).get("plant_version") != truth["plant_version"]:
        why.append("the sample was drawn from another plant file")
    if M == "M2" and (rec.get("sample", {}).get("life_years") or 0) < A["min_life_years"]:
        why.append(f"the sample holds fewer than {A['min_life_years']:,} life-years")
    items = rec.get("items") or []
    if why or not items:
        return Result(cid, fail_level(cid), "; ".join(why) if why else "the report lists no planted effect")
    fails, seen = [], set()
    tol = control.threshold("G4.1")["relativity_tolerance"]
    if M == "M3":
        sp = [it for it in items if it.get("kind") == "spread"]
        for it in items:
            if it.get("kind") == "fit":
                fails.append(f"the sample was not fitted ({it.get('note', '')})")
        for it in sp:
            f, p = num(it.get("found")), num(it.get("planted"))
            want = truth["policyholder_spread"]
            if f is None or p is None:
                fails.append("the spread between policyholders: no figure")
            elif abs(p - want) > 1e-5:
                fails.append(f"the planted spread in the report ({p}) is not the plant file's ({want})")
            elif abs(f - want) * 100 > A["spread_tolerance_pts"]:
                fails.append(f"spread between policyholders: planted {want:.2%}, found {f:.2%} (tolerance {A['spread_tolerance_pts']:g} points)")
        if not sp and not fails:
            fails.append("no line for the planted spread between policyholders")
        if (rec.get("sample", {}).get("life_years") or 0) != A["sample_life_years"] or rec.get("sample", {}).get("policyholders") != A["sample_policyholders"]:
            fails.append("the sample is not the size the spec names")
        if fails:
            return Result(cid, fail_level(cid), f"the planted spread between policyholders was not recovered on the synthetic "
                                                f"sample: {'; '.join(fails[:SHOW])}", value=len(fails), details=fails)
        it = sp[0]
        return Result(cid, "PASS", f"the planted spread between policyholders ({truth['policyholder_spread']:.2%}) was found as "
                                   f"{num(it['found']):.2%} on a synthetic sample of {rec['sample']['life_years']:,} life-years "
                                   f"(tolerance {A['spread_tolerance_pts']:g} points)", value=1)
    for it in items:
        kind, g = it.get("kind"), it.get("group")
        name = f"{g}: {it.get('what')}"
        f, p = num(it.get("found")), num(it.get("planted"))
        if kind == "fit":
            fails.append(f"{name} ({it.get('note', '')})")
            continue
        if it.get("basis") == "not compared":
            if M == "M2" and models.m2.JOIN not in str(it.get("level")) + str(it.get("base")):
                fails.append(f"{name}: not compared although no level was merged")
            seen.add((g, kind, it.get("part") or it.get("component") or it.get("month"), it.get("factor"), it.get("level")))
            continue
        if f is None or p is None:
            fails.append(f"{name}: no figure")
            continue
        if M == "M1":
            want = truth[f"{it['component']}_pa"] if kind == "trend" else truth["seasonality"][int(it["month"]) - 1]
            ok = abs(f - want) * 100 <= A["trend_tolerance_pts"] if kind == "trend" else abs(f / want - 1) <= A["season_tolerance"]
            seen.add((g, kind, it.get("component") or it.get("month"), None, None))
        else:
            tv = truth["relativities"].get(g, {}).get(it.get("part"), {}).get(it.get("factor"), {})
            want = tv.get(it.get("level"), 1.0) / tv.get(it.get("base"), 1.0)
            ok = abs(f / want - 1) <= tol
            if not ok and (num(it.get("share")) or 0) < A["min_share"]:
                lo, hi = num(it.get("lo")), num(it.get("hi"))
                ok = lo is not None and hi is not None and lo <= want <= hi
            seen.add((g, kind, it.get("part"), it.get("factor"), it.get("level")))
        if abs(p - want) > 1e-5:
            fails.append(f"{name}: the planted value in the report ({p}) is not the plant file's ({round(want, 6)})")
        elif not ok:
            fails.append(f"{name}: planted {round(want, 4)}, found {round(f, 4)}")
    # every planted effect has its line
    if M == "M1":
        groups = sorted({it.get("group") for it in items})
        for g in groups:
            for comp in ("frequency", "severity"):
                if (g, "trend", comp, None, None) not in seen and not any(i.get("group") == g and i.get("kind") == "fit" for i in items):
                    fails.append(f"{g}: no line for the {comp} trend")
        if models.m1.ALL not in groups:
            fails.append("no line for all benefits together")
    else:
        for b, parts in sorted(truth["relativities"].items()):
            for part, facs in sorted(parts.items()):
                for fac, lv in sorted(facs.items()):
                    got = {s[4] for s in seen if s[0] == b and s[2] == part and s[3] == fac}
                    if not got and not any(i.get("group") == b and i.get("kind") == "fit" for i in items):
                        fails.append(f"{b}: no line for the planted {part} effect of {fac}")
    n = len([i for i in items if i.get("basis") not in ("not compared", "fitted")])
    if fails:
        return Result(cid, fail_level(cid), f"{len(fails)} planted effect(s) not recovered within the spec tolerance on the "
                                            f"synthetic sample: {'; '.join(fails[:SHOW])}", value=len(fails), details=fails)
    return Result(cid, "PASS", f"all {n} planted effects recovered within the spec tolerance on a synthetic sample of "
                               f"{rec['sample']['life_years']:,} life-years", value=n)


# ------------------------------------------------------------------------------------------------------------ G4.2
def fitted(ctx):
    """(fit rows that are fitted, fit rows that are not) of the model."""
    fr = rows(ctx, models.FIT[ctx["model"]])
    return [r for r in fr if r["status"] == "fitted"], [r for r in fr if r["status"] != "fitted"]


def _name(ctx, r):
    if ctx["model"] == "M3":
        return _seg(r)
    return f"{_seg(r)} / {r['group'] if ctx['model'] == 'M1' else r['benefit']}"


def nothing_fitted(cid, ctx):
    ok, no = fitted(ctx)
    if ok:
        return None
    why = "; ".join(sorted({r["status"] for r in no})[:3]) or "no segment in the base tables"
    return Result(cid, "STOP", f"no model was fitted ({why})")


@check("G4.2")
def g4_2(ctx):
    cid = "G4.2"
    bad = missing(cid, ctx) or nothing_fitted(cid, ctx)
    if bad:
        return bad
    if ctx["model"] == "M4":
        from . import m4c
        return m4c.g4_2(ctx)
    if ctx["model"] == "M5":
        from . import m5c
        return m5c.g4_2(ctx)
    ok, no = fitted(ctx)
    if ctx["model"] == "M3":
        mn = modeldata.spec("M3")["acceptance"][cid]["min_policyholders"]
        fails = [f"{_seg(r)}: {r['status'][12:]}" for r in no]
        for r in ok:
            k, n = num(r["k"]), num(r["policyholders_in_k"]) or 0
            if k is None or k <= 0:
                fails.append(f"{_seg(r)}: no K")
            elif n < mn:
                fails.append(f"{_seg(r)}: K rests on {n:,.0f} policyholder(s), {mn} needed")
        if fails:
            return Result(cid, fail_level(cid), f"{len(fails)} finding(s): {'; '.join(fails[:SHOW])}", value=len(fails), details=fails)
        return Result(cid, "PASS", "a variance between policyholders was found: " + "; ".join(
            f"{_seg(r)}: K = {num(r['k']):,.0f} life-years from {num(r['policyholders_in_k']):,.0f} policyholders" for r in ok[:SHOW]), value=len(ok))
    fails = [f"{_name(ctx, r)}: did not converge" for r in ok if r["converged"] != "True"]
    fails += [f"{_name(ctx, r)}: {r['status'][12:]}" for r in no if r["converged"] == "False"]
    no = [r for r in no if r["converged"] != "False"]
    if ctx["model"] == "M1":
        fails += [f"{_name(ctx, r)}: {r['months_of_year']} of 12 months of the year in the data" for r in ok
                  if r["months_of_year"] != "12"]
        if not any(r["group"] == models.m1.ALL for r in ok):
            fails.append("the model for all benefits together was not fitted")
    else:
        mn = control.threshold("G4.2")["level_exposure_min_share"]
        share = {}
        for r in rows(ctx, "m2_relativities"):
            if r["part"] in models.m2.PARTS and r["group"]:
                k = (_seg(r), r["benefit"], r["part"], r["factor"], r["group"])
                share[k] = share.get(k, 0.0) + (num(r["exposure_share"]) or 0.0)
        # a level the owner keeps apart (spec M2 thin_levels kept_apart: newborns) is not held to the share
        fails += [f"{k[0]} / {k[1]}: {k[2]} level '{k[4]}' of {k[3]} holds {v:.2%} of exposure" for k, v in sorted(share.items())
                  if v < mn - 1e-9 and k[4] not in models.m2.kept_apart(k[3])]
        apart = sorted({f"{k[3]} {k[4]}" for k, v in share.items() if v < mn - 1e-9 and k[4] in models.m2.kept_apart(k[3])})
    note = f"; left out under the spec's minimum: {'; '.join(_name(ctx, r) + ' (' + r['status'][12:] + ')' for r in no[:SHOW])}" if no else ""
    if fails:
        return Result(cid, fail_level(cid), f"{len(fails)} finding(s): {'; '.join(fails[:SHOW])}{note}", value=len(fails), details=fails)
    return Result(cid, "PASS", f"{len(ok)} model(s) converged, " + ("every month of the year present" if ctx["model"] == "M1"
                               else f"every level at {control.threshold('G4.2')['level_exposure_min_share']:.0%} of exposure or more"
                               + (f" (kept apart by the owner's decision and under it: {', '.join(apart)})" if apart else "")) + note,
                  value=len(ok))


# ------------------------------------------------------------------------------------------------------------ G4.3
def _base_totals(ctx, capped):
    """{market: (visits, cost)} of the claim lines a model may use, worked out from the base tables with this check's
    own query: full-use runs, in experience, mature months, linked to a member."""
    B = bench.cfg()
    E = B["experience"]
    base = Path(ctx["base_dir"])
    man = json.loads((base / "base_manifest.json").read_text(encoding="utf-8"))
    full = [p for p, u in sorted(man["data_use"].items()) if u == B["restricted"]["full"]]
    cap = control.load("thresholds")["large_claim"]["provisional_threshold_aed"]
    cy = B["credibility"]["claimant_year"]
    con = K.connect()
    try:
        con.execute("CREATE TEMP TABLE fu (pool_id VARCHAR)")
        for p in full:
            con.execute("INSERT INTO fu VALUES (?)", [p])
        amt = f"c.{E['amount']}"
        if capped:
            amt = f"""c.{E['amount']} * coalesce((SELECT CASE WHEN sum(k.{E['reported']}) > {cap} THEN {cap} / sum(k.{E['reported']}) ELSE 1.0 END
                      FROM {_pq(base / 'claims.parquet')} k WHERE k.in_experience = 1 AND c.claimant_token IS NOT NULL
                        AND {' AND '.join(f'k.{x} = c.{x}' for x in cy)}), 1.0)"""
        q = con.execute(f"""SELECT c.market, c.benefit, sum(c.{E['count']}), sum({amt})
                            FROM {_pq(base / 'claims.parquet')} c
                            WHERE c.in_experience = 1 AND c.mature AND c.pool_id IN (SELECT pool_id FROM fu)
                              AND EXISTS (SELECT 1 FROM {_pq(base / 'exposure.parquet')} e
                                          WHERE e.submission_id = c.submission_id AND e."LifeID" = c."LifeID")
                            GROUP BY 1, 2 ORDER BY 1, 2""").fetchall()
    finally:
        con.close()
    return q


@check("G4.3")
def g4_3(ctx):
    cid = "G4.3"
    bad = missing(cid, ctx) or nothing_fitted(cid, ctx)
    if bad:
        return bad
    if ctx["model"] == "M4":
        from . import m4c
        return m4c.g4_3(ctx)
    if ctx["model"] == "M5":
        from . import m5c
        return m5c.g4_3(ctx)
    M = ctx["model"]
    tol = control.threshold("G4.3")["balance_tolerance"]
    ok, _no = fitted(ctx)
    cells = _pq(Path(ctx["model_dir"]) / models.CELLS[M])
    fails, worst = [], 0.0
    con = K.connect()
    try:
        if M == "M3":
            got = {(r[0], r[1], r[2]): r[3:] for r in con.execute(
                f"SELECT market, segment, benefit, sum(expected), sum(capped) FROM {cells} GROUP BY ALL").fetchall()}
            bases = rows(ctx, "m3_bases")
            for r in bases:
                c = got.get((r["market"], r["segment"], r["benefit"]))
                if c is None:
                    fails.append(f"{_seg(r)} / {r['benefit']}: no policyholder-years")
                    continue
                if not _tol(c[0], c[1], tol):
                    fails.append(f"{_seg(r)} / {r['benefit']}: the pool expectation is {c[0] / c[1] - 1:+.3%} from the capped developed cost"
                                 if c[1] else f"{_seg(r)} / {r['benefit']}: no cost")
                elif c[1]:
                    worst = max(worst, abs(c[0] / c[1] - 1))
                if not _tol(num(r["actual"]), c[1], 1e-9):
                    fails.append(f"{_seg(r)} / {r['benefit']}: the table of base rates and the policyholder-years disagree")
            base = {(mk, b): a or 0.0 for mk, b, _n, a in _base_totals(ctx, True)}
            for mk, b in sorted({(r["market"], r["benefit"]) for r in bases}):
                have = math.fsum(v[1] for k, v in got.items() if k[0] == mk and k[2] == b)
                lost = math.fsum(num(x["claims_without_exposure_row"]) or 0.0 for x in bases if x["market"] == mk and x["benefit"] == b)
                if not _tol(have + lost, base.get((mk, b), 0.0), TIE):
                    fails.append(f"{mk} / {b}: the policyholder-years hold {have + lost:,.0f} of capped cost, the base tables {base.get((mk, b), 0.0):,.0f}")
            stale = models.reads_changed(ctx["pool_dir"], manifest(ctx))
            if stale:
                fails.append(f"the tables of {', '.join(stale)} are not the ones M3 was read from: fit M3 again")
            if not manifest(ctx).get("reads"):
                fails.append("the manifest does not say which M1 and M2 the model was read from")
        elif M == "M1":
            got = {(r[0], r[1], r[2]): r[3:] for r in con.execute(
                f"SELECT market, segment, \"group\", sum(cnt), sum(fitted_visits), sum(amount), sum(fitted_cost) FROM {cells} GROUP BY ALL").fetchall()}
            for r in ok:
                c = got.get((r["market"], r["segment"], r["group"]))
                if c is None:
                    fails.append(f"{_name(ctx, r)}: no fitted cells")
                    continue
                if not _tol(c[1], c[0], tol):
                    fails.append(f"{_name(ctx, r)}: fitted visits are {c[1] / c[0] - 1:+.3%} from actual" if c[0] else f"{_name(ctx, r)}: no visits")
                if not _tol(num(r["actual_visits"]), c[0], 1e-9) or not _tol(num(r["fitted_cost"]), c[3], 1e-9):
                    fails.append(f"{_name(ctx, r)}: the fit table and the fitted cells disagree")
                if c[2]:
                    worst = max(worst, abs(c[3] / c[2] - 1))
            tot = {}
            for (mk, _sg, g), c in got.items():
                if g == models.m1.ALL:
                    tot[mk] = tot.get(mk, 0.0) + c[0]
            lost = {}
            for r in rows(ctx, "m1_fit"):
                if r["group"] == models.m1.ALL:
                    lost[r["market"]] = lost.get(r["market"], 0.0) + (num(r["visits_without_exposure_cell"]) or 0.0)
            base = {}
            for mk, _b, n, _a in _base_totals(ctx, False):
                base[mk] = base.get(mk, 0.0) + (n or 0.0)
            unfit = {r["market"] for r in _no if r["group"] == models.m1.ALL}
            for mk, n in sorted(base.items()):          # cells + the visits the fit table says had no exposure cell
                have = tot.get(mk, 0.0) + lost.get(mk, 0.0)
                if mk not in unfit and not _tol(have, n, TIE):
                    fails.append(f"{mk}: the fitted cells hold {have:,.1f} visits, the base tables {n:,.1f}")
        else:
            band = modeldata.spec("M2")["balance"]
            got = {(r[0], r[1], r[2]): r[3:] for r in con.execute(
                f"SELECT market, segment, benefit, sum(cnt), sum(fitted_visits), sum(capped), sum(fitted_cost) FROM {cells} GROUP BY ALL").fetchall()}
            for r in ok:
                c = got.get((r["market"], r["segment"], r["benefit"]))
                if c is None:
                    fails.append(f"{_name(ctx, r)}: no fitted cells")
                    continue
                if not _tol(c[1], c[0], tol):
                    fails.append(f"{_name(ctx, r)}: fitted visits are {c[1] / c[0] - 1:+.3%} from actual")
                if not _tol(c[3], c[2], tol):
                    fails.append(f"{_name(ctx, r)}: fitted cost is {c[3] / c[2] - 1:+.3%} from actual after the balancing factor")
                bf, raw = num(r["balance_factor"]), num(r["fitted_cost_unbalanced"])
                if bf is None or raw is None or not _tol(raw * bf, c[2], 1e-6):
                    fails.append(f"{_name(ctx, r)}: the recorded balancing factor does not bring the fitted cost to actual")
                elif not (band["factor_min"] <= bf <= band["factor_max"]):
                    fails.append(f"{_name(ctx, r)}: balancing factor {bf:.4f} is outside {band['factor_min']} to {band['factor_max']}")
                else:
                    worst = max(worst, abs(bf - 1))
            base = {}
            for mk, b, _n, a in _base_totals(ctx, True):
                if b not in modeldata.spec("M2")["by"]["exclude"]:
                    base[(mk, b)] = a or 0.0
            for r in ok:
                have = math.fsum(v[2] for k, v in got.items() if k[0] == r["market"] and k[2] == r["benefit"])
                lost = math.fsum(num(x["claims_without_exposure_row"]) or 0.0 for x in ok
                                 if x["market"] == r["market"] and x["benefit"] == r["benefit"])
                want = base.get((r["market"], r["benefit"]), 0.0)
                if not _tol(have + lost, want, TIE):
                    fails.append(f"{r['market']} / {r['benefit']}: the fitted cells hold {have + lost:,.0f} of capped cost, the base tables {want:,.0f}")
    finally:
        con.close()
    fails = sorted(set(fails))
    if fails:
        return Result(cid, fail_level(cid), f"{len(fails)} finding(s): {'; '.join(fails[:SHOW])}", value=len(fails), details=fails)
    if M == "M3":
        rd = manifest(ctx)["reads"]
        return Result(cid, "PASS", f"the pool expectation equals the capped developed cost in every benefit group (largest gap "
                                   f"{worst:.4%}), the policyholder-years tie to the base tables, and the tables read are those of "
                                   f"{' and '.join(v['model_version'] for _k, v in sorted(rd.items()))}", value=round(worst, 6))
    if M == "M1":
        return Result(cid, "PASS", f"fitted visits equal actual in all {len(ok)} model(s) and tie to the base tables; the severity "
                                   f"models' fitted cost is within {worst:.2%} of actual (not a stop: the projection starts "
                                   f"from actual cost)", value=round(worst, 6))
    return Result(cid, "PASS", f"fitted visits and balanced cost equal actual in all {len(ok)} model(s) and tie to the base tables; "
                               f"the largest balancing factor is {worst:.3%} from 1", value=round(worst, 6))


# ------------------------------------------------------------------------------------------------------------ G4.4
def table_id(ctx, table, cols):
    """A short fingerprint of what the owner reviews, so that a sign-off holds for these figures only."""
    raw = json.dumps([[r.get(c, "") for c in cols] for r in rows(ctx, table)], sort_keys=True)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:10]


@check("G4.4")
def g4_4(ctx):
    cid = "G4.4"
    bad = missing(cid, ctx) or nothing_fitted(cid, ctx)
    if bad:
        return bad
    if ctx["model"] == "M4":
        from . import m4c
        return m4c.g4_4(ctx)
    if ctx["model"] == "M5":
        from . import m5c
        return m5c.g4_4(ctx)
    if ctx["model"] == "M3":
        ok, _no = fitted(ctx)
        sizes = modeldata.spec("M3")["acceptance"][cid]["sizes_ly"]
        tid = table_id(ctx, "m3_fit", ["market", "segment", "status", "k", "spread"])
        txt = "; ".join(f"{_seg(r)}: K = {num(r['k']):,.0f} life-years, so Z is " + ", ".join(
            f"{models.m3.z_of(s, num(r['k'])):.2f} at {s:,}" for s in sizes) + " life-years" for r in ok[:SHOW])
        return Result(cid, fail_level(cid), f"the owner reviews K and the credibility it gives (table {tid}): {txt}", value=tid)
    if ctx["model"] == "M1":
        tid = table_id(ctx, "m1_trend", ["market", "segment", "group", "component", "annual_rate"]) + \
            table_id(ctx, "m1_season", ["market", "segment", "group", "month_of_year", "factor"])
        neg = [f"{_seg(r)} / {r['group']}: {r['component']} trend {float(r['annual_rate']):+.1%}" for r in rows(ctx, "m1_trend")
               if (num(r["annual_rate"]) or 0) < 0]
        return Result(cid, fail_level(cid), f"the owner reviews the sign of each trend and the seasonal pattern (table {tid}); "
                                            f"{len(neg)} trend(s) are negative" + (f": {'; '.join(neg[:SHOW])}" if neg else ""),
                      value=tid, details=neg)
    tid = table_id(ctx, "m2_relativities", ["market", "segment", "benefit", "part", "factor", "level", "group", "relativity", "status"])
    n = len([r for r in rows(ctx, "m2_relativities") if r["part"] == "cost" and r["status"] == "fitted"])
    return Result(cid, fail_level(cid), f"the owner reviews sign and shape of {n} cost relativities and the groupings behind them "
                                        f"(table {tid}); unordered factors are not grouped automatically", value=tid)


# ------------------------------------------------------------------------------------------------------------ G4.5
@check("G4.5")
def g4_5(ctx):
    cid = "G4.5"
    bad = missing(cid, ctx) or nothing_fitted(cid, ctx)
    if bad:
        return bad
    if ctx["model"] == "M4":
        from . import m4c
        return m4c.not_applicable(cid)
    if ctx["model"] == "M5":
        from . import m5c
        return m5c.not_applicable(cid)
    if ctx["model"] == "M3":
        return Result(cid, "PASS", "not applicable to M3 (it has no one-way table): the relativities it uses are M2's, checked there")
    if ctx["model"] == "M1":
        t = [r for r in rows(ctx, "m1_trend") if r["component"] == "pmpm" and r["group"] == models.m1.ALL]
        txt = "; ".join(f"{_seg(r)}: mix-fixed {float(r['annual_rate']):+.1%}, raw {float(r['raw_rate']):+.1%}" for r in t if num(r["raw_rate"]) is not None)
        return Result(cid, "PASS", f"not applicable to M1 (it has no one-way table); for information, the trend in cost per member: {txt}")
    mx = control.threshold("G4.5")["one_way_gap_max"]
    gaps = []
    for r in rows(ctx, "m2_relativities"):
        rel, ow = num(r["relativity"]), num(r["one_way"])
        if r["part"] == "cost" and rel and ow and abs(rel / ow - 1) > mx:
            gaps.append(f"{_seg(r)} / {r['benefit']}: {r['factor']} = {r['level']} is {rel:.3f} in the model, {ow:.3f} one-way ({rel / ow - 1:+.0%})")
    if gaps:
        return Result(cid, fail_level(cid), f"{len(gaps)} relativities are more than {mx:.0%} from their one-way value and need a "
                                            f"written reason (list {hashlib.sha256(json.dumps(gaps).encode('utf-8')).hexdigest()[:10]}): "
                                            f"{'; '.join(gaps[:SHOW])}", value=len(gaps), details=gaps)
    return Result(cid, "PASS", f"every relativity is within {mx:.0%} of its one-way value")


# ------------------------------------------------------------------------------------------------------------ G4.6
@check("G4.6")
def g4_6(ctx):
    cid = "G4.6"
    bad = missing(cid, ctx) or nothing_fitted(cid, ctx)
    if bad:
        return bad
    if ctx["model"] == "M4":
        from . import m4c
        return m4c.not_applicable(cid)
    if ctx["model"] == "M5":
        from . import m5c
        return m5c.g4_6(ctx)
    wide = []
    if ctx["model"] == "M3":
        mx = control.threshold("G4.6")["interval_width_max_share"]
        ok, _no = fitted(ctx)
        seen = []
        for r in ok:
            z, lo, hi = num(r["z_at_median"]), num(r["z_at_median_lo"]), num(r["z_at_median_hi"])
            if lo is None or hi is None or not z:
                wide.append(f"{_seg(r)}: no bootstrap interval for K")
            elif (hi - lo) / z >= mx:
                wide.append(f"{_seg(r)}: Z at the median size is {z:.3f} ({lo:.3f} to {hi:.3f})")
            else:
                seen.append(f"{_seg(r)}: Z at the median size {z:.3f} ({lo:.3f} to {hi:.3f}); K {num(r['k']):,.0f} ({num(r['k_lo']):,.0f} to {num(r['k_hi']):,.0f})")
        if wide:
            return Result(cid, fail_level(cid), f"the 90% bootstrap interval of Z at the median policyholder's size is {mx:.0%} of Z or "
                                                f"more, or there is none: {'; '.join(wide[:SHOW])}", value=len(wide), details=wide)
        return Result(cid, "PASS", f"the 90% bootstrap interval of Z at the median size is narrower than {mx:.0%} of Z: {'; '.join(seen[:SHOW])}")
    if ctx["model"] == "M1":
        mx = control.load("thresholds")["trend"]["governed_default_after_M1"]["interval_width_max_pts"]
        t = [r for r in rows(ctx, "m1_trend") if r["component"] == "pmpm"]
        wide = [f"{_seg(r)} / {r['group']}: " + ("no interval" if num(r["width_pts"]) is None else f"{num(r['width_pts']):.1f} points")
                for r in t if r["group"] == models.m1.ALL and (num(r["width_pts"]) is None or num(r["width_pts"]) >= mx)]
        if not any(r["group"] == models.m1.ALL for r in t):
            wide.append("no trend for all benefits together")
        if wide:
            return Result(cid, fail_level(cid), f"the 90% interval of the annual trend in cost per member is {mx:g} points wide or "
                                                f"more: {'; '.join(wide[:SHOW])}", value=len(wide), details=wide)
        return Result(cid, "PASS", f"the 90% interval of the annual trend in cost per member is narrower than {mx:g} points in every segment")
    mx = control.threshold("G4.6")["interval_width_max_share"]
    none = 0
    for r in rows(ctx, "m2_relativities"):
        if r["part"] != "cost" or r["status"] != "fitted":       # the reference level and a factor neither model kept
            continue
        rel, lo, hi = num(r["relativity"]), num(r["lo"]), num(r["hi"])
        if lo is None or hi is None or not rel:
            none += 1
            wide.append(f"{_seg(r)} / {r['benefit']}: {r['factor']} = {r['level']} has no interval")
        elif (hi - lo) / rel >= mx:
            wide.append(f"{_seg(r)} / {r['benefit']}: {r['factor']} = {r['level']} {rel:.3f} ({lo:.3f} to {hi:.3f})")
    if wide:
        return Result(cid, fail_level(cid), f"{len(wide)} relativities have a 90% bootstrap interval of {mx:.0%} of the estimate or "
                                            f"more, or none ({none}): group the level or explain (list "
                                            f"{hashlib.sha256(json.dumps(wide).encode('utf-8')).hexdigest()[:10]}): {'; '.join(wide[:SHOW])}",
                      value=len(wide), details=wide)
    return Result(cid, "PASS", f"every relativity has a 90% bootstrap interval narrower than {mx:.0%} of the estimate")

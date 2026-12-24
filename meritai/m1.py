"""M1, trend and projection (SPEC Stream 4, model ladder; spec control/models.json M1).

For one market segment and one group (all benefits, or one benefit group): the annual trend of frequency and of
severity with the mix held fixed, the month-of-year pattern, the projection of cost per member per month to a target
period, and the two holdouts of Stream 5. Everything is returned as rows; meritai/models.py writes the files."""
import math
from statistics import NormalDist

from . import bench, control, glm
from .glm import sig
from .modeldata import spec

ALL = "All"


def _z():
    return NormalDist().inv_cdf(1 - (1 - spec()["common"]["interval_level"]) / 2)


def month_name(midx):
    return f"{int(midx) // 12:04d}-{int(midx) % 12 + 1:02d}"


def cells(e, c, benefit=None):
    """One row per mix cell and month with ly, cnt, amount (uncapped: D-7 caps after the trend) and the visit sums
    behind Z. Returns (cells, (cost, visits) of claim cells that found no exposure cell)."""
    mix = list(spec("M1")["method"]["mix"])
    k = mix + ["midx", "uwy"]
    ee = e.groupby(k, sort=True, as_index=False)["ly"].sum()
    cc = c if benefit is None else c[c["benefit"] == benefit]
    v = ["cnt", "amount", "sv_n", "sv_1", "sv_2"]
    cc = cc.groupby(k, sort=True, as_index=False)[v].sum()
    d = ee.merge(cc, on=k, how="left")
    d[v] = d[v].fillna(0.0)
    lost = (math.fsum(cc["amount"]) - math.fsum(d["amount"]), math.fsum(cc["cnt"]) - math.fsum(d["cnt"]))
    d["moy"] = (d["midx"] % 12 + 1).map(lambda m: f"{int(m):02d}")
    return d.sort_values(k).reset_index(drop=True), lost


def _fit(d, m0, with_mix=True, reported=False):
    mix = list(spec("M1")["method"]["mix"]) if with_mix else []
    d = d.copy()
    d["t"] = (d["midx"] - m0) / 12.0
    D = glm.Design.of(d, mix + ["moy"], numeric=["t"])
    f = glm.fit(D, d, quasi=True, reported=reported)
    if f.ok:
        j = D.names.index("t")
        if j not in f.frequency.kept or j not in f.severity.kept:
            f.reason = "the months do not separate the trend from the season and the mix"
    return f, d


def _rates(f):
    j = f.design.names.index("t")
    z = _z()
    bf, sf, bs, ss = float(f.frequency.params[j]), f.frequency.se(j), float(f.severity.params[j]), f.severity.se(j)
    out = {}
    for comp, b, s in (("frequency", bf, sf), ("severity", bs, ss), ("pmpm", bf + bs, math.hypot(sf, ss))):
        out[comp] = (math.exp(b) - 1, math.exp(b - z * s) - 1, math.exp(b + z * s) - 1, b, s)
    return out


def _season(f):
    import numpy as np
    D = f.design
    g, nil = np.zeros(12), np.zeros(12, dtype=bool)
    for m in range(1, 13):
        nm = f"moy={m:02d}"
        if nm in D.names:
            g[m - 1] = float(f.frequency.params[D.names.index(nm)])
            nil[m - 1] = D.names.index(nm) in f.frequency.nil
    # a month of the year with no visit at all (common.estimator.no_visits) stays nil and is kept out of the centre
    e = np.exp(g - g[~nil].mean())
    return [0.0 if nil[i] else float(e[i]) for i in range(12)]


def _pmpm(d):
    ly = float(d["ly"].sum())
    return float(d["amount"].sum()) / (ly * 12.0) if ly > 0 else None


def _mean_month(d):
    ly = d["ly"].to_numpy(dtype="float64")
    return float(((d["midx"].to_numpy(dtype="float64") + 0.5) * ly).sum() / ly.sum())


def fit_group(e, c, group, target=None, holdouts=True):
    """Everything M1 produces for one segment and group. e, c: the segment's cells (modeldata.frames); target:
    (first month index, number of months) of the projection, or None when the caller gives none.
    Returns a dict of row lists keyed trend, season, fit, projection, holdout, coefficients, cells."""
    S = spec("M1")
    need = control.load("thresholds")["model_minimums"]["M1"]["developed_months"]
    rd = spec()["common"]["round"]
    cd = spec()["common"]["coefficient_decimals"]
    out = {k: [] for k in ("trend", "season", "fit", "projection", "holdout", "coefficients")}
    out["cells"] = []
    d, lost = cells(e, c, None if group == ALL else group)
    months = sorted(int(x) for x in d["midx"].unique())
    moys = sorted(d["moy"].unique())
    base = {"months": len(months), "months_of_year": len(moys), "claims_without_exposure_cell": sig(lost[0]),
            "visits_without_exposure_cell": sig(lost[1])}
    if len(months) < need:
        out["fit"].append({**base, "status": f"not fitted: {len(months)} developed months, {need} needed (D-3)"})
        return out
    m0 = months[0]
    f, d = _fit(d, m0, reported=True)
    if not f.ok:
        out["fit"].append({**base, "status": f"not fitted: {f.reason}", "converged": False})
        return out
    raw, _ = _fit(d, m0, with_mix=False)
    rates = _rates(f)
    rr = _rates(raw) if raw.ok else {}
    for comp, (r, lo, hi, _b, _s) in rates.items():
        out["trend"].append({"component": comp, "annual_rate": round(r, rd), "lo": round(lo, rd), "hi": round(hi, rd),
                             "width_pts": round((hi - lo) * 100, 4), "raw_rate": round(rr[comp][0], rd) if rr else None,
                             "months": len(months)})
    seas = _season(f)
    for m, s in enumerate(seas, 1):
        out["season"].append({"month_of_year": f"{m:02d}", "factor": round(s, rd)})
    n_hat, s_hat, _ = glm.predict(f, d)
    out["fit"].append({**base, "status": "fitted", "converged": f.frequency.converged and f.severity.converged,
                       "actual_visits": sig(float(d["cnt"].sum())), "fitted_visits": sig(float(n_hat.sum())),
                       "actual_cost": sig(float(d["amount"].sum())), "fitted_cost": sig(float((n_hat * s_hat).sum())),
                       "scale_frequency": sig(f.frequency.scale), "scale_severity": sig(f.severity.scale),
                       "estimator_check": "; ".join(f.notes)})
    for part, q in (("frequency", f.frequency), ("severity", f.severity)):
        for j, nm in enumerate(f.design.names):
            out["coefficients"].append({"model": part, "term": nm, "estimate": round(float(q.params[j]), cd),
                                        "se": round(q.se(j), cd), "kept": j in q.kept})
    dd = d.drop(columns=["moy"]).copy()
    dd["fitted_visits"] = [sig(float(v)) for v in n_hat]                         # rounded: the same on every machine
    dd["fitted_cost"] = [sig(float(v)) for v in n_hat * s_hat]
    out["cells"] = dd
    out["projection"] = _project(d, f, rates, seas, months, target, rd)
    if holdouts:
        out["holdout"] = _out_of_time(d, need, rd) + _out_of_cedant(d, need, rd)
    return out


def _project(d, f, rates, seas, months, target, rd):
    P = spec("M1")["projection"]
    z = _z()
    bm = months[-P["base_months"]:]
    b = d[d["midx"].isin(bm)]
    n = float(b["cnt"].sum())
    pm = _pmpm(b)
    if target is None or pm is None or n <= 0:
        return []
    t0, tn = int(target[0]), int(target[1])
    years = ((t0 + tn / 2.0) - _mean_month(b)) / 12.0
    _r, _lo, _hi, beta, se = rates["pmpm"]
    lyb = b.groupby("midx")["ly"].sum()
    sb = math.fsum(seas[int(m) % 12] * float(w) for m, w in lyb.items()) / float(lyb.sum())
    st = math.fsum(seas[(t0 + k) % 12] for k in range(tn)) / tn
    sf = 1.0 if (tn % 12 == 0 and len(bm) % 12 == 0) else st / sb
    se_log = math.sqrt((years * se) ** 2 + f.frequency.scale / n + f.severity.scale / n)
    mid = pm * math.exp(beta * years) * sf
    return [{"base_from": month_name(bm[0]), "base_to": month_name(bm[-1]), "base_pmpm": round(pm, 4), "base_visits": sig(n),
             "target_from": month_name(t0), "target_months": tn, "years": round(years, rd),
             "annual_rate": round(math.exp(beta) - 1, rd), "season_factor": round(sf, rd),
             "projected_pmpm": round(mid, 4), "lo": round(mid * math.exp(-z * se_log), 4),
             "hi": round(mid * math.exp(z * se_log), 4)}]


def _z_cred(t):
    z, _cv = bench.credibility(float(t["cnt"].sum()), float(t["sv_n"].sum()), float(t["sv_1"].sum()), float(t["sv_2"].sum()))
    return round(z, 6)


def _out_of_time(d, need, rd):
    """Fit on UW years up to E - 1, predict the developed months of UW year E (Stream 5 step 1)."""
    S = spec("M1")
    years = sorted(int(x) for x in d["uwy"].unique())
    row = {"kind": "out_of_time", "subject": str(years[-1]) if years else ""}
    if len(years) < 2:
        return [{**row, "note": "not run: one UW year only"}]
    E = years[-1]
    tr, te = d[d["uwy"] < E], d[d["uwy"] == E]
    tm = sorted(int(x) for x in tr["midx"].unique())
    if len(tm) < need:
        return [{**row, "note": f"not run: {len(tm)} developed months before UW year {E}, {need} needed"}]
    f, tr = _fit(tr, tm[0])
    if not f.ok:
        return [{**row, "note": f"not run: {f.reason}"}]
    te = te.copy()
    te["t"] = (te["midx"] - tm[0]) / 12.0
    n, s, unseen = glm.predict(f, te)
    last = tm[-S["projection"]["base_months"]:]
    t_star = (sum(last) / len(last) + 0.5 - tm[0]) / 12.0            # the middle of the last training year
    n0, s0, _ = glm.predict(f, te, {"t": t_star})
    tt = te["t"].to_numpy(dtype="float64")
    base0 = n0 * s0                                                   # the season stays: only the trend is frozen
    dflt = control.load("thresholds")["trend"]["pricing_default_pa"]
    exp_d = base0 * (1 + dflt) ** (tt + 0.5 / 12.0 - t_star)
    act = float(te["amount"].sum())
    return [{**row, "ly": sig(float(te["ly"].sum())), "visits": sig(float(te["cnt"].sum())), "actual": sig(act),
             "expected": sig(float((n * s).sum())), "expected_no_trend": sig(float(base0.sum())),
             "expected_default": sig(float(exp_d.sum())), "z": _z_cred(te),
             "unseen_ly": sig(float(te["ly"].to_numpy()[unseen].sum())), "note": ""}]


def _out_of_cedant(d, need, rd):
    """Leave each cedant out, fit on the rest, predict its latest 12 developed months from its previous 12 moved at
    the trend fitted without it (spec M1 out_of_cedant)."""
    S = spec("M1")
    nb = S["projection"]["base_months"]
    rows = []
    for p in sorted(d["pool_id"].unique()):
        own = d[d["pool_id"] == p]
        om = sorted(int(x) for x in own["midx"].unique())
        row = {"kind": "out_of_cedant", "subject": p}
        if len(om) < 2 * nb:
            rows.append({**row, "note": f"not scored: {len(om)} developed months, {2 * nb} needed"})
            continue
        rest = d[d["pool_id"] != p]
        rm = sorted(int(x) for x in rest["midx"].unique())
        if len(rm) < need or rest["pool_id"].nunique() < 1:
            rows.append({**row, "note": "not scored: too few months without it"})
            continue
        f, _ = _fit(rest, rm[0])
        if not f.ok:
            rows.append({**row, "note": f"not scored: {f.reason}"})
            continue
        a, b = own[own["midx"].isin(om[-nb:])], own[own["midx"].isin(om[-2 * nb:-nb])]
        pa, pb = _pmpm(a), _pmpm(b)
        if not pa or not pb:
            rows.append({**row, "note": "not scored: a year with no cost"})
            continue
        beta = _rates(f)["pmpm"][3]
        yrs = (_mean_month(a) - _mean_month(b)) / 12.0
        ly = float(a["ly"].sum())
        rows.append({**row, "ly": sig(ly), "visits": sig(float(a["cnt"].sum())), "actual": sig(pa * ly * 12),
                     "expected": sig(pb * math.exp(beta * yrs) * ly * 12), "expected_no_trend": sig(pb * ly * 12),
                     "expected_default": sig(pb * (1 + control.load("thresholds")["trend"]["pricing_default_pa"]) ** yrs * ly * 12),
                     "z": _z_cred(a), "note": ""})
    return rows

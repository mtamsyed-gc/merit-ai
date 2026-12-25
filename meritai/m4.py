"""M4, reserve ranges (SPEC Stream 4 model ladder: "Over-dispersed Poisson bootstrap and Mack on triangles, pooled and
per client. How uncertain is the IBNR?").

A triangle is a table of incremental amounts by cohort (incurred month) and reporting lag 0 .. max lag, with the cells
past the valuation month unknown. Both methods rest on the volume-weighted chain ladder the benchmark step uses
(bench.chain_ladder); a cohort is taken as complete at the last lag.

  chain_ladder   link ratios, completion and the expected run-off of each cohort
  mack           Mack (1993): the standard error of each cohort's reserve and of their total, distribution-free
  odp_bootstrap  England and Verrall (1999, 2002): residuals of the over-dispersed Poisson fit resampled, the triangle
                 refitted, process error drawn; a recorded seed (D-8: written in-house)

Where the published method leaves a choice (spec M4 method 'choices'): a fitted amount below zero (a link ratio below
1) keeps its residual, scaled by the square root of its absolute value, and its process error is drawn on the absolute
value and takes the sign; a cell the fit gives nothing (a month with nothing reported) carries no residual and is not
counted in the scale; a cell the fit meets exactly by construction is not resampled.

The estimators are held to published reference values in tests/test_m4.py (the Taylor and Ashe triangle).
Random numbers: only integers (which residual goes where) and uniforms are drawn; the process error is the Gamma
quantile of a uniform, so no draw depends on a rejection step that the last bit of a float could turn."""
import hashlib
import math
from pathlib import Path

POOL, CEDANT = "pool", "cedant"
HEAD = ["market", "tpa", "benefit", "level", "pool_id"]


def cumulate(inc, known):
    """Cumulative amounts along each cohort, NaN where the cell is not known."""
    import numpy as np
    c = np.where(known, inc, 0.0).cumsum(axis=1)
    return np.where(known, c, np.nan)


def last_known(known):
    """Per cohort, the last lag that is known (-1 when none). known must be a run from lag 0 without gaps."""
    import numpy as np
    n = known.sum(axis=1)
    if not bool((known == (np.arange(known.shape[1])[None, :] < n[:, None])).all()):
        raise ValueError("a cohort's known cells must run from lag 0 without a gap")
    return n - 1


def chain_ladder(inc, known):
    """Volume-weighted chain ladder on an incremental triangle (cohorts x lags). Returns a dict:
    f[k]          link ratio lag k -> k + 1 (NaN where no cohort has reached k + 1 or the volume is not positive)
    n[k]          cohorts in that ratio
    latest[i]     cumulative amount at the cohort's last known lag
    ultimate[i]   latest x the later link ratios
    reserve[i]    ultimate - latest (0 for a cohort that has reached the last lag)
    completion[k] share of the ultimate reported by lag k"""
    import numpy as np
    C = cumulate(inc, known)
    I, J = C.shape
    d = last_known(known)
    f, n = np.full(J - 1, np.nan), np.zeros(J - 1, dtype=int)
    num, dens = np.zeros(J - 1), np.zeros(J - 1)
    for k in range(J - 1):
        use = known[:, k + 1]
        n[k] = int(use.sum())
        den = float(C[use, k].sum())
        if n[k]:
            num[k], dens[k] = float(C[use, k + 1].sum()), den
        if n[k] and den > 0:
            f[k] = float(C[use, k + 1].sum()) / den
    tail = np.ones(J)                                  # product of the link ratios from lag k to the last lag
    for k in reversed(range(J - 1)):
        tail[k] = tail[k + 1] * f[k]
    latest = np.array([C[i, d[i]] if d[i] >= 0 else 0.0 for i in range(I)])
    ult = np.array([latest[i] * tail[d[i]] if d[i] >= 0 else np.nan for i in range(I)])
    return {"f": f, "n": n, "latest": latest, "ultimate": ult, "reserve": ult - latest, "completion": 1.0 / tail, "d": d, "C": C,
            "num": num, "den": dens}


def mack(inc, known):
    """Mack's standard errors. Returns chain_ladder's dict plus sigma2[k], se[i] (per cohort) and se_total.
    sigma2 of a link with one cohort follows Mack's rule: min(s4 / s3 squared ratio, s3, s4) of the two links before."""
    import numpy as np
    cl = chain_ladder(inc, known)
    C, f, d = cl["C"], cl["f"], cl["d"]
    I, J = C.shape
    s2 = np.full(J - 1, np.nan)
    for k in range(J - 1):
        use = known[:, k + 1] & (C[:, k] > 0)
        m = int(use.sum())
        if m >= 2 and math.isfinite(f[k]):
            s2[k] = float((C[use, k] * (C[use, k + 1] / C[use, k] - f[k]) ** 2).sum()) / (m - 1)
    for k in range(J - 1):
        if not math.isfinite(s2[k]) and k >= 2 and math.isfinite(s2[k - 1]) and math.isfinite(s2[k - 2]):
            a, b = s2[k - 1], s2[k - 2]
            s2[k] = min(a * a / b, a, b) if b > 0 else 0.0
    # the full square: known cells as they are, the rest by the link ratios
    full = C.copy()
    for i in range(I):
        for k in range(max(d[i], 0), J - 1):
            if d[i] >= 0:
                full[i, k + 1] = full[i, k] * f[k]
    colsum = np.array([float(C[known[:, k + 1], k].sum()) for k in range(J - 1)])
    se = np.zeros(I)
    for i in range(I):
        if d[i] < 0 or d[i] >= J - 1:
            continue
        t = 0.0
        for k in range(d[i], J - 1):
            if f[k] > 0 and math.isfinite(s2[k]) and full[i, k] > 0 and colsum[k] > 0:
                t += s2[k] / (f[k] * f[k]) * (1.0 / full[i, k] + 1.0 / colsum[k])
        se[i] = math.sqrt(max(full[i, J - 1] ** 2 * t, 0.0))
    tot = float((se ** 2).sum())
    open_ = [i for i in range(I) if 0 <= d[i] < J - 1]
    for i in open_:
        # covariance with every cohort that is less developed (Mack 1993, the total's formula)
        rest = float(sum(full[j, J - 1] for j in open_ if d[j] < d[i]))
        if rest <= 0:
            continue
        t = 0.0
        for k in range(d[i], J - 1):
            if f[k] > 0 and math.isfinite(s2[k]) and colsum[k] > 0:
                t += 2.0 * s2[k] / (f[k] * f[k]) / colsum[k]
        tot += full[i, J - 1] * rest * t
    return {**cl, "sigma2": s2, "se": se, "se_total": math.sqrt(max(tot, 0.0))}


def odp_fit(inc, known):
    """The over-dispersed Poisson fit of the triangle, which is the chain ladder (Renshaw and Verrall): fitted
    incremental amounts on the known cells (back from each cohort's latest cumulative amount), Pearson residuals
    (x - m) / sqrt(|m|), the scale (sum of squared residuals over cells less parameters) and the residuals adjusted for
    the degrees of freedom. Cells and parameters are counted where the fit gives an amount: a month with nothing
    reported adds neither a cell nor a level. 'exact' marks the cells the fit meets by construction (a cohort with one
    cell, a lag one cohort has reached): their residual is nil and they are not resampled."""
    import numpy as np
    cl = chain_ladder(inc, known)
    f, d = cl["f"], cl["d"]
    I, J = known.shape
    fc = np.full((I, J), np.nan)
    for i in range(I):
        if d[i] < 0:
            continue
        fc[i, d[i]] = cl["latest"][i]
        for k in reversed(range(d[i])):
            fc[i, k] = fc[i, k + 1] / f[k]
    m = np.full((I, J), np.nan)
    m[:, 0] = fc[:, 0]
    m[:, 1:] = fc[:, 1:] - fc[:, :-1]
    ok = known & np.isfinite(m) & (m != 0)
    live = ok.any(axis=1)                                               # cohorts the fit gives an amount
    exact = ok & ((d == 0)[:, None] | ((known & live[:, None]).sum(axis=0) == 1)[None, :])
    r = np.zeros((I, J))
    r[ok] = (inc[ok] - m[ok]) / np.sqrt(np.abs(m[ok]))
    r[exact] = 0.0
    cells = int(ok.sum())
    params = int(live.sum()) + int(np.isfinite(f).sum())               # one level per cohort, one per link ratio
    dof = cells - params
    phi = float((r[ok] ** 2).sum()) / dof if dof > 0 else float("nan")
    adj = r * math.sqrt(cells / dof) if dof > 0 else r
    return {**cl, "fitted": m, "residuals": r, "adjusted": adj, "phi": phi, "cells": cells, "parameters": params, "usable": ok,
            "exact": exact}


def odp_bootstrap(inc, known, resamples, seed, level=0.9):
    """Bootstrap of the reserve. Each resample: adjusted residuals placed at random on the known cells, a pseudo
    triangle built from them, the chain ladder fitted again, every future cell forecast, and its process error drawn
    from a Gamma with that mean and variance scale x mean (the Gamma quantile of a uniform; a forecast below zero is
    drawn on its absolute value and takes the sign). Returns the fit plus
    sims (resamples x cohorts, the simulated reserves), total (resamples), and mean, sd, lo, hi of the total."""
    import numpy as np
    from scipy import stats
    fit = odp_fit(inc, known)
    I, J = known.shape
    d = fit["d"]
    m, ok = fit["fitted"], fit["usable"]
    pool = fit["adjusted"][ok & ~fit["exact"]]                          # a cell the fit meets by construction is not resampled
    out = {**fit, "resamples": int(resamples), "seed": int(seed)}
    if not math.isfinite(fit["phi"]) or len(pool) < 2 or not bool((d < J - 1).any()):
        z = np.zeros((int(resamples), I))
        return {**out, "sims": z, "total": z.sum(axis=1), "mean": 0.0, "sd": 0.0, "lo": 0.0, "hi": 0.0, "resamples_used": 0,
                "note": "nothing to develop" if not bool((d < J - 1).any()) else "too few cells for a residual"}
    rng = np.random.default_rng(int(seed))
    B = int(resamples)
    pick = rng.integers(0, len(pool), size=(B, int(ok.sum())))         # which residual goes on which cell
    u = rng.random((B, I, J))                                           # one uniform per future cell, for the process error
    x = np.zeros((B, I, J))
    x[:, ok] = m[ok][None, :] + pool[pick] * np.sqrt(np.abs(m[ok]))[None, :]
    C = np.where(known[None, :, :], x, 0.0).cumsum(axis=2)
    fb = np.full((B, J - 1), np.nan)
    for k in range(J - 1):
        use = known[:, k + 1]
        if use.any():
            den = C[:, use, k].sum(axis=1)
            with np.errstate(all="ignore"):
                fb[:, k] = np.where(den > 0, C[:, use, k + 1].sum(axis=1) / np.where(den > 0, den, 1.0), np.nan)
    good = np.isfinite(fb[:, np.isfinite(fit["f"])]).all(axis=1)      # a pseudo triangle with no volume gives no draw
    mean = np.zeros((B, I, J))
    for i in range(I):
        if d[i] < 0 or d[i] >= J - 1:
            continue
        c0 = C[:, i, d[i]]
        for k in range(d[i], J - 1):
            c1 = c0 * np.where(np.isfinite(fb[:, k]), fb[:, k], 1.0)
            mean[:, i, k + 1] = c1 - c0
            c0 = c1
    nz = mean != 0
    draw = mean.copy()                                                  # below zero: drawn on the absolute value, with the sign
    draw[nz] = np.sign(mean[nz]) * stats.gamma.ppf(u[nz], np.abs(mean[nz]) / fit["phi"], scale=fit["phi"])
    sims = draw.sum(axis=2)[good]                                       # a draw with no volume is left out, not counted as nil
    out["resamples_used"] = int(good.sum())
    total = sims.sum(axis=1)
    if len(total) < 2:
        return {**out, "sims": sims, "total": total, "mean": 0.0, "sd": 0.0, "lo": 0.0, "hi": 0.0,
                "note": "no resample with a volume at every lag"}
    lo, hi = np.percentile(total, [(1 - level) / 2 * 100, (1 + level) / 2 * 100])
    return {**out, "sims": sims, "total": total, "mean": float(total.mean()), "sd": float(total.std(ddof=1)),
            "lo": float(lo), "hi": float(hi), "note": ""}


# ------------------------------------------------------------------------------------------------------ the model
def _S():
    from . import modeldata
    return modeldata.spec("M4")


def max_lag():
    from . import bench
    return int(bench.cfg()["development"]["max_lag"])


def month_name(m):
    return f"{int(m) // 12:04d}-{int(m) % 12 + 1:02d}"


def seed_of(*parts):
    """The seed of one triangle as of one month, from the spec's seed and the triangle's name: what is drawn for a
    triangle does not depend on which other triangles are fitted beside it."""
    s = "|".join(str(p) for p in (_S()["bootstrap"]["seed"],) + tuple(parts))
    return int(hashlib.sha256(s.encode("utf-8")).hexdigest()[:12], 16)


def read(con, base, full=None):
    """Every triangle of a snapshot's base tables, at the grain of the benchmark's development step (bench._development):
    reported amount of the claim lines in experience by market, TPA and benefit (and all benefits together), per cedant,
    by incurred month and reporting lag. The lag is kept as it is (not cut at the last lag), so that the triangle as
    of an earlier month is exactly what was known then. Returns (triangles, counts of odd lines):
    {(market, tpa, benefit): {pool_id: {"v": valuation month, "cells": {(month, lag): [amount, lines, sum of squares]}}}}.
    A line incurred after its run's valuation month is left out; one reported after it is counted in that month; one
    with no reporting month, or one before its incurred month, is counted at lag 0 (as the benchmark step does).
    full: the pool IDs in full use (spec M4 triangles: a restricted run enters no triangle); None takes every cedant."""
    from . import bench
    E, A = bench.cfg()["experience"], bench.cfg()["all"]
    mi = "(year({d}) * 12 + month({d}) - 1)".format

    def pq(n):
        return "read_parquet('" + str(Path(base) / f"{n}.parquet").replace("'", "''") + "')"
    val = {sub: int(v) for sub, v in con.execute(
        f"SELECT submission_id, max({mi(d='month')} + lag) FROM {pq('month_maturity')} GROUP BY 1 ORDER BY 1").fetchall()}
    tris, odd = {}, {"no_valuation": 0, "after_valuation": 0, "moved_to_valuation": 0, "restricted": 0, "lag_taken_as_0": 0}
    q = f"""SELECT market, "TPA", benefit, pool_id, submission_id, {mi(d='incurred_month')},
                   greatest(coalesce({mi(d='reported_month')} - {mi(d='incurred_month')}, 0), 0),
                   sum({E['reported']}), count(*), sum({E['reported']} * {E['reported']}),
                   count(*) FILTER (WHERE reported_month IS NULL OR {mi(d='reported_month')} < {mi(d='incurred_month')})
            FROM {pq('claims')} WHERE coalesce(in_experience, 0) = 1 AND incurred_month IS NOT NULL
            GROUP BY ALL ORDER BY ALL"""
    for mk, tpa, ben, pid, sub, i, lag, amt, n, s2, nolag in con.execute(q).fetchall():
        if full is not None and pid not in full:
            odd["restricted"] += int(n)
            continue
        if sub not in val:
            odd["no_valuation"] += int(n)
            continue
        v, i, lag = val[sub], int(i), int(lag)
        if i > v:
            odd["after_valuation"] += int(n)
            continue
        if i + lag > v:
            odd["moved_to_valuation"] += int(n)
            lag = v - i
        odd["lag_taken_as_0"] += int(nolag)
        for b in (ben, A):
            t = tris.setdefault((mk, tpa, b), {}).setdefault(pid, {"v": v, "cells": {}})
            t["v"] = max(t["v"], v)
            c = t["cells"].setdefault((i, lag), [0.0, 0, 0.0])
            c[0] += float(amt or 0)
            c[1] += int(n)
            c[2] += float(s2 or 0)
    return tris, odd


def pooled(tri):
    """The cedants' triangles of one market, TPA and benefit added up, as of the earliest valuation month among them
    (a triangle needs one valuation month). Returns ({"v", "cells"}, cedant-months left out by the cut)."""
    v = min(t["v"] for t in tri.values())
    cells = {}
    for _p, t in sorted(tri.items()):
        for (i, lag), x in sorted(t["cells"].items()):
            if i + lag <= v:
                c = cells.setdefault((i, lag), [0.0, 0, 0.0])
                c[0] += x[0]
                c[1] += x[1]
                c[2] += x[2]
    return {"v": v, "cells": cells}, sum(t["v"] - v for t in tri.values())


def matrix(cells, v, asof=None):
    """(incremental amounts, known cells, first month) of a triangle as of month a (default: its valuation month):
    one row per month from the first with an amount to a, lags 0 .. max lag; a line reported later than the last lag
    is counted there once it is reported. (None, None, None) when nothing was reported by a."""
    import numpy as np
    ml, a = max_lag(), int(v if asof is None else asof)
    use = sorted((i, lag, x[0]) for (i, lag), x in cells.items() if i + lag <= a)
    if not use:
        return None, None, None
    first = use[0][0]
    inc = np.zeros((a - first + 1, ml + 1))
    for i, lag, x in use:
        inc[i - first, min(lag, ml)] += x
    known = (np.arange(a - first + 1)[:, None] + first + np.arange(ml + 1)[None, :]) <= a
    return inc, known, first


def runoff(cells, a):
    """What was reported after month a on the months up to a: (amount, lines, sum of squares)."""
    late = [x for (i, lag), x in sorted(cells.items()) if i <= a < i + lag]
    return math.fsum(x[0] for x in late), sum(x[1] for x in late), math.fsum(x[2] for x in late)


def _lognormal(mean, sd, z):
    """The range of a lognormal with that mean and standard deviation (Mack 1993 gives a standard error, no shape)."""
    if mean <= 0 or sd <= 0 or not math.isfinite(sd):
        return mean, mean
    s2 = math.log(1.0 + (sd / mean) ** 2)
    mu = math.log(mean) - s2 / 2.0
    return math.exp(mu - z * math.sqrt(s2)), math.exp(mu + z * math.sqrt(s2))


def fit_one(cells, v, with_bootstrap=True, asof=None, seed=()):
    """One triangle as of month a. Returns (row, detail): the row of figures (status 'fitted' or why not) and, when
    fitted, the estimators' own results (mack, bootstrap, first month)."""
    import numpy as np
    from statistics import NormalDist
    from . import control
    from .glm import sig
    S = _S()
    a = int(v if asof is None else asof)
    mn = control.load("thresholds")["model_minimums"]["M4"]["cohorts_per_triangle"]
    r = {"status": "", "as_of": month_name(a), "cohorts": 0, "open_cohorts": None, "reported": None, "reserve": None,
         "ultimate": None, "mack_se": None, "mack_lo": None, "mack_hi": None, "scale": None, "cells": None,
         "parameters": None, "resamples": None, "resamples_used": None, "boot_mean": None, "boot_sd": None, "lo": None,
         "hi": None, "note": ""}
    inc, known, first = matrix(cells, v, a)
    if inc is None:
        r["status"] = "not fitted: no reported amount"
        return r, None
    mk = mack(inc, known)
    J = inc.shape[1]
    r["cohorts"] = int((mk["latest"] > 0).sum())
    r["reported"] = sig(float(mk["latest"].sum()))
    if r["cohorts"] < mn:
        r["status"] = f"not fitted: {r['cohorts']} month(s) with a reported amount, {mn} needed"
        return r, None
    gap = [k for k in range(J - 1) if not (math.isfinite(mk["f"][k]) and mk["f"][k] > 0)]
    if gap:
        r["status"] = f"not fitted: no link ratio from lag {gap[0]} to {gap[0] + 1}"
        return r, None
    z = NormalDist().inv_cdf(1 - (1 - S["range"]["level"]) / 2)
    op = mk["d"] < J - 1
    res = float(mk["reserve"][op].sum())
    lo, hi = _lognormal(res, mk["se_total"], z)
    r.update(status="fitted", open_cohorts=int((op & (mk["latest"] > 0)).sum()), reserve=sig(res),
             ultimate=sig(float(mk["latest"].sum()) + res), mack_se=sig(mk["se_total"]), mack_lo=sig(lo), mack_hi=sig(hi))
    det = {"mack": mk, "first": first, "inc": inc, "known": known, "boot": None}
    if with_bootstrap:
        B = S["bootstrap"]
        b = odp_bootstrap(inc, known, B["resamples"], seed_of(*seed, month_name(a)), S["range"]["level"])
        det["boot"] = b
        r.update(scale=sig(b["phi"]), cells=b["cells"], parameters=b["parameters"], resamples=b["resamples"],
                 resamples_used=b["resamples_used"], note=b["note"])
        if b["note"] == "nothing to develop" or (not b["note"] and b["resamples_used"] >= B["min_valid_share"] * b["resamples"]):
            r.update(boot_mean=sig(b["mean"]), boot_sd=sig(b["sd"]), lo=sig(b["lo"]), hi=sig(b["hi"]))
        elif not b["note"]:
            r["note"] = f"no range: {b['resamples_used']} of {b['resamples']} resamples had a volume at every lag"
        elif res == 0:
            r.update(boot_mean=0.0, boot_sd=0.0, lo=0.0, hi=0.0, note="every amount was reported in the month it was incurred")
    return r, det


def as_of_months(v):
    """The months a triangle is cut back to for the back-test: far enough back that every month up to the cut has
    since reached the last lag (spec M4 backtest)."""
    T = _S()["backtest"]
    return [v - max_lag() - k * T["step_months"] for k in range(T["as_of_months"])]


def _back(cells, v, name, with_bootstrap):
    """Out-of-time rows of one triangle: the range predicted as of each earlier month against what was reported since."""
    from . import bench
    from .glm import sig
    rows = []
    for a in as_of_months(v):
        r, _det = fit_one(cells, v, with_bootstrap, a, name)
        act, n, s2 = runoff(cells, a)
        zc, _cv = bench.credibility(n, n, act, s2)
        row = {"kind": "out_of_time", "as_of": month_name(a), "cohorts": r["cohorts"], "reported": r["reported"],
               "predicted": r["reserve"], "lo": r["lo"], "hi": r["hi"], "mack_lo": r["mack_lo"], "mack_hi": r["mack_hi"],
               "actual": sig(act), "lines": n, "z": round(zc, 6), "inside": None, "inside_mack": None, "predicted_own": None,
               "predicted_share": None, "note": "" if r["status"] == "fitted" else r["status"]}
        if r["status"] == "fitted":
            if r["lo"] is not None:
                row["inside"] = bool(r["lo"] <= row["actual"] <= r["hi"])
            else:
                row["note"] = r["note"]
            row["inside_mack"] = bool(r["mack_lo"] <= row["actual"] <= r["mack_hi"])
        rows.append(row)
    return rows


def _left_out(tri, pid):
    """Out-of-cedant rows: the run-off of the cedant left out, as of each back-test month, predicted with the link
    ratios of the other cedants (their numerators and denominators added, each as of that month or its own valuation
    month if earlier). No range: a range is the triangle's own. Beside it, for comparison: the cedant's own pattern
    (predicted_own) and the other cedants' run-off as one share of what they had reported on their open months,
    applied to what the cedant had reported on its own (predicted_share)."""
    import numpy as np
    from .glm import sig
    me, rows = tri[pid], []
    for a in as_of_months(me["v"]):
        inc, known, _first = matrix(me["cells"], me["v"], a)
        act, n, _s2 = runoff(me["cells"], a)
        row = {"kind": "out_of_cedant", "as_of": month_name(a), "cohorts": None, "reported": None, "predicted": None,
               "lo": None, "hi": None, "mack_lo": None, "mack_hi": None, "actual": sig(act), "lines": n, "z": None,
               "inside": None, "inside_mack": None, "predicted_own": None, "predicted_share": None, "note": ""}
        if inc is None:
            row["note"] = "not fitted: no reported amount"
            rows.append(row)
            continue
        own = chain_ladder(inc, known)
        J = inc.shape[1]
        num, den = np.zeros(J - 1), np.zeros(J - 1)
        o_res, o_rep, o_ok = 0.0, 0.0, True
        for o, t in sorted(tri.items()):
            if o == pid:
                continue
            io, ko, _f = matrix(t["cells"], t["v"], min(a, t["v"]))
            if io is not None:
                c = chain_ladder(io, ko)
                num += c["num"]
                den += c["den"]
                op_ = c["d"] < J - 1
                if np.isfinite(c["reserve"][op_]).all():
                    o_res += float(c["reserve"][op_].sum())
                    o_rep += float(c["latest"][op_].sum())
                else:
                    o_ok = False
        if o_ok and o_rep > 0:
            row["predicted_share"] = sig(float(own["latest"][own["d"] < J - 1].sum()) * o_res / o_rep)
        row.update(cohorts=int((own["latest"] > 0).sum()), reported=sig(float(own["latest"].sum())))
        if np.isfinite(own["reserve"]).all():
            row["predicted_own"] = sig(float(own["reserve"][own["d"] < J - 1].sum()))
        if not bool(((den > 0) & (num > 0)).all()):
            row["note"] = "not fitted: the other cedants give no link ratio at some lag"
            rows.append(row)
            continue
        tail = np.ones(J)
        for k in reversed(range(J - 1)):
            tail[k] = tail[k + 1] * num[k] / den[k]
        row["predicted"] = sig(float(sum(own["latest"][i] * (tail[own["d"][i]] - 1.0) for i in range(inc.shape[0]))))
        rows.append(row)
    return rows


def fit_key(key, tri, with_bootstrap=True, progress=None):
    """Every triangle of one market, TPA and benefit: each cedant's and the pooled one. Returns
    {"fit", "development", "cohorts", "backtest", "notes": rows, "cells": frame}."""
    import numpy as np
    import pandas as pd
    from .glm import sig
    mk_, tpa, ben = key
    out = {"fit": [], "development": [], "cohorts": [], "backtest": [], "notes": [], "cells": []}
    pl, cut = pooled(tri)
    if cut:
        late = len([1 for t in tri.values() if t["v"] > pl["v"]])
        out["notes"].append(f"The pooled triangle is as of {month_name(pl['v'])}, the earliest valuation month among its "
                            f"{len(tri)} cedants: the later months of {late} cedant(s) are not in it.")
    units = [(POOL, "", pl)] + [(CEDANT, p, t) for p, t in sorted(tri.items())]
    for level, pid, t in units:
        head = {"market": mk_, "tpa": tpa, "benefit": ben, "level": level, "pool_id": pid}
        name = (mk_, tpa, ben, level, pid)
        r, det = fit_one(t["cells"], t["v"], with_bootstrap, None, name)
        out["fit"].append({**head, **r, "valuation": month_name(t["v"]), "cedants": len(tri) if level == POOL else 1})
        inc, known, first = matrix(t["cells"], t["v"])
        if inc is not None:
            ii, jj = np.nonzero(known)
            out["cells"].append(pd.DataFrame({**{k: pd.Series([x] * len(ii), dtype="str") for k, x in head.items()},
                                              "month": [month_name(first + i) for i in ii], "lag": jj.astype("int64"),
                                              "incremental": inc[ii, jj]}))
        if det is not None:
            m, b = det["mack"], det["boot"]
            J = inc.shape[1]
            for k in range(J):
                out["development"].append({**head, "lag": k, "link_ratio": sig(float(m["f"][k])) if k < J - 1 else None,
                                           "cohorts": int(m["n"][k]) if k < J - 1 else None,
                                           "completion": sig(float(m["completion"][k])),
                                           "sigma2": sig(float(m["sigma2"][k])) if k < J - 1 else None})
            ok = b is not None and r["lo"] is not None and b["resamples_used"] >= 2
            for i in range(inc.shape[0]):
                if m["d"][i] >= J - 1 or m["latest"][i] <= 0:
                    continue
                lo = hi = None
                if ok:
                    lo, hi = (sig(float(x)) for x in np.percentile(b["sims"][:, i], [(1 - b_level()) / 2 * 100, (1 + b_level()) / 2 * 100]))
                out["cohorts"].append({**head, "month": month_name(first + i), "lag": int(m["d"][i]),
                                       "reported": sig(float(m["latest"][i])), "completion": sig(float(m["completion"][m["d"][i]])),
                                       "ultimate": sig(float(m["ultimate"][i])), "reserve": sig(float(m["reserve"][i])),
                                       "mack_se": sig(float(m["se"][i])), "lo": lo, "hi": hi})
            out["backtest"] += [{**head, **x} for x in _back(t["cells"], t["v"], name, with_bootstrap)]
            if level == CEDANT and len(tri) > 1:
                out["backtest"] += [{**head, **x} for x in _left_out(tri, pid)]
        if progress:
            progress(f"M4 {mk_} / {tpa} / {ben} / {pid or level}: {r['status']}")
    return out


def b_level():
    return _S()["range"]["level"]


# ---------------------------------------------------------------------------------------------- synthetic lags
def plant_lags(c, pmf, seed):
    """Claim cells (modeldata.sample) with a reporting lag planted: the visits of each cell are spread over the lags by
    the planted shares, the cost with them. One row per cell and lag that holds a visit; column 'lag' added."""
    import numpy as np
    p = np.asarray(pmf, dtype=float)
    p = p / p.sum()
    rng = np.random.default_rng(int(seed))
    cnt = np.asarray(c["cnt"]).astype("int64")
    k = rng.multinomial(cnt, p)
    rows, lags = np.nonzero(k)
    d = c.iloc[rows].reset_index(drop=True).copy()
    d["amount"] = np.asarray(c["amount"], dtype=float)[rows] * (k[rows, lags] / cnt[rows])
    d["cnt"] = k[rows, lags].astype(np.asarray(c["cnt"]).dtype)
    d["lag"] = lags.astype("int64")
    return d


def cells_of(d, last):
    """The triangle cells of planted claim cells, as of month last: {(month, lag): [amount, lines, sum of squares]}."""
    import numpy as np
    d = d[d["midx"] + d["lag"] <= last]
    g = d.assign(sq=np.asarray(d["amount"], dtype=float) ** 2).groupby(["midx", "lag"], sort=True).agg(
        amount=("amount", "sum"), n=("amount", "size"), sq=("sq", "sum")).reset_index()
    return {(int(i), int(lag)): [float(a), int(n), float(q)] for i, lag, a, n, q in g.itertuples(index=False)}


def recover_items(c, A):
    """The planted reporting pattern of every TPA of the plant file against the completion found on the synthetic
    sample: the share of the cost reported by each lag."""
    import numpy as np
    from . import synth
    from .glm import sig
    items, last, ml = [], int(c["midx"].max()), max_lag()
    for n, (tpa, pmf) in enumerate(sorted(synth.load_plant()["reporting"]["report_lag_pmf"].items())):
        p = np.asarray(pmf, dtype=float)
        cdf = np.minimum(np.concatenate([np.cumsum(p / p.sum()), np.ones(max(ml + 1 - len(p), 0))])[:ml + 1], 1.0)
        r, det = fit_one(cells_of(plant_lags(c, pmf, A["sample_seed"] + n), last), last, with_bootstrap=False)
        if det is None:
            items.append({"group": tpa, "kind": "fit", "what": "fit", "planted": None, "found": None, "basis": "fitted",
                          "note": r["status"]})
            continue
        for k in range(ml + 1):
            items.append({"group": tpa, "kind": "completion", "lag": k, "what": f"share of the cost reported by lag {k}",
                          "planted": round(float(cdf[k]), 6), "found": sig(float(det["mack"]["completion"][k]), 6),
                          "basis": "points"})
    return items

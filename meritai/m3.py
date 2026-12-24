"""M3, expected loss ratio by policyholder (spec MS-M3 in control/models.json; SPEC Stream 4 model ladder, Stream 6).

The pool's expectation for a policyholder-year is read from the files of M1 and M2 fitted on the same snapshot: a base
rate per benefit group x M2's cost relativities on the policyholder's own mix x M1's trend and month-of-year index. The
policyholder's own developed, capped cost is blended with it by Buhlmann-Straub credibility: Z = w / (w + K), w in
life-years, K = expected process variance / variance of hypothetical means, estimated from the policyholders of the
pool. Nothing is refitted here: a later model uses an earlier one's output, never the reverse.

Every rule and figure comes from control/models.json (M3) and control/thresholds.json."""
import math
from statistics import NormalDist

from . import bench, control
from .glm import sig
from .modeldata import spec

ALL = "All"
JOIN = " + "
PH = ["market", "segment", "pool_id", "policyholder_token"]
OOT, OOC = "out_of_time", "out_of_cedant"


def _S():
    return spec("M3")


def _zq():
    return NormalDist().inv_cdf(1 - (1 - spec()["common"]["interval_level"]) / 2)


# ------------------------------------------------------------------------------------------------- the prior
def prior_from_tables(m1_trend, m1_season, m1_fit, m2_relativities, m2_fit):
    """{(market, segment): prior} from the rows of M1's and M2's tables (lists of dicts, as read from their CSV).
    prior = {"benefits": [...], "rel": {benefit: {factor: {level: cost relativity}}},
             "index": {benefit: (frequency trend, severity trend, [12 month-of-year factors])}, "notes": [...]}"""
    fb = _S()["expectation"]["m1_fallback"]
    out = {}

    def seg(r):
        return (r["market"], r["segment"])
    for r in m2_fit:
        if r["status"] == "fitted":
            out.setdefault(seg(r), {"benefits": [], "rel": {}, "index": {}, "notes": []})["benefits"].append(r["benefit"])
    for r in m2_relativities:
        p = out.get(seg(r))
        if p is None or r["part"] != "cost" or r["benefit"] not in p["benefits"]:
            continue
        for lv in r["level"].split(JOIN):
            p["rel"].setdefault(r["benefit"], {}).setdefault(r["factor"], {})[lv] = float(r["relativity"])
    ok1 = {(seg(r), r["group"]) for r in m1_fit if r["status"] == "fitted"}
    rate = {(seg(r), r["group"], r["component"]): float(r["annual_rate"]) for r in m1_trend if r["annual_rate"] not in ("", None)}
    season = {}
    for r in m1_season:
        season.setdefault((seg(r), r["group"]), {})[int(r["month_of_year"])] = float(r["factor"])
    for s, p in out.items():
        p["benefits"] = sorted(p["benefits"])
        for b in p["benefits"]:
            g = b if (s, b) in ok1 and (s, b, "frequency") in rate and (s, b, "severity") in rate else fb
            if (s, g) not in ok1 or (s, g, "frequency") not in rate or (s, g, "severity") not in rate:
                p["notes"].append(f"{b}: M1 fitted no trend for it nor for all benefits together")
                continue
            if g != b:
                p["notes"].append(f"{b}: M1 fitted no trend of its own; the index of all benefits together is used")
            p["index"][b] = (rate[(s, g, "frequency")], rate[(s, g, "severity")],
                             [season.get((s, g), {}).get(m, 1.0) for m in range(1, 13)])
        p["benefits"] = [b for b in p["benefits"] if b in p["index"]]
    return out


def prior_from_truth(truth, benefits):
    """The planted relativities, trend and seasons as if they were M1's and M2's answer (gate G4.1: the test is of the
    credibility estimate, so the prior is given exact)."""
    rel = {}
    for b in benefits:
        t = truth["relativities"][b]
        rel[b] = {}
        for f in sorted(set(t["frequency"]) | set(t["severity"])):
            lv = sorted(set(t["frequency"].get(f, {})) | set(t["severity"].get(f, {})))
            rel[b][f] = {v: t["frequency"].get(f, {}).get(v, 1.0) * t["severity"].get(f, {}).get(v, 1.0) for v in lv}
    idx = (truth["frequency_pa"], truth["severity_pa"], list(truth["seasonality"]))
    return {"benefits": sorted(benefits), "rel": rel, "index": {b: idx for b in benefits}, "notes": []}


# ----------------------------------------------------------------------------------------- policyholder-years
def month_name(midx):
    return f"{int(midx) // 12:04d}-{int(midx) % 12 + 1:02d}"


def month_index(name):
    y, m = str(name).split("-")
    return int(y) * 12 + int(m) - 1


def policyholder_years(e, c, prior, premium=None, m0=None):
    """One row per policyholder and UW year: life-years, and per benefit of the prior the raw expectation (life-years x
    relativities x index, before the base rate) and the capped developed cost. Returns (table, info).
    e, c: modeldata.frames() of one market segment; premium: rows PH + uwy + prem, or None; m0: the month the index
    counts from (default: the first month of e; a client run gives the month the base rates were fitted from)."""
    import numpy as np
    import pandas as pd
    pop = spec("M2")["population"]
    k = PH + ["uwy"]
    m0 = int(e["midx"].min()) if m0 is None else int(m0)
    t = (e["midx"].to_numpy(dtype="float64") - m0) / 12.0
    moy = (e["midx"].to_numpy(dtype="int64") % 12)
    ly = e["ly"].to_numpy(dtype="float64")
    cols = {"ly": ly}
    unseen = {}
    for b in prior["benefits"]:
        gf, gs, season = prior["index"][b]
        raw = ly * (1.0 + gf) ** t * (1.0 + gs) ** t * np.asarray(season, dtype="float64")[moy]
        p = pop.get(b)
        inside = (e[p["column"]] == p["equals"]).to_numpy() if isinstance(p, dict) else np.ones(len(e), dtype=bool)
        for f, lv in sorted(prior["rel"].get(b, {}).items()):
            if f not in e.columns:
                continue
            r = e[f].map(lv)
            miss = r.isna().to_numpy() & inside
            if miss.any():
                unseen[b] = unseen.get(b, 0.0) + float(ly[miss].sum())
            raw = raw * r.fillna(1.0).to_numpy(dtype="float64")
        cols[f"raw|{b}"] = raw * inside
    T = pd.concat([e[k].reset_index(drop=True), pd.DataFrame(cols)], axis=1).groupby(k, sort=True, as_index=False).sum()
    lost = {}
    for b in prior["benefits"]:
        a = c[c["benefit"] == b].groupby(k, sort=True, as_index=False)[["capped", "cnt", "sv_n", "sv_1", "sv_2"]].sum()
        a = a.rename(columns={v: f"{v}|{b}" for v in ("capped", "cnt", "sv_n", "sv_1", "sv_2")})
        n0 = float(a[f"capped|{b}"].sum())
        T = T.merge(a, on=k, how="left")
        lost[b] = n0 - float(T[f"capped|{b}"].fillna(0.0).sum())
    T = T.fillna({c_: 0.0 for c_ in T.columns if "|" in c_})
    if premium is not None and len(premium):
        T = T.merge(premium[k + ["prem"]], on=k, how="left")
    else:
        T["prem"] = np.nan
    outside = sorted(set(c["benefit"].unique()) - set(prior["benefits"]))
    return T, {"m0": m0, "unseen_ly": {b: sig(v) for b, v in sorted(unseen.items())},
               "claims_without_exposure": {b: sig(v) for b, v in sorted(lost.items())}, "benefits_outside": outside}


def base_rates(T, benefits, keep=None):
    """{benefit: base rate}: the figure that makes the expectation equal the capped developed cost on the rows kept."""
    d = T if keep is None else T[keep]
    out = {}
    for b in benefits:
        raw = float(d[f"raw|{b}"].sum())
        out[b] = float(d[f"capped|{b}"].sum()) / raw if raw > 0 else 0.0
    return out


def with_expectation(T, benefits, rates):
    """T with E (pool expectation) and A (capped developed cost) over the benefits, and X = A / E."""
    import numpy as np
    d = T.copy()
    d["E"] = sum(d[f"raw|{b}"] * rates[b] for b in benefits) if benefits else 0.0
    d["A"] = sum(d[f"capped|{b}"] for b in benefits) if benefits else 0.0
    with np.errstate(all="ignore"):
        d["X"] = np.where(d["E"] > 0, d["A"] / np.where(d["E"] > 0, d["E"], 1.0), np.nan)
    return d


def long_cells(d, benefits, rates):
    """The policyholder-years one row per benefit group: life-years, pool expectation, capped developed cost, visits."""
    import pandas as pd
    k = PH + ["uwy"]
    parts = []
    for b in benefits:
        x = d[k + ["ly"]].copy()
        x["benefit"] = b
        x["expected"] = [sig(float(v)) for v in d[f"raw|{b}"] * rates[b]]      # the same bytes on every machine
        x["capped"], x["cnt"] = d[f"capped|{b}"], d[f"cnt|{b}"]
        parts.append(x)
    return pd.concat(parts, ignore_index=True) if parts else None


# -------------------------------------------------------------------------------------------- Buhlmann-Straub
def stats(d):
    """Per policyholder: n (UW years with an expectation), w (life-years), xbar (weighted mean ratio) and
    s (sum of w x (X - xbar)^2). d: with_expectation() rows."""
    import numpy as np
    import pandas as pd
    u = d[(d["E"] > 0) & (d["ly"] > 0)].copy()
    u["wx"] = u["ly"] * u["X"]
    g = u.groupby(PH, sort=True, as_index=False).agg(n=("ly", "size"), w=("ly", "sum"), wx=("wx", "sum"))
    g["xbar"] = g["wx"] / g["w"]
    u = u.merge(g[PH + ["xbar"]], on=PH, how="left")
    u["s"] = u["ly"] * (u["X"] - u["xbar"]) ** 2
    s = u.groupby(PH, sort=True, as_index=False)["s"].sum()
    g = g.merge(s, on=PH, how="left")
    return g.drop(columns=["wx"]) if isinstance(g, pd.DataFrame) else g


def estimate(n, w, xbar, s):
    """Buhlmann-Straub from per-policyholder arrays (those with the minimum UW years only).
    Returns dict: policyholders, epv, vhm, k (None when no variance between policyholders is found), mean."""
    import numpy as np
    n, w, xbar, s = (np.asarray(v, dtype="float64") for v in (n, w, xbar, s))
    r = len(n)
    dof = float((n - 1).sum())
    if r < 2 or dof <= 0 or w.sum() <= 0:
        return {"policyholders": r, "epv": None, "vhm": None, "k": None, "mean": None}
    epv = float(s.sum()) / dof
    W = float(w.sum())
    mean = float((w * xbar).sum()) / W
    den = W - float((w * w).sum()) / W
    vhm = (float((w * (xbar - mean) ** 2).sum()) - (r - 1) * epv) / den if den > 0 else None
    k = epv / vhm if vhm is not None and vhm > 0 and epv > 0 else None
    C = _S()["credibility"]
    if k is not None:
        if C["k_floor_ly"] is not None:
            k = max(k, float(C["k_floor_ly"]))
        if C["k_cap_ly"] is not None:
            k = min(k, float(C["k_cap_ly"]))
    return {"policyholders": r, "epv": epv, "vhm": vhm, "k": k, "mean": mean}


def fit_k(d):
    """(estimate, per-policyholder stats) on rows d, using the policyholders with the minimum UW years."""
    mn = control.load("thresholds")["model_minimums"]["M3"]["uw_years_per_group"]
    g = stats(d)
    q = g[g["n"] >= mn]
    return estimate(q["n"], q["w"], q["xbar"], q["s"]), g


def z_of(w, k):
    """Z = w / (w + K); 0 when no K was found."""
    return 0.0 if k is None else float(w) / (float(w) + float(k)) if w > 0 else 0.0


def bootstrap_k(g, progress=None):
    """K of each resample of policyholders within cedant (spec bootstrap). g: stats() rows with the minimum UW years.
    Returns the list of K found (a resample with no variance between policyholders gives none)."""
    import numpy as np
    B = _S()["bootstrap"]
    rng = np.random.default_rng(B["seed"])
    g = g.sort_values(PH).reset_index(drop=True)
    idx = {p: np.flatnonzero((g["pool_id"] == p).to_numpy()) for p in sorted(g["pool_id"].unique())}
    n, w, xbar, s = (g[c_].to_numpy(dtype="float64") for c_ in ("n", "w", "xbar", "s"))
    out = []
    for b in range(B["resamples"]):
        pick = np.concatenate([rng.choice(ix, size=len(ix), replace=True) for _p, ix in sorted(idx.items())])
        k = estimate(n[pick], w[pick], xbar[pick], s[pick])["k"]
        if k is not None:
            out.append(k)
        if progress and (b + 1) % 50 == 0:
            progress(f"bootstrap {b + 1} of {B['resamples']}")
    return out


# --------------------------------------------------------------------------------------------------- holdouts
def _score(d_train, d_test, benefits, k_rows=None):
    """Predict the test policyholder-years three ways from the training rows. Returns (rows per policyholder, K found).
    d_train, d_test: policyholder_years() rows; base rates and each own ratio come from d_train; K from k_rows (default
    d_train)."""
    import numpy as np
    mn = control.load("thresholds")["model_minimums"]["M3"]["uw_years_per_group"]
    rates = base_rates(d_train if k_rows is None else k_rows, benefits)
    tr = with_expectation(d_train, benefits, rates)
    est, _g = fit_k(tr if k_rows is None else with_expectation(k_rows, benefits, rates))
    g = stats(tr)
    te = with_expectation(d_test, benefits, rates)
    te = te[(te["E"] > 0) & (te["ly"] > 0)].merge(g[PH + ["n", "w", "xbar"]], on=PH, how="inner")
    te = te[te["n"] >= mn].copy()
    te["z"] = [z_of(w, est["k"]) for w in te["w"]]
    te["p_blend"] = te["z"] * te["xbar"] + 1.0 - te["z"]
    te["p_pool"], te["p_own"] = 1.0, te["xbar"]
    with np.errstate(all="ignore"):
        te["a"] = te["A"] / te["E"]
    return te, est


def _err(te, col):
    w = te["ly"].to_numpy(dtype="float64")
    if not len(te) or w.sum() <= 0:
        return None
    return math.sqrt(float((w * (te["a"].to_numpy(dtype="float64") - te[col].to_numpy(dtype="float64")) ** 2).sum()) / float(w.sum()))


def _hrow(kind, subject, te, est, note=""):
    row = {"kind": kind, "subject": subject, "policyholders": int(len(te)), "note": note}
    if len(te):
        row.update({"ly": sig(float(te["ly"].sum())), "actual": sig(float(te["A"].sum())),
                    "expected_blend": sig(float((te["p_blend"] * te["E"]).sum())), "expected_pool": sig(float(te["E"].sum())),
                    "expected_own": sig(float((te["p_own"] * te["E"]).sum())),
                    "error_blend": sig(_err(te, "p_blend")), "error_pool": sig(_err(te, "p_pool")), "error_own": sig(_err(te, "p_own")),
                    "k": sig(est["k"]) if est["k"] is not None else None})
    return row


def _scored(kind, subject, te):
    """The policyholders scored on a holdout, one row each: what gate G5 works the three errors out again from."""
    rd = spec()["common"]["round"]
    return [{"kind": kind, "subject": subject, "pool_id": r.pool_id, "policyholder_token": r.policyholder_token,
             "ly": sig(float(r.ly)), "actual_ratio": sig(float(r.a)), "own_ratio": sig(float(r.xbar)), "z": round(float(r.z), rd + 6)}
            for r in te.sort_values(PH).itertuples(index=False)]


def _band_z(c, keys):
    """D-3 Z of the claims of the policyholder-years in keys (a frame with PH + uwy)."""
    k = PH + ["uwy"]
    d = c.merge(keys[k].drop_duplicates(), on=k, how="inner")
    z, _cv = bench.credibility(float(d["cnt"].sum()), float(d["sv_n"].sum()), float(d["sv_1"].sum()), float(d["sv_2"].sum()))
    return round(z, 6)


# ------------------------------------------------------------------------------------------------- watch list
def watch(d, g, est, rates, prior, ben):
    """The watch list (spec watch_list, prediction): every policyholder of d, its latest UW year moved one year on at
    M1's trend, blended with est (k, epv, vhm). d: with_expectation() rows; g: stats() of the same rows."""
    rd = spec()["common"]["round"]
    mn = control.load("thresholds")["model_minimums"]["M3"]["uw_years_per_group"]
    zq = _zq()
    rows = []
    last = d[(d["E"] > 0) & (d["ly"] > 0)].sort_values(PH + ["uwy"]).groupby(PH, sort=True, as_index=False).tail(1)
    nxt = sum(last[f"raw|{b}"] * rates[b] * (1.0 + prior["index"][b][0]) * (1.0 + prior["index"][b][1]) for b in ben)
    last = last.assign(E_next=nxt).merge(g[PH + ["n", "w", "xbar"]], on=PH, how="left")
    badges = control.load("thresholds")["credibility"]["badges"]
    for r in last.itertuples(index=False):
        enough = int(r.n) >= mn
        z = z_of(r.w, est["k"]) if enough else 0.0
        ratio = z * float(r.xbar) + 1.0 - z
        sd = math.sqrt(max(est["epv"] / float(r.ly) + (1.0 - z) * est["vhm"], 0.0))
        cost = ratio * float(r.E_next)
        prem = float(r.prem) if r.prem is not None and math.isfinite(float(r.prem)) and float(r.prem) > 0 else None
        rows.append({
            "pool_id": r.pool_id, "policyholder_token": r.policyholder_token, "latest_uwy": int(r.uwy), "uw_years": int(r.n),
            "ly": sig(float(r.w)), "latest_ly": sig(float(r.ly)), "own_ratio": round(float(r.xbar), rd), "z": round(z, rd),
            "badge": "High" if z >= badges["high_min"] else "Medium" if z >= badges["medium_min"] else "Low",
            "blended_ratio": round(ratio, rd), "pool_expectation": sig(float(r.E_next)), "expected_cost": sig(cost),
            "premium": sig(prem), "expected_lr": round(cost / prem, rd) if prem else None,
            "lr_lo": round(max(ratio - zq * sd, 0.0) * float(r.E_next) / prem, rd) if prem else None,
            "lr_hi": round((ratio + zq * sd) * float(r.E_next) / prem, rd) if prem else None,
            "status": "blended" if enough else f"under {mn} UW years: the pool expectation only"})
    rows.sort(key=lambda x: (-(x["expected_lr"] if x["expected_lr"] is not None else -1.0), x["pool_id"], x["policyholder_token"]))
    return rows


# ------------------------------------------------------------------------------------------------ one segment
def fit_segment(e, c, prior, premium=None, with_bootstrap=True, progress=None):
    """M3 of one market segment. Returns dict: fit (one row), bases, watch, holdout, levels, notes, cells."""
    import numpy as np
    S = _S()
    rd = spec()["common"]["round"]
    say = progress or (lambda m: None)
    mn = control.load("thresholds")["model_minimums"]["M3"]["uw_years_per_group"]
    out = {k: [] for k in ("bases", "watch", "holdout", "levels", "scored")}
    out["notes"] = list(prior["notes"]) if prior else []
    out["cells"], out["rates"], out["benefits"] = None, {}, []
    if not prior or not prior["benefits"]:
        out["fit"] = {"status": "not fitted: M1 and M2 hold no fitted benefit group for this segment", "bootstrap_resamples": 0}
        return out
    ben = prior["benefits"]
    T, info = policyholder_years(e, c, prior, premium)
    if info["benefits_outside"]:
        out["notes"].append("benefit groups outside M3 (M2 did not fit them): " + ", ".join(info["benefits_outside"]))
    for b, v in info["unseen_ly"].items():
        out["notes"].append(f"{b}: {v:,.0f} life-years on a level M2's table does not hold (counted at 1)")
    rates = base_rates(T, ben)
    out["rates"], out["benefits"] = rates, list(ben)
    d = with_expectation(T, ben, rates)
    for b in ben:
        raw = float(T[f"raw|{b}"].sum())
        out["bases"].append({"benefit": b, "base_rate": sig(rates[b]), "actual": sig(float(T[f"capped|{b}"].sum())),
                             "expected": sig(raw * rates[b]), "frequency_trend": prior["index"][b][0],
                             "severity_trend": prior["index"][b][1],
                             "claims_without_exposure_row": info["claims_without_exposure"][b]})
    est, g = fit_k(d)
    q = g[g["n"] >= mn]
    fit = {"policyholders": int(len(g)), "policyholders_in_k": int(len(q)), "ly": sig(float(d["ly"].sum())),
           "actual": sig(float(d["A"].sum())), "expected": sig(float(d["E"].sum())),
           "epv": sig(est["epv"]), "vhm": sig(est["vhm"]), "k": sig(est["k"]) if est["k"] is not None else None,
           "spread": sig(math.sqrt(est["vhm"])) if est["vhm"] is not None and est["vhm"] > 0 else None,
           "mean_ratio": sig(est["mean"]), "index_from": month_name(info["m0"]),
           "median_ly": sig(float(np.median(q["w"]))) if len(q) else None, "bootstrap_resamples": 0}
    if est["k"] is None:
        fit["status"] = ("not fitted: no variance between policyholders was found, so no K" if len(q) >= 2
                         else f"not fitted: {len(q)} policyholder(s) with {mn} UW years or more")
        out["fit"] = fit
        out["cells"] = d
        return out
    fit["status"] = "fitted"
    fit["z_at_median"] = round(z_of(fit["median_ly"], est["k"]), rd)
    if with_bootstrap:
        ks = bootstrap_k(q, progress)
        fit["bootstrap_resamples"] = len(ks)
        B = S["bootstrap"]
        if len(ks) >= max(B["min_valid"], B["min_valid_share"] * B["resamples"]):
            lvl = spec()["common"]["interval_level"]
            lo, hi = np.percentile(np.asarray(ks), [(1 - lvl) / 2 * 100, (1 + lvl) / 2 * 100])
            fit["k_lo"], fit["k_hi"] = sig(float(lo)), sig(float(hi))
            # a larger K gives a smaller Z
            fit["z_at_median_lo"] = round(z_of(fit["median_ly"], float(hi)), rd)
            fit["z_at_median_hi"] = round(z_of(fit["median_ly"], float(lo)), rd)
    out["fit"] = fit
    out["cells"] = d
    say(f"M3: K = {est['k']:,.0f} life-years from {len(q)} policyholders")

    out["watch"] = watch(d, g, est, rates, prior, ben)

    # out-of-time: the latest UW year from the years before it
    years = sorted(int(x) for x in T["uwy"].unique())
    if len(years) < mn + 1:
        out["holdout"].append({"kind": OOT, "subject": str(years[-1]), "policyholders": 0,
                               "note": f"not run: {len(years)} UW year(s), {mn + 1} needed"})
    else:
        E = years[-1]
        te, est_t = _score(T[T["uwy"] < E], T[T["uwy"] == E], ben)
        out["holdout"].append(_hrow(OOT, str(E), te, est_t, "" if est_t["k"] is not None else "no K found on the years before: Z = 0"))
        out["scored"] += _scored(OOT, str(E), te)
        if len(te) and "group_size_band" in e.columns:
            band = e[e["uwy"] == E].groupby(PH + ["group_size_band"], sort=True, as_index=False)["ly"].sum() \
                .sort_values(PH + ["ly", "group_size_band"]).groupby(PH, sort=True, as_index=False).tail(1)[PH + ["group_size_band"]]
            te = te.merge(band, on=PH, how="left")
            for lv, gq in te.groupby("group_size_band", sort=True):
                out["levels"].append({"factor": "group_size_band", "level": lv, "policyholders": int(len(gq)),
                                      "ly": sig(float(gq["ly"].sum())), "actual": sig(float(gq["A"].sum())),
                                      "expected": sig(float((gq["p_blend"] * gq["E"]).sum())),
                                      "z": _band_z(c[c["benefit"].isin(ben)], gq.assign(uwy=E))})
    # out-of-cedant: each cedant's latest UW years from its own earlier years, base rates and K from the others
    for p in sorted(T["pool_id"].unique()):
        own, rest = T[T["pool_id"] == p], T[T["pool_id"] != p]
        if not len(rest) or len(years) < mn + 1:
            out["holdout"].append({"kind": OOC, "subject": p, "policyholders": 0, "note": "not scored: no other cedant or too few UW years"})
            continue
        E = int(own["uwy"].max())
        te, est_c = _score(own[own["uwy"] < E], own[own["uwy"] == E], ben, k_rows=rest)
        out["holdout"].append(_hrow(OOC, p, te, est_c, "" if len(te) else "not scored: no policyholder with the minimum UW years before its latest"))
        out["scored"] += _scored(OOC, p, te)
    return out

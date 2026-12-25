"""M5, large loss and tail (SPEC Stream 4 model ladder: "Annual cost per claimant; threshold from the mean-excess plot;
generalised Pareto fit; excess frequency per 1,000 LY by segment. What sits above a retention, for XoL and stop loss?").

  mean_excess    the mean-excess table: at each threshold, the claimants above it and their mean cost above it
  gpd_fit        the generalised Pareto fitted to the costs above a threshold by maximum likelihood
  gpd_sf, excess, layer   what the fitted tail gives above a retention

The likelihood is solved in-house in one dimension (the profile likelihood in shape / scale), with every sum taken
exactly (math.fsum) and every logarithm one number at a time, so that the same claimants give the same figures on every
machine. It is held to scipy's fit (D-8: "scipy (GPD likelihood, distributions)") in tests/test_m5.py."""
import math


def mean_excess(x, thresholds):
    """[(threshold, claimants above, mean cost above the threshold)] for sorted or unsorted costs x."""
    xs = sorted(float(v) for v in x)
    out = []
    for u in thresholds:
        above = [v - u for v in xs if v > u]
        out.append((float(u), len(above), math.fsum(above) / len(above) if above else None))
    return out


def _profile(y, theta):
    """(log-likelihood, shape) of the generalised Pareto at theta = shape / scale, the scale profiled out."""
    n = len(y)
    if abs(theta) < 1e-12:                                   # the exponential limit
        m = math.fsum(y) / n
        return -n * math.log(m) - n, 0.0
    s = math.fsum(math.log1p(theta * v) for v in y)
    xi = s / n
    if xi == 0 or xi / theta <= 0:
        return -math.inf, xi
    return -n * math.log(xi / theta) - s - n, xi


def _slope(y, theta):
    """Slope of the profile log-likelihood in theta, per cost (theta not 0, 1 + theta x cost > 0 for every cost)."""
    n = len(y)
    xi = math.fsum(math.log1p(theta * v) for v in y) / n
    d = math.fsum(v / (1.0 + theta * v) for v in y) / n
    return 1.0 / theta - d / xi - d


def _root(y, theta, top):
    """theta where the slope of the profile likelihood is nil, looked for next to the top a search on the value found.
    A likelihood is flat at its top: a search on its value places the top to about eight digits and leaves the rest
    to the machine's arithmetic (laptop run of 0.8.0: the ninth digit of the shape differed from the cloud's, and with
    it five tables). The slope crosses zero there, and its crossing is found to the last digits. Returns theta
    unchanged where there is no crossing to find (the exponential limit, a top on the edge of the range)."""
    from scipy import optimize
    w = abs(theta) * 1e-4
    a, c = theta - w, theta + w
    if w == 0.0 or abs(theta) < 1e-12 or a <= -1.0 / top:
        return theta
    ga, gc = _slope(y, a), _slope(y, c)
    if not (math.isfinite(ga) and math.isfinite(gc) and ga > 0.0 > gc):
        return theta
    return float(optimize.brentq(lambda t: _slope(y, t), a, c, xtol=abs(theta) * 1e-15, rtol=8.9e-16, maxiter=200))


def gpd_fit(y):
    """Maximum likelihood for costs above the threshold y (each > 0). Returns a dict: xi (shape), sigma (scale),
    loglik, n, and the large-sample standard errors and correlation of the two (valid for xi > -0.5)."""
    from scipy import optimize
    y = [float(v) for v in y if v > 0]
    n = len(y)
    if n < 2:
        raise ValueError("a tail needs at least two costs above the threshold")
    top, mean = max(y), math.fsum(y) / n
    lo = -1.0 / top * (1.0 - 1e-9)
    # a first look on a grid in theta x mean (free of the money unit), then the best point's neighbourhood by Brent,
    # then the point next to it where the slope is nil (_root)
    grid = sorted({lo * f for f in (0.999, 0.9, 0.7, 0.5, 0.3, 0.1, 0.03, 0.01)} | {0.0} |
                  {(10.0 ** (k / 4.0)) / mean for k in range(-16, 17)})
    val = [_profile(y, t)[0] for t in grid]
    b = max(range(len(grid)), key=lambda i: val[i])
    a, c = grid[max(b - 1, 0)], grid[min(b + 1, len(grid) - 1)]
    theta = grid[b]
    if c > a:
        r = optimize.minimize_scalar(lambda t: -_profile(y, t)[0], bounds=(a, c), method="bounded",
                                     options={"xatol": abs(c - a) * 1e-12})
        if -r.fun >= val[b]:
            theta = _root(y, float(r.x), top)
    ll, xi = _profile(y, theta)
    sigma = mean if abs(theta) < 1e-12 else xi / theta
    out = {"xi": xi, "sigma": sigma, "loglik": ll, "n": n, "se_xi": None, "se_sigma": None, "corr": None}
    if xi > -0.5:
        out["se_xi"] = (1.0 + xi) / math.sqrt(n)
        out["se_sigma"] = sigma * math.sqrt(2.0 * (1.0 + xi) / n)
        out["corr"] = -1.0 / math.sqrt(2.0 * (1.0 + xi))
    return out


def gpd_sf(z, xi, sigma):
    """P(cost above the threshold > z) under the fitted tail."""
    if z <= 0:
        return 1.0
    if abs(xi) < 1e-12:
        return math.exp(-z / sigma)
    t = 1.0 + xi * z / sigma
    return 0.0 if t <= 0 else t ** (-1.0 / xi)


def excess(z, xi, sigma):
    """Expected cost above threshold + z, per claimant above the threshold: P(above) x mean cost above. Needs xi < 1
    (a tail with xi of 1 or more has no mean)."""
    if xi >= 1:
        return math.inf
    sf = gpd_sf(z, xi, sigma)
    return 0.0 if sf == 0.0 else sf * (sigma + xi * max(z, 0.0)) / (1.0 - xi)


def end_point(xi, sigma):
    """The cost above the threshold where a bounded tail (shape below 0) ends; None for a tail with no end."""
    return -sigma / xi if xi < -1e-12 else None


def layer(z, width, xi, sigma):
    """Expected cost in the layer from threshold + z to threshold + z + width, per claimant above the threshold."""
    return excess(z, xi, sigma) - excess(z + width, xi, sigma)


def quantile(p, xi, sigma):
    """The cost above the threshold exceeded with probability 1 - p."""
    if abs(xi) < 1e-12:
        return -sigma * math.log1p(-p)
    return sigma / xi * ((1.0 - p) ** (-xi) - 1.0)


# ------------------------------------------------------------------------------------------------- the model
# What follows reads the spec (control/models.json, M5) and holds no figure of its own.
ALL = "All"
HEAD = ["market"]


def _S():
    from . import modeldata
    return modeldata.spec("M5")


def minimum():
    from . import control
    return int(control.load("thresholds")["model_minimums"]["M5"]["claimants_above_threshold"])


def candidates():
    return sorted({float(v) for v in _S()["threshold"]["candidates_aed"]})


def level():
    return float(_S()["range"]["level"])


def thin_share():
    from . import control
    return float(control.threshold("G4.2")["level_exposure_min_share"])


def seed_of(*parts):
    """The seed of one market's draws, from the spec's seed and the market's name."""
    import hashlib
    s = "|".join(str(p) for p in (_S()["bootstrap"]["seed"],) + tuple(parts))
    return int(hashlib.sha256(s.encode("utf-8")).hexdigest()[:12], 16)


def usable(f):
    """A fitted tail the model may use: the shape inside the spec's bounds (a mean exists, the likelihood is regular)."""
    M = _S()["method"]
    return f is not None and float(M["shape_min"]) < f["xi"] < float(M["shape_max"])


def _zq(tests=1):
    """The normal quantile of the two-sided range at the spec's level, shared between tests (Bonferroni)."""
    from scipy import stats
    return float(stats.norm.ppf(1.0 - (1.0 - level()) / (2.0 * max(int(tests), 1))))


def table(xs, cands=None):
    """The mean-excess table of claimant-year costs xs: one row per candidate threshold with the claimants above it,
    their mean cost above it and its spread, and the tail fitted from it where it holds the model's minimum."""
    xs = sorted(float(v) for v in xs)
    rows = []
    for u in (candidates() if cands is None else cands):
        y = [v - u for v in xs if v > u]
        n = len(y)
        r = {"threshold": float(u), "claimants": n, "mean_excess": None, "sd": None, "s1": math.fsum(y),
             "s2": math.fsum(v * v for v in y), "fit": None, "tested": [], "out": []}
        if n:
            r["mean_excess"] = r["s1"] / n
        if n > 1:
            m = r["mean_excess"]
            r["sd"] = math.sqrt(math.fsum((v - m) ** 2 for v in y) / (n - 1))
        if n >= minimum():
            r["fit"] = gpd_fit(y)
        rows.append(r)
    return rows


def implied(f, u, v):
    """The mean cost above v that the tail fitted from u gives (v at or above u)."""
    return (f["sigma"] + f["xi"] * (v - u)) / (1.0 - f["xi"])


def in_line(rows):
    """For every candidate with a usable tail: the higher candidates it is tested at (those holding the minimum
    themselves) and the ones whose mean cost above them lies outside the range around what its tail gives."""
    for i, r in enumerate(rows):
        if not usable(r["fit"]):
            continue
        hi = [q for q in rows[i + 1:] if q["claimants"] >= minimum() and q["sd"] is not None]
        z = _zq(len(hi))
        for q in hi:
            e = implied(r["fit"], r["threshold"], q["threshold"])
            half = z * q["sd"] / math.sqrt(q["claimants"])
            r["tested"].append(q["threshold"])
            if abs(e - q["mean_excess"]) > half:
                r["out"].append(q["threshold"])
    return rows


def choose(rows, override=None):
    """(index of the row the tail is fitted from or None, how it was chosen or why none was)."""
    T = _S()["threshold"]["texts"]
    if override is not None:
        i = [k for k, r in enumerate(rows) if r["threshold"] == float(override)][0]
        r = rows[i]
        if r["claimants"] < minimum():
            return None, T["override_thin"].format(n=r["claimants"], need=minimum(), u=r["threshold"])
        if not usable(r["fit"]):
            return None, T["override_shape"].format(u=r["threshold"], xi=r["fit"]["xi"])
        return i, T["override"]
    if not rows or rows[0]["claimants"] < minimum():
        return None, T["thin"].format(n=rows[0]["claimants"] if rows else 0, need=minimum())
    for i, r in enumerate(rows):
        if usable(r["fit"]) and not r["out"]:
            if r["tested"]:
                return i, T["chosen"].format(n=len(r["tested"]))
            # no higher candidate holds the minimum, so this one cannot be tested: taken only where it is the lowest
            # candidate (nothing was turned down before it), never after lower candidates were turned down
            return (i, T["untested"]) if i == 0 else (None, T["none_untested"].format(u=r["threshold"]))
    return None, T["none"]


def rates(n_s, ly_s, one=False):
    """Claimants above the threshold per 1,000 life-years by segment: {segment: (rate used, rate of its own, basis)}.
    A segment under the thin share of the market's life-years takes the market's rate (G4.2's 1% rule); with one=True
    every segment does (the owner's choice for the market, spec M5 frequency.one_rate_markets)."""
    F = _S()["frequency"]["texts"]
    ly = math.fsum(ly_s.values())
    n = sum(n_s.values())
    mkt = n / ly * 1000.0 if ly > 0 else None
    out = {ALL: (mkt, mkt, F["own"])}
    for s in sorted(ly_s):
        own = n_s.get(s, 0) / ly_s[s] * 1000.0 if ly_s[s] > 0 else None
        thin = ly_s[s] < thin_share() * ly or own is None
        out[s] = (mkt if one or thin else own, own, F["one"] if one else F["thin"] if thin else F["own"])
    return out


def one_rate(market):
    return market in (_S()["frequency"].get("one_rate_markets") or [])


def expected(rt, mix):
    """Claimants above the threshold expected on a mix of life-years {segment: life-years}; a segment the fit did not
    hold takes the market's rate."""
    return math.fsum(v * (rt[s][0] if s in rt else rt[ALL][0]) / 1000.0 for s, v in sorted(mix.items()))


def poisson_range(n, lvl=None):
    """The exact range of a Poisson count's mean, given n seen."""
    from scipy import stats
    a = (1.0 - (level() if lvl is None else lvl)) / 2.0
    lo = 0.0 if n == 0 else float(stats.chi2.ppf(a, 2 * n)) / 2.0
    return lo, float(stats.chi2.ppf(1.0 - a, 2 * n + 2)) / 2.0


def draw(us, xi, sigma):
    """Costs above the threshold at the uniform numbers us, one number at a time (the same on every machine)."""
    if abs(xi) < 1e-12:
        return [-sigma * math.log1p(-u) for u in us]
    return [sigma / xi * math.expm1(-xi * math.log1p(-u)) for u in us]


def bootstrap(f, n_s, seed):
    """Parametric bootstrap of one fitted tail: the claimants of each segment drawn again as Poisson counts, their
    costs above the threshold from the fitted tail, and the tail fitted again. Returns a list with one entry per
    resample: (counts by segment, shape, scale), or None where the resample gave no usable tail."""
    import numpy as np
    from scipy import stats
    B = _S()["bootstrap"]
    rng = np.random.default_rng(int(seed))
    segs = sorted(n_s)
    out = []
    for _ in range(int(B["resamples"])):
        ns = {s: int(stats.poisson.ppf(u, n_s[s])) if n_s[s] > 0 else 0 for s, u in zip(segs, rng.random(len(segs)))}
        n = sum(ns.values())
        if n < 2:
            out.append(None)
            continue
        g = gpd_fit(draw(rng.random(n).tolist(), f["xi"], f["sigma"]))
        out.append((ns, g["xi"], g["sigma"]) if usable(g) else None)
    return out


def pct(vals, lvl=None):
    """(low, high) of the range at the spec's level over the resamples' values."""
    import numpy as np
    a = (1.0 - (level() if lvl is None else lvl)) / 2.0
    v = np.sort(np.asarray(vals, dtype=float))
    return float(np.quantile(v, a)), float(np.quantile(v, 1.0 - a))


def quantile_rows(y, u, f):
    """The quantile plot of the costs above the threshold (y sorted, each above 0): for every probability of the spec
    the actual cost passed by a share 1 - p of the claimant-years, the fitted one, and the sampling range of the actual
    one from the order of the costs (no assumption on their distribution), at the spec's level shared between the
    points. inside: 1 or 0 where both ends of the range exist, None where the sample is too small to give one."""
    from scipy import stats
    P = [float(p) for p in _S()["quantiles"]["probabilities"]]
    al = (1.0 - level()) / (2.0 * len(P))
    n = len(y)
    rows = []
    for p in P:
        k = max(int(math.ceil(p * n)), 1)
        k_lo, k_hi = int(stats.binom.ppf(al, n, p)), int(stats.binom.ppf(1.0 - al, n, p)) + 1
        a = u + y[k_lo - 1] if k_lo >= 1 else None
        b_ = u + y[k_hi - 1] if k_hi <= n else None
        fq = u + quantile(p, f["xi"], f["sigma"])
        rows.append({"p": p, "claimants": n, "actual": u + y[k - 1], "fitted": fq, "lo": a, "hi": b_,
                     "inside": int(a <= fq <= b_) if a is not None and b_ is not None else None})
    return rows


def cost_above(r, u, f, shape):
    """Expected cost above retention r per claimant above the threshold u: fitted where r is at or above u; below it,
    the actual cost between r and u (shape: the market's claimant-years above the lowest candidate) and the fitted
    cost above u. Returns (cost, claimants above r per claimant above u, basis key)."""
    if r >= u:
        return excess(r - u, f["xi"], f["sigma"]), gpd_sf(r - u, f["xi"], f["sigma"]), "fitted"
    n_u = sum(1 for x in shape if x > u)
    lay = math.fsum(min(x, u) - r for x in shape if x > r)
    return lay / n_u + excess(0.0, f["xi"], f["sigma"]), sum(1 for x in shape if x > r) / n_u, "mixed"


TABLES = {
    "m5_fit": HEAD + ["status", "threshold", "threshold_basis", "claimants", "life_years", "rate_per_1000", "xi", "sigma",
                      "se_xi", "se_sigma", "loglik", "mean_excess_fitted", "mean_excess_actual", "cost_per_ly", "cost_lo",
                      "cost_hi", "cost_per_ly_actual", "years", "cedants", "segments", "resamples", "resamples_used", "note"],
    "m5_mean_excess": HEAD + ["threshold", "claimants", "mean_excess", "sd", "lo", "hi", "xi", "sigma", "usable", "tested",
                              "out_of_line", "chosen", "fitted", "ae", "z"],
    "m5_frequency": HEAD + ["kind", "level", "claimants", "life_years", "rate_per_1000", "lo", "hi", "rate_used", "basis",
                            "in_fit", "expected", "ae", "z"],
    "m5_retentions": HEAD + ["segment", "retention", "basis", "rate_per_1000", "mean_cost_above", "cost_per_ly", "lo", "hi",
                             "claimants_actual", "cost_per_ly_actual"],
    "m5_quantiles": HEAD + ["p", "claimants", "actual", "fitted", "lo", "hi", "inside"],
    "m5_holdout": HEAD + ["kind", "level", "train_claimants", "life_years", "xi", "sigma", "expected_claimants",
                          "actual_claimants", "n_lo", "n_hi", "expected_cost", "actual_cost", "cost_lo", "cost_hi",
                          "pool_claimants", "retention", "baseline_cost", "status"],
    "m5_exposure": HEAD + ["segment", "pool_id", "uwy", "in_fit", "life_years"],
    "m5_notes": HEAD + ["note"],
}


def retentions():
    """The retentions of the table: the spec's list and the large-claim cap (D-7), none below the lowest candidate."""
    from . import control
    cap = float(control.load("thresholds")["large_claim"]["provisional_threshold_aed"])
    return sorted(r for r in {float(v) for v in _S()["retentions"]["retentions_aed"]} | {cap} if r >= candidates()[0])


def _by(rows, key, val):
    out = {}
    for r in rows:
        out.setdefault(key(r), []).append(val(r))
    return out


def _tail(C, Lm, u, one=False):
    """The tail of claimant-years C [(segment, cost)] above u and the rates on life-years Lm {segment: life-years}.
    Returns (fit or None, claimants by segment, rates)."""
    y = [x - u for _s, x in C if x > u]
    n_s = {s: 0 for s in Lm}
    for s, x in C:
        if x > u:
            n_s[s] = n_s.get(s, 0) + 1
    f = gpd_fit(y) if len(y) >= 2 else None
    return f, n_s, rates(n_s, Lm, one)


def _sum(d):
    return {k: math.fsum(v) for k, v in d.items()}


def fit_market(market, C, L, with_bootstrap=True, progress=None):
    """One market. C: claimant-years above the lowest candidate, [(segment, pool_id, uwy, closed, cost)];
    L: life-years, [(segment, pool_id, uwy, closed, life-years)]. Returns the rows of every table."""
    from . import bench
    from .glm import sig
    S = _S()
    say = progress or (lambda m: None)
    H = {"market": market}
    out = {t: [] for t in TABLES}
    note = lambda t: out["m5_notes"].append({**H, "note": t})                                   # noqa: E731
    for (s, p, w, c), v in sorted(_sum(_by(L, lambda r: r[:4], lambda r: r[4])).items()):
        out["m5_exposure"].append({**H, "segment": s, "pool_id": p, "uwy": w, "in_fit": int(bool(c)), "life_years": sig(v)})
    Cc = [(s, p, w, x) for s, p, w, c, x in C if c]
    Lc = [(s, p, w, v) for s, p, w, c, v in L if c and v > 0]
    ly_s = _sum(_by(Lc, lambda r: r[0], lambda r: r[3]))
    ly = math.fsum(ly_s.values())
    years = sorted({w for _s, _p, w, _v in Lc})
    open_ = sorted({w for _s, _p, w, c, v in L if not c and v > 0})
    if open_:
        note(S["years"]["texts"]["open"].format(years=", ".join(str(w) for w in open_)))
    fit = {**H, **{c: None for c in TABLES["m5_fit"][1:]}, "life_years": sig(ly), "years": ";".join(str(w) for w in years),
           "cedants": len({p for _s, p, _w, _v in Lc}), "segments": len(ly_s), "note": ""}
    over = (S["threshold"].get("override_aed") or {}).get(market)
    cands = sorted(set(candidates()) | ({float(over)} if over is not None else set()))
    rows = in_line(table([x for _s, _p, _w, x in Cc], cands))
    i, basis = (None, S["years"]["texts"]["none"]) if not Lc else choose(rows, over)
    z1 = _zq()
    f = rows[i]["fit"] if i is not None else None
    u = rows[i]["threshold"] if i is not None else None
    for k, r in enumerate(rows):
        half = z1 * r["sd"] / math.sqrt(r["claimants"]) if r["sd"] is not None else None
        fv = implied(f, u, r["threshold"]) if f is not None and r["threshold"] >= u else None
        zc = bench.credibility(r["claimants"], r["claimants"], r["s1"], r["s2"])[0] if r["claimants"] else 0.0
        out["m5_mean_excess"].append({
            **H, "threshold": r["threshold"], "claimants": r["claimants"], "mean_excess": sig(r["mean_excess"]), "sd": sig(r["sd"]),
            "lo": sig(r["mean_excess"] - half) if half is not None else None,
            "hi": sig(r["mean_excess"] + half) if half is not None else None,
            "xi": sig(r["fit"]["xi"]) if r["fit"] else None, "sigma": sig(r["fit"]["sigma"]) if r["fit"] else None,
            "usable": int(usable(r["fit"])) if r["fit"] else None, "tested": len(r["tested"]) if usable(r["fit"]) else None,
            "out_of_line": ";".join(f"{v:.0f}" for v in r["out"]), "chosen": int(k == i), "fitted": sig(fv),
            "ae": sig(r["mean_excess"] / fv) if fv and r["mean_excess"] is not None else None, "z": round(zc, 6)})
    if i is None:
        fit["status"] = f"not fitted: {basis}"
        out["m5_fit"].append(fit)
        return out
    shape = [x for _s, _p, _w, x in Cc]
    y = sorted(x - u for x in shape if x > u)
    n = len(y)
    one = one_rate(market)
    _f, n_s, rt = _tail([(s, x) for s, _p, _w, x in Cc], ly_s, u, one)
    say(f"M5 {market}: threshold {u:,.0f}, {n} claimant-years above it, shape {f['xi']:.3f}")
    B = bootstrap(f, n_s, seed_of(market)) if with_bootstrap else None
    valid = [b for b in B if b] if B else []
    enough = bool(B) and len(valid) >= float(S["bootstrap"]["min_valid_share"]) * len(B)
    rb = [rates(b[0], ly_s, one) for b in valid] if enough else []
    m_fit = excess(0.0, f["xi"], f["sigma"])
    lo = hi = None
    if enough:
        lo, hi = pct([r_[ALL][0] / 1000.0 * excess(0.0, b[1], b[2]) for r_, b in zip(rb, valid)])
    elif B:
        fit["note"] = S["bootstrap"]["texts"]["few"].format(n=len(valid), of=len(B))
    fit.update({"status": "fitted", "threshold": u, "threshold_basis": basis, "claimants": n, "rate_per_1000": sig(rt[ALL][0]),
                "xi": sig(f["xi"]), "sigma": sig(f["sigma"]), "se_xi": sig(f["se_xi"]), "se_sigma": sig(f["se_sigma"]),
                "loglik": sig(f["loglik"]), "mean_excess_fitted": sig(m_fit), "mean_excess_actual": sig(math.fsum(y) / n),
                "cost_per_ly": sig(rt[ALL][0] / 1000.0 * m_fit), "cost_lo": sig(lo), "cost_hi": sig(hi),
                "cost_per_ly_actual": sig(math.fsum(y) / ly), "resamples": len(B) if B else 0,
                "resamples_used": len(valid) if B else 0})
    out["m5_fit"].append(fit)
    note(S["threshold"]["texts"]["note"].format(u=u, basis=basis))
    # ---- frequency: the market, its segments, its UW years (those left out too) and its cedants
    def frow(kind, lv, k, v, used=None, basis_="", in_fit=1, exp=None):
        a, b_ = poisson_range(k)
        return {**H, "kind": kind, "level": lv, "claimants": k, "life_years": sig(v), "rate_per_1000": sig(k / v * 1000.0),
                "lo": sig(a / v * 1000.0), "hi": sig(b_ / v * 1000.0), "rate_used": sig(used), "basis": basis_, "in_fit": in_fit,
                "expected": sig(exp), "ae": sig(k / exp) if exp else None,
                "z": round(min(1.0, math.sqrt(k / bench.n_full(0.0))), 6) if exp is not None else None}
    out["m5_frequency"].append(frow("market", ALL, n, ly, rt[ALL][0], rt[ALL][2]))
    for s in sorted(ly_s):
        out["m5_frequency"].append(frow("segment", s, n_s.get(s, 0), ly_s[s], rt[s][0], rt[s][2]))
        if rt[s][2] == S["frequency"]["texts"]["thin"]:
            note(S["frequency"]["texts"]["note"].format(segment=s, share=ly_s[s] / ly))
    if one:
        note(S["frequency"]["texts"]["one_note"])
    ly_w = _sum(_by([r for r in L if r[4] > 0], lambda r: (r[2], bool(r[3])), lambda r: r[4]))
    mix_w = {}
    for s, _p, w, v in Lc:
        mix_w.setdefault(w, {}).setdefault(s, []).append(v)
    for (w, c), v in sorted(ly_w.items()):
        k = sum(1 for _s, _p, w2, c2, x in C if w2 == w and bool(c2) == c and x > u)
        # a closed year stands against the rates on its own mix: where cost inflation carries more claimants over a
        # fixed threshold each year, it shows here (gate G5.2)
        out["m5_frequency"].append(frow("year", str(w), k, v, in_fit=int(c), exp=expected(rt, _sum(mix_w[w])) if c else None))
    mix_p = {}
    for s, p, _w, v in Lc:
        mix_p.setdefault(p, {}).setdefault(s, []).append(v)
    for p in sorted(mix_p):
        k = sum(1 for _s, p2, _w, x in Cc if p2 == p and x > u)
        mix = _sum(mix_p[p])
        out["m5_frequency"].append(frow("cedant", p, k, math.fsum(mix.values()), exp=expected(rt, mix)))
    # ---- what sits above each retention
    below = [r for r in retentions() if r < u]
    if below:
        note(S["retentions"]["texts"]["below"].format(n=len(below), u=u))
    end = end_point(f["xi"], f["sigma"])
    beyond = [r for r in retentions() if end is not None and r - u >= end]
    if beyond:
        note(S["retentions"]["texts"]["beyond"].format(n=len(beyond), end=u + end))
    for seg in [ALL] + sorted(ly_s):
        v = ly if seg == ALL else ly_s[seg]
        own = [x for s, _p, _w, x in Cc if seg == ALL or s == seg]
        for r in retentions():
            c, share, key = cost_above(r, u, f, shape)
            a = b_ = None
            if enough and r >= u:
                a, b_ = pct([r_.get(seg, r_[ALL])[0] / 1000.0 * excess(r - u, b[1], b[2]) for r_, b in zip(rb, valid)])
            out["m5_retentions"].append({
                **H, "segment": seg, "retention": r, "basis": S["retentions"]["texts"][key],
                "rate_per_1000": sig(rt[seg][0] * share), "mean_cost_above": sig(c / share) if share > 0 else None,
                "cost_per_ly": sig(rt[seg][0] / 1000.0 * c), "lo": sig(a), "hi": sig(b_),
                "claimants_actual": sum(1 for x in own if x > r),
                "cost_per_ly_actual": sig(math.fsum(x - r for x in own if x > r) / v)})
    # ---- quantile plot: the cost exceeded by a share 1 - p of the claimants above the threshold
    for q in quantile_rows(y, u, f):
        out["m5_quantiles"].append({**H, **q, "actual": sig(q["actual"]), "fitted": sig(q["fitted"]), "lo": sig(q["lo"]),
                                    "hi": sig(q["hi"])})
    out["m5_holdout"] = [{**H, **r} for r in holdouts(market, Cc, Lc, u, with_bootstrap)]
    return out


def holdouts(market, Cc, Lc, u, with_bootstrap=True):
    """Out-of-time: the tail and the rates fitted on the UW years before the latest closed one, against that year;
    and, for information, the cost of that year above each retention at or above the threshold, as the fitted tail gives
    it and as the burning cost of the years before gives it (their actual cost above it per life-year).
    Out-of-cedant: each cedant in turn left out of the fit and predicted on its own mix, beside the plain pool
    average of the others (their claimants above the threshold per life-year, all segments together: the baseline of
    gate G5.3). The threshold is the one the whole fit chose."""
    import numpy as np
    from scipy import stats
    from .glm import sig
    T = _S()["holdout"]["texts"]
    cols = TABLES["m5_holdout"][1:]
    years = sorted({w for _s, _p, w, _v in Lc})
    blank = {c: None for c in cols}
    one_ = one_rate(market)
    joint = 1.0 - (1.0 - level()) / 2.0          # two figures of the year are judged: together they hold at the spec's level
    more = []

    def one(kind, lv, train_c, train_l, test_c, test_l, seed=None, pool_rate=False):
        r = {**blank, "kind": kind, "level": lv}
        ly_tr = _sum(_by(train_l, lambda q: q[0], lambda q: q[3]))
        mix = _sum(_by(test_l, lambda q: q[0], lambda q: q[3]))
        r["life_years"] = sig(math.fsum(mix.values()))
        act = [x - u for _s, _p, _w, x in test_c if x > u]
        r.update({"actual_claimants": len(act), "actual_cost": sig(math.fsum(act))})
        f, n_s, rt = _tail([(s, x) for s, _p, _w, x in train_c], ly_tr, u, one_) if ly_tr else (None, {}, None)
        k = sum(n_s.values())
        r["train_claimants"] = k
        if k < minimum():
            r["status"] = T["thin"].format(n=k, need=minimum())
            return r
        if not usable(f):
            r["status"] = T["shape"].format(xi=f["xi"])
            return r
        en = expected(rt, mix)
        r.update({"xi": sig(f["xi"]), "sigma": sig(f["sigma"]), "expected_claimants": sig(en),
                  "expected_cost": sig(en * excess(0.0, f["xi"], f["sigma"])), "status": T["tested"]})
        if pool_rate:
            r["pool_claimants"] = sig(rt[ALL][0] / 1000.0 * math.fsum(mix.values()))
        if kind == "out_of_time":
            ly_a, ly_b = math.fsum(ly_tr.values()), math.fsum(mix.values())
            for rr in retentions():
                if rr < u:
                    continue
                tr = [x - rr for _s, _p, _w, x in train_c if x > rr]
                te = [x - rr for _s, _p, _w, x in test_c if x > rr]
                more.append({**blank, "kind": "out_of_time_above", "level": f"{lv} above {rr:.0f}", "retention": rr,
                             "train_claimants": len(tr), "life_years": r["life_years"],
                             "expected_claimants": sig(en * gpd_sf(rr - u, f["xi"], f["sigma"])), "actual_claimants": len(te),
                             "expected_cost": sig(en * excess(rr - u, f["xi"], f["sigma"])), "actual_cost": sig(math.fsum(te)),
                             "baseline_cost": sig(math.fsum(tr) / ly_a * ly_b), "status": T["tested"]})
        if seed is not None:
            B = bootstrap(f, n_s, seed_of(*seed))
            valid = [b for b in B if b]
            if len(valid) >= float(_S()["bootstrap"]["min_valid_share"]) * len(B):
                rng = np.random.default_rng(seed_of(*seed, "draw"))
                ns, cs = [], []
                for b in valid:                              # a year drawn from each resample's rates and tail
                    m = int(stats.poisson.ppf(rng.random(), expected(rates(b[0], ly_tr, one_), mix)))
                    ns.append(m)
                    cs.append(math.fsum(draw(rng.random(m).tolist(), b[1], b[2])))
                (a0, b0), (a, b_) = pct(ns, joint), pct(cs, joint)
                r["n_lo"], r["n_hi"], r["cost_lo"], r["cost_hi"] = sig(a0), sig(b0), sig(a), sig(b_)
        return r

    if len(years) < 2:
        rows = [{**blank, "kind": "out_of_time", "level": str(years[-1]) if years else "", "status": T["one_year"]}]
    else:
        E = years[-1]
        rows = [one("out_of_time", str(E), [q for q in Cc if q[2] < E], [q for q in Lc if q[2] < E],
                    [q for q in Cc if q[2] == E], [q for q in Lc if q[2] == E],
                    seed=(market, "time") if with_bootstrap else None)] + more
    cedants = sorted({q[1] for q in Lc})
    for p in cedants if len(cedants) > 1 else []:
        rows.append(one("out_of_cedant", p, [q for q in Cc if q[1] != p], [q for q in Lc if q[1] != p],
                        [q for q in Cc if q[1] == p], [q for q in Lc if q[1] == p], pool_rate=True))
    return rows


# ------------------------------------------------------------------------------------------------- the base tables
def read(con):
    """After modeldata.prepare(con, ...): the claimant-years above the lowest candidate threshold and the life-years
    of every market, {market: (C, L)} as fit_market takes them, and the counts of what was left out.
    A claimant-year is one claimant in one UW year of one run (bench.json credibility.claimant_year), the developed
    amount of its lines counted in experience added up; it sits in the segment that holds most of its cost."""
    from . import modeldata
    Y = _S()["years"]
    floor = min(candidates() + [float(v) for v in (_S()["threshold"].get("override_aed") or {}).values()])
    vm = modeldata.MONTH.format(d="(CAST(valuation_date AS DATE) + INTERVAL 1 DAY)")
    con.execute(f"""CREATE OR REPLACE TEMP TABLE m5_y AS
        SELECT submission_id, "UWY" AS uwy,
               coalesce(bool_and(mature) AND max({vm}) >= 12 * ("UWY" + 1) + {int(Y['term_months'])}, false) AS closed
        FROM m_e0 GROUP BY 1, 2""")
    L = con.execute("""SELECT coalesce(x.market, ''), coalesce(x.segment, ''), x.pool_id, x.uwy, coalesce(y.closed, false), sum(x.ly)
                       FROM mx x LEFT JOIN m5_y y ON y.submission_id = x.submission_id AND y.uwy = x.uwy
                       WHERE x.full_use GROUP BY ALL HAVING sum(x.ly) > 0 ORDER BY ALL""").fetchall()
    C = con.execute(f"""
        WITH a AS (SELECT submission_id, claimant_token, uwy, min(pool_id) AS pool_id, coalesce(market, '') AS market,
                          coalesce(segment, '') AS segment, sum(amount) AS amt
                   FROM mc WHERE full_use AND linked AND claimant_token IS NOT NULL GROUP BY ALL),
             b AS (SELECT *, sum(amt) OVER (PARTITION BY submission_id, claimant_token, uwy) AS x,
                          row_number() OVER (PARTITION BY submission_id, claimant_token, uwy
                                             ORDER BY amt DESC, market, segment) AS rk FROM a)
        SELECT b.market, b.segment, b.pool_id, b.uwy, coalesce(y.closed, false), b.x
        FROM b LEFT JOIN m5_y y ON y.submission_id = b.submission_id AND y.uwy = b.uwy
        WHERE b.rk = 1 AND b.x > {float(floor)} ORDER BY ALL""").fetchall()
    odd = {}
    (odd["no_token"], odd["unlinked"], tot, no_tok, unl) = con.execute("""
        SELECT count(*) FILTER (WHERE claimant_token IS NULL), count(*) FILTER (WHERE claimant_token IS NOT NULL AND NOT linked),
               coalesce(sum(amount), 0), coalesce(sum(amount) FILTER (WHERE claimant_token IS NULL), 0),
               coalesce(sum(amount) FILTER (WHERE claimant_token IS NOT NULL AND NOT linked), 0)
        FROM mc WHERE full_use""").fetchall()[0]
    odd["no_token_cost_share"] = round(float(no_tok) / float(tot), 6) if tot else 0.0
    odd["unlinked_cost_share"] = round(float(unl) / float(tot), 6) if tot else 0.0
    out = {}
    for m, s, p, w, c, v in L:
        out.setdefault(m, ([], []))[1].append((s, p, int(w), bool(c), float(v)))
    for m, s, p, w, c, x in C:
        out.setdefault(m, ([], []))[0].append((s, p, int(w), bool(c), float(x)))
    return out, {k: (v if k.endswith("_share") else int(v)) for k, v in odd.items()}


# ---------------------------------------------------------------------------------------------- synthetic claimants
def plant_claimants(life_years, seed, floor=None, limit=True):
    """Claimant-year costs drawn from the plant: (ordinary claimants, large claimants), each a numpy array.
    Large: plant.json large_loss (a Poisson number per life-year, a Pareto cost from its threshold, held at its limit).
    Ordinary: the made-up body of spec demonstration.large (lognormal, kept below the planted threshold so that the tail
    above it is exactly the planted one). floor: only the ordinary claimants above it are drawn (the others never
    reach a candidate threshold). limit=False leaves the planted limit off: the tail is then the planted Pareto all the
    way up."""
    import numpy as np
    from scipy import stats
    from . import modeldata, synth
    LL = synth.load_plant()["large_loss"]
    Bd = modeldata.spec()["demonstration"]["large"]["body"]
    rng = np.random.default_rng(int(seed))
    thr, alpha, cap = float(LL["threshold"]), float(LL["pareto_alpha"]), float(LL["cap"])
    n_t = int(rng.poisson(LL["rate_per_1000_ly"] * life_years / 1000.0))
    tail = thr * (1.0 - rng.random(n_t)) ** (-1.0 / alpha)
    if limit:
        tail = np.minimum(tail, cap)
    n_b = int(round(Bd["claimants_per_ly"] * life_years))
    mu, sg = math.log(Bd["median_aed"]), float(Bd["sigma"])
    p_hi = float(stats.norm.cdf((math.log(thr) - mu) / sg))
    p_lo = float(stats.norm.cdf((math.log(floor) - mu) / sg)) if floor else 0.0
    if floor:
        n_b = int(rng.binomial(n_b, (p_hi - p_lo) / p_hi))
    body = np.exp(mu + sg * stats.norm.ppf(p_lo + (p_hi - p_lo) * rng.random(n_b)))
    return body, tail


def planted_cost(r):
    """The planted cost per life-year above retention r (at or above the planted threshold), the planted limit left off."""
    from . import synth
    LL = synth.load_plant()["large_loss"]
    thr, a = float(LL["threshold"]), float(LL["pareto_alpha"])
    return LL["rate_per_1000_ly"] / 1000.0 * (r / thr) ** (-a) * r / (a - 1.0)


def recover_items(A):
    """The planted tail against what the model finds on a synthetic sample of claimant-years: the threshold, the shape
    and the cost per life-year above each retention of the spec. The planted limit is left off (spec M5 G4.1)."""
    from . import synth
    from .glm import sig
    LL = synth.load_plant()["large_loss"]
    body, tail = plant_claimants(A["sample_life_years"], A["sample_seed"], floor=candidates()[0], limit=False)
    rows = in_line(table(body.tolist() + tail.tolist(), candidates()))
    i, basis = choose(rows)
    if i is None:
        return [{"group": ALL, "kind": "fit", "what": "fit", "planted": None, "found": None, "basis": "fitted", "note": basis}]
    u, f, n = rows[i]["threshold"], rows[i]["fit"], rows[i]["claimants"]
    items = [{"group": ALL, "kind": "threshold", "what": "threshold the tail is fitted from", "planted": float(LL["threshold"]),
              "found": u, "basis": "equal", "claimants": n},
             {"group": ALL, "kind": "shape", "what": "tail shape (1 / the planted Pareto alpha)",
              "planted": round(1.0 / float(LL["pareto_alpha"]), 6), "found": sig(f["xi"], 6), "basis": "points"}]
    for r in A["retentions_aed"]:
        found = n / A["sample_life_years"] * excess(r - u, f["xi"], f["sigma"]) if r >= u else None
        items.append({"group": ALL, "kind": "cost", "retention": float(r), "what": f"cost per life-year above AED {r:,.0f}",
                      "planted": sig(planted_cost(float(r)), 6), "found": sig(found, 6),
                      "basis": "relative"})
    return items

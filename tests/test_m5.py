"""P6: model M5 (large loss and tail): the estimator against stored figures and scipy, the threshold rule, the rates,
how claimant-years are read from the base tables, and the model through its version, gates G4 and G5, card, review and
release. Synthetic data only. The fail-on-purpose cases of the gates are in test_gate_cases.py."""
import json
import math
import shutil

import numpy as np
from helpers import bench_pool, done, edit_parquet, ok, sign_flags, tmpdir
from scipy import integrate, stats

from meritai import contract as K
from meritai import bench, control, export, m5, modeldata, modeldemo, models, synth

MD, TH = control.load("models"), control.load("thresholds")
import helpers as _helpers  # noqa: E402
SIGNED_IN_FILE = _helpers.draft_specs()     # the suite starts from drafts, whatever the control file holds
S = MD["M5"]
LL = synth.load_plant()["large_loss"]
OWNER, REVIEWER = control.load("gates")["gates"]["G4"]["signer"], control.load("gates")["gates"]["G5"]["signer"]
MIN = TH["model_minimums"]["M5"]["claimants_above_threshold"]

# ---- the estimator. Reference figures: the in-house fit of costs laid on an even grid of probabilities, stored when the
# estimator was written so that a later change of it shows. They are its own output: what holds it to an independent
# source is the comparison with scipy.stats.genpareto.fit made in the same loop (scipy stops a little earlier and agrees
# to 7 digits). Stored again with 0.9.1: the figures of 0.8.0 came from a search on the likelihood's value, which places
# its top to about eight digits, and the laptop's fit differed from them in the ninth (laptop run 11). The fit now ends
# where the slope is nil, and the figures are held to eleven digits here and on the laptop.
REF = {(0.3, 100000.0, 400): (0.29574089012830335, 100313.26692871637, -5124.7176511203415),
       (0.0, 50000.0, 300): (-0.007318901763615897, 50307.858125864564, -3545.5793001865877),
       (-0.2, 80000.0, 500): (-0.20598962363719514, 80433.8188142914, -6044.600187553782),
       (0.8, 20000.0, 250): (0.7943810136298428, 20062.497442491414, -2925.247141506286)}
good = path = True
for (xi, sg, n), (rx, rs, rl) in REF.items():
    y = m5.draw([(i - 0.5) / n for i in range(1, n + 1)], xi, sg)
    f = m5.gpd_fit(y)
    c, _loc, sc = stats.genpareto.fit(y, floc=0)
    ll = float(stats.genpareto.logpdf(y, c, 0, sc).sum())
    good = good and abs(f["xi"] - rx) < 1e-11 and abs(f["sigma"] / rs - 1) < 1e-11 and abs(f["loglik"] / rl - 1) < 1e-12 \
        and abs(f["xi"] - c) < 1e-6 and abs(f["sigma"] / sc - 1) < 1e-6 and f["loglik"] >= ll - 1e-8 and f["n"] == n
    # the same costs in another money unit: every sum rounds differently, so the search takes another path, as it
    # does on another machine. The fit must not depend on the path
    for k in (3.0, 7.0, 0.1):
        g = m5.gpd_fit([v * k for v in y])
        path = path and abs(g["xi"] - f["xi"]) < 1e-11 and abs(g["sigma"] / k / f["sigma"] - 1) < 1e-11
ok(good, "generalised Pareto fit: shape, scale and likelihood of four reference samples (shapes 0.8, 0.3, 0 and -0.2) as stored, "
         "as scipy's fit gives them, and never below scipy's likelihood")
ok(path, "... and the same to eleven digits when the costs are in another money unit (the search then takes another path, "
         "as on another machine: the fit ends where the slope is nil, not where a search on the value stops)")
f = m5.gpd_fit(m5.draw([(i - 0.5) / 400 for i in range(1, 401)], 0.3, 100000.0))
ok(abs(f["se_xi"] - (1 + f["xi"]) / 20) < 1e-12 and abs(f["se_sigma"] - f["sigma"] * math.sqrt(2 * (1 + f["xi"]) / 400)) < 1e-9
   and abs(f["corr"] + 1 / math.sqrt(2 * (1 + f["xi"]))) < 1e-12,
   "... with the large-sample standard errors of shape and scale")
u_ = m5.gpd_fit([float(i) for i in range(1, 201)])
ok(u_["xi"] < -0.5 and u_["se_xi"] is None and not m5.usable(u_) and m5.usable(f),
   "costs spread evenly up to a hard top give a shape below -0.5: no standard error, and the model does not use such a tail")
try:
    m5.gpd_fit([5.0])
    ok(False, "a tail of one cost is refused")
except ValueError:
    ok(True, "a tail of one cost is refused")
num_ = integrate.quad(lambda t: m5.gpd_sf(t, 0.3, 100.0), 50.0, np.inf)[0]
ok(abs(m5.excess(50.0, 0.3, 100.0) / num_ - 1) < 1e-8 and abs(m5.excess(0.0, 0.3, 100.0) - 100.0 / 0.7) < 1e-9
   and abs(m5.layer(50.0, 200.0, 0.3, 100.0) - (m5.excess(50.0, 0.3, 100.0) - m5.excess(250.0, 0.3, 100.0))) < 1e-12
   and m5.excess(0.0, 1.0, 100.0) == math.inf,
   "the cost above a retention is the area under the tail (integrated numerically), a layer is the difference of two, and a "
   "shape of 1 has no mean")
ok(all(abs(m5.gpd_sf(m5.quantile(p, xi, 70.0), xi, 70.0) - (1 - p)) < 1e-12 for p in (0.5, 0.9, 0.99) for xi in (0.4, 0.0, -0.3))
   and m5.gpd_sf(-1.0, 0.4, 70.0) == 1.0 and m5.gpd_sf(1000.0, -0.3, 70.0) == 0.0,
   "quantile and tail probability undo each other for heavy, exponential and bounded tails")
e_ = m5.excess(1000.0, -0.3, 70.0)
ok(e_ == 0.0 and math.copysign(1.0, e_) == 1.0 and abs(m5.end_point(-0.3, 70.0) - 70.0 / 0.3) < 1e-9 and m5.end_point(0.2, 70.0) is None
   and m5.end_point(0.0, 70.0) is None and m5.excess(200.0, -0.3, 70.0) > 0,
   "a tail with a shape below 0 ends: beyond its end the cost above a retention is nil (0, not -0)")
EV = lambda n: [(i - 0.5) / n for i in range(1, n + 1)]                                     # noqa: E731
y_ = sorted(m5.draw(EV(500), 0.45, 100000.0))
q_own = m5.quantile_rows(y_, 250000.0, {"xi": 0.45, "sigma": 100000.0})
q_off = m5.quantile_rows(y_, 250000.0, {"xi": 0.05, "sigma": 100000.0})
q_few = m5.quantile_rows(sorted(m5.draw(EV(50), 0.45, 100000.0)), 250000.0, {"xi": 0.45, "sigma": 100000.0})
ok([q["p"] for q in q_own] == S["quantiles"]["probabilities"] and [q["inside"] for q in q_own] == [1] * 5
   and [q["inside"] for q in q_off] == [1, 0, 0, 0, 0] and [q["inside"] for q in q_few][-2:] == [None, None]
   and all(q["lo"] <= q["actual"] <= q["hi"] for q in q_own),
   "the quantile plot: a tail's own costs lie inside their ranges at every point, a lighter tail falls outside from the 75th "
   "percentile up, and fifty costs give no range at the two highest points")
ok(m5.mean_excess([1, 2, 3, 10], [0, 2.5, 20]) == [(0.0, 4, 4.0), (2.5, 2, 4.0), (20.0, 0, None)],
   "the mean-excess table of four costs by hand")
ok(m5.draw([0.5], 0.0, 100.0)[0] == -100.0 * math.log1p(-0.5) and abs(m5.draw([0.5], 0.4, 100.0)[0] - 100.0 / 0.4 * (0.5 ** -0.4 - 1)) < 1e-10,
   "a cost is drawn from the tail by its probability, one number at a time")
lo0, hi0 = m5.poisson_range(0)
lo10, hi10 = m5.poisson_range(10)
ok(lo0 == 0.0 and abs(hi0 + math.log(0.05)) < 1e-9 and abs(lo10 - 5.4254) < 1e-4 and abs(hi10 - 16.9622) < 1e-4,
   "the exact Poisson range: nil seen gives 0 to 3.0, ten seen gives 5.43 to 16.96")
fx = {"xi": 0.0, "sigma": 100.0}
c_, share, key = m5.cost_above(100.0, 200.0, fx, [120.0, 180.0, 300.0, 500.0])
ok((c_, share, key) == (250.0, 2.0, "mixed") and m5.cost_above(300.0, 200.0, fx, [])[2] == "fitted"
   and abs(m5.cost_above(300.0, 200.0, fx, [])[0] - 100.0 * math.exp(-1.0)) < 1e-12,
   "below the threshold the cost is the actual one up to the threshold plus the fitted one above it (by hand); above it, the fitted tail")


# ---- the threshold rule and the rates, on claimant-years drawn from the plant
def market(seed, total, segs=None, years=(2023, 2024, 2025), cedants=6, floor=100000.0):
    """Claimant-years and life-years of one made-up market: the planted claimants laid on cedants and UW years. segs:
    {segment: (share of each cedant's life-years by cedant number, multiple of the planted rate)}."""
    rng = np.random.default_rng(seed)
    C, L = [], []
    for pi in range(cedants):
        for w in years:
            ly = total / (cedants * len(years)) * (0.5 + pi / (cedants - 1) if cedants > 1 else 1.0)
            for s, (share, k) in sorted((segs or {"S": (lambda i: 1.0, 1.0)}).items()):
                if share(pi) <= 0:
                    continue
                b, tl = m5.plant_claimants(ly * share(pi) * k, int(rng.integers(1 << 30)), floor=floor)
                L.append((s, f"P{pi + 1:03d}", w, True, ly * share(pi)))
                C += [(s, f"P{pi + 1:03d}", w, True, float(x)) for x in list(b) + list(tl)]
    return C, L


C, L = market(20261229, 1500000)
r = m5.fit_market("Synthetic", C, L, with_bootstrap=False)
ft = r["m5_fit"][0]
me = {row["threshold"]: row for row in r["m5_mean_excess"]}
ok(ft["status"] == "fitted" and ft["threshold"] == float(LL["threshold"]) and abs(ft["xi"] - 1 / LL["pareto_alpha"]) < 0.06
   and abs(ft["rate_per_1000"] / LL["rate_per_1000_ly"] - 1) < 0.06 and ft["cost_lo"] is None and ft["resamples"] == 0,
   f"a market of 1.5m life-years: the planted threshold of AED {LL['threshold']:,} is found from the mean-excess table, with the "
   f"planted shape and rate (shape {ft['xi']:.3f}, {ft['rate_per_1000']:.3f} per 1,000)")
ok(all(me[v]["out_of_line"] != "" and me[v]["chosen"] == 0 for v in me if v < LL["threshold"]) and me[float(LL["threshold"])]["chosen"] == 1
   and me[float(LL["threshold"])]["out_of_line"] == "" and me[float(LL["threshold"])]["tested"] >= 3
   and [row["claimants"] for row in r["m5_mean_excess"]] == [len([x for *_, x in C if x > v]) for v in sorted(me)],
   "every candidate below it is turned down (its tail misses the mean excess higher up); the table counts the claimant-years above each")
ok(abs(ft["mean_excess_fitted"] - ft["sigma"] / (1 - ft["xi"])) < 1e-3 and abs(ft["cost_per_ly"] - ft["rate_per_1000"] / 1000 * ft["mean_excess_fitted"]) < 1e-6
   and abs(ft["cost_per_ly_actual"] - sum(x - ft["threshold"] for *_, x in C if x > ft["threshold"]) / ft["life_years"]) < 1e-6,
   "the cost above the threshold per life-year is the rate times the fitted mean cost above it; the actual one stands beside it")
ret = {(q["segment"], q["retention"]): q for q in r["m5_retentions"]}
cap = float(TH["large_claim"]["provisional_threshold_aed"])
ok((m5.ALL, cap) in ret and ret[(m5.ALL, cap)]["basis"] == S["retentions"]["texts"]["fitted"]
   and abs(ret[(m5.ALL, cap)]["rate_per_1000"] - ft["rate_per_1000"] * m5.gpd_sf(cap - ft["threshold"], ft["xi"], ft["sigma"])) < 1e-8
   and ret[(m5.ALL, cap)]["claimants_actual"] == len([x for *_, x in C if x > cap])
   and all(a["cost_per_ly"] > b["cost_per_ly"] for a, b in zip([ret[(m5.ALL, v)] for v in m5.retentions()], [ret[(m5.ALL, v)] for v in m5.retentions()][1:])),
   "the retention table holds the large-claim cap of D-7, the rate and the cost above each retention falling as it rises, "
   "and the actual count beside the fitted one")
qs = r["m5_quantiles"]
ok([q["p"] for q in qs] == S["quantiles"]["probabilities"] and all(q["lo"] <= q["actual"] <= q["hi"] for q in qs if q["lo"] is not None and q["hi"] is not None)
   and sum(q["inside"] or 0 for q in qs) >= len(qs) - 1,
   "the quantile plot: the actual quantile lies in its own range, and the fitted one inside that range at nearly every point")
thinC = [c for c in C if c[4] > 250000.0][:MIN - 1]
r0 = m5.fit_market("Synthetic", thinC, L, with_bootstrap=False)
ok(r0["m5_fit"][0]["status"].startswith("not fitted") and f"{MIN} needed" in r0["m5_fit"][0]["status"] and r0["m5_retentions"] == []
   and len(r0["m5_mean_excess"]) == len(m5.candidates()),
   f"{MIN - 1} claimant-years above the lowest candidate: not fitted, the mean-excess table still written (got: {r0['m5_fit'][0]['status'][:70]})")
TT = S["threshold"]["texts"]
L2Y = [("S", "P001", 2023, True, 4e5), ("S", "P001", 2024, True, 4e5)]


def small(xs, override=None, life=None, boot=False):
    """One made-up market of one cedant and two closed UW years holding the costs xs."""
    S["threshold"]["override_aed"] = {"Synthetic": override} if override else {}
    try:
        return m5.fit_market("Synthetic", [("S", "P001", 2023 + i % 2, True, float(x)) for i, x in enumerate(xs)], life or L2Y,
                             with_bootstrap=boot)
    finally:
        S["threshold"]["override_aed"] = {}


at_min = [100000.0 + v for v in m5.draw(EV(MIN), 0.1, 12000.0)]
ra = small(at_min)["m5_fit"][0]
ok(ra["status"] == "fitted" and ra["threshold"] == m5.candidates()[0] and ra["threshold_basis"] == TT["untested"] and ra["claimants"] == MIN
   and small(at_min[:-1])["m5_fit"][0]["status"] == "not fitted: " + TT["thin"].format(n=MIN - 1, need=MIN),
   f"exactly {MIN} claimant-years above the lowest candidate and none higher up: fitted from it, and the choice said to be untested; "
   f"{MIN - 1} are not fitted")
rng_ = np.random.default_rng(11)
flat = list(100000.0 + 300000.0 * rng_.random(3000))                          # costs spread evenly: no tail at all
mixed = flat + [400000.0 * (1 - u_) ** (-1 / 1.8) for u_ in rng_.random(60)]   # ... and sixty large claimants above them
rb = small(mixed)
meb = {q["threshold"]: q for q in rb["m5_mean_excess"]}
ok(rb["m5_fit"][0]["status"] == "not fitted: " + TT["none_untested"].format(u=400000.0) and meb[400000.0]["usable"] == 1
   and meb[400000.0]["tested"] == 0 and all(meb[v]["usable"] == 0 or meb[v]["out_of_line"] != "" for v in meb if v < 400000.0),
   "a candidate that cannot be tested is not taken after every lower one was turned down: not fitted, the owner sets the threshold")
ok(small(flat)["m5_fit"][0]["status"] == "not fitted: " + TT["none"],
   "costs with no tail at all (spread evenly up to a top): no candidate gives a usable tail, not fitted")
ok(small(mixed, override=1000000)["m5_fit"][0]["status"].startswith("not fitted: " + TT["override_thin"].split("{")[0])
   and small(flat, override=100000)["m5_fit"][0]["status"].startswith("not fitted: " + TT["override_shape"].split("{")[0]),
   "the owner's threshold does not override the minimum of claimant-years or an unusable tail")
rg = small([100000.0 + v for v in m5.draw(EV(2000), -0.3, 100000.0)])
gone = [q for q in rg["m5_retentions"] if q["segment"] == m5.ALL and q["retention"] >= 500000.0]
ok(-0.5 < rg["m5_fit"][0]["xi"] < 0 and len(gone) == 5 and all(q["cost_per_ly"] == 0.0 and str(q["cost_per_ly"]) == "0.0" for q in gone)
   and any("where the fitted tail ends" in n["note"] for n in rg["m5_notes"]),
   "a bounded tail (shape -0.3): above the retentions beyond its end the fitted cost is nil, and a note says where it ends")
S["bootstrap"]["min_valid_share"], S["bootstrap"]["resamples"] = 1.01, 20
try:
    rf = small([100000.0 + v for v in m5.draw(EV(300), 0.3, 80000.0)], boot=True)
finally:
    S["bootstrap"]["min_valid_share"], S["bootstrap"]["resamples"] = 0.5, 1000
ok(rf["m5_fit"][0]["note"].startswith("no range") and rf["m5_fit"][0]["cost_lo"] is None and rf["m5_holdout"][0]["n_lo"] is None,
   "where too few resamples give a usable tail no range is written, and the fit says why")
# three years, the two fitted on holding the flat costs only
S["threshold"]["override_aed"] = {"Synthetic": 100000}
try:
    rh = m5.fit_market("Synthetic", [("S", "P001", 2023 + i % 2, True, float(x)) for i, x in enumerate(flat[:600])]
                       + [("S", "P001", 2025, True, 100000.0 + v) for v in m5.draw(EV(3000), 0.4, 150000.0)],
                       [("S", "P001", w, True, 4e5) for w in (2023, 2024, 2025)], with_bootstrap=False)
finally:
    S["threshold"]["override_aed"] = {}
ok(rh["m5_fit"][0]["status"] == "fitted" and rh["m5_holdout"][0]["status"].startswith(S["holdout"]["texts"]["shape"].split("{")[0])
   and rh["m5_holdout"][0]["expected_claimants"] is None and len(rh["m5_holdout"]) == 1,
   "a held-out year whose earlier years give no usable tail is not tested, and says so")


def trended(seed, total, g, years=(2023, 2024, 2025), cedants=6):
    """The planted claimants with every cost of year k raised by (1 + g) ** k: cost inflation against a fixed threshold."""
    rng = np.random.default_rng(seed)
    Ct, Lt = [], []
    for pi in range(cedants):
        for k, w in enumerate(years):
            ly = total / (cedants * len(years))
            b, tl = m5.plant_claimants(ly, int(rng.integers(1 << 30)), floor=100000.0 / (1 + g) ** k)
            Lt.append(("S", f"P{pi + 1:03d}", w, True, ly))
            Ct += [("S", f"P{pi + 1:03d}", w, True, float(x) * (1 + g) ** k) for x in list(b) + list(tl) if float(x) * (1 + g) ** k > 100000.0]
    return Ct, Lt


G_ = synth.load_plant()["trend"]["sev_pa"]
rt_ = m5.fit_market("Synthetic", *trended(31, 6000000, G_), with_bootstrap=False)
yr_ = [q for q in rt_["m5_frequency"] if q["kind"] == "year"]
ho_ = [q for q in rt_["m5_holdout"] if q["kind"] == "out_of_time"][0]
T52 = TH["checks"]["G5.2"]
ok(rt_["m5_fit"][0]["status"] == "fitted" and [q["ae"] for q in yr_] == sorted(q["ae"] for q in yr_) and yr_[-1]["ae"] > T52["ae_max"]
   and all(q["z"] >= T52["z_min"] and q["expected"] is not None for q in yr_) and ho_["actual_claimants"] / ho_["expected_claimants"] > 1.15,
   f"costs that rise {G_:.0%} a year (the plant's own trend) against a fixed threshold: each UW year holds more claimants above it "
   f"than the one before, the latest stands at {yr_[-1]['ae']:.2f} of the rates on its mix (outside gate G5.2's band), and the year "
   f"held out at {ho_['actual_claimants'] / ho_['expected_claimants']:.2f} of the expected. The made-up claimants of the "
   f"demonstration carry no trend, so only this test shows it")
S["threshold"]["override_aed"] = {"Synthetic": 400000}
try:
    r1 = m5.fit_market("Synthetic", C, L, with_bootstrap=False)
finally:
    S["threshold"]["override_aed"] = {}
ok(r1["m5_fit"][0]["threshold"] == 400000.0 and r1["m5_fit"][0]["threshold_basis"] == S["threshold"]["texts"]["override"]
   and [q for q in r1["m5_retentions"] if q["retention"] == 250000.0][0]["basis"] == S["retentions"]["texts"]["mixed"]
   and [q for q in r1["m5_retentions"] if q["retention"] == 250000.0][0]["lo"] is None,
   "the owner's threshold is used as it is; a retention below it takes the actual cost up to the threshold and carries no range")
rng = np.random.default_rng(5)
expo = [("S", "P001", w, True, float(x)) for w in (2023, 2024) for x in 100000.0 + rng.exponential(150000.0, 600)]
r2 = m5.fit_market("Synthetic", expo, [("S", "P001", 2023, True, 4e5), ("S", "P001", 2024, True, 4e5)], with_bootstrap=False)
ok(r2["m5_fit"][0]["threshold"] == m5.candidates()[0] and abs(r2["m5_fit"][0]["xi"]) < 0.1
   and r2["m5_holdout"][0]["kind"] == "out_of_time" and not [q for q in r2["m5_holdout"] if q["kind"] == "out_of_cedant"],
   "costs that are a generalised Pareto from the lowest candidate up keep the lowest candidate; one cedant is not left out of itself")
ab = [q for q in r["m5_holdout"] if q["kind"] == "out_of_time_above"]
tr_c, te_c = [x for _s, _p, w, _c, x in C if w < 2025], [x for _s, _p, w, _c, x in C if w == 2025]
tr_l, te_l = sum(v for _s, _p, w, _c, v in L if w < 2025), sum(v for _s, _p, w, _c, v in L if w == 2025)
ok([q["retention"] for q in ab] == [v for v in m5.retentions() if v >= ft["threshold"]]
   and all(abs(q["baseline_cost"] / (sum(x - q["retention"] for x in tr_c if x > q["retention"]) / tr_l * te_l) - 1) < 1e-8
           and abs(q["actual_cost"] / sum(x - q["retention"] for x in te_c if x > q["retention"]) - 1) < 1e-8
           and q["actual_claimants"] == len([x for x in te_c if x > q["retention"]]) for q in ab)
   and abs(ab[0]["expected_cost"] - r["m5_holdout"][0]["expected_cost"]) < 1e-6,
   "for information the held-out year's cost above each retention stands against the fitted tail's figure and against the burning "
   "cost of the years before (their actual cost above it per life-year, by hand)")
r3 = m5.fit_market("Synthetic", [c for c in C if c[2] == 2023], [q for q in L if q[2] == 2023], with_bootstrap=False)
ok(r3["m5_holdout"][0]["status"] == S["holdout"]["texts"]["one_year"] and r3["m5_holdout"][0]["expected_claimants"] is None,
   "one closed UW year: fitted, and the held-out year says it was not tested")
open_ = [(s, p, w, w < 2025, x) for s, p, w, _c, x in C]
r4 = m5.fit_market("Synthetic", open_, [(s, p, w, w < 2025, v) for s, p, w, _c, v in L], with_bootstrap=False)
yr = {q["level"]: q for q in r4["m5_frequency"] if q["kind"] == "year"}
ok(r4["m5_fit"][0]["years"] == "2023;2024" and yr["2025"]["in_fit"] == 0 and yr["2025"]["claimants"] > 0 and yr["2023"]["in_fit"] == 1
   and abs(r4["m5_fit"][0]["life_years"] - sum(v for _s, _p, w, _c, v in L if w < 2025)) < 1e-3
   and any("2025" in n["note"] for n in r4["m5_notes"]),
   "a UW year that is not closed stays out of the tail and the rates and is shown beside the others")
# two segments whose planted rates differ fourfold, cedants with different mixes, and a thin third segment
segs = {"A": (lambda i: 0.2 + 0.12 * i, 2.0), "B": (lambda i: 0.795 - 0.12 * i, 0.5), "Thin": (lambda i: 0.005, 1.0)}
C2, L2 = market(7, 4000000, segs)
r5 = m5.fit_market("Synthetic", C2, L2, with_bootstrap=False)
fq = {(q["kind"], q["level"]): q for q in r5["m5_frequency"]}
u5 = r5["m5_fit"][0]["threshold"]
at5 = LL["rate_per_1000_ly"] * (u5 / LL["threshold"]) ** -LL["pareto_alpha"]          # the planted rate above the threshold found
ok(u5 >= LL["threshold"] and abs(fq[("segment", "A")]["rate_per_1000"] / (2.0 * at5) - 1) < 0.1
   and abs(fq[("segment", "B")]["rate_per_1000"] / (0.5 * at5) - 1) < 0.15
   and fq[("segment", "A")]["basis"] == S["frequency"]["texts"]["own"] and fq[("segment", "Thin")]["basis"] == S["frequency"]["texts"]["thin"]
   and fq[("segment", "Thin")]["rate_used"] == fq[("market", m5.ALL)]["rate_per_1000"]
   and any("Thin" in n["note"] for n in r5["m5_notes"]),
   "rates by segment: each segment's planted rate is found, and a segment under 1% of the life-years takes the market's rate")
ooc = [q for q in r5["m5_holdout"] if q["kind"] == "out_of_cedant"]
em = sum(abs(q["expected_claimants"] - q["actual_claimants"]) for q in ooc)
ep = sum(abs(q["pool_claimants"] - q["actual_claimants"]) for q in ooc)
ok(len(ooc) == 6 and em < 0.5 * ep and all(q["status"] == S["holdout"]["texts"]["tested"] for q in ooc),
   f"cedants left out in turn: the rates by segment on each cedant's mix miss {em:,.0f} claimants, the plain pool average {ep:,.0f}")
ced = [q for q in r5["m5_frequency"] if q["kind"] == "cedant"]
yrs = [q for q in r5["m5_frequency"] if q["kind"] == "year"]
ok(len(ced) == 6 and all(abs(q["ae"] - q["claimants"] / q["expected"]) < 1e-9 and 0 <= q["z"] <= 1 for q in ced + yrs)
   and abs(sum(q["expected"] for q in ced) / sum(q["claimants"] for q in ced) - 1) < 0.01 and len(yrs) == 3
   and abs(sum(q["expected"] for q in yrs) / sum(q["claimants"] for q in yrs) - 1) < 0.01
   and abs(ced[0]["z"] - min(1.0, math.sqrt(ced[0]["claimants"] / bench.n_full(0.0)))) < 1e-6,
   "each cedant's and each closed UW year's claimants above the threshold stand against the rates on its mix, with a credibility Z "
   "on the count (D-3's 271 for full credibility)")
S["frequency"]["one_rate_markets"] = ["Synthetic"]
try:
    r6 = m5.fit_market("Synthetic", C2, L2, with_bootstrap=False)
finally:
    S["frequency"]["one_rate_markets"] = []
o6 = [q for q in r6["m5_holdout"] if q["kind"] == "out_of_cedant"]
ok(all(q["basis"] == S["frequency"]["texts"]["one"] for q in r6["m5_frequency"] if q["kind"] == "segment")
   and all(abs(q["expected_claimants"] - q["pool_claimants"]) < 1e-6 for q in o6),
   "one rate for the market, where the owner says so: every segment takes it, and a cedant left out is predicted by the pool average")
Cs, Ls = market(3, 600000)
b1 = m5.fit_market("Synthetic", Cs, Ls)
b2 = m5.fit_market("Synthetic", Cs, Ls)
f1 = b1["m5_fit"][0]
h1 = [q for q in b1["m5_holdout"] if q["kind"] == "out_of_time"][0]
ok(b1 == b2 and f1["resamples"] == S["bootstrap"]["resamples"] and f1["resamples_used"] >= 0.9 * f1["resamples"]
   and f1["cost_lo"] < f1["cost_per_ly"] < f1["cost_hi"] and h1["n_lo"] <= h1["expected_claimants"] <= h1["n_hi"]
   and h1["cost_lo"] < h1["expected_cost"] < h1["cost_hi"]
   and all(q["lo"] < q["cost_per_ly"] < q["hi"] for q in b1["m5_retentions"] if q["retention"] >= f1["threshold"]),
   "the bootstrap: the same market gives the same ranges twice; a range around the cost above every retention and around the held-out year")

# ---- how the base tables are read
BASE0 = tmpdir("meritai_m5_base_") / "pool"
BSID, _t = modeldemo.build(BASE0, life_years=60000, policyholders=30, large=True)
again = tmpdir("meritai_m5_base2_") / "pool"
ok(modeldemo.build(again, life_years=60000, policyholders=30, large=True)[0] == BSID
   and export.sha256_file(BASE0 / "base" / BSID / "claims.parquet") == export.sha256_file(again / "base" / BSID / "claims.parquet")
   and modeldemo.build(tmpdir("meritai_m5_base3_") / "pool", life_years=60000, policyholders=30)[0] != BSID,
   "the claimants demonstration pool is the same when written twice, and is another snapshot than the first pool's")


def read(change_claims=None, change_exposure=None, use=None):
    b = tmpdir("meritai_m5_read_") / BSID
    shutil.copytree(BASE0 / "base" / BSID, b)
    if change_claims:
        edit_parquet(b / "claims.parquet", change_claims)
    if change_exposure:
        edit_parquet(b / "exposure.parquet", change_exposure)
    man = json.loads((b / "base_manifest.json").read_text(encoding="utf-8"))
    man["data_use"].update(use or {})
    con = K.connect()
    try:
        modeldata.prepare(con, b, man)
        return m5.read(con)
    finally:
        con.close()


data, odd = read()
C0, L0 = data["Synthetic"]
ok(list(data) == ["Synthetic"] and {w for _s, _p, w, c, _v in L0 if c} == {2023, 2024, 2025} and {w for _s, _p, w, c, _v in L0 if not c} == {2026}
   and min(x for *_, x in C0) > m5.candidates()[0] and odd["no_token"] > 0 and odd["unlinked"] == 0 and 0 < odd["no_token_cost_share"] < 1
   and odd["unlinked_cost_share"] == 0.0
   and abs(sum(v for *_, v in L0) - 60000) < 1e-6,
   "read from the base tables: the claimant-years above the lowest candidate and every life-year; the year that ended the day before "
   "the valuation date is not closed yet (its last terms still run); lines with no claimant token are counted")
ONE = """(SELECT * FROM t WHERE "UWY" = 2024 AND pool_id = 'P001' AND claimant_token IS NOT NULL ORDER BY claimant_token LIMIT 1)"""
ADD = f"""SELECT * FROM t
    UNION ALL SELECT * REPLACE ('T-1' AS claimant_token, 150001.5 AS ultimate_amount) FROM {ONE}
    UNION ALL SELECT * REPLACE ('T-1' AS claimant_token, 161109.5 AS ultimate_amount) FROM {ONE}
    UNION ALL SELECT * REPLACE ('T-2' AS claimant_token, 222222.0 AS ultimate_amount) FROM {ONE}
    UNION ALL SELECT * REPLACE ('T-2' AS claimant_token, 222223.0 AS ultimate_amount, CAST(2023 AS BIGINT) AS "UWY") FROM {ONE}
    UNION ALL SELECT * REPLACE ('T-3' AS claimant_token, 933333.0 AS ultimate_amount, CAST(0 AS BIGINT) AS in_experience) FROM {ONE}
    UNION ALL SELECT * REPLACE ('T-4' AS claimant_token, 944444.0 AS ultimate_amount, CAST(-7 AS BIGINT) AS "LifeID") FROM {ONE}
    UNION ALL SELECT * REPLACE ('T-5' AS claimant_token, 955555.0 AS ultimate_amount, CAST(2026 AS BIGINT) AS "UWY") FROM {ONE}"""
data1, odd1 = read(ADD)
C1 = data1["Synthetic"][0]
xs = {x: (w, c) for _s, _p, w, c, x in C1}
ok(xs.get(311111.0) == (2024, True) and 150001.5 not in xs and xs.get(222222.0) == (2024, True) and xs.get(222223.0) == (2023, True)
   and 933333.0 not in xs and 944444.0 not in xs and odd1["unlinked"] == 1 and odd1["unlinked_cost_share"] > 0
   and xs.get(955555.0) == (2026, False) and len(C1) == len(C0) + 4,
   "a claimant-year adds the developed amounts of the lines of one claimant in one UW year (the ultimate, not the reported amount); "
   "the same claimant in another year is another claimant-year; a line outside experience or linked to no member is in none, and "
   "its share of the cost is counted; a claimant-year of a year still running is kept apart")
data2, _o = read(use={"P001": [u for u in ("restricted", "benchmark") if u != control.load("bench")["restricted"]["full"]][0]})
ok(all(p != "P001" for _s, p, *_ in data2["Synthetic"][0] + data2["Synthetic"][1]) and len(data2["Synthetic"][1]) < len(L0),
   "a run that is not full-use gives no claimant-year and no life-year")
data3, _o = read(change_exposure="""SELECT * REPLACE (CASE WHEN pool_id = 'P002' AND "UWY" = 2025 AND month = DATE '2025-07-01' THEN false ELSE mature END AS mature) FROM t""")
data4, _o = read(change_exposure="""SELECT * REPLACE (CASE WHEN pool_id = 'P003' THEN DATE '2026-12-30' ELSE valuation_date END AS valuation_date) FROM t""")
closed = lambda d, p: {w for _s, p2, w, c, _v in d["Synthetic"][1] if p2 == p and c}                 # noqa: E731
ok(closed(data3, "P002") == {2023, 2024} and closed(data3, "P001") == {2023, 2024, 2025}
   and closed(data4, "P003") == {2023, 2024} and closed(data4, "P004") == {2023, 2024, 2025},
   "a UW year is closed only when every month of it is developed and the run is valued at or after the end of its last terms")

# ---- claimant-years of a pool that came through Merit's output contract (synthetic runs, ingest, base tables): the
# claimant keys of the runs, several lines to a claimant, developed amounts that differ from the reported ones
_bp, _bs, BDIR, _bso = bench_pool()
bman = json.loads((BDIR / "base_manifest.json").read_text(encoding="utf-8"))
keep_c = S["threshold"]["candidates_aed"]
S["threshold"]["candidates_aed"] = [2000, 5000]              # the small synthetic runs hold few large claimants
try:
    con = K.connect()
    try:
        modeldata.prepare(con, BDIR, bman)
        bdata, bodd = m5.read(con)
    finally:
        con.close()
finally:
    S["threshold"]["candidates_aed"] = keep_c
import pandas as pd                                                                            # noqa: E402
bcl, bex = pd.read_parquet(BDIR / "claims.parquet"), pd.read_parquet(BDIR / "exposure.parquet")
bfull = [p for p, u_ in bman["data_use"].items() if u_ == bench.cfg()["restricted"]["full"]]
bc = bcl[(bcl["in_experience"] == 1) & bcl["claimant_token"].notna() & bcl["pool_id"].isin(bfull)].merge(
    bex[["submission_id", "LifeID"]].drop_duplicates(), on=["submission_id", "LifeID"])
bg = bc.groupby(["submission_id", "claimant_token", "UWY"], as_index=False).agg(
    x=("ultimate_amount", "sum"), rep=("reported_amount", "sum"), n=("ultimate_amount", "size"))
bg = bg[bg["x"] > 2000]
mine = sorted(round(x, 4) for m_ in bdata for *_r, x in bdata[m_][0])
ok(len(bfull) == 5 and len(bman["data_use"]) == 6 and mine == sorted(round(float(v), 4) for v in bg["x"]) and len(mine) > 1000
   and int((bg["n"] > 1).sum()) > 1000 and int(((bg["x"] - bg["rep"]).abs() > 1e-6).sum()) > 100
   and abs(sum(v for m_ in bdata for *_r, v in bdata[m_][1]) - float(bex[bex["pool_id"].isin(bfull)]["EarnedLY_Gross"].sum())) < 1e-6
   and bodd["no_token"] == 0 and bodd["unlinked"] == 0,
   f"on synthetic runs that came through Merit's contract and ingest, the {len(mine):,} claimant-years are the ones added up by hand "
   f"from the base tables (several lines to a claimant, developed amounts that differ from the reported ones, the restricted "
   f"cedant left out), on every life-year of the five full-use cedants")

# ---- the model on the claimants demonstration pool: version, gates, card, review, release
G = MD["demonstration"]["large"]
POOL = tmpdir("meritai_m5_") / "pool"
SID, _t = modeldemo.build(POOL, life_years=600000, policyholders=60, large=True)
man0 = json.loads((POOL / "base" / SID / "base_manifest.json").read_text(encoding="utf-8"))
ok(modeldemo.is_demo(POOL) and man0["sample"]["claimants"] == G["body"],
   "the claimants demonstration pool is written as base tables and says which made-up claimants it carries")
try:
    modeldemo.build(tmpdir("meritai_m5_both_") / "pool", life_years=1000, policyholders=5, large=True, reserves=True)
    ok(False, "one demonstration pool is not written for M4 and M5 at once")
except Exception as ex:                                                                        # noqa: BLE001
    ok("not for both" in str(ex), "one demonstration pool is not written for M4 and M5 at once")
mm, out, runs = models.build_gated(POOL, "M5", fitted_by="Fitter One", owner="Owner One", risk_rating="Medium", next_review="2027-04-30")
s4, s5 = ({x.check_id: x.status for x in r_.results} for r_ in runs)
ok("M5" in models.BUILT and "M5" not in models.MODELS, "M5 is fitted by this release and is not one of the models M3 is read from")
m4_, m5_ = ({x.check_id: x.message for x in r_.results} for r_ in runs)
ok(all(s4[k] == "PASS" for k in ("G4.1", "G4.2", "G4.3", "G4.5")) and s4["G4.4"] == "FLAG" and s4["G4.6"] == "FLAG"
   and "in no claimant-year" in m4_["G4.4"] and "inside its sampling range" in m4_["G4.3"],
   f"gate G4 on M5: planted tail found, likelihood at its top, counts tied to the base tables, the fitted mean cost inside the range "
   f"of the actual one; the tail and the share of cost in no claimant-year wait for the owner, and the wide range is flagged (got {s4})")
ok(all(s5[k] == "PASS" for k in ("G5.2", "G5.3", "G5.4", "G5.5", "G5.6")) and s5["G5.1"] == "FLAG" and s5["G5.7"] == "STOP"
   and all(x != "NOT_BUILT" for x in s5.values()) and "inside the range drawn for the year" in m5_["G5.1"]
   and "quantile plot" in m5_["G5.2"] and "burning cost" in m5_["G5.3"],
   f"gate G5 on M5: every check built. On this made-up pool the held-out year is outside SPEC's band by chance and inside the range "
   f"drawn for it, which is a Flag and not a pass; the levels and the quantile plot hold; only the review is missing (got {s5})")
fitrows = models._read(out, "m5_fit")
ok(len(fitrows) == 1 and fitrows[0]["status"] == "fitted" and float(fitrows[0]["threshold"]) == float(LL["threshold"])
   and fitrows[0]["years"] == "2023;2024;2025" and fitrows[0]["cost_lo"] != "" and int(fitrows[0]["cedants"]) == 6,
   "the tail of the made-up market is fitted from the planted threshold on the three closed UW years of six cedants, with a range")
cells = K.connect().execute(f"SELECT count(*), min(cost), count(*) FILTER (WHERE in_fit = 0) FROM read_parquet('{out / 'm5_cells.parquet'}')").fetchall()[0]
ok(cells[0] == mm["rows"]["m5_cells.parquet"] and cells[1] > m5.candidates()[0] and cells[2] > 0
   and "claimant_token" not in [c[0] for c in K.connect().execute(f"DESCRIBE SELECT * FROM read_parquet('{out / 'm5_cells.parquet'}')").fetchall()],
   "the cells hold the claimant-years above the lowest candidate, the running year's marked, and no claimant token")
ho = models._read(out, "m5_holdout")
ok([h["kind"] for h in ho].count("out_of_time") == 1 and [h["kind"] for h in ho].count("out_of_cedant") == 6
   and [h["kind"] for h in ho].count("out_of_time_above") == len([v for v in m5.retentions() if v >= float(fitrows[0]["threshold"])])
   and ho[0]["level"] == "2025" and ho[0]["n_lo"] != "" and ho[0]["cost_hi"] != "",
   "held-out: the latest closed year with its range, its cost above each retention, and every cedant left out in turn")
card = (out / models.CARD).read_text(encoding="utf-8")
ok(all(f"## {s_}" in card for s_ in MD["texts"]["card_sections"]) and mm["model_version"] in card and "held-out year 2025" in card
   and MD["texts"]["not_signed"].format(spec=S["spec_version"]) in card and "Large-claim cap" not in card
   and f"above the large-claim cap of AED {TH['large_claim']['provisional_threshold_aed']:,.0f} (provisional, D-7)" in card
   and "no claimant token" in card,
   "the model card has every section, the tail, the cost above the large-claim cap marked provisional (D-7), the held-out year and "
   "the note that the spec is not signed")
ok(mm["bootstrap"] is True and mm["seeds"]["bootstrap"] == S["bootstrap"]["seed"]
   and all(f"models.M5.{k}" in mm["proposed_rules_in_use"] for k in ("threshold", "minimum", "method", "odd_lines", "acceptance.G5.1",
                                                                   "acceptance.G5.2", "acceptance.G4.3"))
   and mm["cedants"] == sorted(mm["data_use"]) and mm["odd_lines"]["no_token"] > 0 and "unlinked_cost_share" in mm["odd_lines"]
   and models.entry(POOL, "M5", SID)["status"] == MD["inventory"]["statuses"]["fitted"],
   "the manifest records the seed, the rules that are readings, the full-use cedants and the lines with no claimant; the inventory has its entry")
SO = POOL / "signoffs.json"
sign_flags([runs[0]], SO, OWNER, "Owner One")
so = sign_flags([runs[1]], SO, REVIEWER, "Reviewer Two")
try:
    models.review(POOL, "M5", "Fitter One", SID, so)
    ok(False, "the person who fitted M5 cannot review it")
except models.ModelError:
    ok(True, "the person who fitted M5 cannot review it")
before = dict(mm["files"])
mm2, _o, runs2 = models.review(POOL, "M5", "Reviewer Two", SID, so, date="2026-12-25")
so = sign_flags([runs2[1]], SO, REVIEWER, "Reviewer Two")
mm2, _o, runs2 = models.gate(POOL, "M5", SID, so)
ok(mm2["files"] == before and {f_: export.sha256_file(out / f_) for f_ in before} == before and (mm2["g4"], mm2["g5"]) == ("PASS", "PASS"),
   "reviewed: fitted again from the same snapshot every file came out identical, and with its Flags signed both gates pass")
try:
    models.release(POOL, "M5", SID, so)
    ok(False, "M5 is not released while its spec is not signed")
except models.ModelError as ex:
    ok("not signed" in str(ex), "M5 is not released while its spec is not signed")
mm3, out3, r3_ = models.build_gated(POOL, "M5", fitted_by="Fitter One", with_bootstrap=False)
f3 = models._read(out3, "m5_fit")
g46 = [x for x in r3_[0].results if x.check_id == "G4.6"][0]
g51 = [x for x in r3_[1].results if x.check_id == "G5.1"][0]
ok(f3[0]["cost_lo"] == "" and f3[0]["xi"] == fitrows[0]["xi"] and mm3["bootstrap"] is False and g46.status == "FLAG" and "no range" in g46.message
   and models._read(out3, "m5_holdout")[0]["n_lo"] == "" and g51.status == "FLAG" and g51.message == m5_["G5.1"],
   "fitted without the bootstrap: the same tail, no range, and G4.6 says a width that was not worked out cannot be judged; gate G5.1 "
   "draws the range of the held-out year itself from the recorded seeds and reads as before")
# a pool with no claimant at all: the first demonstration pool
P1 = tmpdir("meritai_m5_none_") / "pool"
sid1, _t = modeldemo.build(P1, life_years=20000, policyholders=20)
mm4, out4, r4_ = models.build_gated(P1, "M5", fitted_by="Fitter One", with_bootstrap=False)
st4 = {x.check_id: x for r_ in r4_ for x in r_.results}
ok(models._read(out4, "m5_fit")[0]["status"].startswith("not fitted: 0 claimant-year(s)") and st4["G4.2"].status == "STOP"
   and "no model was fitted" in st4["G4.2"].message and mm4["g4"] == "STOP",
   "a pool whose claim lines name no claimant: M5 is not fitted and gate G4 stops, saying why")
done("test_m5")

"""P4 and P5: models M1 (trend and projection), M2 (relativities) and M3 (expected loss ratio by policyholder), their
versions, card, inventory, review and release.
Synthetic data only. The fail-on-purpose cases of gates G4 and G5 are in test_gate_cases.py."""
import csv
import json
import math
import shutil

import numpy as np
import pandas as pd
import statsmodels.api as sm
from helpers import bench_pool, done, ok, sign_flags, tmpdir

from meritai import client, control, export, gates, glm, m3, modeldata, modeldemo, models, pool

MD, TH = control.load("models"), control.load("thresholds")
import helpers as _helpers  # noqa: E402
SIGNED_IN_FILE = _helpers.draft_specs()     # the suite starts from drafts, whatever the control file holds
# small and quick: fewer policyholders in the samples, fewer resamples. In memory only; the control files keep theirs.
for m in models.MODELS:
    MD[m]["acceptance"]["G4.1"]["sample_policyholders"] = 40
MD["M2"]["bootstrap"]["resamples"] = 20
OWNER, REVIEWER = control.load("gates")["gates"]["G4"]["signer"], control.load("gates")["gates"]["G5"]["signer"]

# ---- the in-house estimator against statsmodels (SPEC: estimation by pinned statsmodels)
rng = np.random.default_rng(7)
n = 4000
X = np.column_stack([np.ones(n), rng.integers(0, 2, n), rng.integers(0, 2, n), rng.normal(0, 1, n)]).astype(float)
ly = rng.uniform(0.5, 30, n)
mu = ly * np.exp(X @ np.array([-1.0, 0.3, -0.2, 0.05]))
y = rng.poisson(mu).astype(float)
b, cov, scale, conv, dev = glm.irls(X, y, np.ones(n), np.log(ly), "poisson", quasi=True)
ref = sm.GLM(y, X, family=sm.families.Poisson(), offset=np.log(ly)).fit(scale="X2", tol=1e-12, maxiter=200)
ok(conv and np.abs(b - ref.params).max() < 1e-8 and np.abs(np.sqrt(np.diag(cov)) - ref.bse).max() < 1e-8
   and abs(scale - ref.scale) < 1e-8 and abs(dev - ref.deviance) < 1e-6,
   "in-house quasi-Poisson fit = statsmodels: coefficients, standard errors, scale and deviance")
vis = rng.integers(1, 40, n).astype(float)
sev = rng.gamma(vis / 0.8, 0.8 * 300 * np.exp(X @ np.array([0.0, 0.2, -0.1, 0.02])) / vis)
b, cov, scale, conv, dev = glm.irls(X, sev, vis, np.zeros(n), "gamma")
ref = sm.GLM(sev, X, family=sm.families.Gamma(sm.families.links.Log()), var_weights=vis).fit(scale="X2", tol=1e-12, maxiter=200)
ok(conv and np.abs(b - ref.params).max() < 1e-7 and np.abs(np.sqrt(np.diag(cov)) / ref.bse - 1).max() < 1e-6
   and abs(scale / ref.scale - 1) < 1e-6, "in-house Gamma fit weighted by visits = statsmodels")
Xd = np.column_stack([X, X[:, 1]])                                   # a column that repeats another
kept = glm.independent(Xd)
ok(list(kept) == [0, 1, 2, 3], "a column that repeats another is left out of the fit, the first one kept")

# ---- levels with life-years and no visit at all (models.json common.estimator.no_visits), the polish and the agreement
rng = np.random.default_rng(11)
nz = 3000
dz = pd.DataFrame({"gender": rng.choice(["Male", "Female"], nz, p=[0.6, 0.4]), "age": rng.choice(["a", "b", "c", "d"], nz, p=[0.4, 0.3, 0.2, 0.1]),
                   "tier": rng.choice(["x", "y"], nz), "t": rng.uniform(0, 3, nz), "ly": rng.uniform(5, 60, nz)})
rate = 0.05 * np.where(dz["age"] == "b", 1.4, 1.0) * np.where(dz["tier"] == "y", 0.8, 1.0) * np.exp(0.03 * dz["t"])
rate = rate * (dz["gender"] == "Female") * (dz["age"] != "d")                # no visit for men (the base level) nor at age d
dz["cnt"] = rng.poisson(dz["ly"] * rate).astype(float)
dz["amount"] = dz["cnt"] * 300.0 * rng.gamma(20.0, 1 / 20.0, nz)
Dz = glm.Design.of(dz, ["gender", "age", "tier"], numeric=["t"], live=None)     # a design kept from other cells: its base has no visit here
fz = glm.fit(Dz, dz, reported=True)
live = (dz["gender"] == "Female") & (dz["age"] != "d")
sub_ = dz[live].reset_index(drop=True)
fs = glm.fit(glm.Design.of(sub_, ["age", "tier"], numeric=["t"]), sub_, reported=True)
nz_, sz_, _ = glm.predict(fz, dz)
ns_, _ss, _ = glm.predict(fs, sub_)
MD0 = control.load("models")
shift = MD0["common"]["estimator"]["no_visits"]["log_shift"]
ok(Dz.levels["gender"][0] == "Male" and fz.ok and fs.ok and fz.frequency.converged,
   "a frequency fit with a base level and another level that have life-years and no visit at all still settles")
ok(float(nz_[~live.to_numpy()].max()) <= float(dz["ly"].max()) * math.exp(-shift) * 2 and abs(float(nz_.sum()) - float(dz["cnt"].sum())) < 1e-6,
   "... the levels with no visit read as nil, and the fitted visits add up to the actual ones")
ok(float(np.abs(nz_[live.to_numpy()] - ns_).max()) < 1e-9 * float(ns_.max()),
   "... every other cell is fitted exactly as in a fit on the cells with visits alone")
ok(fz.frequency.nil == {Dz.index("gender", "Female"), Dz.index("age", "d")} and Dz.index("age", "d") not in fz.frequency.kept
   and float(fz.frequency.params[Dz.index("age", "d")]) == -shift and float(fz.frequency.shift[0]) == -shift
   and any("no visit at all on gender=Male, age=d: taken as nil" in x for x in fz.notes),
   "... the levels are named in the notes and carry the shift of the control file, not an estimate")
ok(all(float(fz.frequency.unshifted()[j]) == 0.0 for j in fz.frequency.nil) and float(fz.frequency.unshifted()[0]) == float(fz.frequency.params[0]) + shift,
   "... and without the shift the solution is the one a later fit starts from")
fz2 = glm.fit(Dz, dz.sample(frac=1.0, random_state=3).reset_index(drop=True), reported=True)
ok([glm.sig(float(v)) for v in fz2.frequency.params] == [glm.sig(float(v)) for v in fz.frequency.params],
   "... the same estimates whatever the order of the cells")
ok(all("agree within" in x for x in fz.notes if "statsmodels" in x) and len([x for x in fz.notes if "statsmodels" in x]) == 2,
   "the fit table says that statsmodels and the in-house solution agree within the tolerance: no figure that moves with the machine")
bp, _c, _s, cv, _d = glm.irls(X, sev, vis, np.zeros(n), "gamma", polish=True)
ok(cv and np.abs(bp - ref.params).max() < 1e-11, "the polished in-house Gamma solution stands at statsmodels' tightly converged one")
_tol = MD0["common"]["estimator"]["agreement"]["tolerance"]
MD0["common"]["estimator"]["agreement"]["tolerance"] = -1.0
try:
    fbad = glm.fit(Dz, dz, reported=True)
finally:
    MD0["common"]["estimator"]["agreement"]["tolerance"] = _tol
ok(not fbad.ok and "not pinned down by the data" in fbad.reason, "two solutions further apart than the tolerance: the model counts as not fitted")
Dl = glm.Design.of(dz, ["gender", "age", "tier"], numeric=["t"])
fl = glm.fit(Dl, dz, reported=True)
nl_, _sl, _ = glm.predict(fl, dz)
ok(Dl.levels["gender"][0] == "Female" and Dl.levels["age"][0] == "a" and float(dz[dz["gender"] == "Male"]["ly"].sum()) > float(dz[dz["gender"] == "Female"]["ly"].sum()),
   "a design made from the cells: the base is the level with the most life-years among those with visits, never one without")
ok(fl.ok and fl.frequency.nil == {Dl.index("gender", "Male"), Dl.index("age", "d")} and float(fl.frequency.shift[0]) == 0.0
   and float(np.abs(nl_ - nz_).max()) < 1e-9 * float(nz_.max()),
   "... the levels with no visit carry the shift on their own terms, the constant none, and every cell is fitted as before")
# a combination of levels with life-years and no visit that no single level shows: (a1, b2) has no visit, (a2, b1) no row
rw = np.random.default_rng(5)
dw = pd.DataFrame([{"A": a, "B": b, "t": float(t), "ly": float(rw.uniform(50, 150))} for a, b in (("a1", "b1"), ("a1", "b2"), ("a2", "b2"))
                   for t in range(12)])
dw["cnt"] = rw.poisson(dw["ly"] * 0.3).astype(float) * ~((dw["A"] == "a1") & (dw["B"] == "b2"))
dw["amount"] = dw["cnt"] * 200.0
Dw = glm.Design.of(dw, ["A", "B"], numeric=["t"])
fw = [glm.fit(Dw, dw, reported=r, which=("frequency",)) for r in (False, True)]
ok(glm.no_visit_levels(Dw, dw, dw["cnt"].to_numpy())[0] == {} and not fw[0].ok and not fw[1].ok and "did not converge" in fw[0].reason,
   "no visit on a combination of levels that no single level shows: the estimate is on the move when the deviance settles, "
   "so the fit is not converged, in a refit as in the reported fit")
ok(MD0["common"]["estimator"]["wandering"]["status"] == "proposed" and MD0["common"]["estimator"]["no_visits"]["status"] == "proposed",
   "... both rules are marked as proposed in the control file")
# the season of M1: a month of the year with no visit stays nil and is kept out of the centre
from meritai import m1 as M1_
Ds = glm.Design({"moy": [f"{m:02d}" for m in range(1, 13)]})
ps = np.zeros(len(Ds.names))
ps[Ds.index("moy", "02")], ps[Ds.index("moy", "03")] = 0.2, -shift
sh = np.zeros(len(Ds.names))
sh[Ds.index("moy", "03")] = -shift
ss_ = M1_._season(glm.Fit(Ds, glm.Part(ps, np.zeros((len(ps), len(ps))), [], 1.0, True, shift=sh), None))
ok(ss_[2] == 0.0 and abs(ss_[1] / ss_[0] - math.exp(0.2)) < 1e-12 and abs(sum(math.log(x) for i, x in enumerate(ss_) if i != 2)) < 1e-12,
   "M1's season: a month of the year with no visit has a factor of nil and the other eleven are centred among themselves")

# ---- M2 on levels and cedants with no visit (the second independent review of 0.6.1)
from meritai import m2 as M2_


def _m2rows(zero, seed=3):
    r_ = np.random.default_rng(seed)
    tiers = control.load("crosswalk")["network"]["tiers"]
    out = []
    for p, pw in zip(["P1", "P2", "P3", "P4", "P5"], [0.3, 0.25, 0.2, 0.15, 0.1]):
        for ph in range(40):
            for uwy in (2023, 2024, 2025):
                for a, aw in zip(["00-18", "19-35", "36-50", "51-60"], [0.2, 0.4, 0.25, 0.15]):
                    for g_, gw in (("Male", 0.55), ("Female", 0.45)):
                        ly = 400 * pw * aw * gw * r_.uniform(0.5, 1.5)
                        rt = 0.8 * {"00-18": 1.2, "19-35": 1.0, "36-50": 1.3, "51-60": 1.7}[a] * (1.1 if g_ == "Female" else 1.0)
                        row = dict(pool_id=p, policyholder_token=f"{p}-{ph}", uwy=uwy, year=str(uwy), age_band=a, gender=g_,
                                   network_tier_pooled=tiers[0], regulator="R", policy_type="T", group_size_band="1-50",
                                   nationality_group="N", relation="E", ly=ly)
                        row["cnt"] = 0.0 if zero(row) else float(r_.poisson(ly * rt))
                        row["capped"] = row["cnt"] * 250 * r_.gamma(30, 1 / 30)
                        row["sv_n"] = row["sv_1"] = row["sv_2"] = row["cnt"]
                        out.append(row)
    return pd.DataFrame(out)


def _rel(res, part, level, factor="age_band"):
    return [x for x in res["relativities"] if x["part"] == part and x["factor"] == factor and x["level"] == level][0]


NV = M2_.NIL
ra = M2_.fit_benefit(_m2rows(lambda r: r["age_band"] == "51-60"), "OP")
ok(ra["fit"]["status"] == "fitted" and _rel(ra, "frequency", "51-60")["status"] == NV and _rel(ra, "cost", "51-60")["status"] == NV
   and _rel(ra, "cost", "51-60")["relativity"] == 0.0 and _rel(ra, "cost", "51-60")["lo"] is None
   and _rel(ra, "cost", "19-35")["status"] == "reference",
   "M2: an age band with life-years and no visit reads 'no visits' in the frequency and the cost rows, relativity nil, no interval")
ok(abs(_rel(ra, "cost", "36-50")["relativity"] / 1.3 - 1) < 0.05 and _rel(ra, "cost", "36-50")["lo"] is not None,
   "... the other bands keep their relativity and their interval")
rb = M2_.fit_benefit(_m2rows(lambda r: r["age_band"] == "19-35"), "OP")
ok(rb["fit"]["status"] == "fitted" and _rel(rb, "cost", "19-35")["status"] == NV and _rel(rb, "cost", "36-50")["status"] == "reference"
   and _rel(rb, "frequency", "36-50")["status"] == "base" and _rel(rb, "frequency", "51-60")["status"] == "fitted"
   and abs(_rel(rb, "cost", "51-60")["relativity"] / (1.7 / 1.3) - 1) < 0.05 and _rel(rb, "frequency", "51-60")["se_log"] > 0,
   "M2: where the band with the most life-years has no visit, the reference is the largest band with visits; the others "
   "are measured against it with their standard errors")
rc_ = M2_.fit_benefit(_m2rows(lambda r: r["pool_id"] == "P5"), "OP")
mc_ = rc_["model"]
n_fit, _s1, _u1 = mc_.predict(rc_["cells"])
n_new, _s2, _u2 = mc_.predict(rc_["cells"], new_cedant=True)
with_v = (rc_["cells"]["pool_id"] != "P5").to_numpy()
ok(mc_.no_visit_cedants == 1 and abs(mc_.cedant_mean["frequency"]) < 0.05 and abs(float(n_new[with_v].sum()) / float(n_fit[with_v].sum()) - 1) < 0.02
   and float(n_fit[~with_v].sum()) < 1e-6 and any("1 cedant(s) have life-years and no visit" in x for x in rc_["notes"]),
   "M2: a cedant with life-years and no visit in the benefit is left out of the mean cedant term, so a new cedant is "
   "expected to cost what the cedants with visits cost, and the notes say so")
rd_ = M2_.fit_benefit(_m2rows(lambda r: r["pool_id"] == "P1"), "OP")
ok(rd_["model"].fits["frequency"].design.levels["pool_id"][0] == "P2" and abs(rd_["model"].cedant_mean["frequency"]) < 0.05,
   "... the same where it is the largest cedant: the base cedant is the largest with visits")
# newborns that cost what ages 02-18 cost: the grouping test would merge the two bands; the owner's decision keeps them apart
def _nbrows(seed=5):
    r_ = np.random.default_rng(seed)
    tiers = control.load("crosswalk")["network"]["tiers"]
    out = []
    for p, pw in zip(["P1", "P2", "P3", "P4", "P5"], [0.3, 0.25, 0.2, 0.15, 0.1]):
        for ph in range(40):
            for uwy in (2023, 2024, 2025):
                for a, aw, ar in (("00-01", 0.05, 1.2), ("02-18", 0.2, 1.2), ("19-35", 0.45, 1.0), ("36-50", 0.3, 1.2)):
                    ly = 800 * pw * aw * r_.uniform(0.5, 1.5)
                    row = dict(pool_id=p, policyholder_token=f"{p}-{ph}", uwy=uwy, year=str(uwy), age_band=a, gender="Male",
                               network_tier_pooled=tiers[0], regulator="R", policy_type="T", group_size_band="1-50",
                               nationality_group="N", relation="E", ly=ly)
                    row["cnt"] = float(r_.poisson(ly * 0.8 * ar))
                    row["capped"] = row["cnt"] * 250 * r_.gamma(30, 1 / 30)
                    row["sv_n"] = row["sv_1"] = row["sv_2"] = row["cnt"]
                    out.append(row)
    return pd.DataFrame(out)


rn = M2_.fit_benefit(_nbrows(), "OP", with_bootstrap=False)
ok(rn["fit"]["status"] == "fitted" and not any("'00-01'" in x or "00-01 +" in x for x in rn["notes"])
   and all(v == "00-01" for p in M2_.PARTS for k, v in rn["model"].struct[p]["maps"].get("age_band", {}).items() if k == "00-01")
   and any("age_band levels" in x and "merged" in x for x in rn["notes"]),
   "M2 grouping: age bands that do not differ are merged on the test, the newborns never, although they cost what ages 02-18 cost")
bs = M2_.Model(ra["model"].struct).fit(M2_.aggregate(_m2rows(lambda r: r["age_band"] in ("51-60", "19-35")).assign(), ra["kept"]),
                                         designs={p: ra["model"].fits[p].design for p in M2_.PARTS})
ok(bs.ok and M2_._beta(bs, "frequency", "age_band", "36-50")[2] == "not estimable" and M2_._beta(bs, "frequency", "age_band", "51-60")[2] in (NV, "not estimable"),
   "... in a resample where the base band itself has no visit, the draw says nothing of the factor (not a relativity of e^30)")

# ---- the measures of G5.4 and the merging of thin levels, against values worked by hand
from meritai import m2 as M2_
g_ = M2_.gini(np.array([1.0, 2.0]), np.array([10.0, 30.0]), np.array([1.0, 1.0]))
ok(abs(g_ - 0.25) < 1e-12 and abs(M2_.gini(np.array([2.0, 1.0]), np.array([10.0, 30.0]), np.array([1.0, 1.0])) + 0.25) < 1e-12
   and abs(M2_.gini(np.array([1.0, 2.0, 3.0]), np.array([5.0, 5.0, 5.0]), np.array([1.0, 1.0, 1.0]))) < 1e-12,
   "Gini by hand: two cells of equal size with cost 10 and 30 give 0.25, the wrong order -0.25, equal cost 0")
_lo = {"lift": []}
_lm, _la, _ll = np.array([1.0, 2.0, 4.0]), np.array([10.0, 31.0, 47.0]), np.array([1.0, 1.5, 0.7])
M2_._lift(_lo, "out_of_time", _lm * _ll, _lm[::-1] * _ll, _la, _ll, _lm * _ll, _lm[::-1] * _ll, 2)
_lg = [r for r in _lo["lift"] if r["measure"] == "gini"][0]
_gd = control.load("models")["common"]["gini_decimals"]
ok(_gd == 6 and _lg["model"] == round(M2_.gini(_lm, _la, _ll), _gd) and _lg["one_way"] == round(M2_.gini(_lm[::-1], _la, _ll), _gd)
   and _lg["model"] != M2_.gini(_lm, _la, _ll) and len(repr(_lg["model"]).split(".")[1]) <= _gd,
   "the lift table holds each Gini to six decimals (control common.gini_decimals): beyond that the figure turns on near-ties "
   "and on the machine (laptop run 10)")
dl = M2_.double_lift(np.array([1.0, 3.0, 2.0, 4.0]), np.array([2.0, 2.0, 2.0, 2.0]), np.array([1.0, 2.0, 3.0, 4.0]), np.array([1.0, 1.0, 1.0, 1.0]), 2)
ok(dl == [(1, 2.0, 4.0, 3.0, 4.0), (2, 2.0, 6.0, 7.0, 4.0)],
   "double lift by hand: four cells in two halves by model / baseline, each half with its actual and the two predictions")
tm = pd.DataFrame({"age_band": ["00-01", "02-17", "18-40", "41-60"], "ly": [0.5, 30.0, 60.0, 9.5],
                   "network_tier_pooled": ["CN", "GN", "RN3", "VN"], "relation": ["Principal", "Spouse", "Child", "Parent"]})
a_ = M2_.thin_merge(tm, "age_band")
ok(a_ == {"00-01": "00-01", "02-17": "02-17", "18-40": "18-40", "41-60": "41-60"} and M2_.kept_apart("age_band") == {"00-01"}
   and "decided (owner 2026-12-24" in MD["M2"]["thin_levels"]["kept_apart"]["status"],
   "newborns at 0.5% of exposure stay their own age band (the owner's decision of 24 Dec): the thin-level rule does not merge them")
tm3 = pd.DataFrame({"age_band": ["00-01", "02-17", "18-40", "41-60", "61+"], "ly": [0.5, 0.6, 60.0, 38.5, 0.4]})
ok(M2_.thin_merge(tm3, "age_band") == {"00-01": "00-01", "02-17": "02-17 + 18-40", "18-40": "02-17 + 18-40", "41-60": "41-60 + 61+", "61+": "41-60 + 61+"},
   "thin level of an ordered factor: joins the neighbour (0.4% joins the band before it); a thin band beside the newborns "
   "joins its other neighbour, never the newborns")
tm4 = pd.DataFrame({"age_band": ["00-01", "02-17"], "ly": [99.5, 0.5]})
ok(M2_.thin_merge(tm4, "age_band") == {"00-01": "00-01", "02-17": "02-17"},
   "... and where the newborns are its only neighbour it stays as it is (G4.2 then stops on it)")
n_ = M2_.thin_merge(tm, "network_tier_pooled")
ok(n_ == {"CN": "CN + GN", "GN": "CN + GN", "RN3": "RN3", "VN": "VN"} and M2_.order("network_tier_pooled", ["CN"]) is None,
   "thin network tier: falls back to its D-1 roll-up (CN with GN = Top), never to the next tier by order; tiers are not an ordered factor")
tm2 = tm.assign(ly=[30.0, 60.0, 9.5, 0.5])
ok(M2_.thin_merge(tm2, "network_tier_pooled") == {"CN": "CN", "GN": "GN", "RN3": "RN3 + VN", "VN": "RN3 + VN"},
   "thin VN: joins RN3 (roll-up Basic)")
u_ = M2_.thin_merge(tm, "relation")
ok(u_["Principal"] != "Principal" and u_["Principal"] == u_["Child"] and u_["Spouse"] == "Spouse",
   "thin level of an unordered factor: 'Other' still thin joins the level with the most exposure")
bad_cost = pd.DataFrame({"f": ["a", "a", "b", "b", "a", "b"], "ly": [10.0] * 6, "cnt": [5.0, 4.0, 6.0, 3.0, 5.0, 4.0],
                         "amount": [500.0, 400.0, 0.0, 300.0, 450.0, 420.0]})
fb = glm.fit(glm.Design.of(bad_cost, ["f"]), bad_cost, reported=False)
ok(not fb.ok and "zero or less" in fb.reason, "a cell with visits and no cost: the cost model is not fitted and says why (the plan is silent)")

# ---- Buhlmann-Straub against values worked by hand: A has 10 life-years in each of two years at 1.0 and 1.2 of its
#      expectation, B has 30 and 30 at 0.8 and 0.9
bs = pd.DataFrame({"market": "m", "segment": "s", "pool_id": "P", "policyholder_token": ["A", "A", "B", "B"], "uwy": [1, 2, 1, 2],
                   "ly": [10.0, 10.0, 30.0, 30.0], "E": [100.0, 100.0, 300.0, 300.0], "A": [100.0, 120.0, 240.0, 270.0]})
bs["X"] = bs["A"] / bs["E"]
st = m3.stats(bs)
est = m3.estimate(st["n"], st["w"], st["xbar"], st["s"])
ok(abs(est["epv"] - 0.175) < 1e-12 and abs(est["vhm"] - 0.7625 / 30) < 1e-12 and abs(est["k"] - 0.175 / (0.7625 / 30)) < 1e-9
   and abs(est["mean"] - 0.9125) < 1e-12 and abs(m3.z_of(20.0, est["k"]) - 20 / (20 + 0.175 * 30 / 0.7625)) < 1e-12,
   "Buhlmann-Straub by hand: process variance 0.175, variance between policyholders 0.7625 / 30, K = 6.885, Z of 20 life-years 0.744")
flat = m3.estimate([2, 2], [20.0, 60.0], [1.0, 1.0], [0.2, 0.15])
ok(flat["k"] is None and m3.z_of(20.0, None) == 0.0 and m3.estimate([1], [20.0], [1.0], [0.0])["k"] is None,
   "no difference between policyholders, or one policyholder only: no K, and Z is 0")

# ---- the planted sample: what is planted is what the plant file says
truth = modeldata.planted()
e, c, t2 = modeldata.sample(50000, 5, policyholders=10)
ok(t2 == truth and abs(float(e["ly"].sum()) - 50000) < 1e-6 and set(c["benefit"]) == set(truth["relativities"])
   and abs(np.prod(truth["seasonality"]) - 1) < 1e-9, "sample: the life-years asked for, every benefit, seasonal factors centred on 1")
e2, c2, _ = modeldata.sample(50000, 5, policyholders=10)
ok(e.equals(e2) and c.equals(c2), "the same seed draws the same sample")
e3, c3, _ = modeldata.sample(50000, 5, policyholders=10, policyholder_sigma=truth["policyholder_sigma"], size_sigma=truth["size_sigma"],
                             premium=True)
lr3 = float(c3["amount"].sum()) / float(e3["prem"].sum())
sz = e3.groupby("policyholder_token")["ly"].sum()
ok(e3[["policyholder_token", "age_band", "gender", "network_tier_pooled", "midx"]].equals(e[["policyholder_token", "age_band", "gender", "network_tier_pooled", "midx"]])
   and abs(float(e3["ly"].sum()) - 50000) < 1e-6 and 0.6 < lr3 < 1.1 and float(sz.max() / sz.min()) > 20
   and abs(truth["policyholder_spread"] - np.sqrt(np.exp(truth["policyholder_sigma"] ** 2) - 1)) < 1e-6,
   "sample for M3: the same policyholders and attributes, sizes spread, a premium, and the planted spread is the plant file's")

# ---- demonstration pool: both models through the gates
P = tmpdir("meritai_mpool_") / "pool"
SID, _ = modeldemo.build(P, life_years=300000, policyholders=100)
bman = json.loads((P / "base" / SID / "base_manifest.json").read_text(encoding="utf-8"))
ok("demonstration" in bman and all(v == "full" for v in bman["data_use"].values()) and len(bman["data_use"]) == 6,
   "demonstration pool: six cedants in full use, marked as a demonstration in its manifest")
try:
    modeldemo.build(P)
    ok(False, "the demonstration pool is not written over a folder that holds something")
except Exception as x:
    ok("not empty" in str(x), "the demonstration pool is not written over a folder that holds something")
other = tmpdir("meritai_notdemo_")
(other / "base" / "S1").mkdir(parents=True)
(other / "base" / "S1" / "base_manifest.json").write_text(json.dumps({"snapshot_id": "S1"}), encoding="utf-8", newline="\n")
import run as RUN
rc = RUN.main(["model-demo", "--out", str(other)])
ok(modeldemo.is_demo(P) and not modeldemo.is_demo(other) and rc == 2 and (other / "base" / "S1" / "base_manifest.json").exists(),
   "model-demo --out on a folder that is not a demonstration pool: refused, nothing deleted")
shutil.rmtree(other, ignore_errors=True)
# ---- the data every model reads: D-7's cap on developed cost, and a factor over the unmapped limit of G2.3
import duckdb as _ddb
from meritai import contract as K_
PB = tmpdir("meritai_prep_") / "base"
shutil.copytree(P / "base" / SID, PB)
_cl, _ex = pd.read_parquet(PB / "claims.parquet"), pd.read_parquet(PB / "exposure.parquet")
CAP = TH["large_claim"]["provisional_threshold_aed"]
# the demonstration pool names no claimant: two are named here, each with all the lines of one member and UW year
grp_ = _cl[_cl["in_experience"] == 1].groupby(["submission_id", "LifeID", "UWY"])["reported_amount"].agg(["sum", "size"])
two = grp_[grp_["size"] >= 3].sort_values("sum").index[-2:]
big = None
for tok, key, rep_to, dev_to in (("T-UNDER", two[0], 0.9, 1.3), ("T-OVER", two[1], 2.0, 2.2)):
    pick = ((_cl["submission_id"] == key[0]) & (_cl["LifeID"] == key[1]) & (_cl["UWY"] == key[2]) & (_cl["in_experience"] == 1)).to_numpy()
    rep_ = float(_cl.loc[pick, "reported_amount"].sum())
    _cl.loc[pick, "claimant_token"] = tok
    _cl.loc[pick, "ultimate_amount"] = _cl.loc[pick, "reported_amount"] * (dev_to * CAP / rep_)      # developed above the level ...
    _cl.loc[pick, "reported_amount"] = _cl.loc[pick, "reported_amount"] * (rep_to * CAP / rep_)      # ... reported under it, or over
    big = big or (key[0], tok, key[2])
pids = sorted(_ex["pool_id"].unique())
i1, i2 = np.flatnonzero((_ex["pool_id"] == pids[0]).to_numpy()), np.flatnonzero((_ex["pool_id"] == pids[1]).to_numpy())
UL = MD["common"]["unmapped_factor"]["label"]
_ex.loc[_ex.index[i1[::6]], "age_band"] = UL            # about 17% of the first cedant's exposure: over the 10% of G2.3
_ex.loc[_ex.index[i2[::20]], "gender"] = UL             # about 5% of the second's: a Flag in G2.3, still read
_cl.to_parquet(PB / "claims.parquet", index=False)
_ex.to_parquet(PB / "exposure.parquet", index=False)
con_ = K_.connect()
try:
    info_ = modeldata.prepare(con_, PB, bman)
    top = con_.execute("""SELECT max(s), count(*) FILTER (WHERE s > ? * (1 + 1e-9)) FROM (
                            SELECT sum(c.ultimate_amount * k.f) AS s FROM m_c0 c JOIN m_capf k
                              ON k.submission_id = c.submission_id AND k.claimant_token = c.claimant_token AND k."UWY" = c."UWY"
                            WHERE c.in_experience = 1 GROUP BY c.submission_id, c.claimant_token, c."UWY")""", [CAP]).fetchall()[0]
    mine = con_.execute("""SELECT sum(c.ultimate_amount * k.f) FROM m_c0 c JOIN m_capf k
                             ON k.submission_id = c.submission_id AND k.claimant_token = c.claimant_token AND k."UWY" = c."UWY"
                           WHERE c.in_experience = 1 AND c.submission_id = ? AND c.claimant_token = ? AND c."UWY" = ?""",
                        [big[0], big[1], int(big[2])]).fetchall()[0][0]
    lv1 = [r[0] for r in con_.execute("SELECT DISTINCT age_band FROM mx WHERE pool_id = ?", [pids[0]]).fetchall()]
    lv1c = [r[0] for r in con_.execute("SELECT DISTINCT age_band FROM mc WHERE pool_id = ? AND linked", [pids[0]]).fetchall()]
    lv2 = [r[0] for r in con_.execute("SELECT DISTINCT gender FROM mx WHERE pool_id = ?", [pids[1]]).fetchall()]
    lv3 = [r[0] for r in con_.execute("SELECT DISTINCT age_band FROM mx WHERE pool_id = ?", [pids[2]]).fetchall()]
finally:
    con_.close()
ok(abs(float(mine) - CAP) < 1e-6 * CAP and int(top[1]) == 0 and abs(float(top[0]) - CAP) < 1e-6 * CAP,
   "D-7: the cap is worked out on developed cost: a claimant reported under the level and developed above it stands at the "
   "level exactly, and no claimant-year is above it")
ok(info_["factors_left_out"] == [{"pool_id": pids[0], "factor": "age_band"}] and lv1 == [UL] and lv1c == [UL]
   and len(lv2) > 2 and UL in lv2 and UL not in lv3 and len(lv3) > 2,
   "SPEC G2.3: a factor with more than 10% of a cedant's exposure unmapped is not read for that cedant (all its rows take "
   "the unmapped label, its claims too); at 5% it is still read; the other cedants keep their levels; the pair is reported")
ok(MD["common"]["unmapped_factor"]["status"] == "proposed", "... as a proposed rule of the control file")
shutil.rmtree(PB.parent, ignore_errors=True)
SO = P / "signoffs.json"
INV = dict(owner="Owner One", risk_rating="Medium", next_review="2027-04-30")


def statuses(run):
    return {r.check_id: r.status + ("*" if r.signed else "") for r in run.results}


def refused(fn, word):
    try:
        fn()
    except models.ModelError as x:
        return word in str(x)
    return False


# the specs as they stand in the control file: signed by the owner on 25 Dec 2026
ok(all(SIGNED_IN_FILE[m][0] and SIGNED_IN_FILE[m][1] for m in models.BUILT),
   "in the control file the specs of M1 to M5 are signed by the owner")
# a draft (in memory, helpers.draft_specs): what an unsigned spec does
ok(not models.signed("M1") and not models.signed("M2") and models.stamp("M3").endswith("(spec not signed)"),
   "a spec with no signature is a draft and is stamped so")
ok(refused(lambda: models.build(P, "M9", fitted_by="A"), "unknown model") and refused(lambda: models.build(P, "M1"), "name")
   and refused(lambda: models.build(P, "M3", fitted_by="A"), "fit M1")
   and refused(lambda: models.build(P, "M1", fitted_by="A", risk_rating="Severe"), "risk rating")
   and refused(lambda: models.build(P, "M1", fitted_by="A", next_review="next April"), "YYYY-MM-DD"),
   "a fit needs a model of this release, the fitter's name, a listed risk rating and a date; M3 needs M1 and M2 fitted first")
mm, out, runs = models.build_gated(P, "M1", fitted_by="Fitter One", **INV)
card = (out / models.CARD).read_text(encoding="utf-8")
ok(not mm["spec_signed"] and "spec not signed" in mm["spec"] and "has not signed" in card
   and all(f"## {s}" in card for s in MD["texts"]["card_sections"]) and "Owner One" in card and mm["model_version"] in card,
   "M1 under an unsigned spec: stamped in the manifest and the card; the card has its seven sections")
with open(out / "m1_trend.csv", newline="", encoding="utf-8") as f:
    tr = {(r["group"], r["component"]): r for r in csv.DictReader(f)}
ok(tr[("All", "frequency")]["spec"].endswith("(spec not signed)") and tr[("All", "frequency")]["snapshot_id"] == SID
   and tr[("All", "frequency")]["model_version"] == mm["model_version"], "every table row carries model version, spec and snapshot")
ok(abs(float(tr[("All", "frequency")]["annual_rate"]) - truth["frequency_pa"]) < 0.01
   and abs(float(tr[("All", "severity")]["annual_rate"]) - truth["severity_pa"]) < 0.01,
   "M1 on the pool: the planted trends within a point")
ok(refused(lambda: models.release(P, "M1"), "not signed"), "release refuses a model fitted under an unsigned spec")
s4, s5 = statuses(runs[0]), statuses(runs[1])
ok(s4["G4.1"] == "PASS" and s4["G4.2"] == "PASS" and s4["G4.3"] == "PASS" and s4["G4.4"] == "FLAG" and s4["G4.5"] == "PASS"
   and s5["G5.1"] == "PASS" and s5["G5.3"] == "PASS" and s5["G5.4"] == "PASS" and s5["G5.7"] == "STOP"
   and s5["G5.5"] == "PASS" and s5["G5.6"] == "PASS" and (mm["g4"], mm["g5"]) == ("FLAG", "STOP"),
   f"M1 gates on the pool: G4 waits for the owner's Flag, G5 for the review (got {s4} {s5})")

# signed specs (in memory): the whole road to a release
for m in models.MODELS:
    MD[m]["signed_by"], MD[m]["signed_on"] = "Owner One", "2026-12-24"
res = {}
for M in models.MODELS:
    mm, out, runs = models.build_gated(P, M, fitted_by="Fitter One", **INV)
    ok(mm["spec_signed"] and "not signed" not in mm["spec"] and "has not signed" not in (out / models.CARD).read_text(encoding="utf-8"),
       f"{M}: under a signed spec nothing is stamped unsigned")
    stops = [k for r in runs for k, v in statuses(r).items() if v == "STOP"]
    ok(stops == ["G5.7"], f"{M}: on the pool with planted effects the only Stop is the missing review (got {stops}: "
                          f"{[x.message[:150] for r in runs for x in r.results if x.status == 'STOP']})")
    ok(refused(lambda: models.release(P, M, signoffs=[]), "gate G4"), f"{M}: not released while a Flag is unsigned")
    wrong = P.parent / f"wrong_{M}.json"
    sign_flags([runs[0]], wrong, OWNER, "Fitter One")
    sign_flags([runs[1]], wrong, REVIEWER, "Fitter One")
    sign_flags([runs[0]], SO, OWNER, "Owner One")
    so = sign_flags([runs[1]], SO, REVIEWER, "Reviewer Two")
    mm, out, runs = models.gate(P, M, signoffs=so)
    ok(mm["g4"] == "PASS" and mm["g5"] == "STOP" and models.entry(P, M, SID)["g4"] == "PASS",
       f"{M}: Flags signed, gates run again without a fit: G4 passes, the inventory row follows")
    ok(refused(lambda: models.release(P, M, signoffs=so), "gate G5"), f"{M}: not released without the review")
    ok(refused(lambda: models.review(P, M, "fitter one", signoffs=so), "not the person")
       and refused(lambda: models.review(P, M, "Owner  one", signoffs=so), "not the model's owner"),
       f"{M}: neither the fitter nor the model's owner can review")
    before = {f: (out / f).read_bytes() for f in models.reviewed(M)}
    mm, out, runs = models.review(P, M, "Reviewer Two", signoffs=so, date="2026-12-25")
    rv = json.loads((out / models.REVIEW).read_text(encoding="utf-8"))
    ok(rv["rerun"] == "identical" and rv["role"] == REVIEWER and rv["model_version"] == mm["model_version"]
       and before == {f: (out / f).read_bytes() for f in models.reviewed(M)} and not (out.parent / f"{M}.rerun").exists(),
       f"{M}: the review fits the model again, finds every file identical and leaves the version as it was")
    ok((mm["g4"], mm["g5"]) == ("PASS", "PASS") and statuses(runs[1])["G5.7"] == "PASS",
       f"{M}: after the review both gates pass (G5.6 is written for M4 and answers 'not applicable')")
    ok(refused(lambda: models.release(P, M, signoffs=gates.load_signoffs(wrong)), "not signed by"),
       f"{M}: Flags signed by the fitter in the owner's and the reviewer's role: not released")
    rvk = (out / models.REVIEW).read_bytes()
    (out / models.REVIEW).write_text(json.dumps({**rv, "rerun": None}, indent=1, sort_keys=True) + "\n", encoding="utf-8", newline="\n")
    ok(statuses(models.gate(P, M, signoffs=so)[2][1])["G5.7"] == "STOP", f"{M}: a review that records no identical second fit does not pass G5.7")
    (out / models.REVIEW).write_bytes(rvk)
    mm, out, runs = models.gate(P, M, signoffs=so)
    res[M] = (mm, out, so)

# M2 found what was planted, and its tables say how
mm, out, so = res["M2"]
with open(out / "m2_relativities.csv", newline="", encoding="utf-8") as f:
    rel = [r for r in csv.DictReader(f)]
op = {(r["part"], r["factor"], r["level"]): r for r in rel if r["benefit"] == "OP"}
tv = truth["relativities"]["OP"]["frequency"]["age_band"]
base_age = [k[2] for k, r in op.items() if k[:2] == ("frequency", "age_band") and r["status"] == "base"][0]
worst = max(abs(float(r["relativity"]) / (tv[k[2]] / tv[base_age]) - 1) for k, r in op.items()
            if k[:2] == ("frequency", "age_band") and k[2] in tv and r["status"] == "fitted" and float(r["exposure_share"]) >= 0.1)
ok(worst < 0.03, f"M2 on the pool: OP frequency by age band within 3% of the planted relativities (worst {worst:.3%})")
ok(all(r["status"] in ("fitted", "reference", "base", "not in the model") for r in rel)
   and all(r["lo"] != "" and r["hi"] != "" for r in rel if r["part"] == "cost" and r["status"] == "fitted")
   and all(r["lo"] == "" and r["relativity"] == "1.0" for r in rel if r["part"] == "cost" and r["status"] == "not in the model")
   and any(r["status"] == "not in the model" for r in rel if r["part"] == "cost"),
   "M2: every cost relativity of a factor in the model has its bootstrap interval; a factor neither model kept is 1 with none")
with open(out / "m2_fit.csv", newline="", encoding="utf-8") as f:
    fit = list(csv.DictReader(f))
ok(len(fit) == 6 and all(r["status"] == "fitted" and r["bootstrap_resamples"] == "20" and 0.99 <= float(r["balance_factor"]) <= 1.01 for r in fit),
   "M2: six benefit groups fitted, each with its balancing factor inside the band")

# a file changed after the review
keep = (out / "m2_relativities.csv").read_bytes()
(out / "m2_relativities.csv").write_bytes(keep + b"\n")
ok(refused(lambda: models.release(P, "M2", signoffs=so), "changed"), "a table changed after the review: not released")
m2_, _o, r2 = models.gate(P, "M2", signoffs=so)
ok(statuses(r2[1])["G5.7"] == "STOP" and "changed" in [x for x in r2[1].results if x.check_id == "G5.7"][0].message,
   "... and gate G5.7 says the review is of another fit")
(out / "m2_relativities.csv").write_bytes(keep)

# M3 is read from M1 and M2
mm3, out3, so3 = res["M3"]
with open(out3 / "m3_watch.csv", newline="", encoding="utf-8") as f:
    watch = list(csv.DictReader(f))
with open(out3 / "m3_fit.csv", newline="", encoding="utf-8") as f:
    fit3 = list(csv.DictReader(f))
lrs = [float(r["expected_lr"]) for r in watch]
ok(sorted(mm3["reads"]) == ["M1", "M2"] and mm3["reads"]["M2"]["model_version"] == res["M2"][0]["model_version"]
   and mm3["reads"]["M1"]["files"]["m1_trend.csv"] == export.sha256_file(res["M1"][1] / "m1_trend.csv") and mm3["premium"],
   "M3: the manifest names the M1 and M2 versions it was read from, with the hash of each table read")
ok(len(fit3) == 1 and fit3[0]["status"] == "fitted" and float(fit3[0]["k"]) > 0 and float(fit3[0]["k_lo"]) < float(fit3[0]["k"]) < float(fit3[0]["k_hi"])
   and len(watch) == 600 and lrs == sorted(lrs, reverse=True) and all(0 <= float(r["z"]) <= 1 for r in watch)
   and all(float(r["lr_lo"]) <= float(r["expected_lr"]) <= float(r["lr_hi"]) for r in watch)
   and {r["badge"] for r in watch} == {"High", "Medium", "Low"},
   "M3: one K with its interval; the watch list holds every policyholder, highest expected loss ratio first, each with Z, badge and range")
w0 = watch[0]
z0 = float(w0["ly"]) / (float(w0["ly"]) + float(fit3[0]["k"]))
ok(abs(z0 - float(w0["z"])) < 1e-5 and abs(z0 * float(w0["own_ratio"]) + 1 - z0 - float(w0["blended_ratio"])) < 1e-5
   and abs(float(w0["blended_ratio"]) * float(w0["pool_expectation"]) / float(w0["expected_cost"]) - 1) < 1e-5
   and abs(float(w0["expected_cost"]) / float(w0["premium"]) - float(w0["expected_lr"])) < 1e-5,
   "M3: a watch-list row by hand: Z = w / (w + K), blend = Z x own + 1 - Z, cost = blend x pool expectation, loss ratio = cost / premium")
card3 = (out3 / models.CARD).read_text(encoding="utf-8")
ok("Read from M1-" in card3 and "P00" not in card3.split("## Validation results")[1] and "-H0" not in card3,
   "M3: the card names the models it was read from and no policyholder")
ok(refused(lambda: models.release(P, "M3", signoffs=so3), "released only when"), "M3 is not released before M1 and M2 are")

# release, freeze, withdraw
for M in models.MODELS:
    mm, out, so = res[M]
    row = models.release(P, M, signoffs=so, released="2026-12-26T00:00:00Z")
    inv = models.read_inventory(P)
    ok(row["status"] == "released" and row["version"] == mm["model_version"] and row["manifest_sha256"]
       and [r["model"] for r in inv].count(M) == 1 and row["owner"] == "Owner One" and row["g5"] == "PASS",
       f"{M}: released; one row in the inventory with owner, risk rating, next review and the gate outcomes")
    ok(refused(lambda: models.build(P, M, fitted_by="Fitter One"), "frozen") and refused(lambda: models.release(P, M, signoffs=so), "already")
       and refused(lambda: models.review(P, M, "Reviewer Two", signoffs=so), "frozen"),
       f"{M}: a released version is frozen: not fitted again, not released twice, not reviewed again")
    held = {f.name: f.read_bytes() for f in sorted(out.iterdir()) if f.is_file()}
    inv0 = (P / "models" / models.INVENTORY).read_bytes() if (P / "models" / models.INVENTORY).exists() else None
    _m, _o, bare = models.gate(P, M)                                   # no sign-off file: the Flags come back unsigned
    ok(bare[0].outcome.startswith("FLAG") and held == {f.name: f.read_bytes() for f in sorted(out.iterdir()) if f.is_file()}
       and export.sha256_file(out / models.MANIFEST) == models.entry(P, M, SID)["manifest_sha256"]
       and (inv0 is None or inv0 == (P / "models" / models.INVENTORY).read_bytes()),
       f"{M}: the gates run again on the released version write nothing: manifest, reports and inventory stay as released")
# ---- a client run (Stream 6) read from the released models. The prior here is the whole pool, which holds the client:
#      every figure is checked by hand, and gate G6 stops on exactly that (the passing road is in test_gate_cases.py)
def crefused(fn, word):
    try:
        fn()
    except client.ClientError as x:
        return word in str(x)
    return False


CA = dict(prepared_by="Actuary One", as_of="2026-12-31", when="2026-12-31T00:00:00Z")
ok(crefused(lambda: client.predict(P, "P003", SID, prepared_by=" "), "names the person")
   and crefused(lambda: client.predict(P, "P999", SID, **CA), "no submission")
   and crefused(lambda: client.predict(P, "P003", "", **CA), "prior snapshot")
   and crefused(lambda: client.predict(P, "P003", SID, scenario="rate up", **CA), "scenario name")
   and crefused(lambda: client.predict(P, "P003", SID, trend=-1, **CA), "not a scenario")
   and crefused(lambda: client.predict(P, "P003", SID, prepared_by="A", as_of="next week"), "YYYY-MM-DD")
   and crefused(lambda: client.predict(P, "P003", SID, scenario="later", target_start="2027/01", **CA), "YYYY-MM")
   and crefused(lambda: client.predict(P, "P003", SID, scenario="later", target_start="2027-13", **CA), "YYYY-MM"),
   "a client run needs the preparer's name, a client of the snapshot, a prior snapshot, a plain scenario name and sensible figures")
ok(crefused(lambda: client.predict(P, "P003", SID, trend=0.05, **CA), "give it a name")
   and crefused(lambda: client.predict(P, "P003", SID, rate_change=0.1, **CA), "give it a name")
   and crefused(lambda: client.predict(P, "P003", SID, target_start="2030-01", **CA), "give it a name"),
   "a typed trend, rate change or target period is never run under the name base")
LO = modeldemo.leave_out(P, SID, "P003")
ok(pool.load_snapshot(P)["snapshot_id"] == SID and pool.load_snapshot(P, LO).get("without") == ["P003"]
   and "P003" not in pool.load_snapshot(P, LO)["current"] and len(pool.load_snapshot(P, LO)["current"]) == 5,
   "the pool without a client is a snapshot of its own, and is never taken for the pool's latest snapshot")
ok(crefused(lambda: client.predict(P, "P003", LO, SID, **CA), "not fitted on the prior snapshot"),
   "a client run on a prior snapshot with no models: refused (it reads released models, it fits nothing)")
cm, cout, g6 = client.predict(P, "P003", SID, **CA)
with open(cout / "prediction.csv", newline="", encoding="utf-8") as f:
    pr = list(csv.DictReader(f))
r0 = pr[0]
fv = lambda k: float(r0[k])      # noqa: E731
k3 = float(fit3[0]["k"])
ok(len(pr) == 1 and r0["status"] == "predicted" and (r0["window_from"], r0["window_to"], r0["target_from"]) == ("2026-01", "2026-12", "2027-01")
   and r0["client"] == "P003" and r0["prior_snapshot"] == SID and cout == P / "client" / SID / "P003" / "prediction" / "base",
   "client run: the window is the latest 12 developed months, the target the 12 months after it")
ok(fv("result") == fv("pool_expectation") * fv("client_adjustment") + fv("large_loss_load") and fv("large_loss_load") == 0.0
   and abs(fv("z") - fv("ly") / (fv("ly") + k3)) < 1e-5 and abs(fv("own_ratio") - fv("actual") / fv("expected")) < 1e-5
   and abs(fv("client_adjustment") - (fv("z") * fv("own_ratio") + 1 - fv("z"))) < 2e-6
   and abs(fv("projected_lr") - fv("result") / fv("projected_premium")) < 1e-6 and fv("premium_window") == fv("projected_premium")
   and fv("result_lo") < fv("result") < fv("result_hi") and fv("lr_lo") < fv("projected_lr") < fv("lr_hi"),
   "client run by hand: result = pool expectation x client adjustment + 0; Z = w / (w + K); adjustment = Z x own + 1 - Z; loss ratio = result / premium")
ok(abs(fv("trend_factor") - (1 + truth["frequency_pa"]) * (1 + truth["severity_pa"])) < 0.02 and fv("outside_domain_share") <= 1.0,
   f"client run: from the window to the target the expectation moves by M1's trend (got {fv('trend_factor'):.4f})")
with open(cout / "prediction_policyholders.csv", newline="", encoding="utf-8") as f:
    cw = list(csv.DictReader(f))
mine = {r["policyholder_token"]: r for r in watch if r["pool_id"] == "P003"}
ok(len(cw) == 100 and all(r["pool_id"] == "P003" for r in cw)
   and all(abs(float(r["z"]) - float(mine[r["policyholder_token"]]["z"])) < 1e-9 and abs(float(r["expected_cost"]) / float(mine[r["policyholder_token"]]["expected_cost"]) - 1) < 1e-6 for r in cw),
   "client run: its policyholders are listed as in M3's watch list (here the prior is the same pool, so the same figures)")
s6 = statuses(g6)
ok(s6["G6.1"] == "PASS" and s6["G6.2"] == "PASS" and s6["G6.3"] == "STOP" and s6["G6.5"] == "PASS" and s6["G6.7"] == "PASS"
   and s6["G6.8"] == "PASS" and s6["G6.6"] == "FLAG" and cm["g6"] == "STOP" and (cout / "G6.xlsx").exists()
   and "not for use" in (cout / client.STOPPED).read_text(encoding="utf-8"),
   f"client run on a prior that holds the client: gate G6 stops on G6.3 and on nothing else (got {s6})")
md = (cout / "prediction.md").read_text(encoding="utf-8")
ok(all(f"## {s}" in md for s in MD["client"]["texts"]["sections"]) and MD["client"]["large_loss"]["rule"] in md and SID in md
   and res["M3"][0]["model_version"] in md and "P001" not in md,
   "client run: the result is printed with its range, snapshots, model versions and what is not in it; no other cedant is named")
first = {f: (cout / f).read_bytes() for f in client.FILES}
client.predict(P, "P003", SID, **CA)
ok(first == {f: (cout / f).read_bytes() for f in client.FILES}, "client run: the same run again writes the same files, byte for byte")
cm2, cout2, _g = client.predict(P, "P003", SID, scenario="rate-up", rate_change=0.10, trend=0.0, **CA)
with open(cout2 / "prediction.csv", newline="", encoding="utf-8") as f:
    r2 = list(csv.DictReader(f))[0]
with open(cout.parent / client.LOG, newline="", encoding="utf-8") as f:
    log = list(csv.DictReader(f))
ok(abs(float(r2["trend_factor"]) - 1.0) < 1e-6 and abs(float(r2["pool_expectation"]) / float(r0["window_expectation"]) - 1) < 1e-9
   and abs(float(r2["projected_premium"]) / (fv("premium_window") * 1.1) - 1) < 1e-9 and "+10.0%" in (cout2 / "prediction.md").read_text(encoding="utf-8")
   and [x["scenario"] for x in log] == ["base", "base", "rate-up"] and log[2]["trend"] == "0.0" and log[2]["rate_change"] == "0.1"
   and first == {f: (cout / f).read_bytes() for f in client.FILES},
   "a scenario (trend 0%, rate +10%) is its own folder and its own line in the scenario log; the base scenario and the models are untouched")
second = {f: (cout2 / f).read_bytes() for f in client.FILES + [client.MANIFEST]}
ok(crefused(lambda: client.predict(P, "P003", SID, scenario="rate-up", rate_change=0.20, trend=0.0, **CA), "other inputs")
   and second == {f: (cout2 / f).read_bytes() for f in client.FILES + [client.MANIFEST]},
   "a scenario name stands for one set of inputs: the same name with another rate is refused and nothing is overwritten")
md0 = (cout / "prediction.md").read_text(encoding="utf-8")
ok(MD["client"]["texts"]["unsigned"].format(spec=MD["client"]["spec_version"]) in md0 and cm["spec_signed"] is False
   and client.left_out_line(r0) in md0 and r0["benefits_in_result"] and float(r0["cost_not_in_result"]) >= 0
   and "review dates held against a typed date, 2026-12-31" in md0 and MD["client"]["overrides"]["cap"] in md0,
   "client run: the printed result says the spec is not signed, what of the client's cost is not in it, the typed as-of date "
   "and that there is no cap override")
ok(refused(lambda: models.withdraw(P, "M1", "  "), "reason"), "a withdrawal needs its reason")
ok(refused(lambda: models.withdraw(P, "M1", "spec changed"), "withdraw M3 first"),
   "M1 is not withdrawn while a released M3 is read from it")
models.withdraw(P, "M3", "M1 is to be fitted again")
w = models.withdraw(P, "M1", "spec changed")
ok(w["withdrawn"] and w["reason"] == "spec changed" and models.entry(P, "M1", SID) is None
   and (P / "models" / SID / "withdrawn" / "M1-1" / models.MANIFEST).exists() and not (P / "models" / SID / "M1").exists()
   and len(models.read_inventory(P, live=False)) == 3 and models.entry(P, "M2", SID)["status"] == "released",
   "withdrawn: the row keeps its reason, the files are set aside, the other model is untouched")
ok(refused(lambda: models.build(P, "M3", fitted_by="Fitter One"), "fit M1"), "with M1 withdrawn, M3 cannot be fitted on that snapshot")
g62 = gates.REGISTRY["G6.2"]({"pool_dir": P, "pool_id": "P003", "prediction_dir": cout})
ok(g62.status == "STOP" and "not released" in g62.message, "G6.2 on the earlier prediction, once a model it used is withdrawn: STOP")
ok(refused(lambda: models.gate(P, "M1"), "not fitted"), "after the withdrawal the model is no longer fitted on that snapshot")

# ---- under the D-3 minimum M2 is not fitted, and says so
P2 = tmpdir("meritai_mpool_") / "small"
sid2, _ = modeldemo.build(P2, life_years=15000, policyholders=10)
mm, out, runs = models.build_gated(P2, "M2", fitted_by="Fitter One", **INV)
with open(out / "m2_fit.csv", newline="", encoding="utf-8") as f:
    fit = list(csv.DictReader(f))
ok(len(fit) == 1 and fit[0]["status"].startswith("not fitted") and "20,000" in fit[0]["status"] and mm["g4"] == "STOP"
   and statuses(runs[0])["G4.2"] == "STOP", "M2 on 15,000 life-years: not fitted (D-3 minimum), and gate G4 stops on it")

# ---- a pool built through the whole chain (Merit-shaped runs, ingest, base tables): small, so the minimum is lowered
BPOOL, BSNAP, BBASE, _so = bench_pool()
keep_min = dict(TH["model_minimums"]["M2"])
TH["model_minimums"]["M2"].update(life_years=100, cedants=3)
try:
    for M in models.MODELS:
        mm, out, runs = models.build_gated(BPOOL, M, fitted_by="Fitter One", **INV)
        g43 = [x for x in runs[0].results if x.check_id == "G4.3"][0]
        ok("P004" not in mm["cedants"] and mm["data_use"]["P004"] == "restricted" and len(mm["cedants"]) == 5,
           f"{M} on a chain-built pool: the restricted cedant is left out of the fit")
        ok(g43.status == "PASS",
           f"{M} on a chain-built pool: the fitted cells tie to the base tables' own totals (G4.3 {g43.status}: {g43.message[:160]})")
        g42 = [x for x in runs[0].results if x.check_id == "G4.2"][0]
        print(f"    {M} on the chain-built pool: G4.2 {g42.status}: {g42.message[:300]}")
        raw = b"".join((out / f).read_bytes() for f in models.files(M) if f.endswith(".csv"))
        ok(b"P004" not in raw, f"{M}: no row of a restricted cedant in any table")
finally:
    TH["model_minimums"]["M2"].update(keep_min)
with open(models.folder(BPOOL, BSNAP["snapshot_id"], "M2") / "m2_fit.csv", newline="", encoding="utf-8") as f:
    ok(any(r["status"] == "fitted" for r in csv.DictReader(f)), "M2 fits on the chain-built pool once the minimum is lowered for the test")
# launcher 20 on the chain-built pool: the pool without one client and its base tables; the models are then fitted on it
rc = RUN.main(["client-prior", "P001", "--pool", str(BPOOL), "--signoffs", str(_so)])
wo = [s for s in (json.loads(f.read_text(encoding="utf-8")) for f in sorted((BPOOL / "snapshots").glob("*.json"))) if s.get("without") == ["P001"]]
wbase = BPOOL / "base" / wo[0]["snapshot_id"] if wo else BPOOL
wman = json.loads((wbase / "base_manifest.json").read_text(encoding="utf-8")) if wo else {}
ok(rc in (0, 3) and len(wo) == 1 and "P001" not in wman["data_use"] and len(wman["data_use"]) == len(BSNAP["current"]) - 1
   and all("P001" not in set(pd.read_parquet(wbase / t, columns=["pool_id"])["pool_id"]) for t in ("exposure.parquet", "claims.parquet"))
   and pool.load_snapshot(BPOOL)["snapshot_id"] == BSNAP["snapshot_id"],
   "client-prior on a chain-built pool: a snapshot without the client, base tables with no row of it, and the pool's latest "
   "snapshot is still the whole pool")
ok(RUN.main(["client-predict", "P001", "--pool", str(BPOOL), "--prior-snapshot", wo[0]["snapshot_id"], "--prepared-by", "Actuary One"]) == 2,
   "client-predict on that prior before a model is fitted there: refused")
shutil.rmtree(P.parent, ignore_errors=True)
done("test_models")

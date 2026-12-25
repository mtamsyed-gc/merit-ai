"""P6: model M4 (reserve ranges): the estimators against published figures, the triangle rules, the model through its
version, gates G4 and G5 (with G5.6, the coverage of the range), card, review and release.
Synthetic data only. The fail-on-purpose cases of the gates are in test_gate_cases.py."""
import json

import numpy as np
from helpers import done, ok, sign_flags, tmpdir

from meritai import control, export, m4, modeldata, modeldemo, models, synth

MD, TH = control.load("models"), control.load("thresholds")
import helpers as _helpers  # noqa: E402
SIGNED_IN_FILE = _helpers.draft_specs()     # the suite starts from drafts, whatever the control file holds
S = MD["M4"]
OWNER, REVIEWER = control.load("gates")["gates"]["G4"]["signer"], control.load("gates")["gates"]["G5"]["signer"]

# ---- the estimators against the Taylor and Ashe triangle (Mack 1993; England and Verrall 1999)
TA = """357848 766940 610542 482940 527326 574398 146342 139950 227229 67948
352118 884021 933894 1183289 445745 320996 527804 266172 425046
290507 1001799 926219 1016654 750816 146923 495992 280405
310608 1108250 776189 1562400 272482 352053 206286
443160 693190 991983 769488 504851 470639
396132 937085 847498 805037 705960
440832 847631 1131398 1063269
359480 1061648 1443370
376686 986608
344014""".splitlines()
inc, known = np.zeros((10, 10)), np.zeros((10, 10), dtype=bool)
for i, r in enumerate(TA):
    v = [float(x) for x in r.split()]
    inc[i, :len(v)], known[i, :len(v)] = v, True
mk = m4.mack(inc, known)
ok([round(float(x)) for x in mk["reserve"]] == [0, 94634, 469511, 709638, 984889, 1419459, 2177641, 3920301, 4278972, 4625811]
   and round(float(mk["reserve"].sum())) == 18680856,
   "chain ladder: the reserve of every year of the Taylor and Ashe triangle and their total, 18,680,856, as published")
ok([round(float(x)) for x in mk["se"]] == [0, 75535, 121699, 133549, 261406, 411010, 558317, 875328, 971258, 1363155]
   and round(mk["se_total"]) == 2447095,
   "Mack: the standard error of every year and of the total, 2,447,095, as published (Mack 1993)")
fit = m4.odp_fit(inc, known)
ok(round(fit["phi"]) == 52601 and fit["cells"] == 55 and fit["parameters"] == 19,
   "over-dispersed Poisson fit: scale 52,601 from 55 cells and 19 parameters, as published (England and Verrall 1999)")
ok(abs(float(np.where(known, fit["fitted"], 0.0).sum()) / float(inc.sum()) - 1) < 1e-12
   and np.allclose(np.where(known, fit["fitted"], 0.0).sum(axis=1), inc.sum(axis=1)),
   "... and its fitted amounts add up to the actual ones, year by year")
bs = m4.odp_bootstrap(inc, known, 2000, 20261225)
ok(abs(bs["sd"] / 2945659 - 1) < 0.05 and abs(bs["mean"] / 18680856 - 1) < 0.02 and bs["resamples_used"] == 2000 and bs["lo"] < 18680856 < bs["hi"],
   f"bootstrap: the standard deviation of the reserve ({bs['sd']:,.0f}) is within 5% of the published prediction error, 2,945,659")
again, other = m4.odp_bootstrap(inc, known, 2000, 20261225), m4.odp_bootstrap(inc, known, 2000, 7)
ok(np.array_equal(bs["total"], again["total"]) and not np.array_equal(bs["total"], other["total"]),
   "the same seed gives the same draws, another seed gives others")
try:
    k2 = known.copy()
    k2[0, 3] = False
    m4.chain_ladder(inc, k2)
    ok(False, "a triangle with a gap inside a year is refused")
except ValueError:
    ok(True, "a triangle with a gap inside a year is refused")
flat = np.zeros((14, 13))
flat[:, 0] = 100.0
kf = (np.arange(14)[:, None] + np.arange(13)[None, :]) <= 13
bf = m4.odp_bootstrap(flat, kf, 50, 1)
ok(float(m4.chain_ladder(flat, kf)["reserve"].sum()) == 0.0 and (bf["lo"], bf["hi"], bf["resamples_used"]) == (0.0, 0.0, 0),
   "a triangle where everything is reported at once: reserve nil, range nil, and it says why")

# ---- where the published method leaves a choice (spec M4 method.choices)
ok(int(fit["exact"].sum()) == 2 and bool(fit["exact"][0, 9]) and bool(fit["exact"][9, 0])
   and len(fit["adjusted"][fit["usable"] & ~fit["exact"]]) == 53 and float(np.abs(fit["residuals"][fit["exact"]]).max()) == 0.0,
   "the two corners of a triangle fit by construction: they carry no residual and are not resampled, whatever a float's last bit says")
rng = np.random.default_rng(5)
pm = np.array([0.45, 0.25, 0.12, 0.07, 0.04, 0.03, 0.02, 0.02, -0.02, 0.01, 0.005, 0.003, 0.002])
kn = (np.arange(30)[:, None] + np.arange(13)[None, :]) <= 29
neg = np.where(kn, 1e6 * (1 + 0.3 * rng.random(30))[:, None] * pm[None, :] * (1 + 0.08 * rng.standard_normal((30, 13))), 0.0)
fn, bn = m4.odp_fit(neg, kn), m4.odp_bootstrap(neg, kn, 1000, 7)
rn = float(fn["reserve"].sum())
ok(fn["f"][7] < 1 and bool((fn["fitted"][kn] < 0).any()) and fn["cells"] == int(kn.sum()) and bn["resamples_used"] == 1000
   and bn["lo"] < rn < bn["hi"] and abs(bn["mean"] / rn - 1) < 0.01,
   f"a triangle with recoveries (a link ratio below 1): the cells fitted below zero keep their residual, and the range "
   f"({bn['lo']:,.0f} to {bn['hi']:,.0f}) holds the reserve ({rn:,.0f})")
EMPTY = [3, 7, 11, 15, 19, 23]
gap = neg.copy()
gap[EMPTY, :] = 0.0
fg = m4.odp_fit(gap, kn)
ok(fg["cells"] == int(kn.sum()) - int(kn[EMPTY].sum()) and fg["parameters"] == 30 - len(EMPTY) + 12
   and abs(fg["phi"] / (float((fg["residuals"] ** 2).sum()) / (fg["cells"] - fg["parameters"])) - 1) < 1e-12
   and not bool(fg["usable"][EMPTY].any()),
   "a month with nothing reported adds neither a cell nor a level to the scale: the range of a thin triangle is not narrowed by its empty months")

# ---- the triangle rules (spec M4 triangles, pooled, minimum)
ML = m4.max_lag()
cells = {(i, lag): [100.0 * (lag + 1), 2, 100.0 ** 2] for i in range(100, 130) for lag in range(4)}
cells[(105, 20)] = [50.0, 1, 2500.0]                         # reported twenty months on
i0, k0, first = m4.matrix(cells, 140)
ok(first == 100 and i0.shape == (41, ML + 1) and i0[5, ML] == 50.0 and bool(k0[40, 0]) and not bool(k0[40, 1]),
   "a triangle runs from its first month to the valuation month; a line reported after the last lag is counted at the last lag")
i1, k1, _f = m4.matrix(cells, 140, 120)
ok(i1.shape[0] == 21 and i1[5, ML] == 0.0 and float(i1.sum()) == float(sum(x[0] for (i, lag), x in cells.items() if i + lag <= 120)),
   "cut back to an earlier month, it holds exactly what was reported by then (the late line is not yet in)")
act, n, s2 = m4.runoff(cells, 120)
ok(act == float(sum(x[0] for (i, lag), x in cells.items() if i <= 120 < i + lag)) and n == sum(x[1] for (i, lag), x in cells.items() if i <= 120 < i + lag),
   "the actual run-off of a cut is what was reported after it on the months up to it, the late line included")
ok(m4.as_of_months(140) == [140 - ML - k * S["backtest"]["step_months"] for k in range(S["backtest"]["as_of_months"])],
   "the back-test cuts lie far enough back that every month up to the cut has since reached the last lag")
tri = {"A": {"v": 140, "cells": dict(cells)}, "B": {"v": 137, "cells": {k: list(v) for k, v in cells.items()}}}
pl, cut = m4.pooled(tri)
ok(pl["v"] == 137 and cut == 3 and pl["cells"][(110, 0)][0] == 200.0 and all(i + lag <= 137 for i, lag in pl["cells"]),
   "the pooled triangle is as of the earliest valuation month among its cedants; what a cedant reported later is not in it")
few = {(i, lag): [10.0, 1, 100.0] for i in range(100, 108) for lag in range(3)}
r, det = m4.fit_one(few, 120, False)
ok(det is None and r["status"] == f"not fitted: 8 month(s) with a reported amount, {TH['model_minimums']['M4']['cohorts_per_triangle']} needed",
   "a triangle with fewer months than the minimum is not fitted, and says so")
short = {(i, lag): [10.0, 1, 100.0] for i in range(100, 112) for lag in range(2) if i + lag <= 111}
r, det = m4.fit_one(short, 111, False)
ok(det is None and r["status"].startswith("not fitted: no link ratio from lag"),
   "twelve months that have not yet reached the last lag leave a link ratio unobserved: not fitted")

# ---- planted reporting delays (the synthetic sample of the models, each visit given a lag)
e, c, truth = modeldata.sample(30000, 11, policyholders=40)
pmf = synth.load_plant()["reporting"]["report_lag_pmf"]["E-CARE"]
d = m4.plant_lags(c, pmf, 3)
ok(abs(float(d["amount"].sum()) / float(c["amount"].sum()) - 1) < 1e-12 and int(d["cnt"].sum()) == int(c["cnt"].sum())
   and abs(float(d.loc[d["lag"] == 0, "cnt"].sum()) / float(c["cnt"].sum()) - pmf[0] / sum(pmf)) < 0.005 and int(d["lag"].max()) == len(pmf) - 1,
   "planting a reporting delay keeps every visit and every dirham, and spreads the visits by the planted shares")
last = int(c["midx"].max())
cells = m4.cells_of(d, last)
true = float(d.loc[d["midx"] + d["lag"] > last, "amount"].sum())
r, det = m4.fit_one(cells, last, True, None, ("t",))
ok(r["status"] == "fitted" and r["open_cohorts"] == ML and r["resamples_used"] == S["bootstrap"]["resamples"]
   and r["lo"] < r["reserve"] < r["hi"] and r["mack_lo"] < r["reserve"] < r["mack_hi"] and abs(r["reserve"] / true - 1) < 0.25,
   f"a triangle with planted delays: reserve {r['reserve']:,.0f} with a range around it (what was in truth still to come: {true:,.0f})")
S["range"]["level"] = 0.5                                     # in memory only
r50, _ = m4.fit_one(cells, last, True, None, ("t",))
S["range"]["level"] = 0.9
ok(r["mack_lo"] < r50["mack_lo"] < r50["mack_hi"] < r["mack_hi"] and r["lo"] < r50["lo"] < r50["hi"] < r["hi"] and r50["mack_se"] == r["mack_se"],
   "both ranges are taken at the model's own level (spec M4 range): at 50% each is narrower, the standard error the same")
r2, _ = m4.fit_one(cells, last, True, None, ("t",))
r3, _ = m4.fit_one(cells, last, True, None, ("u",))
ok((r2["lo"], r2["hi"]) == (r["lo"], r["hi"]) and (r3["lo"], r3["hi"]) != (r["lo"], r["hi"]) and r3["reserve"] == r["reserve"],
   "a triangle's draws come from the spec's seed and its own name: fitted again it gives the same range")
hit, N = 0, 30
for s in range(N):
    ds = m4.plant_lags(c, pmf, 100 + s)
    rs, _ = m4.fit_one(m4.cells_of(ds, last), last, True, None, ("cal", s))
    hit += rs["lo"] <= float(ds.loc[ds["midx"] + ds["lag"] > last, "amount"].sum()) <= rs["hi"]
ok(0.7 <= hit / N <= 0.99, f"over {N} draws of the delays, the 90% range held what was in truth still to come {hit} times "
                          f"(a range that is far too narrow or too wide fails here)")
items = m4.recover_items(c, {"sample_seed": 5})
gaps = [abs(i["found"] - i["planted"]) for i in items if i["kind"] == "completion"]
ok(len(items) == 5 * (ML + 1) and max(gaps) < 0.02 and {i["group"] for i in items} == set(synth.load_plant()["reporting"]["report_lag_pmf"]),
   "the share reported by each lag is found again for every TPA of the plant file")

# ---- the model on the reserves demonstration pool: version, gates, card, review, release
R = MD["demonstration"]["reserves"]
POOL = tmpdir("meritai_m4_") / "pool"
SID, _t = modeldemo.build(POOL, life_years=60000, policyholders=60, reserves=True)
ok(modeldemo.is_demo(POOL) and json.loads((POOL / "base" / SID / "base_manifest.json").read_text(encoding="utf-8"))["sample"]["report_lags"] == R["tpas"],
   "the reserves demonstration pool is written as base tables and says which reporting pattern each made-up TPA carries")
from meritai import contract as K_

con = K_.connect()
try:
    t_all, odd_all = m4.read(con, POOL / "base" / SID)
    ids = sorted({p for t_ in t_all.values() for p in t_})
    t_one, odd_one = m4.read(con, POOL / "base" / SID, set(ids[1:]))
finally:
    con.close()
ok(odd_all["restricted"] == 0 and odd_one["restricted"] > 0 and all(ids[0] not in t_ for t_ in t_one.values())
   and {k: sorted(v) for k, v in t_one.items()} == {k: sorted(p for p in v if p != ids[0]) for k, v in t_all.items() if set(v) - {ids[0]}}
   and odd_all["lag_taken_as_0"] == 0,
   "a run that is not in full use enters no triangle, and its claim lines are counted (D-2; spec M4 triangles)")
MD["M4"]["acceptance"]["G4.1"]["sample_life_years"] = 60000       # quick: in memory only
MD["M4"]["acceptance"]["G4.1"]["sample_policyholders"] = 60
mm, out, runs = models.build_gated(POOL, "M4", fitted_by="Fitter One", owner="Owner One", risk_rating="Medium", next_review="2027-04-30")
s4, s5 = ({x.check_id: x.status for x in r_.results} for r_ in runs)
ok("M4" in models.BUILT and "M4" not in models.MODELS, "M4 is fitted by this release and is not one of the models a client prediction reads")
ok(all(s4[k] == "PASS" for k in ("G4.1", "G4.2", "G4.3", "G4.5", "G4.6")) and s4["G4.4"] == "FLAG",
   f"gate G4 on M4: planted delays found, triangles complete and tied to the base tables; the pattern waits for the owner (got {s4})")
ok(s5["G5.1"] == "PASS" and s5["G5.3"] == "PASS" and s5["G5.4"] == "PASS" and s5["G5.5"] == "PASS" and s5["G5.2"] in ("PASS", "FLAG")
   and s5["G5.6"] == "PASS" and s5["G5.7"] == "STOP" and all(x != "NOT_BUILT" for x in s5.values()),
   f"gate G5 on M4: every check built; only the review is missing (got {s5})")
r56 = [x for x in runs[1].results if x.check_id == "G5.6"][0]
ok(r56.value is not None and control.threshold("G5.6")["coverage_min"] <= r56.value <= control.threshold("G5.6")["coverage_max"] and "past run-offs" in r56.message,
   f"G5.6: {r56.message[:150]}")
r53 = [x for x in runs[1].results if x.check_id == "G5.3"][0]
ok("for comparison, not part of the rule" in r53.message and "own pattern" in r53.message and "one share of the reported amount" in r53.message,
   f"G5.3 shows the two closer comparisons beside its rule: {r53.message[100:330]}")
fitrows = models._read(out, "m4_fit")
tpas = sorted({r_["tpa"] for r_ in fitrows})
ok(tpas == sorted(R["tpas"]) and {r_["level"] for r_ in fitrows} == {m4.POOL, m4.CEDANT}
   and all(r_["pool_id"] == "" for r_ in fitrows if r_["level"] == m4.POOL)
   and len([r_ for r_ in fitrows if r_["level"] == m4.CEDANT and r_["benefit"] == "All"]) == len(mm["cedants"]),
   "triangles per TPA and benefit and for all benefits together: one per cedant and one pooled")
dev = {(r_["tpa"], r_["lag"]): float(r_["completion"]) for r_ in models._read(out, "m4_development")
       if r_["level"] == m4.POOL and r_["benefit"] == "All"}
plant = synth.load_plant()["reporting"]["report_lag_pmf"]
ok(all(abs(dev[(t, "0")] - plant[R["tpas"][t]][0] / sum(plant[R["tpas"][t]])) < 0.03 for t in tpas) and dev[(tpas[0], "0")] != dev[(tpas[1], "0")],
   "each made-up TPA shows the reporting pattern planted for it")
bt = models._read(out, "m4_backtest")
oot = [r_ for r_ in bt if r_["kind"] == "out_of_time"]
ok(len(oot) == len(fitrows) * S["backtest"]["as_of_months"] and all(r_["inside"] in ("True", "False") for r_ in oot)
   and len([r_ for r_ in bt if r_["kind"] == "out_of_cedant"]) == len([r_ for r_ in fitrows if r_["level"] == m4.CEDANT]) * S["backtest"]["as_of_months"]
   and all(r_["predicted_share"] != "" for r_ in bt if r_["kind"] == "out_of_cedant" and r_["benefit"] == "All"),
   "every triangle is back-tested at each cut; every cedant triangle is also predicted from the other cedants' pattern")
card = (out / models.CARD).read_text(encoding="utf-8")
ok(all(f"## {s_}" in card for s_ in MD["texts"]["card_sections"]) and mm["model_version"] in card and "Back-test:" in card
   and MD["texts"]["not_signed"].format(spec=S["spec_version"]) in card and "Large-claim cap" not in card,
   "the model card has every section, the back-test result and the note that the spec is not signed")
ok(mm["bootstrap"] is True and mm["seeds"]["bootstrap"] == S["bootstrap"]["seed"] and "models.M4.range" in mm["proposed_rules_in_use"]
   and "models.M4.method.choices" in mm["proposed_rules_in_use"]
   and mm["cedants"] == sorted(mm["data_use"]) and models.entry(POOL, "M4", SID)["status"] == MD["inventory"]["statuses"]["fitted"],
   "the manifest records the seed, the rules that are readings and every cedant; the inventory has its entry")
SO = POOL / "signoffs.json"
sign_flags([runs[0]], SO, OWNER, "Owner One")
so = sign_flags([runs[1]], SO, REVIEWER, "Reviewer Two")
try:
    models.review(POOL, "M4", "Fitter One", SID, so)
    ok(False, "the person who fitted M4 cannot review it")
except models.ModelError:
    ok(True, "the person who fitted M4 cannot review it")
before = dict(mm["files"])
mm2, _o, runs2 = models.review(POOL, "M4", "Reviewer Two", SID, so, date="2026-12-25")
so = sign_flags([runs2[1]], SO, REVIEWER, "Reviewer Two")
mm2, _o, runs2 = models.gate(POOL, "M4", SID, so)
ok(mm2["files"] == before and {f: export.sha256_file(out / f) for f in before} == before and (mm2["g4"], mm2["g5"]) == ("PASS", "PASS"),
   "reviewed: fitted again from the same snapshot every file came out identical, and with its Flags signed both gates pass")
try:
    models.release(POOL, "M4", SID, so)
    ok(False, "M4 is not released while its spec is not signed")
except models.ModelError as ex:
    ok("not signed" in str(ex), "M4 is not released while its spec is not signed")
mm3, out3, _r = models.build_gated(tmp := POOL, "M4", fitted_by="Fitter One", with_bootstrap=False)
f3 = models._read(out3, "m4_fit")
ok(all(r_["lo"] == "" and r_["mack_lo"] != "" for r_ in f3 if r_["status"] == "fitted") and mm3["bootstrap"] is False
   and [x for x in _r[1].results if x.check_id == "G5.6"][0].status == "FLAG",
   "fitted without the bootstrap: Mack's range only, and G5.6 says it cannot judge a range that was not made")
done("test_m4")

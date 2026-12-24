"""Stream 3 benchmark layer: roll-up chains, credibility, disclosure, the cube and its ties, restricted runs, lines
with no member, intervals, trend, development, provider index, publishing and determinism.
Expected values are worked out here with pandas from the base tables, not with the module's own SQL."""
import json
import math
import shutil

import duckdb
import pandas as pd
from helpers import bench_pool, done, edit_parquet, ok, pack, rehash_base, sign_flags, tmpdir

from meritai import base as base_mod
from meritai import bench, control, gates, pool

con = duckdb.connect()


def pq(path, cols="*", where=""):
    return con.execute(f"SELECT {cols} FROM read_parquet('{path}') {where}").fetchdf()


# ------------------------------------------------------------------------------------------------- pure functions
B = bench.cfg()
ok(control.validate() == [], "control files are valid with bench.json")
ch = bench.levels(B["views"]["list"]["rating"])
ok(len(ch) == 10 and ch[0] == (0,) * 8 and ch[-1] == (1, 1, 1, 1, 2, 1, 1, 1),
   "rating view: ten levels, from all eight dimensions to the segment total")
ok(ch[1] == (0, 0, 0, 0, 0, 0, 0, 1) and ch[4] == (0, 0, 0, 0, 1, 1, 1, 1) and ch[5] == (0, 0, 0, 0, 2, 1, 1, 1),
   "the last dimension rolls up first; the network tier goes tier -> Top / Mid / Basic -> All")
ok(bench.level_name(["age_band", "gender"], (0, 1)) == "age_band" and bench.level_name(["age_band"], (1,)) == "total",
   "a level is named by the columns it still holds")
ok(bench.n_full(0) == 271 and bench.n_full(1) == 542, "full credibility: 271 x (1 + CV^2) (D-3)")
z, cv = bench.credibility(271 * 2, 100, 100.0, 200.0)          # mean 1, sample variance 100/99
ok(abs(cv - math.sqrt(100 / 99)) < 1e-12 and abs(z - min(1, math.sqrt(542 / (271 * (1 + 100 / 99))))) < 1e-12,
   "Z = sqrt(n / n_F) with the CV of the visit costs")
ok(bench.credibility(1, 1, 5.0, 25.0) == (0.0, None) and bench.credibility(10 ** 9, 50, 50.0, 50.0)[0] == 1.0,
   "fewer than two visits: Z = 0; Z is capped at 1")
ok([bench.badge(x) for x in (0.7, 0.69, 0.3, 0.29)] == ["High", "Medium", "Medium", "Low"], "badges at 0.7 and 0.3 (D-3)")
ok(bench.discloses("loss_cost", 3, 0.5, 500) and not bench.discloses("loss_cost", 2, 0.5, 500)
   and not bench.discloses("loss_cost", 3, 0.51, 500) and not bench.discloses("loss_cost", 3, 0.5, 499.9)
   and not bench.discloses("loss_cost", 3, None, 500), "loss-cost class: 3 cedants, none above 50%, 500 life-years (D-4)")
ok(bench.discloses("pricing", 5, 0.25, 1000) and not bench.discloses("pricing", 4, 0.25, 1000)
   and not bench.discloses("pricing", 5, 0.26, 1000), "pricing class: 5 cedants, none above 25%, 1,000 life-years (D-4)")
ok(bench.measure_value("frequency_per_1000_ly", {"count": 5, "ly": 100}) == 50
   and abs(bench.measure_value("pmpm", {"amount": 1200, "ly": 10}) - 10) < 1e-9, "measures: frequency per 1,000 and PMPM")
# who stands behind a cell (bench.json disclosure_basis): [ly, premium, reported, amount, count, visits, n, sum, sumsq]
by = {"A": [100, 9, 0, 500, 5, 5, 5, 0, 0], "B": [100, 9, 0, 0, 0, 0, 0, 0, 0], "C": [100, 9, 0, 0, 0, 0, 0, 0, 0]}
ok(bench.standing(by, "loss_cost", True) == (1, 1.0, 300) and bench.standing(by, "loss_cost", False) == (3, 1.0, 300)
   and bench.standing(by, "pricing", False)[1] == 1.0,
   "a cedant stands behind a claims cell only with claims in it; the largest share is taken on life-years, claims and visits")
by2 = {"A": [100, 9, 0, 300, 3, 3, 3, 0, 0], "B": [200, 9, 0, 300, 3, 3, 3, 0, 0], "C": [100, 9, 0, 400, 4, 6, 4, 0, 0]}
ok(bench.standing(by2, "loss_cost", True) == (3, 0.5, 400) and abs(bench.standing(by2, "pricing", True)[1] - 0.5) < 1e-12
   and bench.standing({}, "loss_cost", False) == (0, None, 0.0),
   "the largest share is the largest over the bases of the class: here 50% of the life-years and of the visits")
ok(bench.cut_kind("age_band", 0) == (False, False) and bench.cut_kind("benefit", 0) == (True, True)
   and bench.cut_kind("benefit_provider_type", 0) == (True, True) and bench.cut_kind("benefit_provider_type", 1) == (True, True)
   and bench.cut_kind("diagnosis_age_gender", 0) == (True, False) and bench.cut_kind("diagnosis_age_gender", 2) == (True, True)
   and bench.cut_kind("total", 0) == (False, False),
   "a cell is a part of the level above when that level drops a claims attribute; member attributes roll up like for like")
ok(bench.measure_value("severity", {"amount": 5, "count": 0}) is None, "a measure with nothing below the line has no value")
# a triangle with known link ratios 2.0 and 1.25: cumulative 100 -> 200 -> 250 for every month that got there
tri = {"v": 12, 10: {0: 100.0, 1: 100.0, 2: 50.0}, 11: {0: 80.0, 1: 80.0}, 12: {0: 60.0}}
links = bench.chain_ladder(tri, 3)
ok(links[0] == (360.0, 180.0) and links[1] == (250.0, 200.0) and links[2] == (0.0, 0.0),
   "chain ladder: each link uses only the months that reached the later lag")
cf = bench.completion({0: (360.0, 180.0), 1: (250.0, 200.0)}, 2)
ok(cf == {2: 1.0, 1: 0.8, 0: 0.4}, "completion factor = 1 / product of the later link ratios")
ok(bench.completion({0: (360.0, 180.0), 1: (0.0, 0.0)}, 2) == {2: 1.0, 1: None, 0: None},
   "a lag with no data behind it has no factor, and nor has any earlier lag")
import numpy as np  # noqa: E402
X = np.array([[1, 1, 0, 0.0], [1, 0, 1, 1.0], [1, 1, 0, 2.0], [1, 0, 1, 3.5]])
ok(bench._independent(X) == [0, 1, 3] and bench._independent(np.array([[1, 1.0], [1, 1.0]])) is None,
   "trend design: a column that repeats others is dropped; a time term that cannot be told apart gives no fit")

# --------------------------------------------------------------------------------------------------------- build
pl, snap, bdir, so = bench_pool()
sid = snap["snapshot_id"]
bm, out = bench.build(pl)
h1 = dict(bm["files"])
E = pq(bdir / "exposure.parquet")
C = pq(bdir / "claims.parquet")
CU = pq(out / "cube.parquet")
BE = pq(out / "benchmarks.parquet")
CC = pq(out / "cell_cedants.parquet")
ok(sorted(p.name for p in out.iterdir()) == sorted(bench.FILES + ["bench_manifest.json"]), "the nine benchmark files are written")
ok(bm["snapshot_id"] == sid and bm["control"]["bench"] == B["version"] and bm["seed"] == B["interval"]["seed"]
   and bm["g3"] == "not run", "manifest: snapshot, control versions, seed; gate G3 not yet run")
ok(bench.proposed_rules() == [] and not [r for r in bm["proposed_rules_in_use"] if r.startswith("bench.")]
   and "pool.vocabulary" in bm["proposed_rules_in_use"] and "pool.g1_3" not in bm["proposed_rules_in_use"],
   "manifest lists the proposed rules in use: none of the benchmark's since the owner's word of 2026-12-24, the pool's still")
_keep = B["trend"]["status"]
B["trend"]["status"] = "proposed"
try:
    ok(bench.proposed_rules() == ["trend"], "a benchmark rule marked proposed again is listed by name")
finally:
    B["trend"]["status"] = _keep
ok(bm["data_use"]["P004"] == "restricted" and bm["hierarchy_maps"]["network_tier_pooled>network_rollup"]["RN"] == "Mid",
   "manifest carries each cedant's use and the roll-up map of the network tier")

# totals: worked out with pandas from the base tables
Em, Cm = E[E["mature"]], C[C["mature"] & (C["in_experience"] == 1)]
tot = CU[(CU["view"] == "total")].iloc[0]
ok(len(CU[CU["view"] == "total"]) == 1 and abs(tot["ly"] - Em["EarnedLY_Gross"].sum()) < 1e-6
   and abs(tot["premium"] - Em["EarnedPrem_Gross"].sum()) < 1e-4 and abs(tot["amount"] - Cm["ultimate_amount"].sum()) < 1e-4
   and abs(tot["count"] - Cm["ultimate_count"].sum()) < 1e-6 and abs(tot["reported"] - Cm["reported_amount"].sum()) < 1e-4
   and tot["visits"] == Cm["count_flag"].sum(), "segment total = mature months, lines in experience (pandas)")
ok(tot["cedants"] == 6 and abs(tot["top_share"] - Em.groupby("pool_id")["EarnedLY_Gross"].sum().max() / Em["EarnedLY_Gross"].sum()) < 1e-12,
   "the total counts six cedants and the largest one's share of life-years")
tb = BE[BE["view"] == "total"].set_index("measure")
ok(abs(tb.loc["burning_cost_per_ly", "own_value"] - Cm["ultimate_amount"].sum() / Em["EarnedLY_Gross"].sum()) < 1e-9
   and abs(tb.loc["frequency_per_1000_ly", "own_value"] - Cm["ultimate_count"].sum() / Em["EarnedLY_Gross"].sum() * 1000) < 1e-9
   and abs(tb.loc["ultimate_loss_ratio", "own_value"] - Cm["ultimate_amount"].sum() / Em["EarnedPrem_Gross"].sum()) < 1e-12
   and abs(tb.loc["earned_loss_ratio", "own_value"] - Cm["reported_amount"].sum() / Em["EarnedPrem_Gross"].sum()) < 1e-12
   and abs(tb.loc["pmpm", "own_value"] * 12 - tb.loc["burning_cost_per_ly", "own_value"]) < 1e-9,
   "measures of the total: burning cost, frequency, loss ratios, PMPM (pandas)")
ok("utilisation" not in tb.index and "utilisation" in set(BE[(BE["view"] == "benefit") & (BE["benefit"] != "All")]["measure"])
   and "utilisation" not in set(BE[BE["view"] == "age_band"]["measure"]),
   "utilisation and cost per visit are given in the views by benefit only")

# restricted run: level cells only
full = [p for p, u in bm["data_use"].items() if u == "full"]
age0 = CU[(CU["view"] == "age_band") & (CU["level"] == 0)]
ok("P004" not in set(CC[CC["cell_id"].isin(age0["cell_id"])]["pool_id"])
   and "P004" in set(CC[CC["cell_id"] == tot["cell_id"]]["pool_id"]),
   "the restricted run is in the total and in no cell that names a member attribute")
ok(abs(age0["ly"].sum() - Em[Em["pool_id"].isin(full)]["EarnedLY_Gross"].sum()) < 1e-6,
   "a member cut adds up to the full-use runs' life-years")
ben0 = CU[(CU["view"] == "benefit") & (CU["level"] == 0)]
ok("P004" in set(CC[CC["cell_id"].isin(ben0["cell_id"])]["pool_id"]) and abs(ben0["amount"].sum() - tot["amount"]) < 1e-4
   and (ben0["ly"] - tot["ly"]).abs().max() < 1e-6,
   "a cut by benefit names no member attribute: every run is in it, its claims add up to the total, and each "
   "benefit is measured on all life-years")

# credibility, roll-up, published value
zmin = control.threshold("G3.3")["z_rollup_below"]
cu = CU.set_index("cell_id")
one = BE[(BE["view"] == "age_band") & (BE["level"] == 0) & (BE["measure"] == "burning_cost_per_ly")]
okv = True
for _, r in one.iterrows():
    c = cu.loc[r["cell_id"]]
    par = BE[(BE["cell_id"] == c["parent_id"]) & (BE["measure"] == "burning_cost_per_ly")].iloc[0]
    if c["z"] >= zmin:
        okv &= abs(r["value"] - (c["z"] * r["own_value"] + (1 - c["z"]) * par["value"])) < 1e-9 and not r["rolled_up"]
    else:
        okv &= r["value"] == par["value"] and r["rolled_up"] and r["used_cell_id"] == par["used_cell_id"]
ok(okv and (one["rolled_up"]).any() and (~one["rolled_up"]).any(),
   "published value = Z x own + (1 - Z) x parent; below 0.3 the parent's value, with the level it came from")
c0 = age0.iloc[0]
x = Cm.merge(E[["submission_id", "LifeID", "age_band"]].drop_duplicates(), on=["submission_id", "LifeID"])
x = x[(x["age_band"] == c0["age_band"]) & x["pool_id"].isin(full) & (x["count_flag"] == 1)]
cap = control.load("thresholds")["large_claim"]["provisional_threshold_aed"]
cy = C[C["in_experience"] == 1].groupby(["submission_id", "claimant_token", "UWY"])["reported_amount"].sum().rename("tot").reset_index()
x = x.merge(cy, on=["submission_id", "claimant_token", "UWY"])
sev = x["visit_payer_share"] * (cap / x["tot"]).clip(upper=1.0)
zz = min(1.0, math.sqrt(len(x) / (271 * (1 + sev.var(ddof=1) / sev.mean() ** 2))))
ok(abs(c0["z"] - zz) < 1e-9 and c0["visits"] == len(x), "a cell's Z from its visits and the CV of its capped visit costs (pandas)")
# the cap, on a level low enough to bite: every line of a claimant-year above it is scaled by cap / the year's total
from meritai import contract as K  # noqa: E402
LC = control.load("thresholds")["large_claim"]
low = float(cy["tot"].quantile(0.98))
LC["provisional_threshold_aed"] = low
try:
    k2 = K.connect()
    bench._prepare(k2, bdir, json.loads((bdir / "base_manifest.json").read_text(encoding="utf-8")))
    got = k2.execute("SELECT sum(sev * capf), count(*) FILTER (WHERE capf < 1), max(capf) FROM cl WHERE in_exp AND sev IS NOT NULL").fetchall()[0]
    k2.close()
finally:
    LC["provisional_threshold_aed"] = cap
y = C[(C["in_experience"] == 1) & (C["count_flag"] == 1)].merge(cy, on=["submission_id", "claimant_token", "UWY"], how="left")
f = (low / y["tot"]).clip(upper=1.0).fillna(1.0)
ok((cy["tot"] > low).sum() > 5 and abs(got[0] - (y["visit_payer_share"] * f).sum()) < 1e-3 and got[1] == int((f < 1).sum()) > 0
   and got[2] == 1.0 and bm["large_claim_cap"]["aed"] == cap and "provisional" in bm["large_claim_cap"]["status"],
   "the large-claim cap scales every line of a claimant and policy year above it (D-7); the manifest says the level is provisional")

# a cut by a claims attribute: each cell is a part of the total, so it shows its own value or nothing
bn = BE[(BE["view"] == "benefit") & (BE["level"] == 0)].merge(CU[["cell_id", "ok_loss_cost"]], on="cell_id")
bc = bn[bn["measure"] == "burning_cost_per_ly"]
shown_ = bc[bc["value"].notna()]
ok(len(shown_) > 0 and (shown_["value"] == shown_["own_value"]).all() and (shown_["used_cell_id"] == shown_["cell_id"]).all()
   and not shown_["rolled_up"].any() and shown_["value"].sum() <= tb.loc["burning_cost_per_ly", "own_value"] * (1 + 1e-9)
   and abs(bc["own_value"].sum() - tb.loc["burning_cost_per_ly", "own_value"]) < 1e-6,
   "burning cost by benefit: each benefit's own value, never blended with the total; the parts add up to the total")
thin = bn[(bn["z"] < zmin)]
ok((thin["value"].isna() & (thin["used_cell_id"] == "") & ~thin["rolled_up"] & ~thin["client_visible"]).all()
   and (bn[bn["client_visible"]]["value_client"] == bn[bn["client_visible"]]["own_value"]).all()
   and bn[bn["client_visible"]]["ok_loss_cost"].all(),
   "a benefit too thin to stand on its own shows nothing; it does not take the total's value")
dg = BE[(BE["view"] == "diagnosis_age_gender") & (BE["measure"] == "burning_cost_per_ly")]
top_d = dg[dg["level"] == 2]
dmax = float(tb.loc["burning_cost_per_ly", "own_value"])
inner = dg[(dg["level"] == 0) & dg["rolled_up"]]
ok((top_d["value"].dropna() <= dmax * (1 + 1e-9)).all() and len(inner) > 0
   and inner["used_cell_id"].str.startswith("diagnosis_age_gender|").all()
   and not dg["used_cell_id"].str.startswith("total|").any(),
   "diagnosis by age and gender rolls up to the diagnosis chapter and stops there: never to the all-claims total")

# the pool against its own published rates (recorded with every version; the rates are not rebalanced)
rt = BE[(BE["view"] == "rating") & (BE["level"] == 0) & (BE["measure"] == "burning_cost_per_ly")].merge(
    CU[["cell_id", "ly", "amount"]], on="cell_id")
rb = bm["rating_balance"]["UAE|Enhanced"]
ok(abs(rb["actual"] / rt["amount"].sum() - 1) < 1e-9 and abs(rb["expected_internal_rates"] / (rt["ly"] * rt["value"]).sum() - 1) < 1e-9
   and abs(rb["a_e_internal_rates"] - rt["amount"].sum() / (rt["ly"] * rt["value"]).sum()) < 1e-8
   and (rb["a_e_client_rates"] is None or abs(rb["a_e_client_rates"] - rt["amount"].sum() / (rt["ly"] * rt["value_client"]).sum()) < 1e-8),
   "the manifest records the pool's own actual / expected on the published rating rates (pandas)")
ok((BE["snapshot_id"] == sid).all(), "every benchmark row carries its snapshot")
ok(set(BE["badge"]) <= {"High", "Medium", "Low"} and (BE["z"].between(0, 1)).all(), "every figure carries Z and a badge")

# disclosure: pricing class needs 5 cedants and no share above 25%
pr = BE[(BE["view"] == "total") & (BE["class"] == "pricing")]
lc = BE[(BE["view"] == "total") & (BE["class"] == "loss_cost")]
want_p = bench.discloses("pricing", int(tot["cedants"]), float(tot["top_share"]), float(tot["ly"]))
ok(lc["client_visible"].all() and (pr["client_visible"] == want_p).all(),
   f"the total: loss-cost measures may be shown to a client; premium and loss-ratio measures {'too' if want_p else 'not (one cedant above 25%)'}")
hid = BE[~BE["client_visible"] & (BE["class"] == "loss_cost")]
ok(len(BE[BE["client_visible"]]) > 0 and BE["value"].notna().sum() >= BE["client_visible"].sum(),
   "suppressed cells keep their internal value")
vis = BE[BE["client_visible"] & (BE["class"] == "loss_cost")]
g = CC[CC["cell_id"].isin(set(vis["used_cell_id_client"]))].merge(CU[["cell_id", "view", "level"]], on="cell_id")
okd = len(vis) > 0 and vis["used_cell_id_client"].ne("").all()
for cid_, x in g.groupby("cell_id"):
    cut = bench.cut_kind(x["view"].iloc[0], int(x["level"].iloc[0]))[0]
    n_ = int(((x["ly"] > 0) & ((x["visits"] > 0) | (not cut))).sum())
    top_ = max(x[c].max() / x[c].sum() for c in ("ly", "amount", "visits") if x[c].sum() > 0)
    okd &= n_ >= 3 and top_ <= 0.5 and x["ly"].sum() >= 500
ok(bool(okd), "a client-visible loss-cost figure is taken from a level with three cedants that have claims in it, none "
              "above half of its life-years, claims or visits, and 500 life-years (pandas)")

# intervals
iv = BE[(BE["view"] == "total")].set_index("measure")
ok(iv.loc["frequency_per_1000_ly", "interval_method"] == "Poisson"
   and iv.loc["frequency_per_1000_ly", "lo"] < iv.loc["frequency_per_1000_ly", "own_value"] < iv.loc["frequency_per_1000_ly", "hi"]
   and iv.loc["severity", "interval_method"] == ("bootstrap" if tot["visits"] <= B["interval"]["normal_above_n"] else "normal")
   and iv.loc["severity", "lo"] < iv.loc["severity", "own_value"] < iv.loc["severity", "hi"],
   "90% interval: Poisson for frequency; for severity the bootstrap, or the normal limits above 20,000 visits")
bs = BE[(BE["view"] == "benefit") & (BE["benefit"] == "IP") & (BE["measure"] == "severity")].iloc[0]
xs = Cm[(Cm["benefit"] == "IP") & (Cm["count_flag"] == 1)]["visit_payer_share"]
half = 1.645 * xs.std(ddof=1) / math.sqrt(len(xs)) / xs.mean() * bs["own_value"]
ok(bs["interval_method"] == "bootstrap" and bs["lo"] < bs["own_value"] < bs["hi"]
   and 0.6 * 2 * half < bs["hi"] - bs["lo"] < 1.4 * 2 * half,
   "bootstrap interval of a benefit's severity: around the value, and as wide as the spread of its visit costs implies")
from scipy.stats import chi2  # noqa: E402
n = float(tot["visits"])
ok(abs(iv.loc["frequency_per_1000_ly", "lo"] - chi2.ppf(0.05, 2 * n) / 2 * tot["count"] / n / tot["ly"] * 1000) < 1e-3,
   "the Poisson limits are the exact ones on the visits observed")
same = BE[(BE["level_name"] == "total") & (BE["measure"] == "severity")]
mv = same["view"].map(lambda v: any(d in bench.member_dims() for d in B["views"]["list"][v]))
ok(same[mv]["lo"].nunique() == 1 and same[mv]["hi"].nunique() == 1 and same[~mv]["lo"].nunique() == 1 and same[~mv]["hi"].nunique() == 1
   and mv.any() and (~mv).any(), "the same cell gets the same interval in every view (the top of a member view is the full-use runs' total)")
topm = CU[(CU["view"] == "age_band") & (CU["level"] == 1)].iloc[0]
ok("P004" not in set(CC[CC["cell_id"] == topm["cell_id"]]["pool_id"]) and abs(topm["ly"] - Em[Em["pool_id"].isin(full)]["EarnedLY_Gross"].sum()) < 1e-6
   and topm["ly"] < tot["ly"],
   "the level a thin member cell falls back to holds the full-use runs only: a restricted run is in no level of a member view")
ok(BE[BE["rolled_up"] & (BE["level_name"] != "total")]["lo"].isna().all(), "no interval where the value rolled up")
loo = cu.loc[tot["cell_id"]]
by = CC[CC["cell_id"] == tot["cell_id"]]
want = max(abs(((by["amount"].sum() - r["amount"]) / (by["ly"].sum() - r["ly"])) / (by["amount"].sum() / by["ly"].sum()) - 1)
           for _, r in by.iterrows())
ok(abs(loo["loo_change"] - want) < 1e-12, "leave-one-cedant-out: the largest move of the burning cost (pandas)")

# tie-out
T = pd.read_csv(out / "tieout.csv")
ok(abs(T["ly"].sum() - E["EarnedLY_Gross"].sum()) < 1e-6 and abs(T["amount"].sum() - C["ultimate_amount"].sum()) < 1e-3
   and set(T["part"]) >= {"used", "left out: immature month"}, "tie-out: used plus left out = every row of the base tables")

# trend
TR = pd.read_csv(out / "trend.csv", keep_default_na=False)
est = TR[TR["status"] == "estimated"]
al = est[(est["by"] == "all")].set_index("component")
plant = json.loads((pack()[0] / "truth.json").read_text(encoding="utf-8"))
tr = json.loads((bench.control.ROOT / "synth" / "plant.json").read_text(encoding="utf-8"))["trend"]
ok(len(al) == 3 and float(al.loc["frequency", "lo"]) < tr["freq_pa"] < float(al.loc["frequency", "hi"])
   and float(al.loc["severity", "lo"]) < tr["sev_pa"] < float(al.loc["severity", "hi"]),
   "trend: the planted frequency and severity trends lie inside the 90% intervals")
f, s, p = (float(al.loc[c, "annual_rate"]) for c in ("frequency", "severity", "pmpm"))
ok(abs((1 + f) * (1 + s) - 1 - p) < 1e-5, "PMPM trend = (1 + frequency) x (1 + severity) - 1")
wmax = control.threshold("G3.6")["trend_interval_width_max_pts"]
ok(((est["width_pts"].astype(float) > wmax) == (est["label"] == "indicative")).all() and (est["label"] == "indicative").any(),
   "a trend whose interval is wider than 10 points is labelled indicative (G3.6)")
ok(set(est["by"]) == {"all", "benefit", "provider_type"}, "trend by benefit and by provider type")
TS = pq(out / "trend_series.parquet")
sea = TS[(TS["kind"] == "month_of_year") & (TS["by"] == "all")]["value"]
ok(len(sea) == 12 and abs(np.exp(np.log(sea).mean()) - 1) < 1e-4, "twelve month-of-year factors, centred on 1")
ok(bench._fit_trend(pd.DataFrame({"midx": [1, 2], "ly": [1.0, 1.0], "cnt": [1.0, 1.0], "amount": [1.0, 1.0]}), [], [1, 2], 1.645)
   .startswith("not estimated"), "fewer than thirteen developed months: not estimated, said so")

# development
DV = pq(out / "development.parquet")
cft = plant["cf_truth"]
big = DV[(DV["benefit"] == "All")].groupby("tpa")["ly"].max().idxmax()
d1 = DV[(DV["benefit"] == "All") & (DV["tpa"] == big)].set_index("lag")["completion_factor"]
ok(d1.loc[12] == 1.0 and all(abs(d1.loc[k] - cft[big]["IBNR"][k]) < 0.08 for k in range(1, 7)),
   f"development: the pool's completion factors of {big} recover the planted reporting pattern (lags 1 to 6, within 0.08)")
ok(set(DV["benefit"]) >= {"All", "OP", "IP"} and (DV["internal_lowest_cedant"].dropna() <= DV["internal_highest_cedant"].dropna()).all()
   and not DV[DV["cedants"] < 3]["client_visible"].any(), "development by TPA and benefit with the spread across cedants; under three cedants not shown to a client")

# provider index
PI = pq(out / "provider_index.parquet")
w = (PI["cost_index"] * PI["peer_cost_per_visit"] * PI["visits"]).sum() / (PI["peer_cost_per_visit"] * PI["visits"]).sum()
ok(abs(w - 1) < 1e-9 and not PI["client_visible"].any() and PI["provider_id"].is_unique,
   "provider index: 1.00 on average against the peers; internal only")

# determinism
bm2, _ = bench.build(pl)
ok(bm2["files"] == h1, "same snapshot and versions: byte-identical benchmark files")

# gate G3 in the way; publishing
bm3, _, run = bench.build_gated(pl)
ok(run.outcome == "FLAG" and all(r.status != "NOT_BUILT" for r in run.results), "gate G3 is complete; its Flags wait for the lead actuary")
try:
    bench.publish(pl)
    ok(False, "an unsigned Flag blocks publishing")
except bench.BenchError as e:
    ok("FLAG" in str(e), "an unsigned Flag blocks publishing")
g3so = tmpdir("meritai_so_") / "g3.json"
bm4, _, run = bench.build_gated(pl, signoffs=sign_flags([run], g3so, "Lead actuary"))
ok(run.outcome == "PASS" and bm4["g3"] == "PASS" and (out / "G3.xlsx").exists(), "with every Flag signed gate G3 passes; the gate report is written")
row = bench.publish(pl, label="2026Q2", published="2026-07-01T00:00:00Z")
ok(row["label"] == "2026Q2" and bench.read_register(pl)[-1]["snapshot_id"] == sid, "the version is entered in the register")
try:
    bench.publish(pl)
    ok(False, "a version is published once")
except bench.BenchError as e:
    ok("already published" in str(e), "a version is published once")
ok(bench.previous(pl, sid) is None and bench.previous(pl, "another") == pl / "bench" / sid,
   "the last published version before a snapshot is found in the register")
try:
    bench.build(pl)
    ok(False, "a published version is not rebuilt")
except bench.BenchError as e:
    ok("published" in str(e) and (out / "benchmarks.parquet").exists(), "a published version is kept as it is: it cannot be rebuilt in place")
rw, bmp, od = bench.published(pl)
ok(rw["label"] == "2026Q2" and od == out and bmp["g3"] == "PASS" and len(rw["manifest_sha256"]) == 64,
   "the published version is found with its manifest's fingerprint in the register")
pz = tmpdir("meritai_bpoolz_") / "p"
shutil.copytree(pl, pz)
mz = pz / "bench" / sid / "bench_manifest.json"
mz.write_text(mz.read_text(encoding="utf-8").replace('"g3": "PASS"', '"g3": "FLAG"'), encoding="utf-8")
try:
    bench.published(pz)
    ok(False, "a version whose manifest is not the published one is refused")
except bench.BenchError as e:
    ok("not the ones that were published" in str(e), "a version whose manifest is not the published one is refused")
shutil.copy(out / "bench_manifest.json", mz)
edit_parquet(pz / "bench" / sid / "benchmarks.parquet", "SELECT * REPLACE (value_client * 2 AS value_client) FROM t")
try:
    bench.published(pz)
    ok(False, "a benchmark file changed after publishing is refused")
except bench.BenchError as e:
    ok("changed since it was published" in str(e), "a benchmark file changed after publishing is refused")

# refusals
p2 = tmpdir("meritai_bpool2_") / "p"
shutil.copytree(pl, p2)
(p2 / "bench" / bench.REGISTER).unlink()                   # a pool whose benchmarks are not published yet
b2 = p2 / "base" / sid
man = json.loads((b2 / "base_manifest.json").read_text(encoding="utf-8"))
man["g2"]["P001"] = "FLAG"
(b2 / "base_manifest.json").write_text(json.dumps(man), encoding="utf-8")
try:
    bench.build(p2)
    ok(False, "an unsigned G2 Flag blocks the benchmarks")
except bench.BenchError as e:
    ok("P001" in str(e) and "sign-off" in str(e), "an unsigned G2 Flag blocks the benchmarks, naming the cedant")
man["g2"]["P001"] = "PASS"
(b2 / "base_manifest.json").write_text(json.dumps(man), encoding="utf-8")
edit_parquet(b2 / "claims.parquet", "SELECT * FROM t LIMIT 100")
try:
    bench.build(p2)
    ok(False, "a base table changed since it was built blocks the benchmarks")
except bench.BenchError as e:
    ok("changed since" in str(e), "a base table changed since it was built blocks the benchmarks")

# lines with no member: their own row in a member cut; the segment of their TPA when it has only one
p3 = tmpdir("meritai_bpool3_") / "p"
shutil.copytree(pl, p3)
(p3 / "bench" / bench.REGISTER).unlink()
b3 = p3 / "base" / sid
edit_parquet(b3 / "claims.parquet", """SELECT * REPLACE (CASE WHEN pool_id = 'P001' AND hash(claim_line_token) % 10 = 0 THEN NULL
                                       ELSE "LifeID" END AS "LifeID") FROM t""")
rehash_base(b3)
_, o3 = bench.build(p3)
C3 = pq(b3 / "claims.parquet")
cu3 = pq(o3 / "cube.parquet")
nl = B["scope"]["not_linked"]
lost = C3[C3["LifeID"].isna() & C3["mature"] & (C3["in_experience"] == 1)]
row = cu3[(cu3["view"] == "age_band") & (cu3["age_band"] == nl)]
t3 = cu3[cu3["view"] == "total"].iloc[0]
ok(len(lost) > 0 and len(row) == 1 and abs(row.iloc[0]["amount"] - lost["ultimate_amount"].sum()) < 1e-4 and row.iloc[0]["ly"] == 0
   and abs(t3["amount"] - tot["amount"]) < 1e-4,
   "lines with no member: one row of their own in a member cut, no life-years, and still in the segment total")
edit_parquet(b3 / "exposure.parquet", """SELECT * REPLACE (CASE WHEN pool_id = 'P001' AND "LifeID" % 2 = 0 THEN 'Mandatory basic'
                                         ELSE segment END AS segment) FROM t""")
rehash_base(b3)
_, o3 = bench.build(p3)
T3 = pd.read_csv(o3 / "tieout.csv", keep_default_na=False)
part = T3[(T3["segment"] == nl) & (T3["table"] == "claims")]
ok(len(part) >= 1 and (part["part"] != "used").all() and abs(part["amount"].astype(float).sum() - C3[C3["LifeID"].isna()]["ultimate_amount"].sum()) < 1e-3
   and nl not in set(pq(o3 / "cube.parquet")["segment"]),
   "a line with no member whose TPA spans two segments enters no cell and is counted in the tie-out")
r3 = gates.run_gate("G3", {"pool_dir": p3, "snapshot": snap, "base_dir": b3, "bench_dir": o3, "previous_dir": None}, sid)
ok(next(r for r in r3.results if r.check_id == "G3.1").status == "PASS", "G3.1 still ties when lines have no member and two segments exist")

# a benefit only one cedant has claims in: it is that cedant's own figure and is never shown as the market's
p5 = tmpdir("meritai_bpool5_") / "p"
shutil.copytree(pl, p5)
(p5 / "bench" / bench.REGISTER).unlink()
b5 = p5 / "base" / sid
edit_parquet(b5 / "claims.parquet", "SELECT * FROM t WHERE NOT (benefit = 'Optical' AND pool_id <> 'P002')")
rehash_base(b5)
_, o5 = bench.build(p5)
o5b = pq(o5 / "benchmarks.parquet")
opt = o5b[(o5b["benefit"] == "Optical")]
was = BE[(BE["view"] == "benefit") & (BE["benefit"] == "Optical") & (BE["measure"] == "severity")]
ok(len(opt) > 0 and not opt["client_visible"].any() and opt["value_client"].isna().all() and bool(was["client_visible"].all())
   and opt[opt["view"] == "benefit"]["value"].notna().any(),
   "a benefit whose claims all come from one cedant is not shown to a client (it was, with every cedant's claims); "
   "it is still used internally")
r5 = gates.run_gate("G3", {"pool_dir": p5, "snapshot": snap, "base_dir": b5, "bench_dir": o5, "previous_dir": None}, sid)
ok({r.check_id: r.status for r in r5.results}["G3.2"] == "PASS" and {r.check_id: r.status for r in r5.results}["G3.1"] == "PASS",
   "gate G3 agrees: the disclosure check, worked out again per cedant, passes on these tables")
done("test_bench")

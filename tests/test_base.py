"""Stream 2 base tables: pool vocabulary, maturity, segments, comparability profile, dominance, ties, determinism.
Every expected value is worked out here from the submissions with pandas, not with the module's own SQL."""
import json
import shutil

import duckdb
import pandas as pd
from helpers import done, ok, pack, read_table, tmpdir, variety_pool

from meritai import base, control, pool

d, truth = pack()
pl, snap, out, keys = variety_pool()
con = duckdb.connect()


def pq(path, cols="*", where=""):
    return con.execute(f"SELECT {cols} FROM read_parquet('{path}') {where}").fetchdf()


def sub(pid, table):
    folder = snap["current"][pid]
    s = next(x for x in snap["submissions"] if x["folder"] == folder)
    return pq(pl / s["path"] / f"{table}.parquet")


E = pq(out / "exposure.parquet")
C = pq(out / "claims.parquet")
M = pq(out / "month_maturity.parquet")
PIDS = sorted(snap["current"])
dl = {p: sub(p, "dim_life") for p in PIDS}
fm = {p: sub(p, "fact_member_month") for p in PIDS}
fc = {p: sub(p, "fact_claims") for p in PIDS}

# ---- nothing dropped, nothing counted twice (P001 also has an earlier valuation in the snapshot)
ok(len(snap["submissions"]) == 7 and len(PIDS) == 6, "the snapshot holds 7 submissions of 6 cedants")
ok(all(len(E[E.pool_id == p]) == len(fm[p]) for p in PIDS), "exposure: every member-month of each current submission, once")
ok(all(len(C[C.pool_id == p]) == len(fc[p]) for p in PIDS), "claims: every claim line of each current submission, once")
ok(abs(E["EarnedLY_Gross"].sum() - sum(f["EarnedLY_Gross"].sum() for f in fm.values())) < 1e-6
   and abs(C["ultimate_amount"].sum() - sum(f["UltimateAmount"].sum() for f in fc.values())) < 1e-3, "life-years and ultimate claims add up")

# ---- pool vocabulary: network tier, regulator
net = control.load("crosswalk")["network"]
for p in ("P001", "P004", "P005"):
    x = E[E.pool_id == p].merge(dl[p][["LifeID", "Network", "Region Group"]], on="LifeID")
    want = [control.network_tier(t, n) for t, n in zip(x["TPA"], x["Network"])]
    ok(list(x["network_tier"]) == want, f"{p}: network tier of every member-month = the crosswalk on the raw network")
    ok(list(x["network_rollup"]) == [net["rollup"].get(t, "Unmapped") for t in want], f"{p}: roll-up from the tier")
    ok(list(x["network_tier_pooled"]) == [net["pooled_as"].get(t, t) for t in want], f"{p}: GN excl. Mediclinic pooled as GN, own label kept")
un = E[E.pool_id == "P005"].groupby("network_tier")["EarnedLY_Gross"].sum()
ok(0.12 < un["Unmapped"] / un.sum() < 0.30, "P005: the unknown network is Unmapped (about 1 life in 5), never guessed")
reg = control.load("crosswalk")["regulator"]["from_region_group"]
x = E[E.pool_id == "P002"].merge(dl["P002"][["LifeID", "Region Group"]], on="LifeID")
ok(list(x["regulator"]) == [reg[g] for g in x["Region Group"]], "regulator from the crosswalk")

# ---- segments and Not Available
x = E[E.pool_id == "P003"].merge(dl["P003"][["LifeID", "Network", "Gender"]], on="LifeID")
basic = x["Network"].str.strip().str.upper() == "APN (ENHANCED EBP)"
ok(basic.any() and (x.loc[basic, "segment"] == "Mandatory basic").all() and (x.loc[~basic, "segment"] == "Enhanced").all()
   and (x.loc[basic, "network_tier"] == "VN").all(), "P003: the mandatory-basic network is tier VN and its own segment")
ok((E[E.pool_id != "P003"]["segment"] == "Enhanced").all(), "no other cedant has a mandatory-basic life")
ok((x["gender"] == x["Gender"]).all() and 0.08 < (x["gender"] == "Not Available").mean() < 0.2, "P003: Not Available kept as its own level")

# ---- benefit groups (proposed FOB map and pharmacy rule)
fob = {k: v for k, v in control.load("crosswalk")["benefit"]["from_fob"].items()}
x = C[C.pool_id == "P001"]
want = []
for f, pt in zip(fc["P001"].sort_values("claim_line_token")["FOB"], fc["P001"].sort_values("claim_line_token")["Provider Type"]):
    if f.upper() == "OUT-PATIENT" and pt.upper() == "PHARMACY":
        want.append("Pharmacy")
    else:
        want.append(fob.get(f.upper(), "Unmapped"))
ok(list(x.sort_values("claim_line_token")["benefit"]) == want, "P001: benefit group of every line (FOB map; Out-Patient at a pharmacy = Pharmacy)")
ok(set(x.loc[x["benefit"] == "Unmapped", "fob"]) == {"Psychiatry", "Wellness & Preventive"}, "FOB values outside the six groups are Unmapped")
b6 = set(C[C.pool_id == "P006"]["benefit"])
ok("OP_INCL_PHARMACY" in b6 and not ({"OP", "Pharmacy"} & b6), "P006 (no pharmacy provider type): Out-Patient is 'OP incl. pharmacy', never split")

# ---- maturity: factor of the TPA at the month's lag, threshold, assumed months
thr = control.threshold("G2.7")["cf_maturity_min"]
ref = 2026 * 12 + 6                      # July 2026: the claims extract's month in the synthetic pack
bad = 0
m1 = M[M.pool_id == "P001"]
for _, r in m1.iterrows():
    lag = ref - (r["month"].year * 12 + r["month"].month - 1)
    cf = truth["cf_truth"][r["TPA"]]["IBNR"][min(lag, 12)]
    bad += int(r["lag"] != lag or abs(r["cf"] - cf) > 1e-9 or bool(r["mature"]) != (cf >= thr))
ok(len(m1) > 50 and bad == 0, f"P001: lag, completion factor and maturity of {len(m1)} TPA-months equal the planted development")
ok(m1[~m1["mature"]]["reason"].eq("completion factor below threshold").all() and (~m1["mature"]).sum() >= 2, "immature months say why")
m5 = M[(M.pool_id == "P005") & M["assumed"]]
ok(len(m5) >= 1 and not m5["mature"].any() and m5["reason"].str.startswith("assumed loss ratio").all(),
   "P005: a Bornhuetter-Ferguson month is left out of calibration whatever its factor (proposed, R5)")
n5 = M[(M.pool_id == "P005") & M["no_factor"]]
ok(len(n5) >= 1 and not n5["mature"].any() and n5["reason"].eq("no development factor").all() and not M[M.pool_id == "P001"]["no_factor"].any(),
   "P005: a month with no development factor from Merit is not counted as mature (default in use, Q21)")
u5 = M[(M.pool_id == "P005") & M["unrecognised"]]
ok(len(u5) >= 1 and not u5["mature"].any(), "P005: a method wording that is not recognised is left out and marked")
src5 = read_table(d / "C05" / "04_Outputs", "ultimates").iloc[4]
r5 = M[(M.pool_id == "P005") & (M["TPA"] == src5["TPA"]) & (M["month"] == pd.Timestamp(src5["IncurredMonth"]))].iloc[0]
ok(not r5["assumed"] or len(m5) > 2, "P005: BF on the paid basis only ('IBNR on factors') is not an assumed month for the pool's developed amount")
m6 = M[M.pool_id == "P006"]
u6 = pq(pl / next(s for s in snap["submissions"] if s["folder"] == snap["current"]["P006"])["path"] / "ultimates.parquet")
j6 = m6.merge(u6.groupby(["TPA", "IncurredMonth"])["CF_Used"].min().reset_index(), left_on=["TPA", "month"], right_on=["TPA", "IncurredMonth"])
ok((m6["factor_basis"] == "IBNP").all() and not m6["no_factor"].any() and (abs(j6["cf"] - j6["CF_Used"]) < 1e-12).all()
   and (j6["mature"] == (j6["CF_Used"] >= thr)).all() and (~j6["mature"]).any(),
   "P006 (paid-basis TPA): the factor is the one Merit applied (ultimates CF_Used), young months are not mature")
x = E[E.pool_id == "P001"].merge(m1[["TPA", "month", "mature"]], on=["TPA", "month"], suffixes=("", "_m"))
ok(len(x) == len(E[E.pool_id == "P001"]) and (x["mature"] == x["mature_m"]).all(), "every member-month carries its month's maturity")
ok(C["mature"].notna().all() and set(C["in_experience"]) == {1}, "every claim line carries its incurred month's maturity")

# ---- robust z (reference values worked by hand)
z, med, mad = base.robust_z(100, [1, 2, 3, 4, 100])
ok(med == 3 and mad == 1 and abs(z - 0.6745 * 97) < 1e-12, "robust z: 0.6745 x (value - median) / MAD")
ok(base.robust_z(3, [1, 2, 3, 4, 100])[0] == 0 and base.robust_z(9, [5, 5, 5, 9])[0] == float("inf")
   and base.robust_z(5, [5, 5, 5, 9])[0] == 0 and base.robust_z(None, [1, 2])[0] is None, "robust z: the median, a zero MAD, no value")

# ---- comparability profile
cmp_ = pd.read_csv(out / "comparability.csv")
row = cmp_[(cmp_.pool_id == "P002") & (cmp_.metric == "premium_per_ly_gross")].iloc[0]
ok(abs(row["value"] - fm["P002"]["EarnedPrem_Gross"].sum() / fm["P002"]["EarnedLY_Gross"].sum()) < 1e-6, "premium per life-year = earned premium / earned life-years")
allp = cmp_[(cmp_.metric == "premium_per_ly_gross")]
ok(abs(row["pool_median"] - allp["value"].median()) < 1e-9 and row["submissions"] == 6, "pool median over the six current submissions")
e2, c2 = E[(E.pool_id == "P002") & E["mature"]], C[(C.pool_id == "P002") & C["mature"]]
row = cmp_[(cmp_.pool_id == "P002") & (cmp_.metric == "claims_per_ly")].iloc[0]
ok(abs(row["value"] - c2["ultimate_amount"].sum() / e2["EarnedLY_Gross"].sum()) < 1e-6, "claims per life-year = ultimate claims / life-years, mature months only")
bc = cmp_[cmp_.metric == "burning_cost_per_ly"]
ok(set(bc["group"]) <= {"UAE x GROUP", "UAE x SME"} and bc[bc.pool_id == "P006"]["robust_z"].abs().max() > 3.5,
   "burning cost by market x policy type; the cedant with claims x 30 stands out")

ages = cmp_[cmp_.metric.str.startswith("age_share_")]
ok(len(ages) and (abs(ages.groupby("pool_id")["value"].sum() - 1) < 1e-9).all(), "age mix: the shares of life-years by age band add to 1 for each cedant")
na = cmp_[(cmp_.metric == "not_available_share_gender")].set_index("pool_id")
g3 = E[E.pool_id == "P003"]
ok(abs(na.loc["P003", "value"] - g3.loc[g3["gender"] == "Not Available", "EarnedLY_Gross"].sum() / g3["EarnedLY_Gross"].sum()) < 1e-9
   and na.loc["P001", "value"] == 0 and na.loc["P003", "robust_z"] == float("inf"), "Not Available shares are in the profile, against the pool")

# ---- dominance
D = pq(out / "dominance.parquet")
dims = control.load("pool")["factors"]["exposure"]
cells = E.groupby(dims + ["pool_id"])["EarnedLY_Gross"].sum().reset_index()
tot = cells.groupby(dims)["EarnedLY_Gross"].agg(["sum", "max", "count"]).reset_index()
ok(len(D) == len(tot) and abs(D["cell_ly"].sum() - E["EarnedLY_Gross"].sum()) < 1e-6, "one row per cell of the eight exposure dimensions; cells add to the pool")
j = D.merge(tot, on=dims)
ok((abs(j["top_share"] - j["max"] / j["sum"]) < 1e-9).all() and (j["cedants"] == j["count"]).all(), "largest cedant's share and cedant count of every cell")

# ---- factor status, basis register, manifest
fs = pd.read_csv(out / "factor_status.csv")
r = fs[(fs.pool_id == "P005") & (fs.factor == "network_tier")].iloc[0]
ok(r["unmapped_status"] == "excluded from models" and abs(r["unmapped_share"] - un["Unmapped"] / un.sum()) < 1e-6, "P005 network tier: above 10% unmapped -> excluded from models")
r = fs[(fs.pool_id == "P004") & (fs.factor == "relation")].iloc[0]
ok(r["unmapped_status"] == "excluded from models" and 0.25 < r["unmapped_share"] < 0.42 and "no pool list" not in set(fs["unmapped_status"]),
   "P004 relation: a value outside the closed list left its run unlisted and is Unmapped here (every factor is measured)")
ok(set(E[E.pool_id == "P004"]["relation"]) == {"Principal", "Dependant", "Unmapped"}, "no unlisted token and no raw text as a factor level")
br = pd.read_csv(out / "basis_register.csv", keep_default_na=False).set_index("pool_id")
ok(br.loc["P002", "premium_fees"] == "" and br.loc["P003", "claims_amount"] == "invalid" and br.loc["P004", "all_lives_aed_uae"] == "no"
   and br.loc["P001", "all_lives_aed_uae"] == "yes", "basis register: not declared, invalid, another currency")
man = json.loads((out / "base_manifest.json").read_text(encoding="utf-8"))
st = base.rules_by_status()
ok(man["snapshot_id"] == snap["snapshot_id"] and not man["incomplete_gate"] and man["proposed_rules_in_use"] == st["proposed"]
   and man["open_rules"] == st["open"] and st["proposed"] == ["pool.g1_2.claims_tie_abs_max", "pool.g1_3", "pool.g1_3.merit_stop_unexplained", "pool.vocabulary"]
   and "pool.g1_3" not in st["open"] and "pool.segments.government_schemes" not in st["open"]
   and "pool.basis.conversion" in st["open"],
   "the base manifest lists the proposed and open rules as the control files mark them")
ok(man["data_use"] == {**{f"P{i:03d}": "full" for i in (1, 2, 3, 5, 6)}, "P004": "restricted"},
   "the base manifest says which cedant is restricted to level benchmarks (D-2), for the streams that read it")
S = pq(out / "dominance_shares.parquet")
ok(abs(S["ly"].sum() - E["EarnedLY_Gross"].sum()) < 1e-6 and (abs(S.groupby(dims)["share"].sum() - 1) < 1e-9).all()
   and len(S) == len(cells), "every cedant's share of every cell is recorded; shares of a cell add to 1")
man2, _ = base.build(pl, snap["snapshot_id"])
ok(man2["files"] == man["files"], "building again gives byte-identical base files")

# ---- a changed submission file stops the build
pl2 = tmpdir("meritai_pool_") / "p"
shutil.copytree(pl, pl2)
s0 = snap["submissions"][0]
f = pl2 / s0["path"] / "recon_premium.csv"
f.write_text(f.read_text(encoding="utf-8") + "X,Y,1.0\n", encoding="utf-8")
try:
    base.build(pl2, snap["snapshot_id"])
    ok(False, "base tables are not built over a snapshot whose files changed")
except pool.PoolError:
    ok(True, "base tables are not built over a snapshot whose files changed")
# ---- gate G2 stands between the pool and the base tables: a cedant G2 stops is left out and the tables rebuilt
pl3 = tmpdir("meritai_pool_") / "p"
shutil.copytree(pl, pl3)
gm, gout, gruns = base.build_gated(pl3, snap["snapshot_id"])
ge = pq(gout / "exposure.parquet", "DISTINCT pool_id")
gc = pd.read_csv(gout / "comparability.csv")
ok(gm["left_out"] == ["P002", "P003", "P004"] and sorted(ge["pool_id"]) == ["P001", "P005", "P006"],
   "build_gated: the three cedants stopped at G2.2 are not in the base tables")
ok(gm["g2"]["P002"] == "STOP" and gm["g2"]["P001"] == "FLAG" and len(gruns) == 6 and (gout / "G2.xlsx").exists(),
   "build_gated: every cedant's G2 outcome is in the manifest, and the G2 report beside the tables")
ok(set(gc["pool_id"]) == {"P001", "P005", "P006"} and gc[gc.metric == "premium_per_ly_gross"]["submissions"].eq(3).all(),
   "build_gated: pool medians are formed without the stopped cedants")
con.close()
done("test_base")

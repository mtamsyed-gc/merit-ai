"""Submission export (SPEC Stream 1 steps 2-4): what leaves a Merit run, and that nothing else does."""
import datetime as dt
import json

import duckdb
import pandas as pd
import shutil

from helpers import BASIS, ROOT, as_csv, copy_run, done, edit_table, ok, pack, read_table, staged, test_keys, tmpdir

from meritai import control, export

d, truth = pack()
keys = test_keys(truth)
run = d / "C01" / "04_Outputs"
ctx = staged(run, keys)
sub = ctx["submission_dir"]
S = ctx["submission"]
con = duckdb.connect()


def pq(t, where=""):
    return con.execute(f"SELECT * FROM read_parquet('{sub}/{t}.parquet') {where}").fetchdf()


src = {t: read_table(run, t) for t in export.MAIN}
out = {t: pq(t) for t in export.MAIN}

# ---- shape: exactly the allow-list, every row
for t in export.MAIN:
    ok(list(out[t].columns) == export.output_columns(t), f"{t}: columns are exactly the allow-list of pool.json")
    ok(len(out[t]) == len(src[t]), f"{t}: every row of the run is in the submission ({len(src[t])})")
ok(S["submission_id"].startswith("P001-20260630-") and len(S["submission_hash"]) == 64, "submission ID = pool ID, valuation, source hash")

# ---- determinism
ctx2 = staged(run, keys)
ok(ctx2["submission"]["files"] == S["files"] and ctx2["submission"]["submission_hash"] == S["submission_hash"],
   "the same run, pool ID and key file give byte-identical submission files")

# ---- nothing identifying leaves the run
blob = "\n".join(p.read_text(encoding="utf-8") for p in sub.glob("*.csv"))
for t in export.MAIN:
    blob += "\n" + out[t].astype(str).to_csv(index=False)
gone = {"cedant name": [truth["cedants"]["C01"]["name"]], "member keys": src["dim_life"]["MemKey"].unique()[:200],
        "policy keys": src["dim_life"]["PolKey"].unique()[:200], "master contract IDs": src["dim_life"]["Master Contract ID"].unique()[:200],
        "contract names": src["dim_life"]["Contract Name"].unique()[:200], "claim keys": src["fact_claims"]["ClaimKey"].unique()[:200],
        "provider names": src["fact_claims"]["Provider Name"].unique(), "reinsurer name": ["SYNTH-RE"],
        "exception messages": ["no treaty shares supplied"]}
for label, vals in gone.items():
    ok(not any(str(v) in blob for v in vals if str(v)), f"no {label} in any submission file")
dob = set(src["dim_life"]["Member DOB"])
dates = {c for t in export.MAIN for c in out[t].columns if str(out[t][c].dtype).startswith("datetime")}
ok(not any(x in blob for x in list(dob)[:300] if x[8:] != "01"), "no date of birth in any submission file")
tagged = {"valuation_date", "premium_extract_date", "claims_extract_date"}
ok(all((out[t][c].dropna().dt.day == 1).all() for t in export.MAIN for c in out[t].columns
       if c in dates and c not in tagged), "every date is cut to the first of its month")

# ---- tokens
dl, fc, fm = out["dim_life"], out["fact_claims"], out["fact_member_month"]
ok(dl["life_token"].nunique() == src["dim_life"]["LifeKey"].nunique() and dl["life_token"].str.fullmatch("[0-9a-f]{64}").all(),
   "life token: one 64-hex token per life key")
m = dl[["LifeID", "life_token", "member_token"]].merge(fc[["LifeID", "life_token", "member_token"]], on="LifeID")
ok(len(m) and (m["life_token_x"] == m["life_token_y"]).all() and (m["member_token_x"] == m["member_token_y"]).all(),
   "the same life and member carry the same token in dim_life and fact_claims")
ok((fm.merge(dl[["LifeID", "life_token"]], on="LifeID")["life_token_x"] == fm.merge(dl[["LifeID", "life_token"]], on="LifeID")["life_token_y"]).all(),
   "member months carry their life's token")
ok(set(dl["member_token"]).isdisjoint(dl["policy_token"]) and set(dl["policy_token"]).isdisjoint(dl["policyholder_token"]),
   "token kinds never collide (member / policy / policyholder)")
other = json.loads(keys.read_text(encoding="utf-8"))
other["cedants"]["P001"]["secret"] = "77" * 32
k2 = tmpdir("meritai_keys_") / "k.json"
k2.write_text(json.dumps(other), encoding="utf-8")
o2 = staged(run, k2)["submission_dir"]
t2 = con.execute(f"SELECT member_token FROM read_parquet('{o2}/dim_life.parquet')").fetchdf()["member_token"]
ok(set(t2).isdisjoint(dl["member_token"]), "another secret gives other tokens (cedants cannot be matched)")
p3 = con.execute(f"SELECT DISTINCT provider_id FROM read_parquet('{o2}/fact_claims.parquet')").fetchdf()["provider_id"]
ok(set(p3) == set(fc["provider_id"]), "provider IDs do not depend on the cedant's secret (one provider, one ID in the pool)")
ok(fc["provider_id"].nunique() == src["fact_claims"]["Provider Name"].nunique(), "one provider ID per provider name")
ok(dl["plan_token"].isna().all(), "a blank plan stays blank")

# ---- age at each exposure month, from the date of birth
mm = src["fact_member_month"]
birth = dict(zip(src["dim_life"]["LifeID"], src["dim_life"]["Member DOB"]))


def age(dob, month):
    b, x = dt.date.fromisoformat(dob), dt.date.fromisoformat(month)
    return x.year - b.year - ((x.month, x.day) < (b.month, b.day))


want = [age(birth[i], ms) for i, ms in zip(mm["LifeID"], mm["MonthStart"])]
ok(list(fm["AgeAtMonth"]) == want, "AgeAtMonth = completed years at the first day of the exposure month")

# ---- regulator tag, recon, exceptions, manifest
reg = control.load("crosswalk")["regulator"]["from_region_group"]
ok(list(dl["regulator"]) == [reg[g] for g in src["dim_life"]["Region Group"]], "regulator tagged from the crosswalk")
life_reg = dict(zip(src["dim_life"]["LifeID"], [reg[g] for g in src["dim_life"]["Region Group"]]))
ok(list(fm["regulator"]) == [life_reg[i] for i in mm["LifeID"]] and list(fc["regulator"]) == [life_reg[i] for i in src["fact_claims"]["LifeID"]],
   "member months and claim lines carry the regulator of their life")
loose = copy_run(d)
edit_table(loose, "fact_claims", lambda x: x.assign(LifeID=x["LifeID"].where(x.index != 0, ""), LifeKey=x["LifeKey"].where(x.index != 0, "")))
lo = con.execute(f"SELECT regulator, life_token, claim_line_token FROM read_parquet('{staged(loose, keys)['submission_dir']}/fact_claims.parquet') LIMIT 1").fetchall()[0]
ok(lo[0] == "Not Available" and lo[1] is None and lo[2] is not None, "a claim line linked to no life: regulator Not Available, no life token, still in the submission")
rc = pd.read_csv(sub / "recon_claims.csv")
ok(list(rc.columns) == export.RECON_COLS and len(rc) == 20 * src["dim_life"]["TPA"].nunique(), "claims recon unpivoted to TPA, Measure, Value")
ex = pd.read_csv(sub / export.EXC_SUMMARY, keep_default_na=False)
ok(list(ex.columns) == export.EXC_COLS and ex["Rows"].sum() == 1 and ex["Code"].tolist() == ["W-RI-TREATY"],
   "exceptions: counts by code, severity and TPA only")
man = export.read_manifest(sub)
ok(all(man[f"basis_{k}"] == v for k, v in BASIS.items()), "the declared basis is in the submission manifest")
ok(man["contract_version"] == "IP5-0" and man["premium_workflow_version"] == "SYNTH" and man["market"] == "UAE",
   "tags: contract version, workflow versions (proposed reading of 'Merit version'), market")
ok("data_tier" not in man and "ingest_time" not in man, "no data tier (not defined) and no clock time in the files")

# ---- raw text in a 'standard value' column never leaves the run (independent review, B1)
COMPANY, PERSON = "Zenith Assurance Holdings", "Jordan Q Example"
dirty = as_csv(copy_run(d))
edit_table(dirty, "dim_life", lambda x: x.assign(
    Network=x["Network"].where(x.index != 0, COMPANY + " Gold"), Relation=x["Relation"].where(x.index != 1, PERSON),
    **{"Nationality Group": x["Nationality Group"].where(x.index != 2, PERSON), "Gender": x["Gender"].where(x.index != 3, COMPANY),
       "NewRenewal": x["NewRenewal"].where(x.index != 4, PERSON), "AgeBand": x["AgeBand"].where(x.index != 5, COMPANY),
       "PolicyTypeUsed": x["PolicyTypeUsed"].where(x.index != 6, COMPANY), "TPA": x["TPA"].where(x.index != 7, COMPANY)}))
edit_table(dirty, "fact_claims", lambda x: x.assign(
    FOC=x["FOC"].where(x.index != 0, PERSON), FOB=x["FOB"].where(x.index != 1, COMPANY),
    **{"Claim Type": x["Claim Type"].where(x.index != 2, COMPANY.upper()), "ICD Code": x["ICD Code"].where(x.index != 3, PERSON),
       "Provider Type": x["Provider Type"].where(x.index != 4, COMPANY), "MatchTier": x["MatchTier"].where(x.index != 5, PERSON),
       "ICD Chapter": x["ICD Chapter"].where(x.index != 6, PERSON), "Provider Region Group": x["Provider Region Group"].where(x.index != 7, COMPANY),
       "ReportedMonth": x["ReportedMonth"].where(x.index != 8, x["ReportedMonth"].str[:8] + "17")}))
edit_table(dirty, "cf_selected", lambda x: x.assign(Source=x["Source"].where(x.index != 0, COMPANY)))
edit_table(dirty, "recon_premium", lambda x: pd.concat([x.melt("TPA", var_name="Measure", value_name="Value"),
                                                         pd.DataFrame([{"TPA": COMPANY, "Measure": "rows_in", "Value": "1"},
                                                                       {"TPA": "NAS", "Measure": PERSON, "Value": "1"},
                                                                       {"TPA": "NAS", "Measure": "FanDiff_EarnedLY_Net_x", "Value": ""}])]))
edit_table(dirty, "exceptions", lambda x: x.assign(TPA=COMPANY))
edit_table(dirty, "run_manifest_premium", lambda x: x.assign(Value=x["Value"].where(x["Key"] != "workflow", PERSON + " <p@example.com>")))
shutil.copy(dirty / "csv" / "recon_premium.csv", dirty / "csv" / f"recon_{COMPANY}.csv")
shutil.copy(dirty / "csv" / "exceptions.csv", dirty / "csv" / f"exceptions_{PERSON}.csv")
cd = staged(dirty, keys)
dd = cd["submission_dir"]
text = "\n".join(p.name + "\n" + p.read_text(encoding="utf-8") for p in dd.glob("*.csv")) + "\n".join(p.name for p in dd.iterdir())
for t in export.MAIN:
    text += "\n" + con.execute(f"SELECT * FROM read_parquet('{dd}/{t}.parquet')").fetchdf().astype(str).to_csv(index=False)
ok(not any(w.lower() in text.lower() for w in ("Zenith", "Holdings", "Jordan", "Example", "@")),
   "a company or person name typed into any kept text column, recon TPA or measure, exceptions TPA, manifest value or file name does not reach the submission")
dm = export.read_manifest(dd)
ok(int(dm["unlisted_values"]) == 18 and dm["unlisted|dim_life|Network"] == "2" and dm["unlisted|fact_claims|FOC"] == "1"
   and dm["recon_measures_left_out"] == "1" and dm["recon_files_left_out"] == "1" and dm["workflow"] == "invalid"
   and dm["recon_values_not_numeric"] == "1", "what was held back is counted in the manifest (unlisted values, measures, files; a blank FanDiff)")
tok_d = con.execute(f"SELECT \"TPA\" FROM read_parquet('{dd}/dim_life.parquet') WHERE \"LifeID\" = (SELECT \"LifeID\" FROM read_parquet('{dd}/dim_life.parquet') LIMIT 1 OFFSET 7)").fetchall()[0][0]
rp = pd.read_csv(dd / "recon_premium.csv")
ok(tok_d.startswith("Unlisted-") and len(tok_d) == 17 and tok_d in set(rp["TPA"]), "an unlisted value is the same token wherever it appears (an unknown TPA stays one TPA)")
rm_ = con.execute(f"SELECT count(*) FILTER (WHERE day(\"ReportedMonth\") <> 1) FROM read_parquet('{dd}/fact_claims.parquet')").fetchall()[0][0]
ok(rm_ == 0, "a day-level date in a month column is cut to its month")
from meritai import gates as G
G.built()
ok(G.REGISTRY["G1.2"](cd).status == "STOP", "the blank FanDiff stops G1.2")
two = copy_run(d)
edit_table(two, "dim_life", lambda x: x.assign(MasterCedantName=x["MasterCedantName"].where(x.index != 0, "Another Cedant (synthetic)")))
try:
    staged(two, keys)
    ok(False, "a run that holds a second master cedant is refused")
except export.ExportError:
    ok(True, "a run that holds a second master cedant is refused")

# ---- a run written as CSV (Merit before v13) gives the same submission as its Parquet form
cv = staged(as_csv(copy_run(d)), keys)["submission_dir"]
same = all(con.execute(f"SELECT count(*) FROM (SELECT * EXCLUDE (submission_id) FROM read_parquet('{x}/{t}.parquet') EXCEPT ALL "
                       f"SELECT * EXCLUDE (submission_id) FROM read_parquet('{y}/{t}.parquet'))").fetchall()[0][0] == 0
           for t in export.MAIN for x, y in ((cv, sub), (sub, cv)))
ok(same, "a run stored as CSV exports to the same rows as its Parquet form")
ok(all((cv / f).read_bytes() == (sub / f).read_bytes() for f in ("recon_premium.csv", "recon_claims.csv", export.EXC_SUMMARY)),
   "its recon figures and exception counts are the same too")

# ---- runs of accepted earlier contract versions
r13 = as_csv(copy_run(d))
for f in ("run_manifest_premium", "run_manifest_claims"):
    edit_table(r13, f, lambda x: x.assign(Value=x["Value"].where(x["Key"] != "contract_version", "IP4-13")))
edit_table(r13, "fact_claims", lambda x: x.drop(columns=["VisitPayerShare", "Claim_Report_Status", "Treatment Country",
                                                       "Activity Type", "COpt_1", "COpt_2", "COpt_3"]))
c13 = staged(r13, keys)
v = con.execute(f"SELECT count(*), count(VisitPayerShare) FROM read_parquet('{c13['submission_dir']}/fact_claims.parquet')").fetchall()[0]
ok(v[0] == len(src["fact_claims"]) and v[1] == 0, "an IP4-13 run exports; the visit payer share is left empty")
r12 = copy_run(d)
edit_table(r12, "dim_life", lambda x: x.drop(columns=["ReinsuredPct"]))
try:
    staged(r12, keys)
    ok(False, "a run that does not match the contract is not exported")
except export.ExportError as e:
    ok("G1.1" in str(e), "a run that does not match the contract is not exported")

# ---- wrong cedant, key file rules
try:
    staged(run, keys, pool_id="P002")
    ok(False, "a run exported under another cedant's pool ID is refused")
except export.ExportError as e:
    ok(not any(c["name"] in str(e) for c in truth["cedants"].values()), "a run under another cedant's pool ID is refused, no name in the message")
kf = tmpdir("meritai_keys_") / "new.json"
export.init_keys(kf)
ok(export.add_cedant(kf, "Some Cedant (synthetic)") == "P001" and export.add_cedant(kf, "Another One (synthetic)") == "P002",
   "pool IDs are handed out in order")
for label, fn in (("a key file is never overwritten", lambda: export.init_keys(kf)),
                  ("a cedant is registered once (case and spaces ignored)", lambda: export.add_cedant(kf, " some  cedant (SYNTHETIC) "))):
    try:
        fn()
        ok(False, label)
    except export.ExportError:
        ok(True, label)
ok(len({c["secret"] for c in json.loads(kf.read_text(encoding="utf-8"))["cedants"].values()}) == 2, "each cedant has its own secret")

# ---- Merit's own synthetic sample, when an ete-dashboard clone sits next to this repository
sample = ROOT.parent / "ete-dashboard" / "side_tools" / "merit" / "out" / "oracle_raw" / "csv"
if not sample.exists():
    print("  SKIP Merit's own sample (no ete-dashboard clone next to this repository)")
else:
    s_dim = pd.read_csv(sample / "dim_life.csv", dtype=str, keep_default_na=False, encoding="utf-8-sig")
    s_fc = pd.read_csv(sample / "fact_claims.csv", dtype=str, keep_default_na=False, encoding="utf-8-sig")
    kk = tmpdir("meritai_keys_") / "k.json"
    export.init_keys(kk, provider_secret="cd" * 32)
    pid = export.add_cedant(kk, s_dim["MasterCedantName"].iloc[0], secret="ef" * 32)
    try:
        cs = staged(sample, kk, pool_id=pid)
    except export.ExportError as e:
        cs = None
        ok(False, f"Merit's own sample exports (refused: {e})")
    if cs:
        sd = cs["submission_dir"]
        text = "\n".join(p.read_text(encoding="utf-8") for p in sd.glob("*.csv"))
        for t in export.MAIN:
            text += "\n" + con.execute(f"SELECT * FROM read_parquet('{sd}/{t}.parquet')").fetchdf().astype(str).to_csv(index=False)
        names = set()
        for c in ("Payer Name", "Risk Carrier", "MasterCedantName", "RI Name", "Contract Name", "MemKey", "PolKey", "Master Contract ID"):
            names |= set(s_dim[c])
        names |= set(s_fc["Provider Name"]) | set(s_fc["RI Name"]) | set(s_fc["ClaimKey"])
        names = {n for n in names if len(n) >= 4 and n not in set(s_dim["TPA"])}
        ok(not [n for n in names if n in text], f"Merit's own sample: none of its {len(names)} company, member, policy or provider values in the submission")
        from meritai import gates
        gates.built()
        r4, r5 = gates.REGISTRY["G1.4"](cs), gates.REGISTRY["G1.5"](cs)
        ok(r4.status == "PASS" and r5.status == "PASS", f"Merit's own sample: G1.4 {r4.status}, G1.5 {r5.status} on its submission")
        r2 = gates.REGISTRY["G1.2"](cs)
        print(f"  note Merit's own sample at G1.2: {r2.status} ({r2.message[:110]}); unlisted values: {export.read_manifest(sd)['unlisted_values']}")
con.close()
done("test_export")

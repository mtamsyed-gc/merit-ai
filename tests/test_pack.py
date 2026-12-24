"""Client positioning (Stream 3 step 8) and the client pack v1 with gate G7 (Stream 7 step 6).
Expected values are worked out here with pandas from the base and benchmark tables."""
import json
import math
import shutil
import subprocess
import sys

import duckdb
import pandas as pd
from helpers import ROOT, bench_pool, done, edit_parquet, ok, rehash_base, sign_flags, tmpdir
from openpyxl import load_workbook

from meritai import bench, control, export, pack, position

con = duckdb.connect()


def pq(path, cols="*", where=""):
    return con.execute(f"SELECT {cols} FROM read_parquet('{path}') {where}").fetchdf()


pl, snap, bdir, so = bench_pool()
sid = snap["snapshot_id"]
pl0 = tmpdir("meritai_ppool0_") / "p"                 # the same pool before any benchmark is built or published
shutil.copytree(pl, pl0)
_, out, run = bench.build_gated(pl)
try:
    position.build(pl, "P001")
    ok(False, "a client is positioned against a published version only")
except bench.BenchError as e:
    ok("published" in str(e), "a client is positioned against a published version only")
bench.build_gated(pl, signoffs=sign_flags([run], tmpdir("meritai_so_") / "g3.json", "Lead actuary"))
bench.publish(pl, label="2026Q2", published="2026-07-01T00:00:00Z")
E = pq(bdir / "exposure.parquet")
C = pq(bdir / "claims.parquet")
BE = pq(out / "benchmarks.parquet")
CC = pq(out / "cell_cedants.parquet")

# ---------------------------------------------------------------------------------------------------- positioning
pm, po = position.build(pl, "P005")
S = pd.read_csv(po / "position.csv", keep_default_na=False).iloc[0]
PC = pq(po / "position_cells.parquet")
mine = E[(E["pool_id"] == "P005") & E["mature"]]
cl = C[(C["pool_id"] == "P005") & C["mature"] & (C["in_experience"] == 1)]
ok(abs(float(S["ly"]) - mine["EarnedLY_Gross"].sum()) < 1e-6 and abs(float(S["actual"]) - cl["ultimate_amount"].sum()) < 1e-3
   and abs(PC["ly"].sum() - float(S["ly"])) < 1e-6, "the client's life-years and actual claims: mature months, in experience (pandas)")
ok(abs(float(S["expected"]) - (PC["ly"] * PC["pool_rate"]).sum()) < 1e-4 and abs(float(S["a_e"]) - float(S["actual"]) / float(S["expected"])) < 1e-12
   and float(S["coverage"]) == 1.0, "expected = the client's life-years x the pool rate, cell by cell; A/E = actual / expected")
v = cl[cl["count_flag"] == 1]["visit_payer_share"]
sd = math.sqrt((v ** 2).sum()) * float(S["actual"]) / v.sum()
ok(abs(float(S["a_e_hi"]) - (float(S["actual"]) + 1.6448536269514722 * sd) / float(S["expected"])) < 1e-9
   and float(S["a_e_lo"]) < float(S["a_e"]) < float(S["a_e_hi"]), "A/E interval: actual +/- 1.645 x sqrt(sum of squared visit costs), over expected")
tot = BE[(BE["view"] == "total") & (BE["measure"] == "burning_cost_per_ly")].iloc[0]
ok(abs(float(S["client_burning_cost"]) - float(S["actual"]) / float(S["ly"])) < 1e-9
   and abs(float(S["pool_burning_cost"]) - tot["value_client"]) < 1e-9
   and abs(float(S["raw_ratio"]) - float(S["client_burning_cost"]) / float(S["pool_burning_cost"])) < 1e-12,
   "the raw comparison stands beside it: client burning cost / market burning cost")
plain = PC[PC["note"] == ""].merge(BE[BE["measure"] == "burning_cost_per_ly"][["cell_id", "value_client"]],
                                   left_on="used_cell_id", right_on="cell_id", suffixes=("", "_b"))
ok(len(plain) > 0 and (plain["pool_rate"] - plain["value_client"]).abs().max() < 1e-9,
   "the pool rate of a rating cell is the value a client may see at the level used")
ok(set(PC["level_used"]) - {""} and (PC["used_cell_id"] != "").all(), "every rating cell names the level its rate came from")
D5 = pd.read_csv(po / "position_by_dimension.csv", keep_default_na=False)
ag = D5[D5["dimension"] == "age_band"]
ok(abs(ag["ly"].astype(float).sum() - float(S["ly"])) < 1e-6 and abs(ag["expected"].astype(float).sum() - float(S["expected"])) < 1e-3
   and abs(ag["actual"].astype(float).sum() - float(S["actual"])) < 1e-3 and set(D5["dimension"]) == set(bench.cfg()["views"]["list"]["rating"]),
   "A/E by member attribute: each attribute's rows add up to the client's totals")
CB = pd.read_csv(po / "client_benchmarks.csv", keep_default_na=False)
OWN_OUT = position.note("own_out")
j = CB.merge(BE[["cell_id", "measure", "value_client", "client_visible", "used_cell_id_client"]], on=["cell_id", "measure"], how="left")
same = j[j["note"] != OWN_OUT]
ok(len(same) > 50 and bool(same["client_visible"].all()) and (same["pool_value"].astype(float) - same["value_client"]).abs().max() < 1e-9
   and (same["used_cell_id"] == same["used_cell_id_client"]).all() and set(CB["dimension"]) >= {"total", "age_band", "benefit"},
   "the client's benchmark table: where its own data is not left out, exactly the published client-visible values and levels")
ok(set(BE[BE["client_visible"] & BE["view"].isin(set(CB["dimension"]) | {"total"}) & (BE["level"] == 0)]["cell_id"]) <= set(CB["cell_id"]),
   "every published client-visible figure of the one-way cuts is in the client's table")
bal = json.loads((out / "bench_manifest.json").read_text(encoding="utf-8"))["rating_balance"]["UAE|Enhanced"]["a_e_client_rates"]
ok((S["pool_a_e"] == "" and bal is None) or abs(float(S["pool_a_e"]) - bal) < 1e-12,
   "the pool's own actual / expected on the same rates stands beside the client's (the rates are not rebalanced)")
CUq = pq(out / "cube.parquet")[["cell_id", "z", "badge"]].rename(columns={"cell_id": "used_cell_id", "z": "z_used", "badge": "badge_used"})
jz = same.merge(CUq, on="used_cell_id")
wide = jz[jz["used_cell_id"] != jz["cell_id"]]
ok(len(jz) == len(same) and (jz["z"].astype(float) - jz["z_used"]).abs().max() < 1e-12 and (jz["badge"] == jz["badge_used"]).all() and len(wide) > 0,
   "the credibility and badge beside a market figure are those of the level it is taken from, never of a cell that may not be shown")
ok(bench.cfg()["scope"]["not_linked"] not in set(CB["value"]), "claim lines with no member are not a row of the client's table")
ok(pm["bench_manifest_sha256"] == bench.read_register(pl)[-1]["manifest_sha256"], "the positioning manifest names the published version by its fingerprint")
ok(S["snapshot_id"] == sid and (CB["snapshot_id"] == sid).all() and (PC["snapshot_id"] == sid).all() and (D5["snapshot_id"] == sid).all(),
   "every row of the client's tables carries the snapshot")
ok(pm["bench_files"] == json.loads((out / "bench_manifest.json").read_text(encoding="utf-8"))["files"] and pm["by_dimension"] == "given"
   and pm["benchmark_label"] == "2026Q2", "the positioning manifest names the benchmark version and its files")

# a restricted client: positioned on its totals, no split by member attribute
pm4, po4 = position.build(pl, "P004")
S4 = pd.read_csv(po4 / "position.csv", keep_default_na=False).iloc[0]
ok(pm4["data_use"] == "restricted" and "not given" in pm4["by_dimension"] and len(pd.read_csv(po4 / "position_by_dimension.csv")) == 0
   and S4["a_e"] != "" and float(S4["coverage"]) == 1.0,
   "a restricted client gets its mix-adjusted A/E (its exposure is whole) and no split of claims by member attribute")
try:
    position.build(pl, "P099")
    ok(False, "a cedant that is not in the snapshot is refused")
except bench.BenchError:
    ok(True, "a cedant that is not in the snapshot is refused")

# the client as the majority of a level (D-4): leave its own data out if the rest still passes, else the level above
rate = "burning_cost_per_ly"
tid = tot["cell_id"]
b2 = tmpdir("meritai_maj_") / "b"
shutil.copytree(out, b2)
edit_parquet(b2 / "cell_cedants.parquet", "SELECT * REPLACE (CASE WHEN pool_id = 'P005' THEN ly * 20 ELSE ly END AS ly) FROM t")
m2 = position.Market(b2, "P005")
rest = CC[(CC["cell_id"] == tid) & (CC["pool_id"] != "P005")]
val, note, used = m2.value(tid, rate)
ok(m2.share(tid, "loss_cost") > 0.5 and note == OWN_OUT and used == tid and abs(val - rest["amount"].sum() / rest["ly"].sum()) < 1e-9,
   "client the majority of the total: the market figure is the total without the client's own data")
ok(position.Market(b2, "P001").value(tid, rate)[0] is None,
   "another client may not be shown a level one cedant holds most of: leaving data out is for that cedant's own pack only")
b3 = tmpdir("meritai_maj_") / "b"
shutil.copytree(b2, b3)
edit_parquet(b3 / "cell_cedants.parquet", "SELECT * FROM t WHERE pool_id IN ('P005', 'P001', 'P002')")
ok(position.Market(b3, "P005").value(tid, rate)[0] is None,
   "client the majority and too few other cedants: the figure may not be shown at all")
age = BE[(BE["view"] == "age_band") & (BE["level"] == 0) & (BE["measure"] == rate) & ~BE["rolled_up"] & BE["client_visible"]]
age = age[age["used_cell_id_client"] == age["cell_id"]].iloc[0]
b4 = tmpdir("meritai_maj_") / "b"
shutil.copytree(out, b4)
edit_parquet(b4 / "cell_cedants.parquet", f"""SELECT * REPLACE (CASE WHEN pool_id = 'P005' AND cell_id = '{age['cell_id']}' THEN ly * 50
                                              ELSE ly END AS ly) FROM t WHERE NOT (cell_id = '{age['cell_id']}' AND pool_id IN ('P002', 'P003', 'P006'))""")
val, note, used = position.Market(b4, "P005").value(age["cell_id"], rate)
par_id = pq(out / "cube.parquet", "parent_id", f"WHERE cell_id = '{age['cell_id']}'").iloc[0, 0]
ok(used == par_id and abs(val - BE[(BE["cell_id"] == par_id) & (BE["measure"] == rate)].iloc[0]["value_client"]) < 1e-9,
   "client the majority of a cell whose rest fails its class: the level above is shown")

# the same rule end to end, on tables that agree with each other: one cedant's membership made twenty times larger in the
# base tables, the benchmarks built, gated, signed and published, and both that cedant and another positioned
b0 = pl0 / "base" / sid
edit_parquet(b0 / "exposure.parquet", """SELECT * REPLACE (CASE WHEN pool_id = 'P005' THEN "EarnedLY_Gross" * 20 ELSE "EarnedLY_Gross" END
                                         AS "EarnedLY_Gross") FROM t""")
rehash_base(b0)
_, o0, run0 = bench.build_gated(pl0)
bench.build_gated(pl0, signoffs=sign_flags([run0], tmpdir("meritai_so_") / "g3.json", "Lead actuary"))
bench.publish(pl0, label="big", published="2026-07-01T00:00:00Z")
BE0, CC0 = pq(o0 / "benchmarks.parquet"), pq(o0 / "cell_cedants.parquet")
t0 = BE0[(BE0["view"] == "total") & (BE0["measure"] == rate)].iloc[0]
rest0 = CC0[(CC0["cell_id"] == t0["cell_id"]) & (CC0["pool_id"] != "P005")]
_, q5 = position.build(pl0, "P005")
_, q1 = position.build(pl0, "P001")
S5 = pd.read_csv(q5 / "position.csv", keep_default_na=False).iloc[0]
S1 = pd.read_csv(q1 / "position.csv", keep_default_na=False).iloc[0]
ok(not t0["client_visible"] and abs(float(S5["pool_burning_cost"]) - rest0["amount"].sum() / rest0["ly"].sum()) < 1e-9
   and S5["pool_note"] == OWN_OUT and S5["a_e"] != "",
   "a client that is the majority of the market: its pack shows the market without its own data, and says so (D-4)")
ok(S1["pool_burning_cost"] == "" and S1["a_e"] == "" and len(pd.read_csv(q1 / "client_benchmarks.csv")) == 0,
   "every other client of that market is shown no market figure at all: the level does not meet its class")
m0, _, g0 = pack.build(pl0, "P005", prepared_by="Preparer One")
ok({r.check_id: r.status for r in g0.results} == {"G7.1": "PASS", "G7.2": "PASS", "G7.3": "PASS", "G7.4": "PASS", "G7.5": "STOP"},
   "gate G7 works the leave-own-out figures out again from the per-cedant table and agrees")

# ----------------------------------------------------------------------------------------------------------- pack
ok(pack.shown(1.3949, "ratio") == "1.39" and pack.shown(0.8312, "percent") == "83.1%" and pack.shown(12345.6, "amount") == "12,346"
   and pack.shown(280.56, "ly") == "280.6", "figures are quoted as the workbook shows them")
ok(pack.nice("age_band x gender") == "Age band x Gender" and pack.nice("total") == "All members", "table names in the pack's words")
try:
    pack.build(pl, "P005", prepared_by=" ")
    ok(False, "a pack names who prepared it")
except bench.BenchError:
    ok(True, "a pack names who prepared it")
man, pd_, g7 = pack.build(pl, "P005", prepared_by="Preparer One", client_name="Echo Insurance (synthetic)")
st = {r.check_id: r.status for r in g7.results}
ok(g7.outcome == "STOP" and st == {"G7.1": "PASS", "G7.2": "PASS", "G7.3": "PASS", "G7.4": "PASS", "G7.5": "STOP"} and man["g7"] == "STOP",
   "a new pack passes every automatic check and waits for the second actuary (G7.5)")
ok(sorted(p.name for p in pd_.iterdir()) == ["G7.md", "G7.xlsx", man["workbook"], "figures.csv", "narrative.md", "pack_manifest.json"],
   "pack folder: workbook, figures, narrative, manifest, gate report")
wb = load_workbook(pd_ / man["workbook"], data_only=True)
F = pd.read_csv(pd_ / "figures.csv", keep_default_na=False)
nums = [(ws.title, c.coordinate) for ws in wb.worksheets for row in ws.iter_rows() for c in row
        if isinstance(c.value, (int, float)) and not isinstance(c.value, bool)]
ok(wb.sheetnames == control.load("pack")["sheets"] and sorted(nums) == sorted(zip(F["sheet"], F["cell"])) and len(F) > 50,
   "six sheets from the fixed template; every number in the workbook is a listed figure")
cover = " ".join(str(c.value) for row in wb["Cover"].iter_rows() for c in row if c.value)
ok("Echo Insurance (synthetic) (P005)" in cover and "2026Q2" in cover and sid in cover and "Preparer One" in cover
   and control.load("pack")["draft_mark"] in cover, "cover: client, benchmark version, snapshot, who prepared it, and the draft mark while the wording is not approved")
text = " ".join(str(c.value) for ws in wb.worksheets for row in ws.iter_rows() for c in row if isinstance(c.value, str))
ok(not any(p in text for p in ("P001", "P002", "P003", "P004", "P006")), "no other cedant of the pool is named in the workbook")
ae = F[(F["table"] == "position.csv") & (F["column"] == "a_e")].iloc[0]
nar = (pd_ / "narrative.md").read_text(encoding="utf-8")
ok(ae["shown"] in nar and abs(float(ae["value"]) - float(S["a_e"])) < 1e-12 and ae["badge"] == S["badge"],
   "the narrative quotes the A/E as the workbook shows it")
ok(set(F["badge"]) <= {"High", "Medium", "Low"} and (F["basis"] != "").all(), "every figure has a badge and a basis")
ok("pack.wording" in man["proposed_rules_in_use"] and man["wording"] == "proposed" and "pool.vocabulary" in man["proposed_rules_in_use"]
   and "bench.positioning" not in man["proposed_rules_in_use"],
   "the pack manifest lists the proposed rules it rests on, the draft wording among them (the benchmark's are decided)")
h1 = export.sha256_file(pd_ / man["workbook"])
basis = " ".join(str(c.value) for row in wb["Basis"].iter_rows() for c in row if c.value)
ok("500,000" in basis and "provisional" in basis, "the basis of preparation names the large-claim cap and that its level is provisional")
ok(man["built"] == man["files"] and set(man["built"]) == {man["workbook"], "figures.csv", "narrative.md"},
   "the pack manifest keeps the fingerprints of the files as built")
try:
    pack.review(pl, "P005", "preparer one")
    ok(False, "the reviewer is not the person who prepared the pack")
except bench.BenchError as e:
    ok("second actuary" in str(e), "the reviewer is not the person who prepared the pack")
man2, _, g7b = pack.review(pl, "P005", "Reviewer Two", date="2026-07-02")
ok(g7b.outcome == "PASS" and man2["g7"] == "PASS" and man2["prepared_by"] == "Preparer One", "reviewed by a second actuary: gate G7 passes and the pack is released")
rv = json.loads((pd_ / "peer_review.json").read_text(encoding="utf-8"))
ok(rv["files"] == man2["built"], "the review record names the workbook, the figure list and the narrative that were reviewed")
# after the review: a sentence reworded by hand, or a sheet taken out, and the pack is no longer released
keep = (pd_ / "narrative.md").read_text(encoding="utf-8")
(pd_ / "narrative.md").write_text(keep.replace("The basis of preparation", "The basis"), encoding="utf-8")
_, _, g7x = pack.review(pl, "P005", "Reviewer Two", date="2026-07-03")
st = {r.check_id: r.status for r in g7x.results}
ok(g7x.outcome == "STOP" and st["G7.1"] == "STOP" and st["G7.5"] == "PASS" and json.loads((pd_ / "pack_manifest.json").read_text(encoding="utf-8"))["built"] == man2["built"],
   "a narrative reworded by hand is not the file the build wrote: G7.1 stops even after a new review, and the built fingerprints stay")
(pd_ / "narrative.md").write_text(keep, encoding="utf-8")
wbx = load_workbook(pd_ / man["workbook"])
del wbx["Limitations"]
wbx["Cover"]["A20"] = "A competitor's loss ratio is about ninety percent."
wbx.save(pd_ / man["workbook"])
_, _, g7y = pack.review(pl, "P005", "Reviewer Two", date="2026-07-03")
ok({r.check_id: r.status for r in g7y.results}["G7.1"] == "STOP", "a workbook edited by hand (a sheet removed, a sentence typed in) is stopped")
man3, _, g7c = pack.build(pl, "P005", prepared_by="Preparer One", client_name="Echo Insurance (synthetic)")
ok(export.sha256_file(pd_ / man3["workbook"]) == h1, "same tables and versions: a byte-identical workbook")
ok(g7c.outcome == "STOP" and not (pd_ / "peer_review.json").exists(), "a pack built again is reviewed again")
man4, pd4, g74 = pack.build(pl, "P004", prepared_by="Preparer One")
ok({r.check_id: r.status for r in g74.results}["G7.4"] == "PASS" and "restricted" in " ".join(
    str(c.value) for row in load_workbook(pd4 / man4["workbook"])["Basis"].iter_rows() for c in row if c.value),
   "a restricted client's pack says why it has no comparison by member attribute")

# command line
r = subprocess.run([sys.executable, str(ROOT / "run.py"), "pack", "--pool", str(pl), "--pool-id", "P001", "--prepared-by", "Preparer One"],
                   capture_output=True, text=True, cwd="/")
ok(r.returncode == 1 and "G7.5" in r.stdout and "client pack:" in r.stdout and "draft" in r.stdout, "run.py pack: exit 1 until the pack is reviewed, and it says the wording is a draft")
r = subprocess.run([sys.executable, str(ROOT / "run.py"), "review", "--pool", str(pl), "--pool-id", "P001", "--reviewer", "Reviewer Two"],
                   capture_output=True, text=True, cwd="/")
ok(r.returncode == 0 and "PASS" in r.stdout, "run.py review: exit 0 once a second actuary has signed")
r = subprocess.run([sys.executable, str(ROOT / "run.py"), "publish", "--pool", str(pl)], capture_output=True, text=True, cwd="/")
ok(r.returncode == 2 and "already published" in r.stdout, "run.py publish: a version is published once (exit 2, said plainly)")
r = subprocess.run([sys.executable, str(ROOT / "run.py"), "bench", "--pool", str(pl)], capture_output=True, text=True, cwd="/")
ok(r.returncode == 2 and "published" in r.stdout, "run.py bench: a published version is not built again (exit 2, said plainly)")
(pl0 / "bench" / bench.REGISTER).unlink()
r = subprocess.run([sys.executable, str(ROOT / "run.py"), "bench", "--pool", str(pl0)], capture_output=True, text=True, cwd="/")
ok(r.returncode == 3 and "to sign: check G3." in r.stdout and "fingerprint" in r.stdout,
   "run.py bench: exit 3 with Flags to sign, and it prints what to type to sign each one")
for name in ("08_Build_benchmarks.cmd", "09_Publish_benchmarks.cmd", "10_Client_pack.cmd", "11_Review_pack.cmd", "12_Sign_a_flag.cmd",
             "13_Withdraw_benchmarks.cmd",
             "05_Snapshot_and_base.cmd"):
    raw = (ROOT / "launchers" / name).read_bytes()
    t = raw.decode("utf-8")
    ok(raw.count(b"\n") == raw.count(b"\r\n") and 'pushd "%~dp0.."' in t and "py run.py " in t and ".ps1" not in t,
       f"{name}: Windows line ends, runs from its own folder with the py launcher")

# ------------------------------------------------------------------------------ a published version and what it stands on
from meritai import base as base_mod  # noqa: E402
try:
    base_mod.build_gated(pl)
    ok(False, "base tables under a published version are not built again")
except Exception as e:  # noqa: BLE001
    ok("withdraw" in str(e), "base tables under a published version are not built again")
pv = tmpdir("meritai_ppoolv_") / "p"
shutil.copytree(pl, pv)
bv = pv / "base" / sid
edit_parquet(bv / "claims.parquet", "SELECT * REPLACE (ultimate_amount / 2 AS ultimate_amount) FROM t")
try:
    position.build(pv, "P005")
    ok(False, "a base table changed under a published version blocks the pack")
except bench.BenchError as e:
    ok("base table" in str(e), "a base table that is not the one the published benchmarks were built on blocks the pack")
TH = control.load("thresholds")
keep_v = TH["version"]
TH["version"] = "TH-9.9"
try:
    position.build(pl, "P005")
    ok(False, "rules changed since the version was published block the pack")
except bench.BenchError as e:
    ok("thresholds" in str(e) and "withdraw" in str(e), "rules changed since the version was published block the pack, naming the file")
finally:
    TH["version"] = keep_v
# withdraw, build and publish again: the old pack no longer passes, a new one does
man5, pd5, _ = pack.build(pl, "P005", prepared_by="Preparer One")
pack.review(pl, "P005", "Reviewer Two", date="2026-07-02")
try:
    bench.withdraw(pl, sid, " ")
    ok(False, "withdrawing a version needs a reason")
except bench.BenchError:
    ok(True, "withdrawing a version needs a reason")
row_w, kept = bench.withdraw(pl, sid, "rule changed", when="2026-08-01T00:00:00Z")
reg_all = bench.read_register(pl, live=False)
ok(row_w["withdrawn"] == "2026-08-01T00:00:00Z" and bench.read_register(pl) == [] and len(reg_all) == 1 and reg_all[0]["reason"] == "rule changed"
   and (kept / "benchmarks.parquet").exists() and not (pl / "bench" / sid).exists(),
   "a withdrawn version stays in the register with its reason and its files are kept; it is no longer the published one")
try:
    pack.review(pl, "P005", "Reviewer Two", date="2026-08-02")
    ok(False, "a pack of a withdrawn version cannot be reviewed")
except bench.BenchError as e:
    ok("not published" in str(e) or "no benchmark version" in str(e), "a pack of a withdrawn version cannot be reviewed")
_, _, runw = bench.build_gated(pl)
bench.build_gated(pl, signoffs=sign_flags([runw], tmpdir("meritai_so_") / "g3b.json", "Lead actuary"))
bench.publish(pl, label="2026Q2 second issue", published="2026-08-03T00:00:00Z")
_, _, g7old = pack.review(pl, "P005", "Reviewer Two", date="2026-08-04")
ok({r.check_id: r.status for r in g7old.results}["G7.1"] == "STOP" and "withdrawn or published again" in
   next(r.message for r in g7old.results if r.check_id == "G7.1"),
   "a pack built on the withdrawn issue is stopped at G7.1 although the same snapshot is published again")
_, _, g7new = pack.build(pl, "P005", prepared_by="Preparer One")
ok({r.check_id: r.status for r in g7new.results}["G7.1"] == "PASS" and len(bench.read_register(pl, live=False)) == 2,
   "a pack built on the new issue ties to it; the register holds both issues")
r = subprocess.run([sys.executable, str(ROOT / "run.py"), "withdraw", "--pool", str(pl), "--snapshot", "S000", "--reason", "x"],
                   capture_output=True, text=True, cwd="/")
ok(r.returncode == 2 and "not published" in r.stdout, "run.py withdraw: a snapshot that is not published is said so (exit 2)")
# a manifest that does not say what the build wrote: the review does not adopt the files as they stand
mfp = pd5 / "pack_manifest.json"
mm = json.loads(mfp.read_text(encoding="utf-8"))
mm.pop("built")
mfp.write_text(json.dumps(mm), encoding="utf-8")
try:
    pack.review(pl, "P005", "Reviewer Two")
    ok(False, "a review never sets what the build wrote")
except bench.BenchError as e:
    ok("build the pack again" in str(e), "a pack whose manifest does not name the built files is not reviewed: it is built again")
from meritai.checks import g7 as g7mod  # noqa: E402
ok(g7mod.NUMBER.findall("from -0.12 to 0.34, A-1 and 5%") == ["-0.12", "0.34", "1", "5%"],
   "the narrative check reads a negative figure with its sign")
done("test_pack")

"""The pool store (SPEC Stream 1 steps 5-6): ingest decisions, the ingest register, replacement, snapshots, views."""
import json
import shutil

from helpers import BASIS, copy_run, done, edit_table, ok, pack, test_keys, tmpdir

from meritai import export, gates, pool

d, truth = pack()
keys = test_keys(truth)
pl = tmpdir("meritai_pool_")
run1, run2 = d / "C01" / "04_Outputs", d / "C02" / "04_Outputs"
T = "2026-01-01T00:00:00Z"


def ing(run, pid, **kw):
    kw.setdefault("approved_by", "Pool Owner (test)")
    return pool.ingest(run, pl, pid, keys, basis=BASIS, ingest_time=T, **kw)


# a gate with a check that is not built cannot pass: without the dev label nothing enters the pool
impl13 = gates.REGISTRY.pop("G1.3") if "G1.3" in gates.built() else None
r = ing(run1, "P001")
gates.REGISTRY["G1.3"] = impl13
ok(r["decision"] == "rejected" and r["gate"].outcome == "INCOMPLETE" and r["reason_codes"] == ["G1.3 (not built)"],
   "a gate with a check that is not built is incomplete -> not loaded")
ok(not (pl / "submissions").exists(), "nothing was written to the pool")
r = ing(run1, "P001", approved_by="")
ok(r["decision"] == "rejected" and r["reason_codes"] == ["APPROVER"], "no approver named -> not loaded")

a1 = ing(run1, "P001")
a2 = ing(run2, "P002")
ok(a1["decision"] == "accepted" and a1["gate"].outcome == "PASS" and a2["decision"] == "accepted"
   and a1["use"] == "full" and pool.read_register(pl)[-1]["use"] == "full",
   "two cedants accepted, gate G1 PASS with every check built, used fully")
dest = pool.submission_path(pl, pool.live(pl)[0])
ok(dest.exists() and "market=UAE/pool_id=P001/valuation=2026-06-30" in dest.as_posix(), "stored under market / pool ID / valuation date")
ok(export.folder_hash(dest)[0] == a1["summary"]["submission_hash"], "the stored files are the files the gate checked")
reports = sorted(x.name for x in (pl / "gate_reports" / a1["folder"]).glob("G1_attempt_*.xlsx"))
ok(reports == ["G1_attempt_0001.xlsx", "G1_attempt_0002.xlsx", "G1_attempt_0003.xlsx"], "one gate report per attempt is kept with the pool")
cleared = (pl / "gate_reports" / a1["folder"] / "G1_attempt_0003.xlsx").read_bytes()
ok(not (pl / "staging" / "P001").exists(), "staging is empty after the load")

# the same submission again
r = ing(run1, "P001")
ok(r["decision"] == "rejected" and "G1.6" in r["reason_codes"], "the same submission again -> rejected (G1.6)")
ok(len(list((pl / "gate_reports" / a1["folder"]).glob("G1_attempt_*.xlsx"))) == 4
   and (pl / "gate_reports" / a1["folder"] / "G1_attempt_0003.xlsx").read_bytes() == cleared,
   "the later attempt has its own report; the one that cleared the submission is untouched")
keep = sorted(p.name for p in pl.iterdir())
r = ing(run1, "..")
ok(r["decision"] == "rejected" and sorted(p.name for p in pl.iterdir()) == keep and (pl / "submissions").exists(),
   "a pool ID that is not one is refused before any folder is touched")
kin = pl / "pool_keys.json"
shutil.copy(keys, kin)
r = pool.ingest(run1, pl, "P001", kin, basis=BASIS, approved_by="x")
kin.unlink()
ok(r["decision"] == "rejected" and "inside the pool folder" in r["reason"], "a key file inside the pool folder is refused")
real = export.export
export.export = lambda *a, **k: (_ for _ in ()).throw(ValueError("Could not convert string '784-1990-1234567-1 A. Person' to INT64"))
r = ing(run1, "P001")
export.export = real
ok(r["decision"] == "rejected" and "784" not in r["reason"] and "Person" not in r["reason"] and "ValueError" in r["reason"]
   and pool.read_register(pl)[-1]["reason_codes"] == "EXPORT", "an unexpected error is one rejected row; its text, which can quote raw data, is withheld")

# same cedant and valuation, other content: Flag, then a signed replacement
run1b = copy_run(d)
edit_table(run1b, "fact_claims", lambda x: x.assign(FOC=x["FOC"].where(x.index != 0, "Accident")))
r = ing(run1b, "P001")
ok(r["decision"] == "rejected" and r["reason_codes"] == ["G1.7 (Flag, not signed)"], "same cedant and valuation -> Flag, not loaded unsigned")
flag = [x for x in r["gate"].results if x.check_id == "G1.7"][0]
so = tmpdir("meritai_so_") / "signoffs.json"
gates.add_signoff(so, "G1.7", r["summary"]["submission_id"], flag.fingerprint(), "A. Owner", "Pool owner", "corrected run")
r = ing(run1b, "P001", signoffs=gates.load_signoffs(so))
ok(r["decision"] == "accepted" and "(signed)" not in r["gate"].outcome, "signed by the pool owner -> loaded")
reg = pool.read_register(pl)
ok(reg[-1]["replaces"] == a1["folder"] and reg[-1]["reason"] == "signed: A. Owner", "the register names what it replaces and who signed")
ok([x["folder"] for x in pool.live(pl) if x["pool_id"] == "P001"] == [r["folder"]], "the replaced submission is no longer live")
ok(pool.submission_path(pl, reg[2]).exists(), "the replaced submission's files stay in the pool folder")

# an earlier valuation of the same cedant stays beside the current one
old = copy_run(d, "C02")
for f in ("run_manifest_premium", "run_manifest_claims"):
    edit_table(old, f, lambda x: x.assign(Value=x["Value"].where(x["Key"] != "valuation_date", "2025-12-31")))
r = ing(old, "P002")
ok(r["decision"] == "accepted", "an earlier valuation of a cedant is accepted beside the later one")

# a run exported under the wrong pool ID: one register row, a reason, no name
n = len(pool.read_register(pl))
r = ing(run1, "P003")
row = pool.read_register(pl)[-1]
ok(r["decision"] == "rejected" and row["reason_codes"] == "EXPORT" and len(pool.read_register(pl)) == n + 1,
   "a refused export is one rejected row in the register")
ok(not any(c["name"] in json.dumps(pool.read_register(pl)) for c in truth["cedants"].values()), "no cedant name anywhere in the register")
ok([x["decision"] for x in pool.read_register(pl)] == ["rejected", "rejected", "accepted", "accepted", "rejected", "rejected",
                                                       "rejected", "rejected", "rejected", "accepted", "accepted", "rejected"],
   "every attempt has its register row, in order")

# snapshots
s1 = pool.snapshot(pl, created=T)
s2 = pool.snapshot(pl, created="2026-02-02T00:00:00Z")
ok(s1["snapshot_id"] == s2["snapshot_id"] and len((pl / "register" / "snapshots.csv").read_text().splitlines()) == 2,
   "the same live submissions give the same snapshot (written once)")
ok(len(s1["submissions"]) == 3 and set(s1["current"]) == {"P001", "P002"} and not s1["incomplete_gate"]
   and {s["use"] for s in s1["submissions"]} == {"full"},
   "snapshot: 3 live submissions, 2 cedants, gate G1 complete, each with its use")
cur2 = next(s for s in s1["submissions"] if s["folder"] == s1["current"]["P002"])
ok(cur2["valuation_date"] == "2026-06-30", "current = the latest valuation of the cedant")
# the pool without one client (Stream 6 step 2): a snapshot of its own, never the pool's latest
sw = pool.snapshot(pl, created="2026-02-03T00:00:00Z", without=["P002"])
ok(sw["snapshot_id"] != s1["snapshot_id"] and set(sw["current"]) == {"P001"} and sw["without"] == ["P002"]
   and all(s["pool_id"] == "P001" for s in sw["submissions"]) and pool.load_snapshot(pl, sw["snapshot_id"])["without"] == ["P002"]
   and pool.load_snapshot(pl)["snapshot_id"] == s1["snapshot_id"] and pool.verify_snapshot(pl, sw) == [],
   "a snapshot without one cedant lists none of its submissions, says so, and is not taken for the latest snapshot of the pool")
for bad_ in (["P009"], ["P001", "P002"]):
    try:
        pool.snapshot(pl, without=bad_)
        ok(False, f"a snapshot without {bad_} is refused")
    except pool.PoolError as e:
        ok("not a cedant" in str(e) or "no live submission" in str(e), f"a snapshot without {bad_} is refused, said plainly")
con = pool.connect(pl, s1)
n_all = con.execute("SELECT count(*) FROM sub_dim_life WHERE pool_id = 'P002'").fetchall()[0][0]
n_cur = con.execute("SELECT count(*) FROM cur_dim_life WHERE pool_id = 'P002'").fetchall()[0][0]
tm = con.execute("SELECT count(*), min(ingest_time) FROM submissions").fetchall()[0]
row = con.execute("SELECT count(*), count(DISTINCT ingest_time), min(pool_id), max(market) FROM cur_fact_claims WHERE pool_id = 'P002'").fetchall()[0]
cols = [c[0] for c in con.execute("DESCRIBE cur_dim_life").fetchall()]
con.close()
ok(row[0] > 0 and row[1] == 1 and row[2] == "P002" and row[3] == "UAE" and "valuation" not in cols and cols.count("pool_id") == 1,
   "every row of the views carries its ingest time; tags come from the files, not from folder names")
ok(n_all == 2 * n_cur and n_cur > 0, "views: every submission (sub_) and the current one per cedant (cur_)")
ok(tm == (3, T), "the ingest time of each submission is in the pool views, not in its files")
ok(pool.load_snapshot(pl)["snapshot_id"] == s1["snapshot_id"] and pool.verify_snapshot(pl, s1) == [], "the snapshot reloads and verifies")

# a snapshot edited by hand, or listing a folder the register never accepted, does not load
sp = pl / "snapshots" / f"{s1['snapshot_id']}.json"
orig = sp.read_text(encoding="utf-8")
for label, text in (("a snapshot changed after it was written does not load", orig.replace('"P002"', '"P009"', 1)),):
    sp.write_text(text, encoding="utf-8")
    try:
        pool.load_snapshot(pl, s1["snapshot_id"])
        ok(False, label)
    except pool.PoolError:
        ok(True, label)
sp.write_text(orig, encoding="utf-8")

# a file changed after ingest is seen
f = pool.submission_path(pl, pool.live(pl)[0]) / "recon_premium.csv"
f.write_text(f.read_text(encoding="utf-8") + "X,Y,1.0\n", encoding="utf-8")
ok(len(pool.verify_snapshot(pl, s1)) == 1, "a submission file changed after the snapshot is detected")
try:
    pool.snapshot(pl)
    ok(False, "no new snapshot over changed files")
except pool.PoolError:
    ok(True, "no new snapshot over changed files")

# D-2: a run with 85% to 95% of its claims linked enters as restricted, and the tag travels with it
pl4 = tmpdir("meritai_pool_")
run4 = copy_run(d, "C03")


def _linked(x, rate):
    n, s = x["claim_lines_in"].astype(float), x["payer_share_in"].astype(float)
    return x.assign(matched_lines=(n * rate).round().map(repr), out_of_cover_lines="0.0",
                    unmatched_lines=(n - (n * rate).round()).map(repr), matched_share=(s * rate).round(2).map(repr))


edit_table(run4, "recon_claims", lambda x: _linked(x, 0.90))
ok(pool.ingest(run1, pl4, "P001", keys, basis=BASIS, approved_by="t", ingest_time=T)["use"] == "full", "a run at 98% is loaded for full use")
r = pool.ingest(run4, pl4, "P003", keys, basis=BASIS, approved_by="t", ingest_time=T)
g13 = [x for x in r["gate"].results if x.check_id == "G1.3"][0]
ok(r["decision"] == "accepted" and r["use"] == "restricted" and r["gate"].outcome == "PASS" and g13.status == "INFO",
   "a run at 90% is loaded as restricted: an Info at G1.3, never a Flag to sign")
s4 = pool.snapshot(pl4, created=T)
ok({s["pool_id"]: s["use"] for s in s4["submissions"]} == {"P001": "full", "P003": "restricted"}, "the snapshot carries each submission's use")
con = pool.connect(pl4, s4)
got = dict(con.execute("SELECT pool_id, data_use FROM submissions").fetchall())
con.close()
ok(got == {"P001": "full", "P003": "restricted"}, "the pool views carry it too (submissions.data_use)")
edit_table(run4, "recon_claims", lambda x: _linked(x, 0.80))
edit_table(run4, "fact_claims", lambda x: x.assign(FOC=x["FOC"].where(x.index != 0, "Accident")))
r = pool.ingest(run4, pl4, "P003", keys, basis=BASIS, approved_by="t", ingest_time=T)
ok(r["decision"] == "rejected" and "G1.3" in r["reason_codes"] and pool.read_register(pl4)[-1]["use"] == "",
   "the same cedant at 80% is rejected at G1.3 and carries no use")

# a register begun by an earlier release (no use column) is carried over, its rows kept
reg4 = pl4 / "register" / "ingest_register.csv"
rows = pool.read_register(pl4)
old_cols = [c for c in pool.REGISTER_COLS if c != "use"]
with open(reg4, "w", newline="", encoding="utf-8") as f:
    import csv
    w = csv.DictWriter(f, fieldnames=old_cols, lineterminator="\n")
    w.writeheader()
    w.writerows({c: x[c] for c in old_cols} for x in rows)
r = pool.ingest(run2, pl4, "P002", keys, basis=BASIS, approved_by="t", ingest_time=T)
now = pool.read_register(pl4)
ok(r["decision"] == "accepted" and len(now) == len(rows) + 1 and [x["folder"] for x in now[:-1]] == [x["folder"] for x in rows]
   and [x["use"] for x in now] == ["", "", "", "full"], "a register without the use column gains it; earlier rows are kept, their use empty")
s5 = pool.snapshot(pl4, created=T)
ok("use" not in s5["submissions"][0] and s5["submissions"][1]["use"] == "full" and not reg4.with_name(reg4.name + ".new").exists(),
   "a submission loaded before G1.3 existed has no use recorded; the carried-over register left no working file")
con = pool.connect(pl4, s5)
got = con.execute("SELECT DISTINCT pool_id, data_use FROM cur_dim_life ORDER BY 1").fetchall()
con.close()
ok(got == [("P001", ""), ("P002", "full"), ("P003", "")], "every row of the views carries its submission's use ('' = never banded)")
# a snapshot of submissions that carry no use is the snapshot an earlier release wrote: same ID
body = {"submissions": [{k: v for k, v in s.items() if k != "use"} for s in s1["submissions"]], "current": s1["current"]}
ok(all(s["use"] == "full" for s in s1["submissions"]) and "S" + __import__("hashlib").sha256(
    json.dumps(body, sort_keys=True).encode("utf-8")).hexdigest()[:12] != s1["snapshot_id"],
   "the use is part of what a snapshot fixes: a different use is a different snapshot")

# a register this release cannot write to (a later release's columns): refused before anything is touched
pl5 = tmpdir("meritai_pool_")
ok(pool.ingest(run1, pl5, "P001", keys, basis=BASIS, approved_by="t", ingest_time=T)["decision"] == "accepted", "a pool to refuse on")
reg5 = pl5 / "register" / "ingest_register.csv"
text5 = reg5.read_text(encoding="utf-8")
reg5.write_text(text5.replace("meritai_version,use", "meritai_version,use,later_column").replace("\n", ",\n").replace(",\n", "\n", 1)
                .replace("later_column,", "later_column"), encoding="utf-8")
kept5 = reg5.read_bytes()
tree5 = sorted(p.relative_to(pl5).as_posix() for p in pl5.rglob("*") if "staging" not in p.parts)
try:
    pool.ingest(run2, pl5, "P002", keys, basis=BASIS, approved_by="t", ingest_time=T)
    ok(False, "a register with columns of a later release is refused")
except pool.PoolError as e:
    ok("later Merit AI release" in str(e), "a register with columns of a later release is refused, said plainly")
ok(reg5.read_bytes() == kept5 and sorted(p.relative_to(pl5).as_posix() for p in pl5.rglob("*") if "staging" not in p.parts) == tree5,
   "and nothing was moved into the pool or written to the register")
done("test_pool")

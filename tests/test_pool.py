"""The pool store (SPEC Stream 1 steps 5-6): ingest decisions, the ingest register, replacement, snapshots, views."""
import json

from helpers import BASIS, copy_run, done, edit_csv, ok, pack, test_keys, tmpdir

from meritai import export, gates, pool

d, truth = pack()
keys = test_keys(truth)
pl = tmpdir("meritai_pool_")
run1, run2 = d / "C01" / "04_Outputs", d / "C02" / "04_Outputs"
T = "2026-01-01T00:00:00Z"


def ing(run, pid, **kw):
    kw.setdefault("approved_by", "Pool Owner (test)")
    kw.setdefault("allow_incomplete", True)
    return pool.ingest(run, pl, pid, keys, basis=BASIS, ingest_time=T, **kw)


# G1 cannot pass while G1.3 is not built: without the dev label nothing enters the pool
r = ing(run1, "P001", allow_incomplete=False)
ok(r["decision"] == "rejected" and r["gate"].outcome == "INCOMPLETE" and r["reason_codes"] == ["G1.3 (not built)"],
   "gate G1 incomplete (G1.3 not built) -> not loaded")
ok(not (pl / "submissions").exists(), "nothing was written to the pool")
r = ing(run1, "P001", approved_by="")
ok(r["decision"] == "rejected" and r["reason_codes"] == ["APPROVER"], "no approver named -> not loaded")

a1 = ing(run1, "P001")
a2 = ing(run2, "P002")
ok(a1["decision"] == "accepted" and a1["gate"].outcome == "PASS (incomplete)" and a2["decision"] == "accepted",
   "two cedants accepted, labelled incomplete")
dest = pool.submission_path(pl, pool.live(pl)[0])
ok(dest.exists() and "market=UAE/pool_id=P001/valuation=2026-06-30" in dest.as_posix(), "stored under market / pool ID / valuation date")
ok(export.folder_hash(dest)[0] == a1["summary"]["submission_hash"], "the stored files are the files the gate checked")
ok((pl / "gate_reports" / a1["folder"] / "G1.xlsx").exists(), "the gate report is kept with the pool")
ok(not (pl / "staging" / "P001").exists(), "staging is empty after the load")

# the same submission again
r = ing(run1, "P001")
ok(r["decision"] == "rejected" and "G1.6" in r["reason_codes"], "the same submission again -> rejected (G1.6)")

# same cedant and valuation, other content: Flag, then a signed replacement
run1b = copy_run(d)
edit_csv(run1b, "fact_claims", lambda x: x.assign(FOC=x["FOC"].where(x.index != 0, "Accident")))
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
    edit_csv(old, f, lambda x: x.assign(Value=x["Value"].where(x["Key"] != "valuation_date", "2025-12-31")))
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
                                                       "accepted", "accepted", "rejected"], "every attempt has its register row, in order")

# snapshots
s1 = pool.snapshot(pl, created=T)
s2 = pool.snapshot(pl, created="2026-02-02T00:00:00Z")
ok(s1["snapshot_id"] == s2["snapshot_id"] and len((pl / "register" / "snapshots.csv").read_text().splitlines()) == 2,
   "the same live submissions give the same snapshot (written once)")
ok(len(s1["submissions"]) == 3 and set(s1["current"]) == {"P001", "P002"} and s1["incomplete_gate"],
   "snapshot: 3 live submissions, 2 cedants, labelled incomplete")
cur2 = next(s for s in s1["submissions"] if s["folder"] == s1["current"]["P002"])
ok(cur2["valuation_date"] == "2026-06-30", "current = the latest valuation of the cedant")
con = pool.connect(pl, s1)
n_all = con.execute("SELECT count(*) FROM sub_dim_life WHERE pool_id = 'P002'").fetchall()[0][0]
n_cur = con.execute("SELECT count(*) FROM cur_dim_life WHERE pool_id = 'P002'").fetchall()[0][0]
tm = con.execute("SELECT count(*), min(ingest_time) FROM submissions").fetchall()[0]
con.close()
ok(n_all == 2 * n_cur and n_cur > 0, "views: every submission (sub_) and the current one per cedant (cur_)")
ok(tm == (3, T), "the ingest time of each submission is in the pool views, not in its files")
ok(pool.load_snapshot(pl)["snapshot_id"] == s1["snapshot_id"] and pool.verify_snapshot(pl, s1) == [], "the snapshot reloads and verifies")

# a file changed after ingest is seen
f = pool.submission_path(pl, pool.live(pl)[0]) / "recon_premium.csv"
f.write_text(f.read_text(encoding="utf-8") + "X,Y,1.0\n", encoding="utf-8")
ok(len(pool.verify_snapshot(pl, s1)) == 1, "a submission file changed after the snapshot is detected")
try:
    pool.snapshot(pl)
    ok(False, "no new snapshot over changed files")
except pool.PoolError:
    ok(True, "no new snapshot over changed files")
done("test_pool")

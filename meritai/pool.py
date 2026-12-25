"""The pool store (SPEC Stream 1 steps 5-6): load accepted submissions, the ingest register, snapshots, views.

Layout of a pool folder (never committed; on the GC laptop it holds real, anonymised data):
  submissions/market=<M>/pool_id=<P>/valuation=<date>/<submission id>_<hash8>/   the submission's files, unchanged
  register/ingest_register.csv     one row per ingest attempt: accepted or rejected, reason codes, who approved, and
                                   for an accepted one its use: full or restricted (D-2, check G1.3)
  register/snapshots.csv           when each snapshot was first written
  gate_reports/<submission id>_<hash8>/   the G1 report that cleared (or stopped) the submission
  snapshots/<snapshot id>.json     immutable list of the live submissions with their file hashes
  base/<snapshot id>/              Stream 2's analysis base tables and reports (meritai/base.py)
  staging/                         the export being checked; emptied at every ingest

A submission enters only through ingest(): export -> gate G1 -> load. A submission is live while no later accepted
submission replaces it (same cedant and valuation, G1.7 signed). A snapshot is content-addressed: the same live
submissions always give the same snapshot ID.
"""
import csv
import datetime as dt
import hashlib
import json
import os
import re
import shutil
from pathlib import Path


from . import VERSION
from . import contract as K
from . import control, export, gates

REGISTER_COLS = ["ingest_time", "submission_id", "submission_hash", "pool_id", "market", "valuation_date",
                 "contract_version", "gate_outcome", "decision", "reason_codes", "reason", "approved_by", "replaces",
                 "folder", "meritai_version", "use"]
SNAP_COLS = ["created", "snapshot_id", "submissions", "cedants"]
TABLES = list(export.MAIN)


class PoolError(Exception):
    pass


def _register_path(pool_dir):
    return Path(pool_dir) / "register" / "ingest_register.csv"


def read_register(pool_dir):
    p = _register_path(pool_dir)
    if not p.exists():
        return []
    with open(p, newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


def _append(path, cols, row):
    path.parent.mkdir(parents=True, exist_ok=True)
    _carry_over(path, cols)
    new = not path.exists()
    with open(path, "a", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=cols, lineterminator="\n")
        if new:
            w.writeheader()
        w.writerow({c: row.get(c, "") for c in cols})


def _carry_over(path, cols):
    """A register begun by an earlier release: its rows are kept and the columns added since are empty. The new file is
    written beside the old one and put in its place in one step, so a failure half-way leaves the old one whole.
    Raises PoolError for a register of a later release (columns this one does not know)."""
    if not path.exists():
        return
    with open(path, newline="", encoding="utf-8") as f:
        had = next(csv.reader(f), [])
    if had == cols:
        return
    if not set(had) <= set(cols):
        raise PoolError(f"{path.name} carries columns this release does not know: it was written by a later Merit AI "
                        f"release. Nothing was changed")
    with open(path, newline="", encoding="utf-8") as f:
        rows = list(csv.DictReader(f))
    tmp = path.with_name(path.name + ".new")
    with open(tmp, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=cols, lineterminator="\n")
        w.writeheader()
        w.writerows({c: r.get(c, "") for c in cols} for r in rows)
    os.replace(tmp, path)


def accepted(pool_dir):
    return [r for r in read_register(pool_dir) if r["decision"] == "accepted"]


def live(pool_dir):
    """Accepted submissions no later accepted submission replaced."""
    acc = accepted(pool_dir)
    gone = {x for r in acc for x in r["replaces"].split(";") if x}
    return [r for r in acc if r["folder"] not in gone]


def _now(ingest_time=None):
    return ingest_time or dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def check(run_dir, pool_dir, pool_id, keys_path, basis=None, signoffs=None, allow_incomplete=False):
    """Export a run to the pool's staging folder and run gate G1 on it. Nothing is loaded.
    Returns (summary or None, GateRun or None, reason): reason is set when the export itself refused the run."""
    pool_dir = Path(pool_dir)
    if not re.fullmatch(r"P[0-9]{3,}", str(pool_id)):
        return None, None, "a pool ID is P followed by three or more digits"
    if pool_dir.resolve() in Path(keys_path).resolve().parents:
        return None, None, "the key file sits inside the pool folder; keep it outside the pool and the repository"
    stage = pool_dir / "staging" / pool_id
    if stage.exists():
        shutil.rmtree(stage)
    try:
        summary = export.export(run_dir, stage, pool_id, keys_path, basis)
    except (export.ExportError, export.K.ReadError, export.K.ContractError) as e:
        why = str(e)                                  # these messages are written here and carry no value of the run
    except Exception as e:                            # anything else may quote raw content: only its kind is kept
        why = f"the export could not finish ({type(e).__name__}); detail withheld because error messages can " \
              f"contain raw file content"
    else:
        why = None
    if why is not None:
        if stage.exists():
            shutil.rmtree(stage)
        return None, None, why
    ctx = {"run_dir": Path(run_dir), "submission_dir": stage, "pool_dir": pool_dir, "submission": summary,
           "allowed_columns": export.allowed_columns(stage)}
    g = gates.run_gate("G1", ctx, summary["submission_id"], signoffs=signoffs or [], allow_incomplete=allow_incomplete)
    return summary, g, ""


def ingest(run_dir, pool_dir, pool_id, keys_path, basis=None, approved_by="", signoffs=None, allow_incomplete=False,
           ingest_time=None):
    """Export, gate G1, and load the submission if the gate passes. Always writes one ingest-register row.
    Returns {decision, gate, summary, reason_codes, reason, folder}."""
    pool_dir = Path(pool_dir)
    when = _now(ingest_time)
    _carry_over(_register_path(pool_dir), REGISTER_COLS)      # before the gate: a register this release cannot write to
    summary, g, why = check(run_dir, pool_dir, pool_id, keys_path, basis, signoffs, allow_incomplete)
    row = {"ingest_time": when, "pool_id": pool_id, "market": control.load("pool")["market"]["value"],
           "approved_by": approved_by, "meritai_version": VERSION}
    if summary is None:
        row.update({"decision": "rejected", "reason_codes": "EXPORT", "reason": why, "gate_outcome": "not run"})
        _append(_register_path(pool_dir), REGISTER_COLS, row)
        return {"decision": "rejected", "gate": None, "summary": None, "reason_codes": ["EXPORT"], "reason": why,
                "folder": ""}
    folder = f"{summary['submission_id']}_{summary['submission_hash'][:8]}"
    stage = Path(summary["dir"])
    attempt = len(read_register(pool_dir)) + 1        # one report per attempt: a later attempt never overwrites it
    gates.write_report([g], pool_dir / "gate_reports" / folder, f"G1_attempt_{attempt:04d}")
    ok = g.outcome == "PASS" or (allow_incomplete and g.outcome == "PASS (incomplete)")
    stops = [r.check_id for r in g.results if r.status == "STOP"]
    flags = [r.check_id for r in g.results if r.status == "FLAG" and not r.signed]
    pending = [r.check_id for r in g.results if r.status == "NOT_BUILT"]
    codes = stops + [f"{c} (Flag, not signed)" for c in flags]
    if not ok and not codes:
        codes = [f"{c} (not built)" for c in pending]
    row.update({"submission_id": summary["submission_id"], "submission_hash": summary["submission_hash"],
                "valuation_date": summary["valuation_date"], "contract_version": summary["contract_version"],
                "gate_outcome": g.outcome, "folder": folder})
    if not ok:
        row.update({"decision": "rejected", "reason_codes": ";".join(codes),
                    "reason": "gate G1 did not pass; see the gate report"})
        _append(_register_path(pool_dir), REGISTER_COLS, row)
        shutil.rmtree(stage)
        return {"decision": "rejected", "gate": g, "summary": summary, "reason_codes": codes, "reason": row["reason"],
                "folder": folder}
    if not str(approved_by).strip():
        row.update({"decision": "rejected", "reason_codes": "APPROVER", "reason": "no approver named"})
        _append(_register_path(pool_dir), REGISTER_COLS, row)
        shutil.rmtree(stage)
        return {"decision": "rejected", "gate": g, "summary": summary, "reason_codes": ["APPROVER"],
                "reason": row["reason"], "folder": folder}
    replaced = [r["folder"] for r in live(pool_dir)
                if r["pool_id"] == pool_id and r["valuation_date"] == summary["valuation_date"]]
    dest = (pool_dir / "submissions" / f"market={summary['market']}" / f"pool_id={pool_id}"
            / f"valuation={summary['valuation_date']}" / folder)
    if dest.exists():
        raise PoolError(f"{folder} is already in the pool folder")
    dest.parent.mkdir(parents=True, exist_ok=True)
    shutil.move(str(stage), str(dest))
    signed = sorted({r.signed["signer"] for r in g.results if r.signed})
    from .checks import g1
    use = g1.submission_use(g.results)                # D-2: 'restricted' = level benchmarks only (G1.3)
    row.update({"decision": "accepted", "use": use, "reason_codes": ";".join(f"{c} (not built)" for c in pending),
                "reason": "signed: " + ", ".join(signed) if signed else "", "replaces": ";".join(replaced)})
    _append(_register_path(pool_dir), REGISTER_COLS, row)
    return {"decision": "accepted", "gate": g, "summary": summary, "reason_codes": [], "reason": "", "folder": folder,
            "use": use}


def submission_path(pool_dir, row):
    return (Path(pool_dir) / "submissions" / f"market={row['market']}" / f"pool_id={row['pool_id']}"
            / f"valuation={row['valuation_date']}" / row["folder"])


# ---------------------------------------------------------------------------------------------------- snapshots
def snapshot(pool_dir, created=None, without=()):
    """Write (or find) the snapshot of the pool's live submissions. Returns the snapshot dict.
    without: pool IDs left out of it. Such a snapshot is the pool without a client (SPEC Stream 6 step 2: the prior
    of a client is built without the client's own data); it is never taken as the pool's latest snapshot."""
    pool_dir = Path(pool_dir)
    without = sorted({str(p).strip() for p in without if str(p).strip()})
    known = {r["pool_id"] for r in live(pool_dir)}
    if [p for p in without if p not in known]:
        raise PoolError(f"{', '.join(p for p in without if p not in known)}: not a cedant with a live submission in this pool")
    subs = []
    for r in sorted(live(pool_dir), key=lambda x: (x["pool_id"], x["valuation_date"], x["folder"])):
        if r["pool_id"] in without:
            continue
        path = submission_path(pool_dir, r)
        h, files = export.folder_hash(path)
        if h != r["submission_hash"]:
            raise PoolError(f"{r['folder']}: files changed since ingest (hash differs from the register)")
        subs.append({"submission_id": r["submission_id"], "folder": r["folder"], "pool_id": r["pool_id"],
                     "market": r["market"], "valuation_date": r["valuation_date"], "hash": h, "files": files,
                     "gate_outcome": r["gate_outcome"], "contract_version": r["contract_version"],
                     "path": path.relative_to(pool_dir).as_posix()})
        if r.get("use"):              # absent for a submission loaded before 0.3.0: its snapshot ID stays what it was
            subs[-1]["use"] = r["use"]
    if not subs:
        raise PoolError("the pool holds no live submission")
    current = {}
    for s in subs:
        if s["pool_id"] not in current or s["valuation_date"] > current[s["pool_id"]][0]:
            current[s["pool_id"]] = (s["valuation_date"], s["folder"])
    body = {"submissions": subs, "current": {k: v[1] for k, v in sorted(current.items())}}
    sid = "S" + hashlib.sha256(json.dumps(body, sort_keys=True).encode("utf-8")).hexdigest()[:12]
    snap = {"snapshot_id": sid, "incomplete_gate": any(s["gate_outcome"] != "PASS" for s in subs), **body}
    if without:
        snap["without"] = without
    p = pool_dir / "snapshots" / f"{sid}.json"
    if not p.exists():
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(snap, indent=1, sort_keys=True) + "\n", encoding="utf-8", newline="\n")
        _append(pool_dir / "register" / "snapshots.csv", SNAP_COLS,
                {"created": _now(created), "snapshot_id": sid, "submissions": len(subs), "cedants": len(current)})
    return snap


def load_snapshot(pool_dir, snapshot_id=None):
    d = Path(pool_dir) / "snapshots"
    if snapshot_id is None:
        p = Path(pool_dir) / "register" / "snapshots.csv"
        if not p.exists():
            raise PoolError("the pool has no snapshot yet")
        with open(p, newline="", encoding="utf-8") as f:
            ids = [r["snapshot_id"] for r in csv.DictReader(f)]
        for i in reversed(ids):               # the latest snapshot of the whole pool: one taken without a client is skipped
            q = d / f"{i}.json"
            if not q.exists() or not json.loads(q.read_text(encoding="utf-8")).get("without"):
                snapshot_id = i
                break
        if snapshot_id is None:
            raise PoolError("the pool has no snapshot of all its cedants yet")
    p = d / f"{snapshot_id}.json"
    if not p.exists():
        raise PoolError(f"snapshot {snapshot_id} not found")
    snap = json.loads(p.read_text(encoding="utf-8"))
    body = {"submissions": snap.get("submissions"), "current": snap.get("current")}
    if snap.get("snapshot_id") != "S" + hashlib.sha256(json.dumps(body, sort_keys=True).encode("utf-8")).hexdigest()[:12] \
            or snap["snapshot_id"] != snapshot_id:
        raise PoolError(f"snapshot {snapshot_id} was changed after it was written (its ID no longer matches its content)")
    ok = {(r["folder"], r["submission_hash"]) for r in accepted(pool_dir)}
    if any((s["folder"], s["hash"]) not in ok for s in snap["submissions"]):
        raise PoolError(f"snapshot {snapshot_id} lists a submission the ingest register did not accept")
    return snap


def verify_snapshot(pool_dir, snap):
    """Folders of the snapshot whose files no longer match it (empty = intact)."""
    bad = []
    for s in snap["submissions"]:
        path = Path(pool_dir) / s["path"]
        if not path.exists() or export.folder_hash(path)[0] != s["hash"]:
            bad.append(s["folder"])
    return bad


def connect(pool_dir, snap, con=None, exclude=()):
    """DuckDB views over a snapshot: sub_<table> (every submission of the snapshot) and cur_<table> (the latest
    valuation of each cedant, without the cedants in exclude), each row with its submission's ingest time and
    data_use, and the table submissions. data_use = 'full' or 'restricted' (D-2: a restricted submission feeds level
    benchmarks only), or '' for a submission loaded before 0.3.0, which G1.3 never banded.
    The row tags come from the files; the folder names are not read as columns."""
    con = K.one_thread(con) if con is not None else K.connect()
    cur = {f for p, f in snap["current"].items() if p not in set(exclude)}
    times = {r["folder"]: r["ingest_time"] for r in accepted(pool_dir)}
    con.execute("CREATE OR REPLACE TEMP TABLE submissions (submission_id VARCHAR, folder VARCHAR, pool_id VARCHAR, "
                "market VARCHAR, valuation_date DATE, hash VARCHAR, gate_outcome VARCHAR, ingest_time VARCHAR, "
                "is_current BOOLEAN, data_use VARCHAR)")
    for s in snap["submissions"]:
        con.execute("INSERT INTO submissions VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    [s["submission_id"], s["folder"], s["pool_id"], s["market"], s["valuation_date"], s["hash"],
                     s["gate_outcome"], times.get(s["folder"], ""), s["folder"] in cur, s.get("use", "")])
    for t in TABLES:
        for view, pick in (("sub", snap["submissions"]), ("cur", [s for s in snap["submissions"] if s["folder"] in cur])):
            files = ", ".join("'" + str(Path(pool_dir) / s["path"] / f"{t}.parquet").replace("'", "''") + "'" for s in pick)
            if not pick:
                raise PoolError("no submission left to read")
            con.execute(f"CREATE OR REPLACE TEMP VIEW {view}_{t} AS SELECT p.*, s.ingest_time, s.data_use FROM read_parquet([{files}], "
                        f"union_by_name = true, hive_partitioning = false) p "
                        f"LEFT JOIN (SELECT DISTINCT submission_id, ingest_time, data_use FROM submissions) s USING (submission_id)")
    return con

"""The quarterly publication window (D-10; rule: control/models.json 'monitoring.publication').

window() compares the latest snapshot of the whole pool with the snapshot of the published benchmark version and
records whether the quarter gets a new version or carries the published one forward. It publishes nothing: publishing
stays the benchmark step, behind gate G3, which asks held() whether the window allows it. The record is
<pool>/register/publication_windows.csv."""
import datetime as dt
import json
from pathlib import Path

from . import bench, control, modeldata, models, pool
from . import contract as K
from .glm import sig

WINDOW_COLS = ["decided", "quarter", "as_of", "snapshot_id", "published_snapshot", "ly_published", "ly_new", "exposure_added",
               "valuations_moved", "cedants_left", "decision", "label", "reason", "decided_by"]
NEW, CARRIED = "new version", "carried forward"


class RefreshError(Exception):
    pass


def quarter_of(as_of):
    d = dt.date.fromisoformat(str(as_of))
    return f"{d.year}Q{(d.month - 1) // 3 + 1}"


def _texts():
    return modeldata.spec("monitoring")["publication"]["texts"]


def _life_years(pool_dir, snapshot_id):
    """Life-years of a snapshot's exposure table, which is held to what a model step holds it to (models._base)."""
    try:
        _snap, base, _man = models._base(pool_dir, snapshot_id)
    except (models.ModelError, pool.PoolError) as e:
        raise RefreshError(f"snapshot {snapshot_id}: {e}") from None
    f = base / "exposure.parquet"
    ly = bench.cfg()["experience"]["ly"]
    con = K.connect()
    try:
        src = str(f).replace("'", "''")
        return float(K.one_row(con.execute(f"SELECT coalesce(sum({ly}), 0) FROM read_parquet('{src}')"))[0])
    finally:
        con.close()


def _valuations(snap):
    cur = set(snap["current"].values())
    return {s["pool_id"]: s["valuation_date"] for s in snap["submissions"] if s["folder"] in cur}


def windows(pool_dir):
    """Rows of the register of publication windows."""
    import csv
    p = Path(pool_dir) / "register" / "publication_windows.csv"
    if not p.exists():
        return []
    with open(p, newline="", encoding="utf-8") as f:
        return [dict(r) for r in csv.DictReader(f)]


def window(pool_dir, decided_by, as_of=None, snapshot_id=None, when=None):
    """Record the decision of one publication window. Returns the row written."""
    pool_dir = Path(pool_dir)
    C = control.load("thresholds")["cadence"]
    t = _texts()
    pct = lambda v: f"{v:.1%}"
    lim = f"{C['publish_if_exposure_added_min']:.0%}"
    who = " ".join(str(decided_by).split())
    if not who:
        raise RefreshError("a publication window names the person who records it")
    try:
        as_of = dt.date.fromisoformat(str(as_of).strip()).isoformat() if str(as_of or "").strip() else dt.date.today().isoformat()
    except ValueError:
        raise RefreshError("the as-of date is written as YYYY-MM-DD") from None
    try:
        snap = pool.load_snapshot(pool_dir, snapshot_id)
    except pool.PoolError as e:
        raise RefreshError(str(e)) from None
    if snap.get("without"):
        raise RefreshError(f"snapshot {snap['snapshot_id']} was taken without {', '.join(snap['without'])}: benchmarks are "
                           f"published from a snapshot of the whole pool")
    sid, q = snap["snapshot_id"], quarter_of(as_of)
    ly_new = _life_years(pool_dir, sid)
    row = {"decided": when or dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"), "quarter": q, "as_of": as_of,
           "snapshot_id": sid, "ly_new": sig(ly_new), "decided_by": who, "label": q}
    live = bench.read_register(pool_dir)
    if not live:
        row.update({"decision": NEW, "reason": t["none_published"]})
    else:
        pub = live[-1]["snapshot_id"]
        try:
            old = pool.load_snapshot(pool_dir, pub)
        except pool.PoolError as e:
            raise RefreshError(str(e)) from None
        ly_old = _life_years(pool_dir, pub)
        added = (ly_new - ly_old) / ly_old if ly_old > 0 else None
        v0, v1 = _valuations(old), _valuations(snap)
        moved = sorted(p for p in v1 if p in v0 and v1[p] > v0[p])
        left = sorted(p for p in v0 if p not in v1)
        row.update({"published_snapshot": pub, "ly_published": sig(ly_old), "exposure_added": "" if added is None else round(added, 6),
                    "valuations_moved": " ".join(moved), "cedants_left": " ".join(left)})
        why = []
        if added is None or added >= C["publish_if_exposure_added_min"]:
            why.append(t["added"].format(added=pct(added), limit=lim) if added is not None else t["no_ly"])
        if moved and C["publish_if_valuation_moves"]:
            why.append(t["moved"].format(n=len(moved), cedants=", ".join(moved)))
        if left:
            why.append(t["left"].format(n=len(left), cedants=", ".join(left)))
        if pub == sid:
            row.update({"decision": CARRIED, "label": live[-1].get("label") or q, "reason": t["same_snapshot"]})
        elif (live[-1].get("label") or "") == q:           # one version per quarter
            row.update({"decision": CARRIED, "label": q, "reason": t["quarter_done"].format(quarter=q, published=pub)})
        elif why:
            row.update({"decision": NEW, "reason": "; ".join(why)})
        else:
            row.update({"decision": CARRIED, "label": live[-1].get("label") or q,
                        "reason": t["carried"].format(added=pct(added), limit=lim)})
    pool._append(pool_dir / "register" / "publication_windows.csv", WINDOW_COLS, row)
    return {c: row.get(c, "") for c in WINDOW_COLS}


def held(pool_dir, snapshot_id, label=""):
    """Why the benchmarks of a snapshot may not be published yet under D-10 ('' when they may), and the label the window
    gave ('' for a first version): control 'publication.rule'. Returns (reason, label)."""
    t = _texts()
    live = bench.read_register(pool_dir)
    if not live:
        return "", ""
    pub = live[-1]["snapshot_id"]
    rows = [w for w in windows(pool_dir) if w["snapshot_id"] == snapshot_id]
    if not rows:
        return t["hold_no_window"].format(published=pub, snapshot=snapshot_id), ""
    last = rows[-1]
    if last["decision"] != NEW:
        return t["hold_carried"].format(quarter=last["quarter"], reason=last["reason"]), ""
    if (last.get("published_snapshot") or "") != pub:
        return t["hold_stale"].format(snapshot=snapshot_id, then=last.get("published_snapshot") or "none", published=pub), ""
    if " ".join(str(label).split()) not in ("", last["label"]):
        return t["hold_label"].format(label=last["label"]), ""
    return "", last["label"]


def words(row):
    """The decision in one sentence (rule text: control models.json monitoring.publication)."""
    S = modeldata.spec("monitoring")["publication"]
    if row["decision"] == NEW:
        return S["texts"]["new"].format(quarter=row["quarter"], snapshot=row["snapshot_id"], label=row["label"],
                                        reason=row["reason"]) + " " + S["rule"]
    return S["texts"]["forward"].format(quarter=row["quarter"], published=row["published_snapshot"], reason=row["reason"]) \
        + " " + S["rule"]

"""Monitoring after release (SPEC Stream 5 steps 7 and 8, 'Monitoring triggers (after release)', D-10).
Rules: control/models.json 'monitoring'; limits: control/thresholds.json 'monitoring' and 'cadence'.

run() reads
  - the champion: M1, M2 and M3 as released on a snapshot of the whole pool, and the base tables they were fitted on;
  - the base tables of the new snapshot;
  - a challenger, when M1, M2 and M3 are fitted on a later snapshot of the whole pool,
and writes to <pool>/monitoring/<new snapshot>/:
  monitor_ae.csv          actual / expected by market segment and calendar quarter, on what the champion has not seen
  monitor_psi.csv         population stability index of each factor of M2, with the shares by level
  monitor_trend.csv       realised against projected trend
  monitor_cedants.csv     life-years of the new snapshot by cedant, and whether the champion knew the cedant
  monitor_triggers.csv    one row per trigger and subject: reading, limit, status, action
  monitor_notes.csv       what the readings leave out (a benefit group the champion does not hold, life-years on a level
                          M2 does not know, claims with no exposure row), with its size
  champion_challenger.csv champion and challenger on the cedant-months neither has seen (empty without a challenger)
  monitoring.md           the same in plain words
  monitor_manifest.json   snapshots, model versions, limits, rules in use, file hashes
and appends to <pool>/monitoring/: log.csv (every trigger reading), tickets.csv (one review ticket per breach),
champion_challenger_log.csv (one line per segment and cycle).

Nothing of a model is changed here and nothing is fitted: monitoring only reads."""
import csv
import datetime as dt
import json
import math
from pathlib import Path

from . import VERSION, bench, client, control, export, m3, modeldata, models, pool
from . import contract as K
from .glm import sig

MANIFEST = "monitor_manifest.json"
SEG = ["market", "segment"]
TABLES = {
    "monitor_ae": SEG + ["quarter", "months", "cedants", "ly", "immature_share", "actual", "expected", "ae", "z", "status"],
    "monitor_psi": SEG + ["factor", "level", "fitted_share", "new_share", "psi", "status"],
    "monitor_trend": SEG + ["group", "base_from", "base_to", "new_from", "new_to", "new_months", "years_between", "base_ae",
                            "new_ae", "projected_pa", "gap_pts", "chance_pts", "z_base", "z_new", "status"],
    "monitor_cedants": ["pool_id", "known_to_champion", "ly", "share"],
    "monitor_triggers": ["trigger", "market", "segment", "subject", "reading", "limit", "status", "action", "models", "note"],
    "monitor_notes": SEG + ["kind", "subject", "value", "note"],
    "champion_challenger": SEG + ["months", "cedants", "ly", "actual", "champion_expected", "challenger_expected", "champion_ae",
                                  "challenger_ae", "champion_error", "challenger_error", "closer", "z", "counts", "why_not"],
}
TAIL = ["snapshot_id", "champion_snapshot", "as_of"]
ALL_LEVELS = "All levels"
ALL = m3.ALL
LOG_COLS = ["when", "as_of", "snapshot_id", "champion_snapshot", "trigger", "market", "segment", "subject", "reading", "limit",
            "status", "ticket"]
TICKET_COLS = ["ticket", "opened", "as_of", "snapshot_id", "champion_snapshot", "models", "trigger", "market", "segment",
               "subject", "reading", "limit", "action", "status", "closed", "closed_by", "resolution"]
CC_COLS = ["when", "as_of", "snapshot_id", "champion_snapshot", "challenger_snapshot"] + TABLES["champion_challenger"] \
    + ["champion_versions", "challenger_versions", "challenger_files", "spec_signed"]
OPEN, CLOSED = "open", "closed"
YES, NO = "yes", "no"
THIN, SHORT = "thin", "short"          # why a row of the champion and challenger log does not count as a cycle


class MonitorError(Exception):
    pass


def spec():
    return modeldata.spec("monitoring")


def limits():
    return control.load("thresholds")["monitoring"]


def signed():
    s = spec()
    return bool(str(s.get("signed_by") or "").strip() and str(s.get("signed_on") or "").strip())


def stamp():
    s = spec()
    return s["spec_version"] if signed() else f"{s['spec_version']} ({modeldata.spec()['unsigned']['stamp']})"


def proposed_rules():
    """The rules of monitoring the plan does not state: [{rule, status}], for the manifest."""
    s = spec()
    return [{"rule": f"monitoring.{k}", "status": v["status"]} for k, v in sorted(s.items())
            if isinstance(v, dict) and "proposed" in str(v.get("status", ""))]


def folder(pool_dir, snapshot_id):
    return Path(pool_dir) / "monitoring" / snapshot_id


def quarter_of(as_of):
    d = dt.date.fromisoformat(str(as_of))
    return f"{d.year}Q{(d.month - 1) // 3 + 1}"


def _qname(q):
    return f"{int(q) // 4:04d}Q{int(q) % 4 + 1}"


# ------------------------------------------------------------------------------------------- champion, challenger
def whole_snapshots(pool_dir):
    """Snapshot IDs of the whole pool, in the order they were taken (one taken without a client is left out)."""
    pool_dir = Path(pool_dir)
    p = pool_dir / "register" / "snapshots.csv"
    if not p.exists():
        return []
    with open(p, newline="", encoding="utf-8") as f:
        ids = [r["snapshot_id"] for r in csv.DictReader(f)]
    out = []
    for i in ids:
        q = pool_dir / "snapshots" / f"{i}.json"
        if i not in out and q.exists() and not json.loads(q.read_text(encoding="utf-8")).get("without"):
            out.append(i)
    return out


def chain(pool_dir, snapshot_id, released):
    """{model: inventory row} when every model of the chain is on the snapshot (released: with that status), else None."""
    rel = modeldata.spec("inventory")["statuses"]["released"]
    got = {}
    for M in spec()["champion"]["models"]:
        e = models.entry(pool_dir, M, snapshot_id)
        if not e or (released and e["status"] != rel) or not (models.folder(pool_dir, snapshot_id, M) / models.MANIFEST).exists():
            return None
        got[M] = e
    return got


def champion(pool_dir, snapshot_id=None):
    """The champion's snapshot for a monitoring run on snapshot_id (default: the latest of the whole pool): the latest
    snapshot of the whole pool, not later than it, with the chain released. None when there is none."""
    ids = whole_snapshots(pool_dir)
    if snapshot_id in ids:
        ids = ids[:ids.index(snapshot_id) + 1]
    for i in reversed(ids):
        if chain(pool_dir, i, True):
            return i
    return None


def challenger(pool_dir, champion_snapshot, snapshot_id=None, before=False):
    """The challenger's snapshot: the latest of the whole pool after the champion's (and not after snapshot_id; with
    before, earlier than it) with the chain fitted. None when there is none."""
    ids = whole_snapshots(pool_dir)
    if champion_snapshot not in ids:
        return None
    end = ids.index(snapshot_id) + (0 if before else 1) if snapshot_id in ids else len(ids)
    for i in reversed(ids[ids.index(champion_snapshot) + 1:end]):
        if chain(pool_dir, i, False):
            return i
    return None


# ------------------------------------------------------------------------------------------------------- reading
def _frames(pool_dir, snapshot_id, immature):
    """Frames of a snapshot's base tables, which are held to what a model step holds them to (models._base): built
    through gate G2, every Flag signed, and the files those of their manifest."""
    try:
        _snap, base, man = models._base(pool_dir, snapshot_id)
    except (models.ModelError, pool.PoolError) as e:
        raise MonitorError(f"snapshot {snapshot_id}: {e}") from None
    con = K.connect()
    try:
        info = modeldata.prepare(con, base, man)
        e, c = modeldata.frames(con, immature=immature)
    finally:
        con.close()
    return e, c, man, info


def _key(d):
    import pandas as pd
    return pd.MultiIndex.from_frame(d[SEG + ["pool_id", "midx"]])


def _tab(e, c, pr, m0):
    """m3.policyholder_years with the calendar quarter in the place of the UW year: one row per policyholder and quarter."""
    T, info = m3.policyholder_years(e.assign(uwy=e["midx"] // 3), c.assign(uwy=c["midx"] // 3), pr, None, m0=m0)
    return T, info


def _z(d, ben):
    n, ns, s1, s2 = (math.fsum(float(d[f"{v}|{b}"].sum()) for b in ben) for v in ("cnt", "sv_n", "sv_1", "sv_2"))
    return round(bench.credibility(n, ns, s1, s2)[0], 6)


def _ae(d, ben, rates):
    """(actual, expected) of the rows of a policyholder table over the benefit groups."""
    a = math.fsum(float(d[f"capped|{b}"].sum()) for b in ben)
    x = math.fsum(float(d[f"raw|{b}"].sum()) * rates[b] for b in ben)
    return a, x


def _spread(d, ben):
    """Variance of the capped cost of the rows by chance alone: the sum of the squared visit costs (a compound Poisson
    count of visits), scaled up where not every visit has a cost on record."""
    v = 0.0
    for b in ben:
        n, ns, s2 = (float(d[f"{k}|{b}"].sum()) for k in ("cnt", "sv_n", "sv_2"))
        v += s2 * (n / ns if ns > 0 else 1.0)
    return v


def _ratio(a, x, rd):
    return round(a / x, rd) if x > 0 else None


def _err(d, ben, rates):
    """Sum over cedant and quarter of |actual - expected|, as a share of the actual cost."""
    x = m3.with_expectation(d, ben, rates).groupby(["pool_id", "uwy"], sort=True)[["A", "E"]].sum()
    tot = float(x["A"].sum())
    return float((x["A"] - x["E"]).abs().sum()) / tot if tot > 0 else None


def _mean_month(e):
    w = float(e["ly"].sum())
    return float((e["midx"] * e["ly"]).sum()) / w if w > 0 else None


def psi(fitted, new, floor):
    """(index, [(level, fitted share, new share, contribution)]) of two {level: weight}."""
    tf, tn = math.fsum(fitted.values()), math.fsum(new.values())
    rows, tot = [], 0.0
    for lv in sorted(set(fitted) | set(new)):
        p, q = (fitted.get(lv, 0.0) / tf if tf > 0 else 0.0), (new.get(lv, 0.0) / tn if tn > 0 else 0.0)
        pp, qq = max(p, floor), max(q, floor)
        v = (qq - pp) * math.log(qq / pp)
        tot += v
        rows.append((lv, p, q, v))
    return tot, rows


def evaluate(eA, cA, eN, cN, priors, bases, fit3, known, as_of, released_on, also=None):
    """The readings of one monitoring run, from the champion's frames (eA, cA: the developed months it was fitted on),
    the new snapshot's (eN, cN: immature months included, column 'mature'), the champion's tables (priors, bases, fit3
    as client.prior_tables gives them), the cedants it was fitted on, the as-of date and the date its models were
    released. also = (priors, bases, fit3, frames of the challenger's fit) for the champion and challenger comparison.
    Returns {table: rows} and the list of notes."""
    import pandas as pd
    S, L = spec(), limits()
    T2 = control.threshold(S["ae"]["z_from"])
    z_min = T2["z_min"]
    rd = modeldata.spec()["common"]["round"]
    zq, level = m3._zq(), modeldata.spec()["common"]["interval_level"]
    txt = S["texts"]
    out = {t: [] for t in TABLES}
    notes = []
    seen = _key(eA).unique()
    new_mask = ~_key(eN).isin(seen)
    eU, cU = eN[new_mask], cN[~_key(cN).isin(seen)]
    trig = out["monitor_triggers"]
    if not len(eU):
        notes.append("nothing_new")
    last_ae = {}
    seen_segments = set()
    for (mk, sg), es in eU.groupby(SEG, sort=True):
        head = {"market": mk, "segment": sg}
        seen_segments.add((mk, sg))
        cs = cU[(cU["market"] == mk) & (cU["segment"] == sg)]
        eF = eA[(eA["market"] == mk) & (eA["segment"] == sg)]
        if len(eF):                    # a new cedant's history up to the champion's last fitted month is not new experience
            last0 = int(eF["midx"].max())
            es = es[es["pool_id"].isin(known) | (es["midx"] > last0)]
            cs = cs[cs["pool_id"].isin(known) | (cs["midx"] > last0)]
            if not len(es):
                trig.append({**head, "trigger": "A/E", "subject": "", "status": txt["not_tested"], "note": txt["only_history"]})
                continue
        pr, f3 = priors.get((mk, sg)), fit3.get((mk, sg))
        ben = [b for b in (pr or {}).get("benefits", []) if b in bases.get((mk, sg), {})]
        if not pr or not ben or not f3 or f3.get("status") != "fitted":
            trig.append({**head, "trigger": "A/E", "subject": "", "status": txt["not_tested"], "note": txt["no_models"]})
            continue
        rates = {b: bases[(mk, sg)][b] for b in ben}
        m0 = m3.month_index(f3["index_from"])
        T, inf = _tab(es, cs, pr, m0)
        # ---- what the readings of this segment leave out, with its size (M3 writes the same three notes)
        for b in inf["benefits_outside"]:
            out["monitor_notes"].append({**head, "kind": "benefit group", "subject": b,
                                         "value": sig(float(cs[cs["benefit"] == b]["capped"].sum())), "note": txt["note_benefit"]})
        for b, v in inf["unseen_ly"].items():
            if v:
                out["monitor_notes"].append({**head, "kind": "unknown level", "subject": b, "value": v, "note": txt["note_level"]})
        tie = modeldata.spec()["common"]["tie"]["rel_tolerance"]
        for b, v in inf["claims_without_exposure"].items():
            if abs(v) > tie * max(float(cs[cs["benefit"] == b]["capped"].sum()), 1.0):      # not the rounding of a sum
                out["monitor_notes"].append({**head, "kind": "claims without exposure", "subject": b, "value": v,
                                             "note": txt["note_no_exposure"]})
        # ---- A/E by calendar quarter
        tested = []
        for q, d in T.groupby("uwy", sort=True):
            eq = es[es["midx"] // 3 == q]
            a, x = _ae(d, ben, rates)
            w = float(d["ly"].sum())
            ae, z = _ratio(a, x, rd), _z(d, ben)
            months = int(eq["midx"].nunique())
            whole = months == 3                      # SPEC: two quarters. A part of a quarter is shown and not judged
            ok = whole and x > 0 and z >= z_min
            inside = ok and L["ae_min"] <= a / x <= L["ae_max"]
            out["monitor_ae"].append({**head, "quarter": _qname(q), "months": months,
                                      "cedants": int(eq["pool_id"].nunique()), "ly": sig(w),
                                      "immature_share": round(float(eq[~eq["mature"]]["ly"].sum()) / w, rd) if w > 0 else None,
                                      "actual": sig(a), "expected": sig(x), "ae": ae, "z": z,
                                      "status": txt["part_quarter"] if not whole else txt["not_tested"] if not ok
                                      else txt["ok"] if inside else txt["outside"]})
            if ok:
                tested.append((_qname(q), ae, inside))
        n_q = int(L["ae_quarters"])
        lastq = tested[-n_q:]
        fired = len(lastq) == n_q and not any(i for _q, _a, i in lastq)
        watch = bool(tested) and not tested[-1][2] and not fired
        last_ae[(mk, sg)] = bool(tested) and not tested[-1][2]
        trig.append({**head, "trigger": "A/E", "subject": "",
                     "reading": "; ".join(f"{q} {a:.3f}" for q, a, _i2 in lastq) if tested else "",
                     "limit": f"{L['ae_min']:g} to {L['ae_max']:g} for {n_q} quarters",
                     "status": txt["fired"] if fired else txt["watch"] if watch else txt["ok"] if tested else txt["not_tested"],
                     "action": S["ae"]["action"] if fired else "",
                     "note": "" if tested else txt["no_quarter"]})
        # ---- population stability of each factor of M2
        for f in sorted({f for b in ben for f in pr["rel"].get(b, {}) if f in es.columns}):
            v, rows = psi({k: float(x) for k, x in eF.groupby(f, sort=True)["ly"].sum().items()},
                          {k: float(x) for k, x in es.groupby(f, sort=True)["ly"].sum().items()}, S["psi"]["floor"])
            judged = bool(tested)                    # a mix is judged where the segment's new experience can be judged
            hit = judged and v > L["psi_max"]
            state = txt["not_tested"] if not judged else txt["fired"] if hit else txt["ok"]
            for lv, p, q_, part in rows:
                out["monitor_psi"].append({**head, "factor": f, "level": lv, "fitted_share": round(p, rd), "new_share": round(q_, rd),
                                           "psi": round(part, rd), "status": ""})
            out["monitor_psi"].append({**head, "factor": f, "level": ALL_LEVELS, "fitted_share": 1.0, "new_share": 1.0,
                                       "psi": round(v, rd), "status": state})
            trig.append({**head, "trigger": "PSI", "subject": f, "reading": f"{v:.4f}", "limit": f"{L['psi_max']:g}",
                         "status": state, "action": S["psi"]["action"] if hit else "",
                         "note": (S["psi"]["also"] if last_ae[(mk, sg)] else S["psi"]["not_also"]) if hit
                         else "" if judged else txt["no_quarter"]})
        # ---- realised against projected trend: cedants the champion knew
        cF = cA[(cA["market"] == mk) & (cA["segment"] == sg)]
        bm = sorted(int(x) for x in eF["midx"].unique())[-int(S["trend"]["base_months"]):]
        eB, cB = eF[eF["midx"].isin(bm)], cF[cF["midx"].isin(bm)]
        eK, cK = es[es["pool_id"].isin(known)], cs[cs["pool_id"].isin(known)]
        nm = sorted(int(x) for x in eK["midx"].unique())
        if len(eB) and len(eK):
            TB, _i = _tab(eB, cB, pr, m0)
            TK, _i = _tab(eK, cK, pr, m0)
            tb, tk = _mean_month(eB), _mean_month(eK)
            years = (tk - tb) / 12.0
            for g in [ALL] + ben:
                gb = ben if g == ALL else [g]
                (a0, x0), (a1, x1) = _ae(TB, gb, rates), _ae(TK, gb, rates)
                r0, r1 = _ratio(a0, x0, rd), _ratio(a1, x1, rd)
                z0, z1 = _z(TB, gb), _z(TK, gb)
                ok = bool(r0 and r1 and years > 0 and len(nm) >= S["trend"]["min_new_months"] and min(z0, z1) >= z_min)
                gap = ((a1 / x1) / (a0 / x0)) ** (1.0 / years) - 1.0 if (r0 and r1 and years > 0) else None
                chance = None if gap is None else \
                    zq * (1.0 + gap) * math.sqrt(_spread(TB, gb) / (a0 * a0) + _spread(TK, gb) / (a1 * a1)) / years * 100.0
                over = ok and abs(gap) * 100.0 > L["trend_gap_pts"]
                hit = over and g == ALL                      # the trigger is read on all benefit groups together
                state = txt["not_tested"] if not ok else txt["fired"] if hit else txt["watch"] if over else txt["ok"]
                gf, gs, _season = pr["index"][g] if g != ALL else (None, None, None)
                out["monitor_trend"].append({
                    **head, "group": g, "base_from": m3.month_name(bm[0]), "base_to": m3.month_name(bm[-1]),
                    "new_from": m3.month_name(nm[0]), "new_to": m3.month_name(nm[-1]), "new_months": len(nm),
                    "years_between": round(years, rd), "base_ae": r0, "new_ae": r1,
                    "projected_pa": round((1.0 + gf) * (1.0 + gs) - 1.0, rd) if g != ALL else None,
                    "gap_pts": round(gap * 100.0, 4) if gap is not None else None,
                    "chance_pts": round(chance, 4) if chance is not None else None, "z_base": z0, "z_new": z1, "status": state})
                trig.append({**head, "trigger": "Trend", "subject": g,
                             "reading": f"{gap * 100.0:+.2f} points a year" if gap is not None else "",
                             "limit": f"{L['trend_gap_pts']:g} points a year",
                             "status": state, "action": S["trend"]["action"] if hit else "",
                             "note": (S["trend"]["chance"].format(pts=f"{chance:.2f}", level=f"{level:.0%}")
                                      + (" " + S["trend"]["one_group"] if over and not hit else "")) if ok
                             else txt["trend_thin"].format(months=len(nm), z0=f"{z0:.2f}", z1=f"{z1:.2f}")})
        else:
            trig.append({**head, "trigger": "Trend", "subject": ALL, "limit": f"{L['trend_gap_pts']:g} points a year",
                         "status": txt["not_tested"], "note": txt["no_trend_base"]})
        # ---- champion and challenger on what neither has seen
        if also:
            priors2, bases2, fit32, e2 = also
            pr2, f32 = priors2.get((mk, sg)), fit32.get((mk, sg))
            both = ~_key(es).isin(_key(e2).unique())
            e3, c3 = es[both], cs[~_key(cs).isin(_key(e2).unique())]
            ben2 = [b for b in ben if pr2 and b in pr2["benefits"] and b in bases2.get((mk, sg), {})]
            if len(e3) and ben2 and f32 and f32.get("status") == "fitted":
                r2 = {b: bases2[(mk, sg)][b] for b in ben2}
                r1_ = {b: rates[b] for b in ben2}
                T1, _i = _tab(e3, c3, pr, m0)
                T2_, _i = _tab(e3, c3, pr2, m3.month_index(f32["index_from"]))
                (a, x1), (_a, x2) = _ae(T1, ben2, r1_), _ae(T2_, ben2, r2)
                e1_, e2_ = _err(T1, ben2, r1_), _err(T2_, ben2, r2)
                closer = "" if e1_ is None or e2_ is None else "champion" if e1_ < e2_ else "challenger" if e2_ < e1_ else "equal"
                # does the row count as a cycle (spec challenger.cycle): enough months, and enough visits to judge
                months3, z3 = int(e3["midx"].nunique()), _z(T1, ben2)
                why = SHORT if months3 < int(S["challenger"]["min_months"]) else THIN if (z3 < z_min or not (x1 > 0 and x2 > 0)) else ""
                out["champion_challenger"].append({
                    **head, "months": months3, "cedants": int(e3["pool_id"].nunique()),
                    "ly": sig(float(e3["ly"].sum())), "actual": sig(a), "champion_expected": sig(x1), "challenger_expected": sig(x2),
                    "champion_ae": _ratio(a, x1, rd), "challenger_ae": _ratio(a, x2, rd),
                    "champion_error": None if e1_ is None else round(e1_, rd),
                    "challenger_error": None if e2_ is None else round(e2_, rd), "closer": closer,
                    "z": z3, "counts": NO if why else YES, "why_not": why})
    # ---- segments of the champion with nothing new in this snapshot: said, not left out
    for (mk, sg) in sorted(k for k, f in fit3.items() if f.get("status") == "fitted" and k in priors and k not in seen_segments):
        if len(eU):
            trig.append({"market": mk, "segment": sg, "trigger": "A/E", "subject": "", "status": txt["not_tested"],
                         "note": txt["no_new"]})
    # ---- cedants the champion did not know
    by = eN.groupby("pool_id", sort=True)["ly"].sum()
    tot = float(by.sum())
    new_ly = 0.0
    for pid, w in by.items():
        k = pid in known
        new_ly += 0.0 if k else float(w)
        out["monitor_cedants"].append({"pool_id": pid, "known_to_champion": "yes" if k else "no", "ly": sig(float(w)),
                                       "share": round(float(w) / tot, rd) if tot > 0 else None})
    share = new_ly / tot if tot > 0 else 0.0
    hit = share > L["new_cedant_share_max"]
    trig.append({"market": "", "segment": "", "trigger": "New cedants", "subject": "", "reading": f"{share:.1%}",
                 "limit": f"{L['new_cedant_share_max']:.0%}", "status": txt["fired"] if hit else txt["ok"],
                 "action": S["new_cedants"]["action"] if hit else "", "note": ""})
    # ---- the year's recalibration (D-10)
    d = dt.date.fromisoformat(as_of)
    by_month = int(control.load("thresholds")["cadence"]["recalibration_finish_by_month"])
    done = bool(released_on) and str(released_on)[:10] >= f"{d.year:04d}-01-01"
    missed = not done and not (bool(released_on) and str(released_on)[:10] >= f"{d.year - 1:04d}-01-01")   # last year's too
    late = not done and (d.month > by_month or missed)
    trig.append({"market": "", "segment": "", "trigger": "Annual recalibration", "subject": str(d.year),
                 "reading": f"champion released {str(released_on)[:10]}" if released_on else "",
                 "limit": f"finished by the end of month {by_month}",
                 "status": txt["ok"] if done else txt["fired"] if late else txt["due"],
                 "action": S["annual"]["action"] if late else "",
                 "note": txt["missed_year"].format(year=d.year - 1) if missed and d.month <= by_month else ""})
    return out, notes


# ------------------------------------------------------------------------------------------------------ registers
def _rows(path):
    if not Path(path).exists():
        return []
    with open(path, newline="", encoding="utf-8") as f:
        return [dict(r) for r in csv.DictReader(f)]


def tickets(pool_dir, open_only=False):
    rows = _rows(Path(pool_dir) / "monitoring" / "tickets.csv")
    return [r for r in rows if r["status"] == OPEN] if open_only else rows


def cycles(pool_dir):
    """Rows of the champion and challenger log."""
    return _rows(Path(pool_dir) / "monitoring" / "champion_challenger_log.csv")


def _write(path, cols, rows):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".new")
    with open(tmp, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=cols, lineterminator="\n")
        w.writeheader()
        w.writerows({c: r.get(c, "") for c in cols} for r in rows)
    tmp.replace(path)


def close_ticket(pool_dir, ticket, closed_by, resolution, when=None):
    """Close a review ticket: a named person and what was done. Returns the ticket's row."""
    who, why = " ".join(str(closed_by).split()), " ".join(str(resolution).split())
    if not who or not why:
        raise MonitorError("closing a ticket needs the name of the person who closes it and what was done")
    p = Path(pool_dir) / "monitoring" / "tickets.csv"
    rows = _rows(p)
    hit = [r for r in rows if r["ticket"] == str(ticket).strip()]
    if not hit:
        raise MonitorError(f"ticket {ticket} is not in the register")
    if hit[0]["status"] != OPEN:
        raise MonitorError(f"ticket {ticket} was closed on {hit[0]['closed'][:10]} by {hit[0]['closed_by']}")
    hit[0].update({"status": CLOSED, "closed": when or dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
                   "closed_by": who, "resolution": why})
    _write(p, TICKET_COLS, rows)
    return hit[0]


def files_id(pool_dir, snapshot_id, model):
    """A short fingerprint of the reviewed files of a model version as they stand (the files a review freezes): what the
    champion and challenger log keeps of a challenger, so that a cycle is the cycle of those files and of no later fit."""
    import hashlib
    d = models.folder(pool_dir, snapshot_id, model)
    files = {f: export.sha256_file(d / f) for f in models.reviewed(model) if (d / f).exists()}
    return hashlib.sha256(json.dumps(files, sort_keys=True).encode("utf-8")).hexdigest()[:16] if files else ""


def held(pool_dir, model, snap):
    """Why a version may not be released yet under the challenger rule ('' when it may): control 'challenger.release_rule'.
    The champion is the one monitoring reads: the latest earlier snapshot of the whole pool with the chain released."""
    S = spec()
    t = S["challenger"]["texts"]
    sid = snap["snapshot_id"]
    if model not in S["champion"]["models"] or snap.get("without"):
        return ""
    ids = whole_snapshots(pool_dir)
    if sid not in ids or ids.index(sid) == 0:
        return ""
    champ = champion(pool_dir, ids[ids.index(sid) - 1])
    if champ is None:
        return ""
    head = t["held"].format(model=model, champion=champ, snapshot=sid)
    rows = [r for r in cycles(pool_dir) if r["champion_snapshot"] == champ and r["challenger_snapshot"] == sid]
    if not rows:
        return head + " " + t["no_cycle"]
    mine = files_id(pool_dir, sid, model)
    same = [r for r in rows if dict(x.split(":", 1) for x in (r.get("challenger_files") or "").split() if ":" in x).get(model) == mine]
    if not same:
        return head + " " + t["refitted"]
    runs = {}                                   # the lines of one run: same snapshot, time, spec state and files
    for r in same:
        runs.setdefault((r["snapshot_id"], r["when"], r.get("spec_signed") or "", r.get("challenger_files") or ""), []).append(r)
    full = [rr for _k, rr in sorted(runs.items())
            if any(r.get("counts") == YES for r in rr) and all(r.get("counts") == YES or r.get("why_not") == THIN for r in rr)]
    if not full:
        return head + " " + t["too_little"].format(months=S["challenger"]["min_months"])
    if not any(all(r.get("spec_signed") == YES for r in rr) for rr in full):
        return head + " " + t["unsigned"].format(spec=S["spec_version"])
    return ""


# ------------------------------------------------------------------------------------------------------- the run
def _same_base(dirs, man, snapshot_id):
    """The base tables read are the ones the models of that snapshot were fitted on (as models.release holds them)."""
    for M in sorted(dirs):
        mm = json.loads((dirs[M] / models.MANIFEST).read_text(encoding="utf-8"))
        if mm.get("base_files") != man["files"]:
            raise MonitorError(spec()["texts"]["other_base"].format(model=M, snapshot=snapshot_id))


def _csv(out, name, rows, tail):
    cols = TABLES[name]
    with open(out / f"{name}.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f, lineterminator="\n")
        w.writerow(cols + TAIL)
        for r in rows:
            w.writerow(["" if r.get(c) is None else r.get(c) for c in cols] + tail)
    return len(rows)


def run(pool_dir, snapshot_id=None, as_of=None, run_by="", when=None, progress=None):
    """One monitoring run on a snapshot of the whole pool (default: the latest). Returns (manifest, folder).
    as_of 'YYYY-MM-DD' (default today): the date the year's recalibration is held against."""
    pool_dir = Path(pool_dir)
    S, L = spec(), limits()
    say = progress or (lambda m: None)
    who = " ".join(str(run_by).split())
    if not who:
        raise MonitorError("a monitoring run names the person who runs it")
    try:
        as_of = dt.date.fromisoformat(str(as_of).strip()).isoformat() if str(as_of or "").strip() else dt.date.today().isoformat()
    except ValueError:
        raise MonitorError("the as-of date is written as YYYY-MM-DD") from None
    try:
        snap = pool.load_snapshot(pool_dir, snapshot_id)
    except pool.PoolError as e:
        raise MonitorError(str(e)) from None
    sid = snap["snapshot_id"]
    if snap.get("without"):
        raise MonitorError(f"snapshot {sid} was taken without {', '.join(snap['without'])}: monitoring runs on a snapshot of the "
                           f"whole pool")
    champ = champion(pool_dir, sid)
    if champ is None:
        raise MonitorError(S["texts"]["no_champion"])
    try:
        used, dirs = client.prior_models(pool_dir, champ)
        priors, bases, fit3, _lz = client.prior_tables(dirs)
    except client.ClientError as e:
        raise MonitorError(str(e)) from None
    inv = chain(pool_dir, champ, True)
    released_on = max(r["released"] for r in inv.values())
    known = sorted({p for M in dirs for p in json.loads((dirs[M] / models.MANIFEST).read_text(encoding="utf-8")).get("cedants", [])})
    say(f"  champion {champ}: " + ", ".join(v["model_version"] for _m, v in sorted(used.items())))
    eA, cA, manA, _iA = _frames(pool_dir, champ, False)
    eN, cN, manN, infoN = _frames(pool_dir, sid, True)
    _same_base(dirs, manA, champ)
    odd = sorted(M for M, v in used.items() if float(v["large_claim_cap_aed"]) != float(infoN["cap_aed"]))
    if odd:
        raise MonitorError(S["texts"]["other_cap"].format(models=", ".join(odd)))
    chall = challenger(pool_dir, champ, sid, before=True)
    here = sid != champ and chain(pool_dir, sid, False) is not None      # a chain fitted on this snapshot has seen it
    also, used2 = None, {}
    if chall:
        try:
            used2, dirs2 = client.prior_models(pool_dir, chall)
            p2, b2, f2, _lz2 = client.prior_tables(dirs2)
            e2, _c2, man2, _i2 = _frames(pool_dir, chall, False)
            _same_base(dirs2, man2, chall)
            also = (p2, b2, f2, e2)
            say(f"  challenger {chall}: " + ", ".join(v["model_version"] for _m, v in sorted(used2.items())))
        except client.ClientError as e:
            raise MonitorError(str(e)) from None
    tabs, notes = evaluate(eA, cA, eN, cN, priors, bases, fit3, set(known), as_of, released_on, also)
    rel = modeldata.spec("inventory")["statuses"]["released"]
    on = sorted(M for M in models.BUILT if (models.entry(pool_dir, M, champ) or {}).get("status") == rel)
    for r in tabs["monitor_triggers"]:
        r["models"] = " ".join(on if r["trigger"] == "New cedants" else S["champion"]["models"])
    out = folder(pool_dir, sid)
    out.mkdir(parents=True, exist_ok=True)
    tail = [sid, champ, as_of]
    n = {t: _csv(out, t, tabs[t], tail) for t in TABLES}
    fired = [r for r in tabs["monitor_triggers"] if r["status"] == S["texts"]["fired"]]
    blind = [r for r in tabs["monitor_triggers"] if r["status"] == S["texts"]["not_tested"]]
    ids = whole_snapshots(pool_dir)
    skipped = [i for i in ids[ids.index(champ) + 1:ids.index(sid)] if not (folder(pool_dir, i) / MANIFEST).exists()] \
        if champ in ids and sid in ids else []
    cyc = [r for r in tabs["champion_challenger"] if r["counts"] == YES]
    cnote = "" if tabs["champion_challenger"] else S["texts"]["challenger_here" if here and not chall else
                                                              "challenger_nothing" if chall else "challenger_none"]
    man = {"snapshot_id": sid, "champion_snapshot": champ, "challenger_snapshot": chall or (sid if here else ""), "as_of": as_of,
           "quarter": quarter_of(as_of), "run_by": who, "meritai_version": VERSION, "spec": stamp(),
           "spec_signed": signed(), "champion": used, "challenger": used2, "cedants_known": known,
           "limits": {**L, "z_min": control.threshold(S["ae"]["z_from"])["z_min"], "psi_floor": S["psi"]["floor"],
                      "trend_base_months": S["trend"]["base_months"], "trend_min_new_months": S["trend"]["min_new_months"],
                      "recalibration_finish_by_month": control.load("thresholds")["cadence"]["recalibration_finish_by_month"]},
           "large_claim_cap_aed": infoN["cap_aed"], "factors_left_out": infoN["factors_left_out"],
           "base_files": manN["files"], "notes": notes,
           "challenger_note": cnote, "cycle": {"rows": len(tabs["champion_challenger"]), "counting": len(cyc)},
           "not_tested": len(blind), "left_out": len(tabs["monitor_notes"]), "snapshots_not_monitored": skipped,
           "control": {k: control.load(k)["version"] for k in ("models", "thresholds", "bench", "crosswalk", "gates", "pool")},
           "proposed_rules_in_use": proposed_rules(), "not_built": {"M6": S["m6"]["rule"]},
           "triggers": {"fired": len(fired), "rows": len(tabs["monitor_triggers"])}, "rows": n}
    (out / "monitoring.md").write_text(_words(man, tabs), encoding="utf-8", newline="\n")
    man["files"] = {f: export.sha256_file(out / f) for f in sorted([f"{t}.csv" for t in TABLES] + ["monitoring.md"])}
    (out / MANIFEST).write_text(json.dumps(man, indent=1, sort_keys=True) + "\n", encoding="utf-8", newline="\n")
    # the registers: every reading in the log, one ticket per breach, one line per segment and cycle
    now = when or dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    tp = pool_dir / "monitoring" / "tickets.csv"
    tk = _rows(tp)
    opened = []
    for r in tabs["monitor_triggers"]:
        ticket = ""
        if r["status"] == S["texts"]["fired"]:
            key = (champ, r["trigger"], r["market"], r["segment"], r["subject"])
            have = [t for t in tk if t["status"] == OPEN
                    and (t["champion_snapshot"], t["trigger"], t["market"], t["segment"], t["subject"]) == key]
            if have:
                ticket = have[0]["ticket"]
            else:
                ticket = f"T{len(tk) + 1:04d}"
                tk.append({"ticket": ticket, "opened": now, "as_of": as_of, "snapshot_id": sid, "champion_snapshot": champ,
                           "models": r["models"], "trigger": r["trigger"], "market": r["market"], "segment": r["segment"],
                           "subject": r["subject"], "reading": r["reading"], "limit": r["limit"], "action": r["action"],
                           "status": OPEN, "closed": "", "closed_by": "", "resolution": ""})
                opened.append(ticket)
        pool._append(pool_dir / "monitoring" / "log.csv", LOG_COLS,
                     {"when": now, "as_of": as_of, "snapshot_id": sid, "champion_snapshot": champ, "trigger": r["trigger"],
                      "market": r["market"], "segment": r["segment"], "subject": r["subject"], "reading": r.get("reading", ""),
                      "limit": r.get("limit", ""), "status": r["status"], "ticket": ticket})
    if opened:
        _write(tp, TICKET_COLS, tk)
    for r in tabs["champion_challenger"]:
        pool._append(pool_dir / "monitoring" / "champion_challenger_log.csv", CC_COLS,
                     {"when": now, "as_of": as_of, "snapshot_id": sid, "champion_snapshot": champ, "challenger_snapshot": chall,
                      **{c: ("" if r.get(c) is None else r.get(c)) for c in TABLES["champion_challenger"]},
                      "champion_versions": " ".join(v["model_version"] for _m, v in sorted(used.items())),
                      "challenger_versions": " ".join(v["model_version"] for _m, v in sorted(used2.items())),
                      "challenger_files": " ".join(f"{M}:{files_id(pool_dir, chall, M)}" for M in sorted(used2)),
                      "spec_signed": YES if signed() else NO})
    man["tickets_opened"] = opened
    return man, out


def _words(man, tabs):
    S = spec()
    t = S["texts"]
    L = man["limits"]
    lines = ["# " + t["title"].format(champion=" ".join(v["model_version"] for _m, v in sorted(man["champion"].items())),
                                       snapshot=man["snapshot_id"], as_of=man["as_of"]), "",
             f"Spec {man['spec']}. Run by {man['run_by']}. {t['prohibited']}", ""]
    if "nothing_new" in man["notes"]:
        lines += [t["nothing_new"].format(snapshot=man["snapshot_id"]), ""]
    fired = [r for r in tabs["monitor_triggers"] if r["status"] == t["fired"]]
    lines += ["## Triggers", ""]
    if not fired:
        lines += [t["none_fired"], ""]
    if man["not_tested"]:
        lines += [t["some_not_tested"].format(n=man["not_tested"]), ""]
    if man["snapshots_not_monitored"]:
        lines += [t["not_monitored"].format(snapshots=", ".join(man["snapshots_not_monitored"])), ""]
    for r in fired:
        seg = " / ".join(x for x in (r["market"], r["segment"]) if x)
        lines.append(f"- **{r['trigger']}**{' ' + r['subject'] if r['subject'] else ''}{' (' + seg + ')' if seg else ''}: "
                     f"{r['reading']} against {r['limit']}. Action: {r['action']}.{' ' + r['note'] if r.get('note') else ''}")
    if fired:
        lines.append("")
    rest = [r for r in tabs["monitor_triggers"] if r["status"] != t["fired"]]
    lines += ["| Trigger | Segment | Subject | Reading | Limit | Status | Note |", "| --- | --- | --- | --- | --- | --- | --- |"]
    for r in rest:
        seg = " / ".join(x for x in (r["market"], r["segment"]) if x)
        lines.append(f"| {r['trigger']} | {seg} | {r['subject']} | {r.get('reading', '')} | {r.get('limit', '')} | {r['status']} | "
                     f"{r.get('note', '')} |")
    lines += ["", "## Actual against expected, by quarter", "", S["ae"]["rule"], "",
              "| Segment | Quarter | Months | Life-years | In immature months | Actual | Expected | A/E | Z | Status |",
              "| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |"]
    for r in tabs["monitor_ae"]:
        lines.append(f"| {r['market']} / {r['segment']} | {r['quarter']} | {r['months']} | {r['ly']:,.0f} | "
                     f"{(r['immature_share'] or 0):.1%} | {r['actual']:,.0f} | {r['expected']:,.0f} | "
                     f"{'' if r['ae'] is None else format(r['ae'], '.3f')} | {r['z']:.2f} | {r['status']} |")
    if tabs["monitor_notes"]:
        lines += ["", "## Left out of the readings", "", "| Segment | What | Subject | Size | Note |", "| --- | --- | --- | --- | --- |"]
        for r in tabs["monitor_notes"]:
            lines.append(f"| {r['market']} / {r['segment']} | {r['kind']} | {r['subject']} | {r['value']:,.0f} | {r['note']} |")
    lines += ["", "## Factor mix (population stability index)", "", S["psi"]["rule"], "",
              "| Segment | Factor | Index | Status |", "| --- | --- | --- | --- |"]
    for r in tabs["monitor_psi"]:
        if r["level"] == ALL_LEVELS:
            lines.append(f"| {r['market']} / {r['segment']} | {r['factor']} | {r['psi']:.4f} | {r['status']} |")
    lines += ["", "## Trend", "", S["trend"]["rule"], "",
              "| Segment | Benefit group | New months | A/E fitted side | A/E new side | Gap, points a year | Chance alone, +/- | Status |",
              "| --- | --- | --- | --- | --- | --- | --- | --- |"]
    for r in tabs["monitor_trend"]:
        lines.append(f"| {r['market']} / {r['segment']} | {r['group']} | {r['new_months']} ({r['new_from']} to {r['new_to']}) | "
                     f"{'' if r['base_ae'] is None else format(r['base_ae'], '.3f')} | "
                     f"{'' if r['new_ae'] is None else format(r['new_ae'], '.3f')} | "
                     f"{'' if r['gap_pts'] is None else format(r['gap_pts'], '+.2f')} | "
                     f"{'' if r['chance_pts'] is None else format(r['chance_pts'], '.2f')} | {r['status']} |")
    new = [r for r in tabs["monitor_cedants"] if r["known_to_champion"] == "no"]
    lines += ["", "## Cedants", "", S["new_cedants"]["rule"], "",
              f"{len(new)} of {len(tabs['monitor_cedants'])} cedant(s) were not known to the champion; they hold "
              f"{math.fsum((r['share'] or 0.0) for r in new):.1%} of the life-years (limit {L['new_cedant_share_max']:.0%}).", ""]
    lines += ["## Champion and challenger", "", S["challenger"]["rule"], ""]
    if tabs["champion_challenger"]:
        lines += [f"Challenger: {' '.join(v['model_version'] for _m, v in sorted(man['challenger'].items()))} "
                  f"(snapshot {man['challenger_snapshot']}).", "",
                  "| Segment | Months | Life-years | Actual | Champion A/E | Challenger A/E | Champion error | Challenger error | Closer | Counts as a cycle |",
                  "| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |"]
        for r in tabs["champion_challenger"]:
            lines.append(f"| {r['market']} / {r['segment']} | {r['months']} | {r['ly']:,.0f} | {r['actual']:,.0f} | "
                         f"{'' if r['champion_ae'] is None else format(r['champion_ae'], '.3f')} | "
                         f"{'' if r['challenger_ae'] is None else format(r['challenger_ae'], '.3f')} | "
                         f"{'' if r['champion_error'] is None else format(r['champion_error'], '.1%')} | "
                         f"{'' if r['challenger_error'] is None else format(r['challenger_error'], '.1%')} | {r['closer']} | "
                         f"{r['counts']}{' (' + S['challenger']['texts']['why_' + r['why_not']] + ')' if r['why_not'] else ''} |")
    else:
        lines.append(man["challenger_note"])
    lines += ["", "## Not built", "", S["m6"]["rule"], ""]
    return "\n".join(lines) + "\n"

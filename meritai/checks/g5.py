"""Gate G5 (Release, per model), built in P4 for M1 and M2: validation on data the fit never saw, and the documents.
G5.5 (the blend, M3) and G5.6 (the reserve range, M4) are built with their models in P5 and P6.

ctx: as gate G4 (meritai/checks/g4.py). The holdout figures are added up again here from the holdout tables."""
import hashlib
import json
import math
from pathlib import Path

from .. import control, export, modeldata, models
from ..gates import Result, check, fail_level
from .g4 import SHOW, _seg, missing, nothing_fitted, num, rows


def _hold(ctx):
    return rows(ctx, "m1_holdout" if ctx["model"] == "M1" else "m2_holdout")


def _ae(a, e):
    return a / e if a is not None and e not in (None, 0) and e > 0 else None


def _mae(rs, col):
    """Life-year weighted mean distance of actual / expected from 1 over the rows that could be scored."""
    w = t = 0.0
    for r in rs:
        ae, ly = _ae(num(r["actual"]), num(r[col])), num(r["ly"]) or 0.0
        if ae is not None and ly > 0:
            w += ly
            t += ly * abs(ae - 1)
    return (t / w, w) if w > 0 else (None, 0.0)


# ------------------------------------------------------------------------------------------------------------ G5.1
@check("G5.1")
def g5_1(ctx):
    cid = "G5.1"
    bad = missing(cid, ctx) or nothing_fitted(cid, ctx)
    if bad:
        return bad
    T = control.threshold(cid)
    M = ctx["model"]
    whole = models.m1.ALL
    hs = [r for r in _hold(ctx) if r["kind"] == "out_of_time" and (r["group"] if M == "M1" else r["benefit"]) == whole]
    fails, seen = [], []
    for r in hs:
        ae = _ae(num(r["actual"]), num(r["expected"]))
        if ae is None:
            fails.append(f"{_seg(r)}: the held-out year could not be scored ({r['note'] or 'no expected cost'})")
        elif not (T["ae_min"] <= ae <= T["ae_max"]):
            fails.append(f"{_seg(r)}: actual / expected {ae:.3f} on UW year {r['subject']}")
        else:
            seen.append(f"{_seg(r)}: {ae:.3f} on UW year {r['subject']}")
    if not hs:
        fails.append("no out-of-time holdout was run")
    if fails:
        return Result(cid, fail_level(cid), f"{'; '.join(fails[:SHOW])} (band {T['ae_min']} to {T['ae_max']})", value=len(fails), details=fails)
    return Result(cid, "PASS", f"actual / expected on the year the model never saw: {'; '.join(seen[:SHOW])}")


# ------------------------------------------------------------------------------------------------------------ G5.2
@check("G5.2")
def g5_2(ctx):
    cid = "G5.2"
    bad = missing(cid, ctx) or nothing_fitted(cid, ctx)
    if bad:
        return bad
    T = control.threshold(cid)
    out, n = [], 0
    if ctx["model"] == "M1":
        lv = [(f"{_seg(r)} / {r['group']}", r) for r in _hold(ctx) if r["kind"] == "out_of_time" and r["group"] != models.m1.ALL]
    else:
        lv = [(f"{_seg(r)} / {r['factor']} = {r['level']}", r) for r in rows(ctx, "m2_levels")]
    for name, r in lv:
        z = num(r["z"])
        if z is None or z < T["z_min"]:
            continue
        n += 1
        ae = _ae(num(r["actual"]), num(r["expected"]))
        if ae is None or not (T["ae_min"] <= ae <= T["ae_max"]):
            out.append(f"{name}: {'not scored' if ae is None else format(ae, '.3f')} (Z {z:.2f})")
    if not lv:
        return Result(cid, "STOP", "the table of actual against expected by level on the held-out year is empty: nothing was validated")
    if out:
        lid = hashlib.sha256(json.dumps(out).encode("utf-8")).hexdigest()[:10]
        return Result(cid, fail_level(cid), f"{len(out)} of {n} level(s) with Z of {T['z_min']} or more are outside {T['ae_min']} to "
                                            f"{T['ae_max']} on the held-out year (list {lid}): {'; '.join(out[:SHOW])}", value=len(out), details=out)
    return Result(cid, "PASS", f"all {n} level(s) with Z of {T['z_min']} or more are within {T['ae_min']} to {T['ae_max']} on the held-out year"
                  if n else f"no level reaches Z of {T['z_min']} on the held-out year: nothing to hold against the band", value=n)


# ------------------------------------------------------------------------------------------------------------ G5.3
@check("G5.3")
def g5_3(ctx):
    cid = "G5.3"
    bad = missing(cid, ctx) or nothing_fitted(cid, ctx)
    if bad:
        return bad
    M = ctx["model"]
    base_col, base_name = ("expected_no_trend", "no trend") if M == "M1" else ("expected_pool", "the pool average")
    hs = [r for r in _hold(ctx) if r["kind"] == "out_of_cedant" and (M == "M2" or r["group"] == models.m1.ALL)]
    segs = sorted({(r["market"], r["segment"]) for r in hs})
    fails, seen = [], []
    for mk, sg in segs:
        rs = [r for r in hs if (r["market"], r["segment"]) == (mk, sg)]
        scored = [r for r in rs if _ae(num(r["actual"]), num(r["expected"])) is not None and _ae(num(r["actual"]), num(r[base_col])) is not None]
        m, w = _mae(scored, "expected")
        b, _w = _mae(scored, base_col)
        if m is None or b is None:
            fails.append(f"{mk} / {sg}: no cedant left out could be scored")
        elif m > b + 1e-12:
            fails.append(f"{mk} / {sg}: the model's error is {m:.3f}, {base_name} {b:.3f} ({len(scored)} cedant(s) left out)")
        elif M == "M2":
            # the one-way tables' error on the cedants' totals is shown, not judged: it turns on each cedant's own level,
            # which no table knows. Whether the model beats the one-way tables out-of-cedant is G5.4's (ranking)
            both = [r for r in scored if _ae(num(r["actual"]), num(r.get("expected_one_way"))) is not None]
            o, _w = _mae(both, "expected_one_way")
            seen.append(f"{mk} / {sg}: model {m:.3f}, {base_name} {b:.3f} ({len(scored)} of {len(rs)} cedant(s) scored); for information, "
                        f"the one-way tables {'not scored' if o is None else format(o, '.3f')}")
        else:
            seen.append(f"{mk} / {sg}: model {m:.3f}, {base_name} {b:.3f} ({len(scored)} of {len(rs)} cedant(s) scored)")
    if not segs:
        fails.append("no cedant was left out")
    if fails:
        return Result(cid, fail_level(cid), f"predicting a cedant left out of the fit: {'; '.join(fails[:SHOW])}", value=len(fails), details=fails)
    return Result(cid, "PASS", f"mean distance of actual / expected from 1 for a cedant left out of the fit: {'; '.join(seen[:SHOW])}")


# ------------------------------------------------------------------------------------------------------------ G5.4
@check("G5.4")
def g5_4(ctx):
    cid = "G5.4"
    bad = missing(cid, ctx) or nothing_fitted(cid, ctx)
    if bad:
        return bad
    fails, seen = [], []
    if ctx["model"] == "M1":
        hs = [r for r in _hold(ctx) if r["kind"] == "out_of_time" and r["group"] == models.m1.ALL]
        for r in hs:
            a = num(r["actual"])
            e = {k: num(r[k]) for k in ("expected", "expected_no_trend", "expected_default")}
            if a is None or None in e.values():
                fails.append(f"{_seg(r)}: the held-out year could not be scored")
                continue
            err = {k: abs(a - v) for k, v in e.items()}
            txt = (f"{_seg(r)}: error on the held-out year {err['expected'] / a:.1%} of actual with the model, "
                   f"{err['expected_no_trend'] / a:.1%} with no trend, {err['expected_default'] / a:.1%} with the pricing default")
            (seen if err["expected"] < min(err["expected_no_trend"], err["expected_default"]) else fails).append(txt)
        if not hs:
            fails.append("no out-of-time holdout was run")
    else:
        lf = rows(ctx, "m2_lift")
        A = modeldata.spec("M2")["acceptance"][cid]
        for mk, sg in sorted({(r["market"], r["segment"]) for r in lf}):
            for hold, name in sorted(A["holdouts"].items()):
                rs = [r for r in lf if (r["market"], r["segment"], r.get("holdout")) == (mk, sg, hold)]
                g = [r for r in rs if r["measure"] == "gini"]
                d = [r for r in rs if r["measure"] == "double_lift"]
                gm, go = (num(g[0]["model"]), num(g[0]["one_way"])) if g else (None, None)
                em = eo = w = 0.0
                for r in d:
                    a, m, o = num(r["actual"]), num(r["model"]), num(r["one_way"])
                    if None in (a, m, o) or a <= 0:
                        continue
                    w += 1
                    em += abs(m / a - 1)
                    eo += abs(o / a - 1)
                if gm is None or go is None or w < A["min_tenths"]:
                    fails.append(f"{mk} / {sg}, {name}: Gini or the double-lift table could not be worked out")
                    continue
                txt = f"{mk} / {sg}, {name}: Gini {gm:.4f} against {go:.4f} one-way; mean error by tenth {em / w:.2%} against {eo / w:.2%}"
                (seen if gm > go and em < eo else fails).append(txt)
        if not lf:
            fails.append("no lift table was built")
    if fails:
        return Result(cid, fail_level(cid), f"not strictly better than today's method: {'; '.join(fails[:SHOW])}", value=len(fails), details=fails)
    return Result(cid, "PASS", "; ".join(seen[:SHOW]))


# ------------------------------------------------------------------------------------------------------------ G5.7
@check("G5.7")
def g5_7(ctx):
    cid = "G5.7"
    bad = missing(cid, ctx)
    if bad:
        return bad
    M = ctx["model"]
    d = Path(ctx["model_dir"])
    T = modeldata.spec()["texts"]
    man = json.loads((d / models.MANIFEST).read_text(encoding="utf-8"))
    fails = []
    card = d / models.CARD
    if not card.exists():
        fails.append("no model card")
    else:
        txt = card.read_text(encoding="utf-8")
        gone = [s for s in T["card_sections"] if f"## {s}" not in txt]
        if gone:
            fails.append(f"the model card lacks: {', '.join(gone)}")
        if man["model_version"] not in txt or man["snapshot_id"] not in txt:
            fails.append("the model card does not name this model version and snapshot")
    ent = models.entry(ctx["pool_dir"], M, man["snapshot_id"])
    if ent is None or ent["version"] != man["model_version"]:
        fails.append("no inventory entry for this model version")
    else:
        need = [c for c in modeldata.spec()["inventory"]["required"] if not str(ent.get(c, "")).strip()]
        if need:
            fails.append(f"the inventory entry lacks: {', '.join(need)}")
    rv = d / models.REVIEW
    if not rv.exists():
        fails.append("no sign-off by the independent reviewer")
    else:
        r = json.loads(rv.read_text(encoding="utf-8"))
        who = str(r.get("reviewer", "")).strip()
        if not who or not str(r.get("date", "")).strip():
            fails.append("the reviewer's sign-off names no reviewer or no date")
        elif models._same(who, man.get("fitted_by", "")):
            fails.append("the reviewer is the person who fitted the model: the review is by a GC actuary outside the build (D-9)")
        elif models._same(who, (man.get("inventory") or {}).get("owner", "")):
            fails.append("the reviewer is the model's owner: the review is by a GC actuary outside the build (D-9)")
        if modeldata.spec()["review"]["rerun"] and r.get("rerun") != "identical":
            fails.append("the review does not record that the second fit came out identical")
        if r.get("role") != control.load("gates")["gates"]["G5"]["signer"]:
            fails.append("the sign-off is not in the independent reviewer's role")
        now = {f: export.sha256_file(d / f) for f in models.reviewed(M) if (d / f).exists()}
        if r.get("files") != now or r.get("model_version") != man["model_version"]:
            fails.append("the model's files changed since the reviewer signed: the review is of another fit")
    if fails:
        return Result(cid, fail_level(cid), "; ".join(fails), value=len(fails), details=fails)
    return Result(cid, "PASS", f"model card, inventory entry and the sign-off of {json.loads(rv.read_text(encoding='utf-8'))['reviewer']} "
                               f"are complete for {man['model_version']}")

"""Gate G5 (Release, per model), built in P4 for M1 and M2, in P5 for M3 and in P6 for M4 and M5: validation on data the fit
never saw, and the documents. G5.5 (the blend) is M3's; G5.6 (the coverage of the reserve range) is M4's. M4's
and M5's readings of the other checks are in m4c.py and m5c.py.

ctx: as gate G4 (meritai/checks/g4.py). The holdout figures are added up again here from the holdout tables."""
import hashlib
import json
import math
from pathlib import Path

from .. import control, export, modeldata, models
from ..gates import Result, check, fail_level
from .g4 import SHOW, _seg, missing, nothing_fitted, num, rows


def _hold(ctx):
    return rows(ctx, {"M1": "m1_holdout", "M2": "m2_holdout", "M3": "m3_holdout"}[ctx["model"]])


def _rescored(ctx):
    """M3: the three holdout errors worked out again from the scored policyholders (m3_scored).
    {(market, segment, kind, subject): {"n", "error_blend", "error_pool", "error_own"}}."""
    acc = {}
    for r in rows(ctx, "m3_scored"):
        ly, a, own, z = (num(r[c]) for c in ("ly", "actual_ratio", "own_ratio", "z"))
        if None in (ly, a, own, z) or ly <= 0:
            continue
        t = acc.setdefault((r["market"], r["segment"], r["kind"], r["subject"]), [0, 0.0, 0.0, 0.0, 0.0])
        t[0] += 1
        t[1] += ly
        t[2] += ly * (a - (z * own + 1.0 - z)) ** 2
        t[3] += ly * (a - 1.0) ** 2
        t[4] += ly * (a - own) ** 2
    return {k: {"n": t[0], "error_blend": math.sqrt(t[2] / t[1]), "error_pool": math.sqrt(t[3] / t[1]),
                "error_own": math.sqrt(t[4] / t[1])} for k, t in acc.items()}


def _agrees(r, again):
    """A row of m3_holdout against the errors worked out again: None when they agree, else what differs."""
    tol = modeldata.spec()["common"]["tie"]["rel_tolerance"]
    g = again.get((r["market"], r["segment"], r["kind"], r["subject"]))
    n = int(num(r["policyholders"]) or 0)
    if g is None:
        return None if n == 0 else "no scored policyholder behind it"
    if g["n"] != n:
        return f"{n} policyholders in the table, {g['n']} scored"
    for c in ("error_blend", "error_pool", "error_own"):
        v = num(r[c])
        if v is None or abs(v - g[c]) > tol * max(abs(v), abs(g[c]), 1e-12):
            return f"{c.replace('_', ' ')} is {r[c] or 'empty'} in the table and {g[c]:.6g} from the scored policyholders"
    return None


def _pooled(rs, col):
    """Root of the life-year weighted mean squared error over holdout rows that each carry such an error."""
    w = t = 0.0
    for r in rs:
        e, ly = num(r[col]), num(r["ly"]) or 0.0
        if e is not None and ly > 0:
            w += ly
            t += ly * e * e
    return math.sqrt(t / w) if w > 0 else None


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
    if ctx["model"] == "M4":
        from . import m4c
        return m4c.g5_1(ctx)
    if ctx["model"] == "M5":
        from . import m5c
        return m5c.g5_1(ctx)
    T = control.threshold(cid)
    M = ctx["model"]
    whole = models.m1.ALL
    col = "expected_blend" if M == "M3" else "expected"
    hs = [r for r in _hold(ctx) if r["kind"] == "out_of_time" and (M == "M3" or (r["group"] if M == "M1" else r["benefit"]) == whole)]
    fails, seen = [], []
    for r in hs:
        ae = _ae(num(r["actual"]), num(r[col]))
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
    if ctx["model"] == "M4":
        from . import m4c
        return m4c.g5_2(ctx)
    if ctx["model"] == "M5":
        from . import m5c
        return m5c.g5_2(ctx)
    T = control.threshold(cid)
    out, n = [], 0
    if ctx["model"] == "M1":
        lv = [(f"{_seg(r)} / {r['group']}", r) for r in _hold(ctx) if r["kind"] == "out_of_time" and r["group"] != models.m1.ALL]
    elif ctx["model"] == "M3":
        lv = [(f"{_seg(r)} / {r['factor']} = {r['level']}", r) for r in rows(ctx, "m3_levels")]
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
    if ctx["model"] == "M4":
        from . import m4c
        return m4c.g5_3(ctx)
    if ctx["model"] == "M5":
        from . import m5c
        return m5c.g5_3(ctx)
    M = ctx["model"]
    if M == "M3":
        hs = [r for r in _hold(ctx) if r["kind"] == "out_of_cedant"]
        fails, seen = [], []
        again = _rescored(ctx)
        fails += [f"{_seg(r)}, cedant left out {r['subject']}: the holdout table does not agree with the scored policyholders "
                  f"({_agrees(r, again)})" for r in hs if _agrees(r, again)]
        for mk, sg in sorted({(r["market"], r["segment"]) for r in hs}):
            rs = [r for r in hs if (r["market"], r["segment"]) == (mk, sg)]
            scored = [r for r in rs if num(r["error_blend"]) is not None and num(r["error_pool"]) is not None]
            b, p_, o = _pooled(scored, "error_blend"), _pooled(scored, "error_pool"), _pooled(scored, "error_own")
            if b is None or p_ is None:
                fails.append(f"{mk} / {sg}: no cedant left out could be scored")
            elif len(scored) < len(rs):
                fails.append(f"{mk} / {sg}: {len(rs) - len(scored)} of {len(rs)} cedant(s) left out could not be scored")
            elif b > p_ + 1e-12:
                fails.append(f"{mk} / {sg}: the blend's error is {b:.4f}, the pool expectation alone {p_:.4f} ({len(scored)} cedant(s) left out)")
            else:
                seen.append(f"{mk} / {sg}: blend {b:.4f}, pool expectation alone {p_:.4f}, own experience alone "
                            f"{'not scored' if o is None else format(o, '.4f')} ({len(scored)} of {len(rs)} cedant(s) scored)")
        if not hs:
            fails.append("no cedant was left out")
        if fails:
            return Result(cid, fail_level(cid), f"predicting the policyholders of a cedant left out: {'; '.join(fails[:SHOW])}", value=len(fails), details=fails)
        return Result(cid, "PASS", f"error on the policyholders of a cedant left out of the base rates and of K: {'; '.join(seen[:SHOW])}")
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
    if ctx["model"] == "M4":
        from . import m4c
        return m4c.not_applicable(cid)
    if ctx["model"] == "M5":
        from . import m5c
        return m5c.not_applicable(cid)
    fails, seen = [], []
    if ctx["model"] == "M3":
        return Result(cid, "PASS", "not applicable to M3: its measure against today's method is the error of the blend against "
                                   "the pool expectation alone and own experience alone, which is G5.5")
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


# ------------------------------------------------------------------------------------------------------------ G5.5
@check("G5.5")
def g5_5(ctx):
    cid = "G5.5"
    bad = missing(cid, ctx)
    if bad:
        return bad
    scope = modeldata.spec()["common"]["gate_scope"][cid]
    if ctx["model"] not in scope:
        return Result(cid, "PASS", f"not applicable to {ctx['model']}: the check is of the credibility blend ({', '.join(scope)})")
    bad = nothing_fitted(cid, ctx)
    if bad:
        return bad
    hs = [r for r in _hold(ctx) if r["kind"] == "out_of_time"]
    fails, seen = [], []
    again = _rescored(ctx)
    for r in hs:
        b, p_, o = num(r["error_blend"]), num(r["error_pool"]), num(r["error_own"])
        if None in (b, p_, o) or not (num(r["policyholders"]) or 0):
            fails.append(f"{_seg(r)}: the held-out year could not be scored ({r['note'] or 'no policyholder with enough years before it'})")
            continue
        odd = _agrees(r, again)
        if odd:
            fails.append(f"{_seg(r)}: the holdout table does not agree with the scored policyholders ({odd})")
            continue
        g = again[(r["market"], r["segment"], r["kind"], r["subject"])]     # the verdict rests on the figures worked out here
        b, p_, o = g["error_blend"], g["error_pool"], g["error_own"]
        txt = (f"{_seg(r)}: on UW year {r['subject']}, {num(r['policyholders']):,.0f} policyholders, the blend's error is {b:.4f}, "
               f"the pool expectation alone {p_:.4f}, own experience alone {o:.4f}")
        (seen if b < p_ and b < o else fails).append(txt)
    if not hs:
        fails.append("no out-of-time holdout was run")
    if fails:
        return Result(cid, fail_level(cid), f"the blend does not beat both extremes: {'; '.join(fails[:SHOW])}", value=len(fails), details=fails)
    return Result(cid, "PASS", "; ".join(seen[:SHOW]))


# ------------------------------------------------------------------------------------------------------------ G5.6
@check("G5.6")
def g5_6(ctx):
    cid = "G5.6"
    bad = missing(cid, ctx)
    if bad:
        return bad
    scope = modeldata.spec()["common"]["gate_scope"][cid]
    if ctx["model"] not in scope:
        return Result(cid, "PASS", f"not applicable to {ctx['model']}: the check is of the reserve range ({', '.join(scope)})")
    bad = nothing_fitted(cid, ctx)
    if bad:
        return bad
    from . import m4c
    return m4c.g5_6(ctx)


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

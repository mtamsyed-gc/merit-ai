"""Gate G6 (Client output), built in P5: one client's prediction (meritai/client.py) before it goes anywhere.

ctx keys:
  pool_dir         the pool folder
  pool_id          the client
  prediction_dir   <pool>/client/<client snapshot>/<pool id>/prediction/<scenario>

Each check reads the files of the prediction and, where it can, goes back to the snapshot lists, the inventory and the
released models' own files rather than trusting what the run wrote down. No result names another cedant."""
import csv
import datetime as dt
import json
import math
import re
from pathlib import Path

from .. import bench, client, control, export, m3, modeldata, models, pool
from .. import contract as K
from ..gates import Result, check, fail_level

SHOW = 8


def missing(cid, ctx):
    lack = [k for k in ("pool_dir", "pool_id", "prediction_dir") if ctx.get(k) is None]
    if lack:
        return Result(cid, "STOP", f"this check runs on a client prediction; not given: {', '.join(lack)}")
    d = Path(ctx["prediction_dir"])
    gone = [f for f in client.FILES + [client.MANIFEST] if not (d / f).exists()]
    if gone:
        return Result(cid, "STOP", f"prediction file(s) missing: {', '.join(gone)}")
    m = man(ctx)
    if m.get("client") != ctx["pool_id"]:
        return Result(cid, "STOP", "the prediction in this folder is of another client")
    return None


def man(ctx):
    return json.loads((Path(ctx["prediction_dir"]) / client.MANIFEST).read_text(encoding="utf-8"))


def rows(ctx, name):
    with open(Path(ctx["prediction_dir"]) / f"{name}.csv", newline="", encoding="utf-8") as f:
        return [dict(r) for r in csv.DictReader(f)]


def num(x):
    try:
        v = float(x)
    except (TypeError, ValueError):
        return None
    return v if math.isfinite(v) else None


def _seg(r):
    return f"{r['market']} / {r['segment']}"


def predicted(ctx):
    return [r for r in rows(ctx, "prediction") if r["status"] == "predicted"]


LOAD = modeldata.spec()["client"]["large_loss"]["model"]


def _used(m):
    """The models a prediction must account for: those of the prior, and the large-loss model when it read one."""
    return list(modeldata.spec()["client"]["prior"]["models"]) + ([LOAD] if LOAD in (m.get("models") or {}) else [])


def nothing(cid, ctx):
    if predicted(ctx):
        return None
    why = "; ".join(sorted({r["status"][15:] for r in rows(ctx, "prediction")})[:3]) or "the client has no segment"
    return Result(cid, "STOP", f"nothing was predicted ({why})")


# ------------------------------------------------------------------------------------------------------------ G6.1
@check("G6.1")
def g6_1(ctx):
    cid = "G6.1"
    bad = missing(cid, ctx)
    if bad:
        return bad
    m = man(ctx)
    pid, csid = ctx["pool_id"], m["client_snapshot"]
    try:
        snap = pool.load_snapshot(ctx["pool_dir"], csid)
    except pool.PoolError as e:
        return Result(cid, "STOP", f"the client's snapshot cannot be read: {e}")
    cur = snap["current"].get(pid)
    sub = [s for s in snap["submissions"] if s["folder"] == cur]
    fails = []
    if not sub:
        fails.append(f"{pid} has no submission in snapshot {csid}")
    elif sub[0]["gate_outcome"] != "PASS":
        fails.append(f"gate G1 of the client's run is {sub[0]['gate_outcome']}, not PASS")
    base = Path(ctx["pool_dir"]) / "base" / csid
    mf = base / "base_manifest.json"
    if not mf.exists():
        fails.append("the client's snapshot has no base tables")
    else:
        bm = json.loads(mf.read_text(encoding="utf-8"))
        g2 = bm.get("g2")
        if not isinstance(g2, dict) or g2.get(pid) != "PASS":
            fails.append(f"gate G2 of the client's base tables is {g2.get(pid, 'not run') if isinstance(g2, dict) else 'not run'}, not PASS")
        now = {f: export.sha256_file(base / f) if (base / f).exists() else None for f in sorted(bm.get("files", {}))}
        if now != bm.get("files") or bm.get("files") != m.get("client_base_files"):
            fails.append("the base tables are not the ones the prediction was made from")
    if fails:
        return Result(cid, fail_level(cid), "; ".join(fails), value=len(fails), details=fails)
    return Result(cid, "PASS", f"the client's run passed gate G1 and its base tables gate G2 in snapshot {csid}")


# ------------------------------------------------------------------------------------------------------------ G6.2
@check("G6.2")
def g6_2(ctx):
    cid = "G6.2"
    bad = missing(cid, ctx)
    if bad:
        return bad
    m = man(ctx)
    psid, as_of = m["prior_snapshot"], m["form"]["as_of"]
    rel = modeldata.spec()["inventory"]["statuses"]["released"]
    fails, seen = [], []
    for M in _used(m):
        rec = (m.get("models") or {}).get(M)
        ent = models.entry(ctx["pool_dir"], M, psid)
        d = models.folder(ctx["pool_dir"], psid, M)
        if rec is None:
            fails.append(f"{M}: the prediction does not say which version it used")
            continue
        if ent is None or ent["status"] != rel or ent["version"] != rec["model_version"]:
            fails.append(f"{rec['model_version']} is not released")
            continue
        if not (d / models.MANIFEST).exists() or export.sha256_file(d / models.MANIFEST) != ent["manifest_sha256"] \
                or {f: export.sha256_file(d / f) for f in models.reviewed(M) if (d / f).exists()} != rec["files"]:
            fails.append(f"{rec['model_version']}: its files are not the released ones the prediction was made from")
            continue
        mm = json.loads((d / models.MANIFEST).read_text(encoding="utf-8"))      # the released manifest (hash held above)
        try:
            models._unchanged(d, mm)
        except models.ModelError as e:
            fails.append(f"{rec['model_version']}: {str(e).split(':')[0]} (the released files are frozen)")
            continue
        if M != LOAD and (mm.get("large_claim_cap") or {}).get("aed") != m.get("large_claim_cap_aed"):
            fails.append(f"{rec['model_version']} was fitted at another large-claim cap than the client's experience was capped at")
            continue
        if M == LOAD:      # the large-loss model records no cap: it must hold a line at the cap in force for every market it fitted
            try:
                _r, lines, _w, tails = client.large_loss(ctx["pool_dir"], psid, m.get("large_claim_cap_aed"))
            except client.ClientError as e:
                fails.append(f"{rec['model_version']} cannot be read again: {e}")
                continue
            if any(not any(k[0] == mk for k in lines) for mk in tails):
                fails.append(f"{rec['model_version']} holds no line at the large-claim cap the client's experience was capped at: "
                             f"it was fitted at another cap")
                continue
        try:
            current = dt.date.fromisoformat(str(ent.get("next_review", ""))) >= dt.date.fromisoformat(str(as_of))
        except ValueError:
            current = False
        nr = ent.get("next_review", "")
        if not current:
            fails.append(f"{rec['model_version']} is past its review date ({nr or 'none given'}; this run is held against {as_of})")
            continue
        seen.append(f"{rec['model_version']} (next review {nr})")
    if fails:
        return Result(cid, fail_level(cid), "; ".join(fails), value=len(fails), details=fails)
    return Result(cid, "PASS", f"every model used is released and inside its review date on {as_of}: {'; '.join(seen)}")


# ------------------------------------------------------------------------------------------------------------ G6.3
@check("G6.3")
def g6_3(ctx):
    cid = "G6.3"
    bad = missing(cid, ctx)
    if bad:
        return bad
    m = man(ctx)
    pid, psid = ctx["pool_id"], m["prior_snapshot"]
    try:
        snap = pool.load_snapshot(ctx["pool_dir"], psid)
    except pool.PoolError as e:
        return Result(cid, "STOP", f"the prior snapshot cannot be read: {e}")
    fails = []
    if any(s["pool_id"] == pid for s in snap["submissions"]):
        fails.append(f"the prior snapshot {psid} lists a submission of the client itself")
    for M in _used(m):
        mf = models.folder(ctx["pool_dir"], psid, M) / models.MANIFEST
        if not mf.exists():
            fails.append(f"{M} is not fitted on the prior snapshot")
            continue
        mm = json.loads(mf.read_text(encoding="utf-8"))
        if mm.get("snapshot_id") != psid or pid in mm.get("data_use", {}) or pid in mm.get("cedants", []):
            fails.append(f"{mm.get('model_version', M)} was fitted on data that holds the client")
    if fails:
        return Result(cid, fail_level(cid), "; ".join(fails), value=len(fails), details=fails)
    n = len({s["pool_id"] for s in snap["submissions"]})
    return Result(cid, "PASS", f"the prior snapshot {psid} lists {n} cedant(s) and no submission of the client; every model used "
                               f"was fitted on it", value=n)


# ------------------------------------------------------------------------------------------------------------ G6.4
def _client_cost(ctx):
    """{(market, segment): the client's capped cost in its base tables}, on the member-months the prediction reads
    (full use, developed, linked to a member): what the cost in the result and the cost not in it must add up to."""
    base = Path(ctx["pool_dir"]) / "base" / man(ctx)["client_snapshot"]
    bm = json.loads((base / "base_manifest.json").read_text(encoding="utf-8"))
    con = K.connect()
    try:
        modeldata.prepare(con, base, bm)
        got = con.execute("""SELECT coalesce(market, ''), coalesce(segment, ''), sum(capped) FROM mc
                             WHERE full_use AND mature AND linked AND pool_id = ? GROUP BY ALL ORDER BY ALL""",
                          [ctx["pool_id"]]).fetchall()
    finally:
        con.close()
    return {(str(a), str(b)): float(v or 0.0) for a, b, v in got}


def _client_ly(ctx):
    """{(market, segment): {month index: life-years}} of the client in its base tables, on the member-months the
    prediction reads (full use, developed): what the life-years of the window must add up from."""
    base = Path(ctx["pool_dir"]) / "base" / man(ctx)["client_snapshot"]
    bm = json.loads((base / "base_manifest.json").read_text(encoding="utf-8"))
    con = K.connect()
    try:
        modeldata.prepare(con, base, bm)
        got = con.execute("""SELECT coalesce(market, ''), coalesce(segment, ''), midx, sum(ly) FROM mx
                             WHERE full_use AND mature AND pool_id = ? GROUP BY ALL ORDER BY ALL""", [ctx["pool_id"]]).fetchall()
    finally:
        con.close()
    out = {}
    for a, b, mi, v in got:
        out.setdefault((str(a), str(b)), {})[int(mi)] = float(v or 0.0)
    return out


@check("G6.4")
def g6_4(ctx):
    cid = "G6.4"
    bad = missing(cid, ctx) or nothing(cid, ctx)
    if bad:
        return bad
    T = control.threshold(cid)
    dom = rows(ctx, "prediction_domain")
    out, seen = [], []
    psid = man(ctx)["prior_snapshot"]
    try:                                       # M2's released tables, read again: the table by level is held against them
        priors, _b, _f, levels_z = client.prior_tables({M: models.folder(ctx["pool_dir"], psid, M)
                                                        for M in modeldata.spec()["client"]["prior"]["models"]})
    except (OSError, KeyError, ValueError) as e:
        return Result(cid, "STOP", f"the tables of the prior's models cannot be read: {e}")
    tol = modeldata.spec()["common"]["tie"]["rel_tolerance"]
    for r in predicted(ctx):
        rec = num(r["outside_domain_share"])
        mine = [x for x in dom if (x["market"], x["segment"]) == (r["market"], r["segment"])]
        by, worst = {}, []
        pr = priors.get((r["market"], r["segment"])) or {"benefits": [], "rel": {}}
        for x in mine:
            z, w = num(x["z"]), num(x["window_ly"]) or 0.0
            zt = levels_z.get((r["market"], r["segment"], x["factor"], x["level"]))
            if (x["in_table"] == "yes") != (x["level"] in client.known_levels(pr, x["factor"])) or (z is None) != (zt is None) \
                    or (z is not None and abs(z - zt) > tol * max(abs(zt), 1.0)):
                return Result(cid, "STOP", f"{_seg(r)}: the table by level does not agree with M2's released tables on "
                                           f"{x['factor']} = {x['level']}")
            inside = x["in_table"] == "yes" and z is not None and z >= T["z_low"]
            if (x["inside"] == "yes") != inside:
                return Result(cid, "STOP", f"{_seg(r)}: the table by level marks {x['factor']} = {x['level']} against its own figures")
            t = by.setdefault(x["factor"], [0.0, 0.0])
            t[0] += w
            if not inside:
                t[1] += w
                worst.append((w, f"{x['factor']} = {x['level']} ({'not in the table' if x['in_table'] != 'yes' else 'Z ' + (x['z'] or 'not measured')})"))
        shares = [b / a for a, b in by.values() if a > 0]
        if rec is None or not mine or rec < max(shares, default=0.0) - 1e-5 or rec > min(1.0, sum(shares)) + 1e-5:
            return Result(cid, "STOP", f"{_seg(r)}: the recorded share outside the model's domain does not agree with the table by level")
        txt = f"{_seg(r)}: {rec:.1%} of the window's life-years"
        if rec > T["out_of_domain_share_max"]:
            out.append(txt + ": " + "; ".join(t for _w, t in sorted(worst, reverse=True)[:SHOW]))
        else:
            seen.append(txt)
    # owner 2026-12-24 (Q84): the client's cost that is not in the result (benefit groups the models do not cover, cost
    # with no exposure behind it), against its whole cost. The whole cost is worked out again from the base tables.
    fl, st = T["cost_not_in_result_flag_above"], T["cost_not_in_result_stop_above"]
    try:
        whole = _client_cost(ctx)
    except Exception as e:
        return Result(cid, "STOP", f"the client's cost cannot be worked out again from its base tables ({type(e).__name__})")
    over, stop, cost = [], [], []
    for r in predicted(ctx):
        left, share, act = num(r["cost_not_in_result"]) or 0.0, num(r["cost_not_in_result_share"]), num(r["actual"]) or 0.0
        want = left / (left + act) if left + act > 0 else 0.0
        if share is None or left < 0 or act < 0 or abs(share - want) > 1e-5:
            return Result(cid, "STOP", f"{_seg(r)}: the recorded share of cost not in the result does not agree with the amounts beside it")
        base = whole.get((r["market"], r["segment"]), 0.0)
        if abs(left + act - base) > tol * max(abs(base), abs(left + act), 1.0):
            return Result(cid, "STOP", f"{_seg(r)}: the cost in the result and the cost not in it do not add up to the client's cost "
                                       f"in its base tables")
        txt = f"{_seg(r)}: {share:.1%} of the client's cost is not in the result ({r['benefits_not_in_result'] or 'none'})"
        (stop if share > st else over if share > fl else cost).append(txt)
    if stop:
        return Result(cid, "STOP", f"more than {st:.0%} of the client's cost is not in the result (benefit groups the models do not "
                                   f"cover, or cost with no exposure behind it), while the premium is whole: "
                                   f"{'; '.join(stop)}", value=len(stop), details=stop)
    if out or over:
        said = []
        if out:
            said.append(f"partly outside model domain (more than {T['out_of_domain_share_max']:.0%} on levels M2's table does not "
                        f"hold or with Z under {T['z_low']}): {'; '.join(out)}")
        if over:
            said.append(f"more than {fl:.0%} of the client's cost is not in the result (benefit groups the models do not cover, or "
                        f"cost with no exposure behind it), while the premium is whole: {'; '.join(over)}")
        return Result(cid, fail_level(cid), "; ".join(said), value=len(out) + len(over), details=out + over)
    return Result(cid, "PASS", f"inside the model's domain (at most {T['out_of_domain_share_max']:.0%} outside): {'; '.join(seen)}; "
                               f"cost not in the result at most {fl:.0%}: {'; '.join(cost)}")


# ------------------------------------------------------------------------------------------------------------ G6.5
@check("G6.5")
def g6_5(ctx):
    cid = "G6.5"
    bad = missing(cid, ctx) or nothing(cid, ctx)
    if bad:
        return bad
    fails = []
    m = man(ctx)
    try:
        rec5, lines5, why5, tails5 = client.large_loss(ctx["pool_dir"], m["prior_snapshot"], m.get("large_claim_cap_aed"))
    except client.ClientError as e:
        return Result(cid, fail_level(cid), f"the large-loss model cannot be read again: {e}")
    try:
        lys = _client_ly(ctx)
    except Exception as e:
        return Result(cid, "STOP", f"the client's life-years cannot be worked out again from its base tables ({type(e).__name__})")
    tol = modeldata.spec()["common"]["tie"]["rel_tolerance"]
    no_tail = 0
    said = (m.get("models") or {}).get(LOAD)
    if rec5 is None and said is not None:
        fails.append(f"the prediction says it read {said.get('model_version', LOAD)}, which is not released on the prior snapshot")
    elif rec5 is not None and said is None:
        fails.append(f"{rec5['model_version']} is released on the prior snapshot and the prediction did not read it: run it again")
    elif rec5 is not None and (said.get("model_version"), said.get("files")) != (rec5["model_version"], rec5["files"]):
        fails.append(f"the prediction read another {LOAD} than the one released on the prior snapshot")
    elif rec5 is None and ((m.get("large_loss") or {}).get("why") or "") != why5:
        fails.append(f"the prediction gives another reason for a load of 0 than the inventory gives now ({LOAD} is "
                     f"{'fitted and not released' if why5 == 'not_released' else 'not fitted'} on the prior snapshot): run it again")
    for r in predicted(ctx):
        wl = num(r["window_ly"]) or 0.0
        try:
            a, b = m3.month_index(r["window_from"]), m3.month_index(r["window_to"])
            base_ly = math.fsum(v for k, v in lys.get((r["market"], r["segment"]), {}).items() if a <= k <= b)
        except ValueError:
            base_ly = None
        if base_ly is None or abs(base_ly - wl) > tol * max(base_ly, wl, 1.0):
            fails.append(f"{_seg(r)}: the life-years of the window are not those of the client's base tables")
            continue
        per, want, src = client.load_of(lines5, r["market"], r["segment"], wl) if not fails else (None, None, "")
        why = client.why_of(rec5, why5, lines5, tails5, r["market"], r["segment"])
        no_tail += why == "no_tail"
        if not fails and why == "other_cap":
            fails.append(f"{_seg(r)}: {LOAD} holds a tail for the market and no line at the large-claim cap in force")
        elif not fails and r.get("large_loss_why", "") != why:
            fails.append(f"{_seg(r)}: the reason given for the large-loss load is not the one the released {LOAD} gives now")
        elif not fails and per is not None and r.get("large_loss_basis", "") != src:
            fails.append(f"{_seg(r)}: where the cost above the cap is said to come from is not the line {LOAD}'s table gives")
        if not fails and num(r["large_loss_per_ly"]) != per:
            fails.append(f"{_seg(r)}: the cost above the cap per life-year is not the one {LOAD}'s table gives"
                         if per is not None else f"{_seg(r)}: a cost above the cap is given although no released {LOAD} holds one")
        elif not fails and num(r["large_loss_load"]) != want:
            fails.append(f"{_seg(r)}: the large-loss load is not {LOAD}'s cost above the cap per life-year x the window's life-years")
        v = {k: num(r[k]) for k in ("pool_expectation", "client_adjustment", "large_loss_load", "result", "z", "own_ratio",
                                    "result_lo", "result_hi", "projected_premium", "projected_lr")}
        if None in [v[k] for k in ("pool_expectation", "client_adjustment", "large_loss_load", "result", "z", "own_ratio")]:
            fails.append(f"{_seg(r)}: a component is missing")
            continue
        if v["pool_expectation"] * v["client_adjustment"] + v["large_loss_load"] != v["result"]:
            fails.append(f"{_seg(r)}: pool expectation x client adjustment + large-loss load is "
                         f"{v['pool_expectation'] * v['client_adjustment'] + v['large_loss_load']:,.2f}, the result {v['result']:,.2f}")
        if abs(v["z"] * v["own_ratio"] + 1.0 - v["z"] - v["client_adjustment"]) > 1.5e-6:
            fails.append(f"{_seg(r)}: the client adjustment is not Z x own ratio + 1 - Z")
        if v["result_lo"] is None or v["result_hi"] is None or not (v["result_lo"] <= v["result"] <= v["result_hi"]):
            fails.append(f"{_seg(r)}: the result is not inside its own range")
        if v["projected_lr"] is not None and (not v["projected_premium"] or abs(v["result"] / v["projected_premium"] - v["projected_lr"]) > 1e-6):
            fails.append(f"{_seg(r)}: the loss ratio is not the result over the projected premium")
    if fails:
        return Result(cid, fail_level(cid), "; ".join(fails[:SHOW]), value=len(fails), details=fails)
    n = len(predicted(ctx))
    if rec5 is None:
        said = f"0: no {LOAD} is released on the prior snapshot ({'fitted and not released' if why5 == 'not_released' else 'not fitted'})"
    elif no_tail == n:
        said = f"0: {rec5['model_version']} holds no tail for the market of any segment"
    else:
        said = (f"{rec5['model_version']}'s cost above the cap per life-year x the window's life-years (those of the base tables), "
                f"worked out again" + (f"; 0 in {no_tail} segment(s) whose market it holds no tail for" if no_tail else ""))
    return Result(cid, "PASS", f"pool expectation x client adjustment + large-loss load = the result, exactly, in {n} segment(s); "
                               f"the large-loss load is {said}")


# ------------------------------------------------------------------------------------------------------------ G6.6
@check("G6.6")
def g6_6(ctx):
    cid = "G6.6"
    bad = missing(cid, ctx) or nothing(cid, ctx)
    if bad:
        return bad
    m = man(ctx)
    R = modeldata.spec()["client"]["z_rule"]
    f3 = models.folder(ctx["pool_dir"], m["prior_snapshot"], "M3") / "m3_fit.csv"
    if not f3.exists():
        return Result(cid, "STOP", "the released M3 of the prior cannot be read: no K to hold Z against")
    with open(f3, newline="", encoding="utf-8") as f:
        ks = {(r["market"], r["segment"]): num(r["k"]) for r in csv.DictReader(f)}
    high, seen = [], []
    for r in predicted(ctx):
        z, w, k = num(r["z"]), num(r["ly"]), ks.get((r["market"], r["segment"]))
        if z is None or w is None or not k or not (0.0 <= z <= 1.0) or abs(z - w / (w + k)) > 1e-5 or abs((num(r["k"]) or 0) / k - 1) > 1e-9:
            return Result(cid, "STOP", f"{_seg(r)}: Z does not follow from the client's life-years and the released K (Z = w / (w + K))")
        txt = f"{_seg(r)}: Z = {z:.3f} from {w:,.0f} life-years against K = {k:,.0f}"
        (high if z > R["flag_above"] else seen).append(txt)
    if high:
        return Result(cid, fail_level(cid), f"{'; '.join(high)}. Z is above {R['flag_above']}: the owner's rule on what a small client "
                                            f"is has not been set, so the client actuary reads this figure against the client's size",
                      value=len(high), details=high)
    return Result(cid, "PASS", f"Z is between 0 and 1, follows from the client's size and is not above {R['flag_above']}: {'; '.join(seen)}")


# ------------------------------------------------------------------------------------------------------------ G6.7
@check("G6.7")
def g6_7(ctx):
    cid = "G6.7"
    bad = missing(cid, ctx)
    if bad:
        return bad
    m = man(ctx)
    pid = ctx["pool_id"]
    d = Path(ctx["prediction_dir"])
    others = sorted({r["pool_id"] for r in pool.accepted(ctx["pool_dir"])} - {pid})
    fails = []
    for f in client.FILES + [client.MANIFEST]:
        txt = (d / f).read_text(encoding="utf-8")
        hit = [o for o in others if re.search(r"(?<![A-Za-z0-9])" + re.escape(o) + r"(?![A-Za-z0-9])", txt)]
        if hit:
            fails.append(f"{f} names {len(hit)} other cedant(s)")
    if any(r["pool_id"] != pid for r in rows(ctx, "prediction_policyholders")):
        fails.append("the list of policyholders holds a policyholder of another cedant")
    cls = modeldata.spec()["client"]["disclosure"]["class"]
    cells = models.folder(ctx["pool_dir"], m["prior_snapshot"], "M3") / models.CELLS["M3"]
    if not cells.exists():
        fails.append("the prior's policyholder-years cannot be read: its standing under the disclosure rule is not shown")
    else:
        con = K.connect()
        try:
            q = con.execute("SELECT market, segment, pool_id, sum(ly) FROM (SELECT DISTINCT market, segment, pool_id, policyholder_token, "
                            "uwy, ly FROM read_parquet(?)) GROUP BY ALL ORDER BY ALL", [str(cells)]).fetchall()
        finally:
            con.close()
        for r in predicted(ctx):
            ly = [x[3] for x in q if (x[0], x[1]) == (r["market"], r["segment"]) and x[3] and x[3] > 0]
            tot = math.fsum(ly)
            if not bench.discloses(cls, len(ly), max(ly) / tot if tot > 0 else None, tot):
                fails.append(f"{_seg(r)}: the prior behind the pool expectation does not meet the {cls} disclosure class "
                             f"({len(ly)} cedant(s), largest share {max(ly) / tot if tot > 0 else 0:.0%}, {tot:,.0f} life-years)")
    # the second market figure an output can show: the large-loss model's cost above the cap per life-year (spec disclosure)
    loaded = [r for r in predicted(ctx) if num(r.get("large_loss_per_ly")) is not None]
    if loaded:
        LLS = modeldata.spec()["client"]["large_loss"]
        try:
            ex = client._read(models.folder(ctx["pool_dir"], m["prior_snapshot"], LOAD), LLS["exposure_table"])
        except (OSError, KeyError, ValueError):
            ex = None
        if ex is None:
            fails.append(f"the life-years behind {LOAD}'s cost above the cap cannot be read: its standing under the disclosure rule is not shown")
        for r in loaded if ex is not None else []:
            whole = r.get("large_loss_basis", "").endswith("the market's line")
            by = {}
            for x in ex:
                if x["market"] == r["market"] and (whole or x["segment"] == r["segment"]) and str(x.get("in_fit")) == "1":
                    by[x["pool_id"]] = by.get(x["pool_id"], 0.0) + (num(x["life_years"]) or 0.0)
            ly = [v for v in by.values() if v > 0]
            tot = math.fsum(ly)
            if pid in by:
                fails.append(f"{_seg(r)}: {LOAD}'s cost above the cap rests on life-years of the client itself")
            elif not bench.discloses(cls, len(ly), max(ly) / tot if tot > 0 else None, tot):
                fails.append(f"{_seg(r)}: the life-years behind {LOAD}'s cost above the cap do not meet the {cls} disclosure class "
                             f"({len(ly)} cedant(s), largest share {max(ly) / tot if tot > 0 else 0:.0%}, {tot:,.0f} life-years)")
    if fails:
        return Result(cid, fail_level(cid), "; ".join(fails), value=len(fails), details=fails)
    return Result(cid, "PASS", f"no other cedant is named in any file of the prediction, and the pool expectation rests on a prior "
                               f"that meets the {cls} disclosure class"
                               + (f"; so do the life-years behind {LOAD}'s cost above the cap in {len(loaded)} segment(s)" if loaded else ""))


# ------------------------------------------------------------------------------------------------------------ G6.8
@check("G6.8")
def g6_8(ctx):
    cid = "G6.8"
    bad = missing(cid, ctx)
    if bad:
        return bad
    m = man(ctx)
    d = Path(ctx["prediction_dir"])
    S = modeldata.spec()["client"]
    txt = (d / "prediction.md").read_text(encoding="utf-8")
    f = m.get("form") or {}
    fails = [f"the section '{s}' is missing" for s in S["texts"]["sections"] if f"## {s}" not in txt]
    for r in predicted(ctx):
        for k in ("result", "result_lo", "result_hi"):
            if client._money(r[k]) not in txt:
                fails.append(f"{_seg(r)}: the {'result' if k == 'result' else 'range'} is not printed")
    for r in predicted(ctx):
        if client.left_out_line(r) not in txt:
            fails.append(f"{_seg(r)}: what of the client's cost is not in the result is not printed")
        if client.large_loss_line(r, m) not in txt:
            fails.append(f"{_seg(r)}: where the large-loss load comes from is not printed")
    if not client.signed() and S["texts"]["unsigned"].format(spec=S["spec_version"]) not in txt:
        fails.append("the spec of the client run is not signed and the output does not say so")
    if f.get("as_of_typed") and S["texts"]["as_of"].format(date=f.get("as_of")) not in txt:
        fails.append("the typed as-of date is not printed with the overrides")
    for what, v in (("client snapshot", m.get("client_snapshot")), ("prior snapshot", m.get("prior_snapshot")),
                    ("as-of date", f.get("as_of")), ("person who prepared it", f.get("prepared_by")), ("scenario", f.get("scenario"))):
        if not v or str(v) not in txt:
            fails.append(f"the {what} is not printed")
    for M, v in sorted((m.get("models") or {}).items()):
        if v["model_version"] not in txt:
            fails.append(f"the version of {M} is not printed")
    if sorted(m.get("models") or {}) != sorted(_used(m)):
        fails.append("the models used are not all named")
    if f.get("trend") is not None and f"{float(f['trend']):+.1%}" not in txt:
        fails.append("the typed trend is not printed")
    if f.get("rate_change") and f"{float(f['rate_change']):+.1%}" not in txt:
        fails.append("the typed rate change is not printed")
    if f.get("target_start") and str(f["target_start"]) not in txt:
        fails.append("the typed target period is not printed")
    for k in S["not_included"] + ["large_loss"]:
        if S[k]["rule"] not in txt:
            fails.append(f"the statement on what is not included ({k}) is not printed")
    if export.sha256_file(d / "prediction.md") != (m.get("files") or {}).get("prediction.md"):
        fails.append("the printed result changed after the run wrote it")
    fails = sorted(set(fails))
    if fails:
        return Result(cid, fail_level(cid), "; ".join(fails[:SHOW]), value=len(fails), details=fails)
    return Result(cid, "PASS", "the result is printed with its range, both snapshots, the model versions, what was typed into the "
                               "run and what is not included")

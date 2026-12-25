"""Stream 6, client application: one client's prediction from released models (rules: control/models.json 'client').

predict() reads
  - the client's own member-months and claims from the base tables of a snapshot that holds it, and
  - M1, M2 and M3 as fitted on a snapshot that holds no submission of the client (the prior, SPEC Stream 6 step 2),
and writes to <pool>/client/<client snapshot>/<pool id>/prediction/<scenario>/:
  prediction.csv                per market segment: the result, its range and every component of it
  prediction_policyholders.csv  the client's policyholders as in M3's watch list, with the released K
  prediction_domain.csv         the window's life-years by level of each factor M2 uses, and whether the level is in
                                the model's domain (gate G6.4)
  prediction.md                 the result in plain words, with its range and its assumptions
  prediction_manifest.json      snapshots, model versions, what was typed, file hashes, rules in use
and appends one line to scenario_log.csv beside the scenarios. Gate G6 (meritai/checks/g6.py) is run on the output.

Nothing of a released model is changed here, and nothing is fitted: a client run only reads."""
import csv
import datetime as dt
import json
import math
import re
from pathlib import Path

from . import VERSION, control, export, m3, modeldata, models, pool
from . import contract as K
from .glm import sig

FILES = ["prediction.csv", "prediction_policyholders.csv", "prediction_domain.csv", "prediction.md"]
MANIFEST, LOG = "prediction_manifest.json", "scenario_log.csv"
STOPPED = "NOT_FOR_USE.txt"                  # written beside a prediction whose gate G6 did not pass
SEG = ["market", "segment"]
TAIL = ["client", "scenario", "client_snapshot", "prior_snapshot"]
COLS = SEG + ["status", "window_from", "window_to", "target_from", "target_months", "uw_years", "ly", "actual", "expected",
              "own_ratio", "k", "z", "badge", "client_adjustment", "window_ly", "window_expectation", "trend_factor",
              "pool_expectation", "large_loss_load", "large_loss_per_ly", "large_loss_basis", "large_loss_why", "result", "result_lo", "result_hi",
              "premium_window", "rate_change",
              "projected_premium", "projected_lr", "lr_lo", "lr_hi", "outside_domain_share", "benefits_in_result", "benefits_not_in_result",
              "cost_not_in_result", "cost_not_in_result_share"]
WATCH = [c for c in models.TABLES["M3"]["m3_watch"]]
DOMAIN = SEG + ["factor", "level", "window_ly", "in_table", "z", "inside"]
LOG_COLS = ["when", "client", "scenario", "prepared_by", "client_snapshot", "prior_snapshot", "target_from", "trend",
            "rate_change", "result", "projected_lr", "g6", "manifest_sha256", "meritai_version"]


class ClientError(Exception):
    pass


def spec():
    return modeldata.spec()["client"]


def folder(pool_dir, client_snapshot, pool_id, scenario):
    return Path(pool_dir) / "client" / client_snapshot / pool_id / "prediction" / scenario


def signed():
    s = spec()
    return bool(str(s.get("signed_by") or "").strip() and str(s.get("signed_on") or "").strip())


def stamp():
    s = spec()
    return s["spec_version"] if signed() else f"{s['spec_version']} ({modeldata.spec()['unsigned']['stamp']})"


def proposed_rules():
    out = []
    for k, v in sorted(spec().items()):
        if isinstance(v, dict) and ("proposed" in str(v.get("status", "")) or "open" in str(v.get("status", ""))):
            out.append(f"models.client.{k}")
    return out


def _read(d, table):
    with open(Path(d) / f"{table}.csv", newline="", encoding="utf-8") as f:
        return [dict(r) for r in csv.DictReader(f)]


def _num(x):
    try:
        v = float(x)
    except (TypeError, ValueError):
        return None
    return v if math.isfinite(v) else None


def prior_models(pool_dir, prior_snapshot):
    """The models of the prior as they stand: {model: {model_version, spec, status, next_review, manifest_sha256,
    files}}, and their folders. A model not fitted on that snapshot is an error (nothing to read)."""
    got, dirs = {}, {}
    for M in spec()["prior"]["models"]:
        d = models.folder(pool_dir, prior_snapshot, M)
        mf = d / models.MANIFEST
        if not mf.exists():
            raise ClientError(f"{M} is not fitted on the prior snapshot {prior_snapshot}: a client run reads released models")
        mm = json.loads(mf.read_text(encoding="utf-8"))
        try:
            models._unchanged(d, mm)             # the tables read are the ones the model wrote (and the review froze)
        except models.ModelError as e:
            raise ClientError(f"{M} on the prior snapshot {prior_snapshot}: {e}") from None
        ent = models.entry(pool_dir, M, prior_snapshot) or {}
        got[M] = {"model_version": mm["model_version"], "spec": mm["spec"], "status": ent.get("status", "not in the inventory"),
                  "next_review": ent.get("next_review", ""), "manifest_sha256": export.sha256_file(mf),
                  "large_claim_cap_aed": mm["large_claim_cap"]["aed"],
                  "files": {f: export.sha256_file(d / f) for f in models.reviewed(M) if (d / f).exists()}}
        dirs[M] = d
    return got, dirs


def prior_tables(dirs):
    """What a client run reads of the prior's models: (priors per segment, {segment: {benefit: base rate}}, M3's fit row
    per segment, {(market, segment, factor, level): Z on M2's held-out year})."""
    tab = {t: _read(dirs[M], t) for M, ts in models.READS.items() for t in ts}
    priors = m3.prior_from_tables(tab["m1_trend"], tab["m1_season"], tab["m1_fit"], tab["m2_relativities"], tab["m2_fit"])
    fit3 = {(r["market"], r["segment"]): r for r in _read(dirs["M3"], "m3_fit")}
    bases = {}
    for r in _read(dirs["M3"], "m3_bases"):
        bases.setdefault((r["market"], r["segment"]), {})[r["benefit"]] = float(r["base_rate"])
    levels_z = {}
    for r in _read(dirs["M2"], "m2_levels"):
        for lv in r["level"].split(m3.JOIN):
            levels_z[(r["market"], r["segment"], r["factor"], lv)] = _num(r["z"])
    return priors, bases, fit3, levels_z


def large_loss(pool_dir, prior_snapshot, cap):
    """Where the large-loss load comes from (spec large_loss): the model named there, when a version of it is released on
    the prior snapshot. Returns (record, lines, why, tails): the record as prior_models gives it for the other models, or
    None; {(market, segment): the row of its retention table at the cap}; when it is not read, the key of the spec's
    text that says why ('none': not fitted on that snapshot, 'not_released'); and the markets it holds a fitted tail for."""
    M = spec()["large_loss"]["model"]
    d = models.folder(pool_dir, prior_snapshot, M)
    mf = d / models.MANIFEST
    ent = models.entry(pool_dir, M, prior_snapshot)
    if not mf.exists() or ent is None:
        return None, {}, "none", set()
    if ent.get("status") != modeldata.spec()["inventory"]["statuses"]["released"]:
        return None, {}, "not_released", set()
    mm = json.loads(mf.read_text(encoding="utf-8"))
    try:
        models._unchanged(d, mm)                 # the tables read are the ones the model wrote (and the review froze)
    except models.ModelError as e:
        raise ClientError(f"{M} on the prior snapshot {prior_snapshot}: {e}") from None
    rec = {"model_version": mm["model_version"], "spec": mm["spec"], "status": ent.get("status", "not in the inventory"),
           "next_review": ent.get("next_review", ""), "manifest_sha256": export.sha256_file(mf),
           "files": {f: export.sha256_file(d / f) for f in models.reviewed(M) if (d / f).exists()}}
    at = {}
    for r in _read(d, spec()["large_loss"]["table"]):
        if _num(r["retention"]) == float(cap) and _num(r["cost_per_ly"]) is not None:
            at[(r["market"], r["segment"])] = r
    tails = {r["market"] for r in _read(d, "m5_fit") if r.get("status") == "fitted"}
    return rec, at, "", tails


def why_of(rec, why, lines, tails, market, segment):
    """Why a segment takes no large-loss load: '' when it takes one; the reason the model is not read ('none',
    'not_released'); 'no_tail' when the released model holds no fitted tail for the market; 'other_cap' when it holds
    one and its retention table has no line at the cap in force (it was fitted at another cap: no prediction)."""
    from . import m5
    if rec is None:
        return why
    if (market, segment) in lines or (market, m5.ALL) in lines:
        return ""
    return "other_cap" if market in tails else "no_tail"


def load_of(lines, market, segment, window_ly):
    """(cost above the cap per life-year, the load, where it is from) for one segment of the client: the segment's line
    of the retention table, else the market's; (None, 0.0, '') when the model holds neither. The load is worked out
    from the two figures as they are written, so that gate G6.5 can work it out again to the last digit."""
    from . import m5
    ll, src = lines.get((market, segment)), "segment"
    if ll is None:
        ll, src = lines.get((market, m5.ALL)), "market"
    if ll is None:
        return None, 0.0, ""
    per = float(ll["cost_per_ly"])
    return per, sig(per * float(window_ly)), f"{ll['basis']}; the {src}'s line"


def large_loss_line(r, man):
    """The sentence of prediction.md on the large-loss load of one segment (spec large_loss texts)."""
    T = spec()["large_loss"]["texts"]
    seg = f"{r['market']} / {r['segment']}"
    per, info = _num(r.get("large_loss_per_ly")), man.get("large_loss") or {}
    if per is None:
        why = r.get("large_loss_why") or info.get("why") or "no_tail"
        return T[why].format(seg=seg, model=info.get("model") or spec()["large_loss"]["model"])
    return T["line"].format(seg=seg, load=_money(r["large_loss_load"]), per_ly=f"AED {per:,.2f}", cap=_money(man["large_claim_cap_aed"]),
                            model=info.get("model"), basis=r["large_loss_basis"], ly=f"{float(r['window_ly']):,.0f}")


def known_levels(pr, factor):
    """The levels of a factor that M2's table of a segment holds (any benefit group of the prior)."""
    known = set()
    for b in pr["benefits"]:
        known |= set(pr["rel"].get(b, {}).get(factor, {}))
    return known


def left_out_line(r):
    """The sentence of prediction.md on what of the client's cost is not in the result (spec benefits)."""
    T = spec()["texts"]
    seg = f"{r['market']} / {r['segment']}"
    left = _num(r["cost_not_in_result"]) or 0.0
    if left <= 0:
        return T["left_out_none"].format(seg=seg, inside=r["benefits_in_result"])
    return T["left_out"].format(seg=seg, inside=r["benefits_in_result"], amount=_money(left),
                                share=f"{float(r['cost_not_in_result_share']):.1%}", names=r["benefits_not_in_result"])


def _domain(ew, pr, levels_z, z_low):
    """(rows of prediction_domain for one segment, share of the window's life-years outside the model's domain)."""
    import numpy as np
    facs = sorted({f for b in pr["benefits"] for f in pr["rel"].get(b, {}) if f in ew.columns})
    ly = ew["ly"].to_numpy(dtype="float64")
    out_any = np.zeros(len(ew), dtype=bool)
    rows = []
    for f in facs:
        known = known_levels(pr, f)
        by = ew.groupby(f, sort=True)["ly"].sum()
        bad = set()
        for lv, w in by.items():
            z = levels_z.get((f, lv))
            inside = lv in known and z is not None and z >= z_low
            if not inside:
                bad.add(lv)
            rows.append({"factor": f, "level": lv, "window_ly": sig(float(w)), "in_table": "yes" if lv in known else "no",
                         "z": "" if z is None else round(z, 6), "inside": "yes" if inside else "no"})
        out_any |= ew[f].isin(bad).to_numpy()
    tot = float(ly.sum())
    return rows, (float(ly[out_any].sum()) / tot if tot > 0 else 0.0)


def predict(pool_dir, pool_id, prior_snapshot, client_snapshot=None, prepared_by="", scenario="base", target_start=None,
            rate_change=0.0, trend=None, as_of=None, signoffs=None, progress=None, when=None):
    """One scenario of one client's prediction, with gate G6 in the way. Returns (manifest, folder, G6 run).
    target_start 'YYYY-MM' or None; rate_change and trend as fractions (0.05 = 5%); as_of 'YYYY-MM-DD' (default today):
    the date the models' review dates are held against."""
    from . import gates
    pool_dir = Path(pool_dir)
    S = spec()
    say = progress or (lambda m: None)
    who = " ".join(str(prepared_by).split())
    pool_id = str(pool_id).strip()
    scenario = str(scenario).strip()
    if not who:
        raise ClientError("a client run names the person who prepares it")
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,40}", scenario):
        raise ClientError("the scenario name is 1 to 40 letters, digits, - or _")
    try:
        rate_change = float(rate_change or 0.0)
        trend = None if trend in (None, "") else float(trend)
    except (TypeError, ValueError):
        raise ClientError("the rate change and the trend are numbers, such as 0.05 for 5%") from None
    if not math.isfinite(rate_change) or rate_change <= -1 or (trend is not None and (not math.isfinite(trend) or trend <= -1)):
        raise ClientError("a rate change or a trend of -100% or less is not a scenario")
    as_of_typed = bool(str(as_of or "").strip())
    try:
        as_of = dt.date.fromisoformat(str(as_of).strip()).isoformat() if as_of_typed else dt.date.today().isoformat()
    except ValueError:
        raise ClientError("the as-of date is written as YYYY-MM-DD") from None
    target_start = str(target_start or "").strip() or None
    if target_start and not re.fullmatch(r"\d{4}-(0[1-9]|1[0-2])", target_start):
        raise ClientError("the start of the target period is written as YYYY-MM")
    if scenario == "base" and (trend is not None or rate_change or target_start):
        raise ClientError("a typed trend, rate change or target period is a scenario of its own: give it a name (the base "
                          "scenario is the run with nothing typed)")
    if S["window"]["months"] != S["target"]["months"]:
        raise ClientError("a target period of another length than the window is not built")
    if not str(prior_snapshot or "").strip():
        raise ClientError("a client run names the prior snapshot: the snapshot of the pool without the client")
    try:
        csnap = pool.load_snapshot(pool_dir, client_snapshot)
        psnap = pool.load_snapshot(pool_dir, prior_snapshot)
    except pool.PoolError as e:
        raise ClientError(str(e)) from None
    csid, psid = csnap["snapshot_id"], psnap["snapshot_id"]
    if pool_id not in csnap["current"]:
        raise ClientError(f"{pool_id} has no submission in snapshot {csid}")
    cbase = pool_dir / "base" / csid
    if not (cbase / "base_manifest.json").exists():
        raise ClientError(f"snapshot {csid} has no base tables yet: build them first")
    cman = json.loads((cbase / "base_manifest.json").read_text(encoding="utf-8"))
    if pool_id not in cman.get("data_use", {}):
        raise ClientError(f"{pool_id} is not in the base tables of snapshot {csid} (left out by gate G2?)")
    if cman["data_use"][pool_id] != control.load("bench")["restricted"]["full"]:
        raise ClientError(f"{pool_id} is a restricted-use run: {S['data']['rule'].split(': ')[-1]}")
    out = folder(pool_dir, csid, pool_id, scenario)
    form = {"scenario": scenario, "prepared_by": who, "target_start": target_start or "", "rate_change": rate_change,
            "trend": trend, "as_of": as_of, "as_of_typed": as_of_typed}
    if (out / MANIFEST).exists():
        try:
            was = json.loads((out / MANIFEST).read_text(encoding="utf-8")).get("form") or {}
        except ValueError:
            was = {}
        if any(was.get(k_) != form[k_] for k_ in ("target_start", "rate_change", "trend")):
            raise ClientError(f"scenario {scenario} was run with other inputs: a scenario name stands for one set of inputs, "
                              f"give this run another name")
    used, dirs = prior_models(pool_dir, psid)
    priors, bases, fit3, levels_z = prior_tables(dirs)
    con = K.connect()
    try:
        info = modeldata.prepare(con, cbase, cman)
        e, c = modeldata.frames(con)
        prem = modeldata.premium(con) if info["premium"] else None
        pm, pgap = {}, set()                                    # the client's earned premium by segment and month
        if info["premium"]:
            for mk_, sg_, mi_, v_, gaps_ in con.execute(
                    """SELECT coalesce(market, ''), coalesce(segment, ''), midx, sum(prem),
                              count(*) FILTER (WHERE prem IS NULL AND ly > 0)
                       FROM mx WHERE full_use AND mature AND pool_id = ? GROUP BY ALL ORDER BY ALL""", [pool_id]).fetchall():
                if gaps_:
                    pgap.add((mk_, sg_, int(mi_)))
                elif v_ is not None and math.isfinite(float(v_)):
                    pm[(mk_, sg_, int(mi_))] = float(v_)
    finally:
        con.close()
    odd = sorted(M for M, v in used.items() if float(v["large_claim_cap_aed"]) != float(info["cap_aed"]))
    rec5, lines5, why5, tails5 = large_loss(pool_dir, psid, info["cap_aed"])      # M5 holds its line at today's cap, or says why not
    if rec5 is not None:
        used[S["large_loss"]["model"]] = rec5
    if odd:
        raise ClientError(f"{S['cap']['rule']} ({', '.join(odd)}: fitted at another cap than today's {info['cap_aed']:,.0f})")
    e, c = e[e["pool_id"] == pool_id], c[c["pool_id"] == pool_id]
    if not len(e):
        raise ClientError(f"{pool_id} has no developed member-month in the base tables of snapshot {csid}")
    rd = modeldata.spec()["common"]["round"]
    zq = m3._zq()
    W, TG = S["window"]["months"], S["target"]["months"]
    z_low = control.threshold("G6.4")["z_low"]
    rows, watch, dom = [], [], []
    for (mk, sg), es in e.groupby(SEG, sort=True):
        cs = c[(c["market"] == mk) & (c["segment"] == sg)]
        head = {"market": mk, "segment": sg}
        pr, f3 = priors.get((mk, sg)), fit3.get((mk, sg))
        if not pr or not pr["benefits"] or not f3 or f3["status"] != "fitted" or _num(f3["k"]) is None:
            rows.append({**head, "status": "not predicted: the prior holds no fitted M1, M2 and M3 for this segment"})
            continue
        ben = [b for b in pr["benefits"] if b in bases.get((mk, sg), {})]
        rates = {b: bases[(mk, sg)][b] for b in ben}
        k_, epv, vhm = float(f3["k"]), float(f3["epv"]), float(f3["vhm"])
        why_ll = why_of(rec5, why5, lines5, tails5, mk, sg)
        if why_ll == "other_cap":              # as for M1 to M3 (spec cap): a model fitted at another cap gives no prediction
            raise ClientError(f"{S['cap']['rule']} ({S['large_loss']['texts']['other_cap'].format(model=rec5['model_version'], market=mk, cap=_money(info['cap_aed']))})")
        m0 = m3.month_index(f3["index_from"])
        months = sorted(int(x) for x in es["midx"].unique())
        win = months[-W:]
        if len(win) < W or win[-1] - win[0] != W - 1:
            rows.append({**head, "status": f"not predicted: {len(months)} developed month(s); the latest {W} must follow one another"})
            continue
        t0 = win[-1] + 1 if not target_start else m3.month_index(target_start)
        if t0 <= win[-1]:
            rows.append({**head, "status": f"not predicted: the target period starts {m3.month_name(t0)}, inside or before the "
                                           f"window that ends {m3.month_name(win[-1])}"})
            continue
        ps = prem[(prem["market"] == mk) & (prem["segment"] == sg) & (prem["pool_id"] == pool_id)] if prem is not None else None
        Tt, _i = m3.policyholder_years(es, cs, pr, ps, m0=m0)
        d = m3.with_expectation(Tt, ben, rates)
        u = d[(d["E"] > 0) & (d["ly"] > 0)]
        A_, E_, w = float(u["A"].sum()), float(u["E"].sum()), float(u["ly"].sum())
        # spec benefits: what of the client's capped developed cost is not in the result
        c_all = float(cs["capped"].sum())
        names = sorted(str(b) for b in set(cs["benefit"].unique()) - set(ben))
        left = max(c_all - A_, 0.0)
        left = left if left > 1e-9 * max(c_all, 1.0) else 0.0
        if left > 0 and left - float(cs[cs["benefit"].isin(names)]["capped"].sum()) > 1e-9 * max(c_all, 1.0):
            names.append(S["texts"]["no_exposure_row"])
        if E_ <= 0 or w <= 0:
            rows.append({**head, "status": "not predicted: the pool expectation of the client's experience is zero"})
            continue
        own = round(A_ / E_, rd)
        z = round(m3.z_of(w, k_), rd)
        adj = round(z * own + 1.0 - z, rd)
        # the window, as it is and moved to the target period
        ew = es[es["midx"].isin(win)]
        shift = t0 - win[0]
        none = cs.iloc[0:0]
        Tw, _i = m3.policyholder_years(ew.assign(uwy=0), none, pr, None, m0=m0)
        Ts, _i = m3.policyholder_years(ew.assign(uwy=0, midx=ew["midx"] + shift), none, pr, None, m0=m0)
        e_win = math.fsum(float(Tw[f"raw|{b}"].sum()) * rates[b] for b in ben)
        e_tgt = 0.0
        for b in ben:
            v = float(Ts[f"raw|{b}"].sum()) * rates[b]
            if trend is not None:
                gf, gs, _season = pr["index"][b]
                v *= ((1.0 + trend) / ((1.0 + gf) * (1.0 + gs))) ** (shift / 12.0)
            e_tgt += v
        pool_exp = sig(e_tgt)
        w_win = float(ew["ly"].sum())
        per5, load, src5 = load_of(lines5, mk, sg, sig(w_win))      # spec large_loss: 0 where no released M5 gives a line
        result = pool_exp * adj + load
        sd = math.sqrt(max(epv / w_win + (1.0 - z) * vhm, 0.0))
        lo, hi = pool_exp * max(adj - zq * sd, 0.0) + load, pool_exp * (adj + zq * sd) + load
        p_win = math.fsum(pm[(mk, sg, m)] for m in win) if all((mk, sg, m) in pm for m in win) else None
        gap = any((mk, sg, m) in pgap for m in win)
        p_win = p_win if p_win and p_win > 0 else None          # the window's earned premium (gross), every month present
        p_proj = sig(p_win * (1.0 + rate_change)) if p_win else None
        drows, share = _domain(ew, pr, {(f, lv): zz for (m_, s_, f, lv), zz in levels_z.items() if (m_, s_) == (mk, sg)}, z_low)
        dom += [{**head, **x} for x in drows]
        rows.append({**head, "status": "predicted", "window_from": m3.month_name(win[0]), "window_to": m3.month_name(win[-1]),
                     "target_from": m3.month_name(t0), "target_months": TG, "uw_years": int(u["uwy"].nunique()), "ly": sig(w),
                     "actual": sig(A_), "expected": sig(E_), "own_ratio": own, "k": sig(k_), "z": z,
                     "badge": "High" if z >= control.load("thresholds")["credibility"]["badges"]["high_min"]
                     else "Medium" if z >= control.load("thresholds")["credibility"]["badges"]["medium_min"] else "Low",
                     "client_adjustment": adj, "window_ly": sig(w_win), "window_expectation": sig(e_win),
                     "trend_factor": round(e_tgt / e_win, rd) if e_win > 0 else None, "pool_expectation": pool_exp,
                     "large_loss_load": load, "large_loss_per_ly": per5, "large_loss_basis": src5, "large_loss_why": why_ll,
                     "result": result, "result_lo": sig(lo), "result_hi": sig(hi),
                     "premium_window": sig(p_win) if p_win else None, "rate_change": rate_change, "projected_premium": p_proj,
                     "projected_lr": round(result / p_proj, rd) if p_proj else None,
                     "lr_lo": round(lo / p_proj, rd) if p_proj else None, "lr_hi": round(hi / p_proj, rd) if p_proj else None,
                     "outside_domain_share": round(share, rd), "benefits_in_result": "; ".join(ben),
                     "benefits_not_in_result": "; ".join(names), "cost_not_in_result": sig(left),
                     "cost_not_in_result_share": round(left / c_all, rd) if c_all > 0 else 0.0, "_premium_gap": gap})
        g = m3.stats(d)
        watch += [{**head, **x} for x in m3.watch(d, g, {"k": k_, "epv": epv, "vhm": vhm}, rates, pr, ben)]
        say(f"{mk} / {sg}: Z {z:.3f}, own ratio {own:.3f}, result {result:,.0f}")
    out.mkdir(parents=True, exist_ok=True)
    for f in FILES + [MANIFEST, STOPPED, "G6.xlsx", "G6.md"]:
        (out / f).unlink(missing_ok=True)
    tail = [pool_id, scenario, csid, psid]
    for name, cols, rws in (("prediction", COLS, rows), ("prediction_policyholders", WATCH, watch), ("prediction_domain", DOMAIN, dom)):
        with open(out / f"{name}.csv", "w", newline="", encoding="utf-8") as f:
            w_ = csv.writer(f, lineterminator="\n")
            w_.writerow(cols + TAIL)
            for r in rws:
                w_.writerow(["" if r.get(c_) is None else (repr(r[c_]) if isinstance(r[c_], float) else r[c_]) for c_ in cols] + tail)
    man = {"client": pool_id, "client_snapshot": csid, "prior_snapshot": psid, "meritai_version": VERSION,
           "spec_version": S["spec_version"], "spec_signed": signed(), "spec": stamp(), "form": form, "models": used,
           "client_base_files": cman["files"], "large_claim_cap_aed": info["cap_aed"],
           "factors_left_out": info["factors_left_out"],
           "control": {n: control.load(n)["version"] for n in models.CONTROL},
           "not_included": {k: S[k]["rule"] for k in S["not_included"]},
           "large_loss": {"model": rec5["model_version"] if rec5 else None, "why": why5},
           "proposed_rules_in_use": proposed_rules(), "g6": "not run"}
    if any(r["status"] == "predicted" and r["large_loss_per_ly"] is None for r in rows):
        man["not_included"]["large_loss"] = S["large_loss"]["texts"]["not_included"]
    (out / "prediction.md").write_text(_words(man, rows, used), encoding="utf-8", newline="\n")
    man["files"] = {f: export.sha256_file(out / f) for f in FILES}
    (out / MANIFEST).write_text(json.dumps(man, indent=1, sort_keys=True) + "\n", encoding="utf-8", newline="\n")
    ctx = {"pool_dir": pool_dir, "pool_id": pool_id, "prediction_dir": out}
    run = gates.run_gate("G6", ctx, f"{pool_id}-{csid}-{psid}-{scenario}", signoffs=signoffs or [])
    man["g6"] = run.outcome
    if run.outcome != "PASS":
        (out / STOPPED).write_text(S["texts"]["stopped"].format(outcome=run.outcome) + "\n", encoding="utf-8", newline="\n")
    (out / MANIFEST).write_text(json.dumps(man, indent=1, sort_keys=True) + "\n", encoding="utf-8", newline="\n")
    gates.write_report([run], out, "G6")
    ok = [r for r in rows if r["status"] == "predicted"]
    pool._append(out.parent / LOG, LOG_COLS, {
        "when": when or dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"), "client": pool_id, "scenario": scenario,
        "prepared_by": who, "client_snapshot": csid, "prior_snapshot": psid, "target_from": ok[0]["target_from"] if ok else "",
        "trend": "" if trend is None else trend, "rate_change": rate_change,
        "result": "; ".join(repr(r["result"]) for r in ok), "projected_lr": "; ".join(str(r["projected_lr"] or "") for r in ok),
        "g6": run.outcome, "manifest_sha256": export.sha256_file(out / MANIFEST), "meritai_version": VERSION})
    return man, out, run


def _money(x):
    return "not available" if x in (None, "") else f"AED {float(x):,.0f}"


def _words(man, rows, used):
    """prediction.md: the result with its range and its assumptions, in the words of control/models.json."""
    S, T = spec(), spec()["texts"]
    f = man["form"]
    sec = T["sections"]
    L = [f"# {T['title'].format(client=man['client'])}", "",
         T["head"].format(scenario=f["scenario"], by=f["prepared_by"], csnap=man["client_snapshot"], psnap=man["prior_snapshot"],
                          client=man["client"], meritai=man["meritai_version"]), ""]
    if not man["spec_signed"]:
        L += [T["unsigned"].format(spec=man["spec_version"]), ""]
    L += [f"## {sec[0]}", ""]
    for r in rows:
        seg = f"{r['market']} / {r['segment']}"
        if r["status"] != "predicted":
            L.append("- " + T["not_predicted"].format(seg=seg, why=r["status"][15:]))
            continue
        # with the load in it the result is no capped cost, and the headline must not call it one
        head = T["result"] if _num(r.get("large_loss_per_ly")) is None else T["result_with_load"]
        L.append("- " + head.format(seg=seg, start=r["target_from"], result=_money(r["result"]), lo=_money(r["result_lo"]),
                                    hi=_money(r["result_hi"])))
        if r["projected_lr"] is None:
            L.append("- " + (T["premium_gaps"] if r.get("_premium_gap") else T["no_premium"]))
        else:
            L.append("- " + T["lr"].format(premium=_money(r["projected_premium"]), rate=f"{r['rate_change']:+.1%}",
                                           lr=f"{r['projected_lr']:.1%}", lo=f"{r['lr_lo']:.1%}", hi=f"{r['lr_hi']:.1%}"))
    L += ["", f"## {sec[1]}", ""]
    for r in rows:
        if r["status"] != "predicted":
            continue
        seg = f"{r['market']} / {r['segment']}"
        L.append(f"- {seg}. " + T["decomposition"].format(pool=_money(r["pool_expectation"]), adj=f"{r['client_adjustment']:.4f}",
                                                           load=_money(r["large_loss_load"]), result=_money(r["result"])))
        L.append("- " + large_loss_line(r, man))
        L.append("- " + T["adjustment"].format(z=f"{r['z']:.3f}", badge=r["badge"], ly=f"{r['ly']:,.0f}", years=r["uw_years"],
                                               k=f"{r['k']:,.0f}", own=f"{r['own_ratio']:.1%}"))
        basis = T["trend_m1"] if f["trend"] is None else T["trend_override"].format(trend=f"{f['trend']:+.1%}")
        L.append("- " + T["trend"].format(wfrom=r["window_from"], wto=r["window_to"],
                                          factor="not available" if r["trend_factor"] is None else f"{r['trend_factor'] - 1:+.1%}", basis=basis))
        L.append("- " + T["domain"].format(share=f"{r['outside_domain_share']:.1%}"))
    ov = []
    if f["trend"] is not None:
        ov.append(f"trend {f['trend']:+.1%} a year ({S['overrides']['trend']})")
    if f["rate_change"]:
        ov.append(f"rate change {f['rate_change']:+.1%} ({S['overrides']['rate_change']})")
    if f["target_start"]:
        ov.append(f"target period from {f['target_start']}")
    if f.get("as_of_typed"):
        ov.append(T["as_of"].format(date=f["as_of"]))
    L += ["", f"## {sec[2]}", "",
          "- " + T["models"].format(models="; ".join(f"{v['model_version']}, spec {v['spec']}, {v['status']}, next review "
                                                     f"{v['next_review'] or 'not given'}" for _m, v in sorted(used.items()))),
          "- " + T["overrides"].format(overrides="; ".join(ov) if ov else T["no_overrides"]),
          "- " + T["review"].format(date=f["as_of"], cap=_money(man["large_claim_cap_aed"])),
          "- " + T["cap_override"].format(text=S["overrides"]["cap"])]
    for k in ("window", "target", "expectation", "credibility", "large_loss", "premium", "interval", "policyholders", "review_date"):
        L.append(f"- {S[k]['rule']}")
    L += ["", f"## {sec[3]}", ""] + [f"- {v}" for _k, v in sorted(man["not_included"].items())]
    L += ["- " + left_out_line(r) for r in rows if r["status"] == "predicted"]
    if man["proposed_rules_in_use"]:
        L.append("- " + T["proposed"].format(n=len(man["proposed_rules_in_use"]), manifest=MANIFEST))
    return "\n".join(L) + "\n"

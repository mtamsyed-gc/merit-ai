"""Gates G4 and G5 for M5 (large loss and tail), built in P6. Called from the checks of g4.py and g5.py when the model
version under the gate is M5's: a tail has no factor levels beyond the segment's rate and no one-way table, so each
check is read for a tail as spec M5 'acceptance' says (control/models.json), and says so in its result.

Where it can, a check works its figure out again from the claimant-years of the model (m5_cells.parquet), from its
life-years (m5_exposure.csv) or from the base tables. No result carries a claimant's cost or a data value of a cedant
beyond pool IDs, ratios, counts and the pooled figures."""
import json
import math
from pathlib import Path

from .. import VERSION, bench, control, m5, modeldata, models
from .. import contract as K
from ..gates import Result, fail_level
from .g4 import SHOW, TIE, _pq, _tol, num, rows, table_id

M = "M5"
ROUND = 1e-8            # a figure written to ten significant digits against the same figure worked out again


def _A(cid):
    return modeldata.spec(M)["acceptance"][cid]


def _int(x):
    """A count as the tables write it; None where the cell holds no whole number."""
    v = num(x)
    return int(v) if v is not None and v == int(v) else None


def _fits(ctx):
    fr = rows(ctx, "m5_fit")
    return [r for r in fr if r["status"] == "fitted"], [r for r in fr if r["status"] != "fitted"]


def _man(ctx):
    return json.loads((Path(ctx["model_dir"]) / models.MANIFEST).read_text(encoding="utf-8"))


def _cells(ctx):
    """{market: [(segment, pool_id, uwy, cost)]} of the claimant-years in the fit, from the cells file."""
    con = K.connect()
    try:
        q = con.execute(f"""SELECT market, segment, pool_id, uwy, cost FROM {_pq(Path(ctx['model_dir']) / models.CELLS[M])}
                            WHERE in_fit = 1 ORDER BY ALL""").fetchall()
    finally:
        con.close()
    out = {}
    for mk, s, p, w, x in q:
        out.setdefault(mk, []).append((s, p, int(w), float(x)))
    return out


def _exposure(ctx):
    """{market: [(segment, pool_id, uwy, life-years)]} of the UW years in the fit, from the exposure table."""
    out = {}
    for r in rows(ctx, "m5_exposure"):
        if r["in_fit"] == "1":
            out.setdefault(r["market"], []).append((r["segment"], r["pool_id"], int(r["uwy"]), float(r["life_years"])))
    return out


def not_applicable(cid):
    return Result(cid, "PASS", f"not applicable to M5: {_A(cid)['rule'][len('Not applicable: '):]}")


# ------------------------------------------------------------------------------------------------------------ G4.1
def g4_1(ctx):
    from .. import synth
    cid = "G4.1"
    A = _A(cid)
    rec = json.loads((Path(ctx["model_dir"]) / models.RECOVERY).read_text(encoding="utf-8"))
    why = []
    if rec.get("model") != M or rec.get("spec_version") != modeldata.spec(M)["spec_version"] or rec.get("meritai_version") != VERSION:
        why.append("the report is of another model, spec or release")
    if rec.get("sample", {}).get("plant_version") != modeldata.planted()["plant_version"]:
        why.append("the sample was drawn from another plant file")
    if rec.get("sample", {}).get("life_years") != A["sample_life_years"] or rec.get("sample", {}).get("seed") != A["sample_seed"]:
        why.append("the sample is not the one the spec names")
    items = rec.get("items") or []
    if why or not items:
        return Result(cid, fail_level(cid), "; ".join(why) if why else "the report lists no planted effect")
    LL = synth.load_plant()["large_loss"]
    want = {("threshold", None): float(LL["threshold"]), ("shape", None): 1.0 / float(LL["pareto_alpha"])}
    for r in A["retentions_aed"]:
        want[("cost", float(r))] = m5.planted_cost(float(r))
    fails, seen, got = [], set(), {}
    for it in items:
        if it.get("kind") == "fit":
            return Result(cid, fail_level(cid), f"the sample was not fitted ({it.get('note', '')})")
        k = (it.get("kind"), it.get("retention"))
        f, p = num(it.get("found")), num(it.get("planted"))
        if k not in want:
            fails.append(f"{it.get('what')}: not a line of the plant file")
            continue
        seen.add(k)
        if f is None or p is None:
            fails.append(f"{it.get('what')}: no figure")
        elif abs(p - want[k]) > 1e-5 * max(abs(want[k]), 1.0):
            fails.append(f"{it.get('what')}: the report's planted figure {p:,.6g} is not the plant file's {want[k]:,.6g}")
        elif k[0] == "threshold" and f != p:
            fails.append(f"threshold: found AED {f:,.0f}, planted AED {p:,.0f}")
        elif k[0] == "shape" and abs(f - p) > A["shape_tolerance"]:
            fails.append(f"shape: found {f:.4f}, planted {p:.4f} (tolerance {A['shape_tolerance']})")
        elif k[0] == "cost" and abs(f / p - 1.0) > A["cost_tolerance"]:
            fails.append(f"cost per life-year above AED {k[1]:,.0f}: found {f:,.2f}, planted {p:,.2f} "
                         f"({f / p - 1:+.1%}, tolerance {A['cost_tolerance']:.0%})")
        else:
            got[k] = (f, p)
    for k in sorted(set(want) - seen, key=str):
        fails.append(f"{k[0]}{'' if k[1] is None else f' above AED {k[1]:,.0f}'}: not in the report")
    if fails:
        return Result(cid, fail_level(cid), f"{len(fails)} planted figure(s) not found: {'; '.join(fails[:SHOW])}", value=len(fails), details=fails)
    worst = max(abs(f / p - 1.0) for (kind, _r), (f, p) in got.items() if kind == "cost")
    sh = got[("shape", None)]
    return Result(cid, "PASS", f"on {A['sample_life_years']:,} synthetic life-years the planted tail was found: the threshold of AED "
                               f"{want[('threshold', None)]:,.0f}, the shape {sh[0]:.4f} against {sh[1]:.4f} planted (tolerance "
                               f"{A['shape_tolerance']}), and the cost per life-year above {len(A['retentions_aed'])} retention(s) within "
                               f"{worst:.1%} (tolerance {A['cost_tolerance']:.0%}); the planted limit left off, as the spec says",
                  value=round(worst, 6))


# ------------------------------------------------------------------------------------------------------------ G4.2
def _score(y, xi, sigma):
    """The slope of the log-likelihood per claimant, in the shape and in the scale (times the scale), at (xi, sigma)."""
    n = len(y)
    if abs(xi) < 1e-9:
        return 0.0, math.fsum(v / sigma for v in y) / n - 1.0
    t = math.fsum((v / sigma) / (1.0 + xi * v / sigma) for v in y)
    s = math.fsum(math.log1p(xi * v / sigma) for v in y)
    return (s / (xi * xi) - (1.0 + 1.0 / xi) * t) / n, (1.0 + xi) * t / n - 1.0


def g4_2(ctx):
    cid = "G4.2"
    A, S = _A(cid), modeldata.spec(M)
    ok, no = _fits(ctx)
    cells, man = _cells(ctx), _man(ctx)
    mn, thin = m5.minimum(), m5.thin_share()
    cands = m5.candidates()
    over = S["threshold"].get("override_aed") or {}
    me = rows(ctx, "m5_mean_excess")
    fq = rows(ctx, "m5_frequency")
    fails = []
    for r in ok:
        mk, u, xi, sg = r["market"], num(r["threshold"]), num(r["xi"]), num(r["sigma"])
        xs = [x for _s, _p, _w, x in cells.get(mk, [])]
        y = [x - u for x in xs if x > u]
        if len(y) != _int(r["claimants"]):
            fails.append(f"{mk}: {len(y)} claimant-year(s) above the threshold in the cells, {r['claimants']} in the table")
        if len(y) < mn:
            fails.append(f"{mk}: {len(y)} claimant-year(s) above the threshold, {mn} needed")
            continue
        if not (float(S["method"]["shape_min"]) < xi < float(S["method"]["shape_max"])):
            fails.append(f"{mk}: shape {xi:.3f} is outside {S['method']['shape_min']} to {S['method']['shape_max']}")
            continue
        d_xi, d_sg = _score(y, xi, sg)
        if max(abs(d_xi), abs(d_sg)) > A["score_tolerance"]:
            fails.append(f"{mk}: the likelihood is not at its top (slope per claimant {max(abs(d_xi), abs(d_sg)):.2e})")
        mine = [q for q in me if q["market"] == mk]
        for q in mine:
            k = len([x for x in xs if x > float(q["threshold"])])
            if k != _int(q["claimants"]):
                fails.append(f"{mk}: {k} claimant-year(s) above AED {float(q['threshold']):,.0f} in the cells, {q['claimants']} in the mean-excess table")
        # the rule read again on the claimant-years of the cells: the candidates, their tails and what each is tested at
        cs = sorted(set(cands) | ({float(over[mk])} if mk in over else set()))
        again = m5.in_line(m5.table(xs, cs))
        i, _basis = m5.choose(again, over.get(mk))
        if mk in over and u != float(over[mk]):
            fails.append(f"{mk}: the threshold is not the one the owner set")
        elif i is None or again[i]["threshold"] != u:
            fails.append(f"{mk}: the threshold of AED {u:,.0f} is not the one the rule gives on the claimant-years of the cells "
                         f"({'none' if i is None else format(again[i]['threshold'], ',.0f')})")
        for q in mine:
            a = [r_ for r_ in again if r_["threshold"] == float(q["threshold"])]
            want = ";".join(f"{v:.0f}" for v in a[0]["out"]) if a else None
            if want is None or q["out_of_line"] != want or (q["chosen"] == "1") != (i is not None and a[0] is again[i]):
                fails.append(f"{mk}: the mean-excess table's line at AED {float(q['threshold']):,.0f} is not what the rule gives "
                             f"on the claimant-years of the cells")
        tot = math.fsum(float(q["life_years"]) for q in fq if q["market"] == mk and q["kind"] == "segment")
        for q in fq:
            if q["market"] == mk and q["kind"] == "segment" and q["basis"] == S["frequency"]["texts"]["own"] and float(q["life_years"]) < thin * tot:
                fails.append(f"{mk} / {q['level']}: keeps a rate of its own on {float(q['life_years']) / tot:.2%} of the life-years")
        if man.get("bootstrap") and r["cost_lo"] == "":
            fails.append(f"{mk}: no range ({r['note'] or 'no reason given'})")
    note = f"; {len(no)} market(s) not fitted: " + "; ".join(f"{r['market']} ({r['status'][12:]})" for r in no[:SHOW]) if no else ""
    if fails:
        return Result(cid, fail_level(cid), f"{len(fails)} finding(s): {'; '.join(fails[:SHOW])}{note}", value=len(fails), details=fails)
    return Result(cid, "PASS", f"{len(ok)} market(s) fitted: the likelihood at its top, the shape usable, {mn} or more claimant-years "
                               f"above the threshold (counted again from the cells), the threshold the one the rule gives when read "
                               f"again on the cells or the owner's, no thin segment with a rate of its own"
                               + ("; a range for each" if man.get("bootstrap") else "") + note, value=len(ok))


# ------------------------------------------------------------------------------------------------------------ G4.3
def _base(ctx, thresholds):
    """({market: life-years}, {market: claimant-years above its threshold}) of the closed UW years of the full-use runs,
    from the base tables with this check's own query."""
    E = bench.cfg()["experience"]
    Y = modeldata.spec(M)["years"]
    base = Path(ctx["base_dir"])
    man = json.loads((base / "base_manifest.json").read_text(encoding="utf-8"))
    full = sorted(p for p, u in man["data_use"].items() if u == bench.cfg()["restricted"]["full"])
    lit = ", ".join("'" + p.replace("'", "''") + "'" for p in full) or "''"
    mi = "(year({d}) * 12 + month({d}) - 1)".format
    con = K.connect()
    try:
        con.execute(f"""CREATE TEMP TABLE g_y AS
            SELECT submission_id, "UWY" AS uwy, min(market) AS market, sum({E['ly']}) AS ly
            FROM {_pq(base / 'exposure.parquet')} WHERE pool_id IN ({lit}) GROUP BY 1, 2
            HAVING bool_and(mature) AND max({mi(d="(CAST(valuation_date AS DATE) + INTERVAL 1 DAY)")}) >= 12 * ("UWY" + 1) + {int(Y['term_months'])}""")
        ly = {mk: float(v) for mk, v in con.execute("SELECT coalesce(market, ''), sum(ly) FROM g_y GROUP BY 1").fetchall()}
        con.execute(f"""CREATE TEMP TABLE g_c AS
            SELECT c.submission_id, c.claimant_token, c."UWY" AS uwy, sum(c.{E['amount']}) AS x
            FROM {_pq(base / 'claims.parquet')} c
            WHERE coalesce(c.in_experience, 0) = 1 AND c.claimant_token IS NOT NULL AND c.pool_id IN ({lit})
              AND EXISTS (SELECT 1 FROM {_pq(base / 'exposure.parquet')} e WHERE e.submission_id = c.submission_id AND e."LifeID" = c."LifeID")
            GROUP BY 1, 2, 3""")
        n = {}
        for mk, u in sorted(thresholds.items()):
            n[mk] = con.execute("""SELECT count(*) FROM g_c c JOIN g_y y ON y.submission_id = c.submission_id AND y.uwy = c.uwy
                                   WHERE coalesce(y.market, '') = ? AND c.x > ?""", [mk, u]).fetchall()[0][0]
    finally:
        con.close()
    return ly, n


def g4_3(ctx):
    cid = "G4.3"
    tol = control.threshold(cid)["balance_tolerance"]
    ok, _no = _fits(ctx)
    ly, n = _base(ctx, {r["market"]: num(r["threshold"]) for r in ok})
    fq = rows(ctx, "m5_frequency")
    cells = _cells(ctx)
    fails, worst = [], 0.0
    for r in ok:
        mk = r["market"]
        u = num(r["threshold"])
        if _int(r["claimants"]) != n.get(mk):
            fails.append(f"{mk}: {r['claimants']} claimant-year(s) above the threshold in the table, {n.get(mk)} in the base tables")
        if not _tol(num(r["life_years"]), ly.get(mk), ROUND):
            fails.append(f"{mk}: the life-years of the table are not those of the base tables")
        seg = [q for q in fq if q["market"] == mk and q["kind"] == "segment"]
        if sum(_int(q["claimants"]) or 0 for q in seg) != _int(r["claimants"]) or \
                not _tol(math.fsum(float(q["life_years"]) for q in seg), num(r["life_years"]), ROUND):
            fails.append(f"{mk}: the segments do not add up to the market")
        for q in [q for q in fq if q["market"] == mk and q["kind"] in ("market", "segment")]:
            back = (num(q["rate_per_1000"]) or 0.0) * float(q["life_years"]) / 1000.0
            if abs(back - (_int(q["claimants"]) or 0)) > tol * max(_int(q["claimants"]) or 0, 1):
                fails.append(f"{mk} / {q['level']}: the rate times the life-years gives {back:,.2f} claimants, {q['claimants']} counted")
        by_seg = {}
        for s_, _p, _w, x in cells.get(mk, []):
            if x > u:
                by_seg[s_] = by_seg.get(s_, 0) + 1
        for q in seg:
            if (_int(q["claimants"]) or 0) != by_seg.get(q["level"], 0):
                fails.append(f"{mk} / {q['level']}: {q['claimants']} claimant-year(s) above the threshold in the table, "
                             f"{by_seg.get(q['level'], 0)} in the cells")
        # fitted = actual, for a tail: the fitted mean cost above the threshold inside the sampling range of the actual one
        y = [x - u for _s, _p, _w, x in cells.get(mk, []) if x > u]
        f = num(r["mean_excess_fitted"])
        if len(y) < 2 or f is None:
            fails.append(f"{mk}: no mean cost above the threshold to hold the fitted one against")
            continue
        a = math.fsum(y) / len(y)
        half = m5._zq() * math.sqrt(math.fsum((v - a) ** 2 for v in y) / (len(y) - 1)) / math.sqrt(len(y))
        if not _tol(num(r["mean_excess_actual"]), a, ROUND):
            fails.append(f"{mk}: the actual mean cost above the threshold of the table is not what the cells give")
        if abs(f - a) > half:
            fails.append(f"{mk}: the fitted mean cost above the threshold AED {f:,.0f} is outside the sampling range of the actual "
                         f"one, AED {a - half:,.0f} to {a + half:,.0f}")
        worst = max(worst, abs(f / a - 1.0))
    if fails:
        return Result(cid, fail_level(cid), f"{len(fails)} finding(s): {'; '.join(fails[:SHOW])}", value=len(fails), details=fails)
    return Result(cid, "PASS", f"the claimant-years above the threshold and the life-years of {len(ok)} market(s) are those of the base "
                               f"tables, counted again, and the segments those of the cells; every rate times its life-years gives "
                               f"back its claimants. The fitted mean cost above the threshold is within {worst:.1%} of the actual one "
                               f"and inside its sampling range (maximum likelihood does not balance to the dirham, so SPEC's "
                               f"{tol:.1%} is held on the counts)", value=round(worst, 6))


# ------------------------------------------------------------------------------------------------------------ G4.4
def g4_4(ctx):
    cid = "G4.4"
    ok, _no = _fits(ctx)
    tid = table_id(ctx, "m5_mean_excess", ["market", "threshold", "claimants", "mean_excess", "xi", "chosen"]) + \
        table_id(ctx, "m5_fit", ["market", "status", "threshold", "xi", "sigma", "rate_per_1000"]) + \
        table_id(ctx, "m5_frequency", ["market", "kind", "level", "claimants", "rate_per_1000", "in_fit"])
    qs = rows(ctx, "m5_quantiles")
    odd = _man(ctx).get("odd_lines") or {}
    left = float(odd.get("no_token_cost_share") or 0.0) + float(odd.get("unlinked_cost_share") or 0.0)
    txt = []
    for r in ok[:SHOW]:
        q = [x for x in qs if x["market"] == r["market"] and x["inside"] != ""]
        txt.append(f"{r['market']}: threshold AED {num(r['threshold']):,.0f} ({r['threshold_basis']}); shape {num(r['xi']):.3f}, "
                   f"{num(r['rate_per_1000']):.3f} claimants per 1,000 life-years above it; the fitted quantile inside the range of "
                   f"the actual one at {len([x for x in q if x['inside'] == '1'])} of {len(q)} point(s)")
    return Result(cid, fail_level(cid), f"the owner reviews the mean-excess table, the threshold it led to, the tail and the rates by "
                                        f"segment and UW year of {len(ok)} market(s) (table {tid}); {'; '.join(txt)}; "
                                        + modeldata.spec(M)["odd_lines"]["review"].format(share=left), value=tid)


# ------------------------------------------------------------------------------------------------------------ G4.6
def g4_6(ctx):
    cid = "G4.6"
    T = control.threshold(cid)
    S = modeldata.spec(M)
    ok, _no = _fits(ctx)
    fq = rows(ctx, "m5_frequency")
    wide, seen = [], 0
    for r in ok:
        lo, hi, c = num(r["cost_lo"]), num(r["cost_hi"]), num(r["cost_per_ly"])
        seen += 1
        if lo is None or hi is None or not c:
            wide.append(f"{r['market']}: no range was worked out for the cost above the threshold")
        elif (hi - lo) / c > T["interval_width_max_share"]:
            wide.append(f"{r['market']}: the cost above the threshold per life-year moves over {(hi - lo) / c:.0%} of itself")
        for q in fq:
            if q["market"] != r["market"] or q["kind"] != "segment" or q["basis"] != S["frequency"]["texts"]["own"]:
                continue
            seen += 1
            rate, a, b = num(q["rate_per_1000"]), num(q["lo"]), num(q["hi"])
            if not rate:
                wide.append(f"{r['market']} / {q['level']}: no claimant above the threshold, so its rate has no width to judge")
            elif (b - a) / rate > T["interval_width_max_share"]:
                wide.append(f"{r['market']} / {q['level']}: its rate moves over {(b - a) / rate:.0%} of itself ({q['claimants']} claimants)")
    if wide:
        return Result(cid, fail_level(cid), f"{len(wide)} of {seen} figure(s) have a 90% range wider than {T['interval_width_max_share']:.0%} "
                                            f"of the estimate: {'; '.join(wide[:SHOW])}", value=len(wide), details=wide)
    return Result(cid, "PASS", f"the 90% range of the cost above the threshold and of every segment's own rate ({seen} figure(s)) is "
                               f"narrower than {T['interval_width_max_share']:.0%} of the estimate", value=seen)


# ------------------------------------------------------------------------------------------------------------ G5
def _again(ctx, ok, ranges=False):
    """The held-out rows worked out again from the cells and the life-years, and the lines of the table that do not
    agree with them. ranges: the range of the held-out year is drawn again too (the bootstrap of the fit before it,
    from the recorded seeds), and a range the table carries must be that one."""
    cells, expo = _cells(ctx), _exposure(ctx)
    table = {(r["market"], r["kind"], r["level"]): r for r in rows(ctx, "m5_holdout")}
    off, again = [], {}
    for f in ok:
        mk = f["market"]
        for r in m5.holdouts(mk, cells.get(mk, []), expo.get(mk, []), num(f["threshold"]), with_bootstrap=ranges):
            k = (mk, r["kind"], r["level"])
            again[k] = r
            t = table.get(k)
            if t is None or t["status"] != r["status"]:
                off.append(f"{mk}, {r['kind']} {r['level']}: not in the table as the cells give it")
                continue
            for c in ("expected_claimants", "actual_claimants", "expected_cost", "actual_cost", "pool_claimants", "baseline_cost"):
                a, b = num(t[c]), r[c]
                if (a is None) != (b is None) or (a is not None and not _tol(a, float(b), ROUND)):
                    off.append(f"{mk}, {r['kind']} {r['level']}: {c} of the table is not what the cells give")
            for c in ("n_lo", "n_hi", "cost_lo", "cost_hi") if ranges else ():
                a, b = num(t[c]), r[c]
                if a is not None and (b is None or not _tol(a, float(b), ROUND)):
                    off.append(f"{mk}, {r['kind']} {r['level']}: {c} of the table is not the range the recorded seeds give")
    return again, table, off


def g5_1(ctx):
    cid = "G5.1"
    T = control.threshold(cid)
    ok, _no = _fits(ctx)
    again, _table, off = _again(ctx, ok, ranges=True)
    fails, flags, seen = list(off), [], []
    for f in ok:
        mk = f["market"]
        k = [x for x in again if x[0] == mk and x[1] == "out_of_time"]
        r = again[k[0]] if k else None
        if r is None or r["expected_claimants"] is None:
            fails.append(f"{mk}: {r['status'] if r else 'no held-out year'}")
            continue
        part, wide = [], []
        for what, a, e, lo, hi in (("claimants", r["actual_claimants"], r["expected_claimants"], r["n_lo"], r["n_hi"]),
                                   ("cost", r["actual_cost"], r["expected_cost"], r["cost_lo"], r["cost_hi"])):
            ae = a / e if e else None
            if ae is not None and T["ae_min"] <= ae <= T["ae_max"]:
                part.append(f"{what} {ae:.3f}")
            elif ae is not None and lo is not None and hi is not None and lo <= a <= hi:
                wide.append(f"{what} {ae:.3f}, outside {T['ae_min']} to {T['ae_max']} and inside the range drawn for the year "
                            f"({lo / e:.2f} to {hi / e:.2f} of the expected)")
            else:
                fails.append(f"{mk}, year {r['level']}: actual / expected {what} above the threshold "
                             f"{'not available' if ae is None else format(ae, '.3f')}, outside {T['ae_min']} to {T['ae_max']}"
                             + (" and outside the range drawn for the year" + (f" ({lo / e:.2f} to {hi / e:.2f} of the expected)" if e else "")
                                if lo is not None and hi is not None else "; no range could be drawn"))
        if wide:
            flags.append(f"{mk}, year {r['level']}: actual / expected {'; '.join(part + wide)}")
        elif len(part) == 2:
            seen.append(f"{mk}, year {r['level']}: actual / expected {'; '.join(part)}")
    if fails:
        return Result(cid, fail_level(cid), "; ".join(fails[:SHOW]), value=len(fails), details=fails)
    if flags:
        return Result(cid, "FLAG", f"held-out year, above the threshold: outside SPEC's band and inside what chance alone gives a year "
                                   f"of large claims (spec M5 G5.1: a Flag to be signed, not a pass): {'; '.join((flags + seen)[:SHOW])}",
                      value=len(flags), details=flags)
    return Result(cid, "PASS", f"held-out year, above the threshold, inside the band {T['ae_min']} to {T['ae_max']}: "
                               f"{'; '.join(seen[:SHOW])}", value=len(seen))


def g5_2(ctx):
    cid = "G5.2"
    T = control.threshold(cid)
    ok, _no = _fits(ctx)
    cells = _cells(ctx)
    fq = rows(ctx, "m5_frequency")
    out, n, thin, q_seen, q_out, q_none = [], 0, 0, 0, 0, 0
    for f in ok:
        mk, u, xi, sg = f["market"], num(f["threshold"]), num(f["xi"]), num(f["sigma"])
        xs = [x for _s, _p, _w, x in cells.get(mk, [])]
        for v in sorted({float(q["threshold"]) for q in rows(ctx, "m5_mean_excess") if q["market"] == mk}):
            if v < u:
                continue
            y = [x - v for x in xs if x > v]
            z = bench.credibility(len(y), len(y), math.fsum(y), math.fsum(a * a for a in y))[0] if y else 0.0
            if z < T["z_min"]:
                thin += 1
                continue
            n += 1
            ae = (math.fsum(y) / len(y)) / ((sg + xi * (v - u)) / (1.0 - xi))
            if not (T["ae_min"] <= ae <= T["ae_max"]):
                out.append(f"{mk}: mean cost above AED {v:,.0f}, actual / fitted {ae:.3f} on {len(y)} claimant-years")
        for q in fq:
            if q["market"] != mk or q["kind"] not in ("cedant", "year") or (q["kind"] == "year" and q["in_fit"] != "1"):
                continue
            k, e = _int(q["claimants"]) or 0, num(q["expected"])
            if min(1.0, math.sqrt(k / bench.n_full(0.0))) < T["z_min"] or not e:
                thin += 1
                continue
            n += 1
            if not (T["ae_min"] <= k / e <= T["ae_max"]):
                out.append(f"{mk}: {'cedant' if q['kind'] == 'cedant' else 'UW year'} {q['level']}, {k} claimants above the threshold "
                           f"against {e:,.1f} on its mix ({k / e:.3f})")
        # the quantile plot, drawn again from the claimant-years of the cells with the tail of the table
        qr = m5.quantile_rows(sorted(x - u for x in xs if x > u), u, {"xi": xi, "sigma": sg}) if len([x for x in xs if x > u]) > 1 else []
        for q in qr:
            if q["inside"] is None:
                q_none += 1
                continue
            q_seen += 1
            if not q["inside"]:
                q_out += 1
                out.append(f"{mk}: the fitted cost passed by {1 - q['p']:.0%} of the claimant-years above the threshold, AED "
                           f"{q['fitted']:,.0f}, is outside the range of the actual one (AED {q['lo']:,.0f} to {q['hi']:,.0f})")
    qt = (f"; quantile plot: the fitted quantile inside the range of the actual one at {q_seen - q_out} of {q_seen} point(s)"
          + (f", {q_none} point(s) with too few claimant-years for a range" if q_none else ""))
    if out:
        return Result(cid, fail_level(cid), f"{len(out)} finding(s) on {n} level(s) with Z of {T['z_min']} or more (band {T['ae_min']} to "
                                            f"{T['ae_max']}) and {q_seen} quantile point(s): {'; '.join(out[:SHOW])}{qt}",
                      value=len(out), details=out)
    if not n and not q_seen:
        return Result(cid, fail_level(cid), f"nothing could be held against the tail: no level reaches Z of {T['z_min']} ({thin} thinner "
                                            f"level(s)) and no quantile has a range{qt}", value=0)
    return Result(cid, "PASS", f"actual / fitted within {T['ae_min']} to {T['ae_max']} at all {n} level(s) with Z of {T['z_min']} or more "
                               f"(the mean cost above each candidate from the threshold up, each cedant's and each closed UW year's "
                               f"claimants above the threshold); {thin} thinner level(s) not judged{qt}", value=n + q_seen)


def g5_3(ctx):
    cid = "G5.3"
    ok, _no = _fits(ctx)
    again, _table, off = _again(ctx, ok)
    fails, seen = list(off), []
    for f in ok:
        mk = f["market"]
        rs = [r for k, r in sorted(again.items()) if k[0] == mk and k[1] == "out_of_cedant"]
        got = [r for r in rs if r["expected_claimants"] is not None and r["pool_claimants"] is not None]
        if not got or len(got) < len(rs):
            fails.append(f"{mk}: {len(rs) - len(got)} of {len(rs)} cedant(s) could not be predicted from the others"
                         if rs else f"{mk}: one cedant only, none can be left out")
            continue
        act = sum(r["actual_claimants"] for r in got)
        em = math.fsum(abs(r["expected_claimants"] - r["actual_claimants"]) for r in got)
        ep = math.fsum(abs(r["pool_claimants"] - r["actual_claimants"]) for r in got)
        same = abs(em - ep) <= ROUND * max(ep, 1.0)
        txt = (f"{mk}: over {len(got)} cedant(s) left out in turn, the model misses {em:,.1f} of {act:,} claimants above the "
               f"threshold, the pool average {ep:,.1f}" + (" (one rate for the market: the two are the same)" if same else ""))
        ab = [r for k, r in sorted(again.items()) if k[0] == mk and k[1] == "out_of_time_above" and r["baseline_cost"] is not None]
        if ab:
            txt += (f"; for information, the held-out year's cost above {len(ab)} retention(s): the fitted tail misses AED "
                    f"{math.fsum(abs(r['expected_cost'] - r['actual_cost']) for r in ab):,.0f} in all, the burning cost of the "
                    f"years before AED {math.fsum(abs(r['baseline_cost'] - r['actual_cost']) for r in ab):,.0f}")
        (seen if em <= ep or same else fails).append(txt)
    if fails:
        return Result(cid, fail_level(cid), f"the rates by segment predict a cedant left out worse than the pool average, or could not "
                                            f"be tested: {'; '.join(fails[:SHOW])}", value=len(fails), details=fails)
    return Result(cid, "PASS", f"claimants above the threshold of each cedant left out of the fit, predicted from the others on its mix "
                               f"of segments, against the others' plain average: {'; '.join(seen[:SHOW])}", value=len(seen))

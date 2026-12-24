"""Gate G1 (Ingest). Built in P1: G1.1 contract, G1.4 identifiers. Built in P2: G1.2 Merit's own checks, G1.3 match
rate (the rate of control/pool.json g1_3 on Merit's claims recon, banded by D-2; owner 2026-12-24), G1.5 anonymisation
keeps rows and amounts, G1.6 not already in the pool, G1.7 same cedant and valuation, G1.8 maturity.

ctx keys:
  run_dir          the Merit run folder (04_Outputs)
  submission_dir   the anonymised submission written by meritai.export (P2 checks; G1.4 scans it when present)
  pool_dir         the pool folder (G1.6, G1.7)
  submission       the export's summary (submission_id, submission_hash, pool_id, valuation_date)
  allowed_columns  {table: [columns]} for G1.4 (the export's allow-list)

No result ever carries a data value or an unknown column name: only table names, contract and pool column names,
measure and code names of Merit, positions and counts.
"""
import csv
import math
import re
from pathlib import Path


from .. import contract as K
from .. import control
from ..gates import REGISTRY, Result, check, fail_level


@check("G1.1")
def g1_1(ctx):
    th = control.threshold("G1.1")
    pin, _ = K.load_pin()
    issues = K.check_schema(ctx["run_dir"])
    stamps = K.manifest_values(ctx["run_dir"]).get("contract_version", [])
    values = sorted({v for _, v in stamps})
    earlier = th.get("accepted_earlier", {}).get(values[0]) if len(values) == 1 else None
    if earlier:                                # an accepted earlier version may lack the columns added since
        absent = {(t, c) for t, cols in earlier["columns_absent"].items() for c in cols}
        issues = [i for i in issues if not (i["kind"] == "missing_column" and (i["table"], i["column"]) in absent)]
    hard = [i for i in issues if i["kind"] != "extra_column"]
    extra = [i for i in issues if i["kind"] == "extra_column"]
    details = [dict(i) for i in hard + extra]
    if hard:
        kinds = sorted({i["kind"].replace("_", " ") for i in hard})
        return Result("G1.1", fail_level("G1.1"), f"{len(hard)} contract problem(s): {', '.join(kinds)}",
                      value=len(hard), threshold=0, details=details)
    note = (f"{len(extra)} extra column(s) not in the contract (ignored)" if extra
            else "all contract tables and columns present")
    if len(values) > 1:
        return Result("G1.1", fail_level("G1.1"), f"the run's manifests carry conflicting contract versions "
                                                  f"({', '.join(values)})", value=values, threshold=pin["version"],
                      details=details + [{"file": f, "contract_version": v} for f, v in stamps])
    if earlier:
        return Result("G1.1", earlier["level"].upper(), f"run stamped contract {values[0]}, accepted beside "
                                                        f"{pin['version']} ({earlier.get('basis', 'thresholds accepted_earlier')}); {note}"
                                                        + ("; it lacks the columns added since, which the pool "
                                                           "leaves empty" if absent else ""),
                      value=values[0], threshold=pin["version"], details=details)
    if values and values[0] != pin["version"]:
        return Result("G1.1", fail_level("G1.1"), f"run stamped contract {values[0]}; this release accepts "
                                                  f"{pin['version']}", value=values[0], threshold=pin["version"],
                      details=details)
    if not values:
        lvl = th["contract_version_missing_level"].upper()
        return Result("G1.1", lvl, f"schema matches contract {pin['version']}; {note}; the run carries no "
                                   f"contract_version stamp (written by Merit v7.3.2 and later; this run predates it)",
                      value="not stamped", threshold=pin["version"], details=details)
    return Result("G1.1", "PASS", f"contract {pin['version']}; {note}", value=values[0], threshold=pin["version"],
                  details=details)


def _tables(run):
    out = [(t, K.find_table(run, t)) for t in K.MAIN_TABLES]
    for fam in K.FAMILIES:
        out += [(p.stem, p) for p in K.find_family(run, fam)]
    return [(t, p) for t, p in out if p is not None]


def _known_columns(contract, table):
    key = table if table in K.MAIN_TABLES else next((f for f in K.FAMILIES if table.startswith(f)), None)
    return {c for c, _ in K.columns(contract, key, table)} if key else set()


@check("G1.4")
def g1_4(ctx):
    th = control.threshold("G1.4")
    pats = sorted(th["patterns"].items())
    _, contract = K.load_pin()
    con = K.connect()
    hits, extra_cols, unread = [], [], []
    allowed = ctx.get("allowed_columns")
    try:
        for t, path in _tables(ctx.get("submission_dir") or ctx["run_dir"]):
            try:
                have = K.materialise(con, path)
            except K.ReadError as e:
                unread.append({"table": t, "kind": "unreadable", "reason": str(e)})
                continue
            known = _known_columns(contract, t) | set((allowed or {}).get(t, []))
            label = lambda i, c: c if c in known else f"(column {i})"  # noqa: E731
            if allowed is not None:
                ok = set(allowed.get(t, []))
                extra_cols += [{"table": t, "column": label(i, c), "kind": "column not allowed"}
                               for i, c in enumerate(have, 1) if c not in ok]
            for i, c in enumerate(have, 1):            # a column name can itself be an identifier
                for name, rx in pats:
                    if K.one_row(con.execute("SELECT regexp_matches(?, ?)", [c, rx]))[0]:
                        hits.append({"table": t, "column": f"(column {i}) header", "pattern": name, "rows": 1})
            pairs = [(i, c, name, rx) for i, c in enumerate(have, 1) for name, rx in pats]
            if not pairs:
                continue
            exprs = ["count_if(regexp_matches(CAST(\"%s\" AS VARCHAR), '%s'))"
                     % (c.replace('"', '""'), rx.replace("'", "''")) for _, c, _, rx in pairs]
            counts = K.one_row(con.execute(f'SELECT {", ".join(exprs)} FROM "t"'))
            for (i, c, name, _), n in zip(pairs, counts):
                if n:
                    hits.append({"table": t, "column": label(i, c), "pattern": name, "rows": int(n)})
    finally:
        con.close()
    if unread:
        return Result("G1.4", fail_level("G1.4"), f"{len(unread)} table(s) could not be read exactly, so they "
                                                  f"cannot be cleared of identifiers", value=len(unread),
                      threshold=0, details=unread)
    found = sum(h["rows"] for h in hits)
    if found > th["max_hits"] or extra_cols:
        parts = []
        if found:
            parts.append(f"{found} value(s) look like identifiers "
                         f"({', '.join(sorted({h['pattern'] for h in hits}))})")
        if extra_cols:
            parts.append(f"{len(extra_cols)} column(s) outside the allowed list")
        return Result("G1.4", fail_level("G1.4"), "; ".join(parts) + ". Values are not shown in this report.",
                      value=found + len(extra_cols), threshold=th["max_hits"], details=hits + extra_cols)
    scope = ("names are covered by the allowed-column list" if allowed is not None
             else "names are not pattern-detectable and are covered by the allowed-column list from P2")
    return Result("G1.4", "PASS", f"no ID, e-mail or phone patterns in any header or value; {scope}", value=0,
                  threshold=th["max_hits"])


# ------------------------------------------------------------------------------------------------------ P2 checks
def _missing(cid, ctx, *keys):
    lack = [k for k in keys if ctx.get(k) is None]
    if lack:
        return Result(cid, "STOP", "this check runs on the anonymised submission of a run (ingest or check); "
                                   f"not given: {', '.join(lack)}")
    return None


class RepeatedMeasure(Exception):
    """A recon file gives one measure of one TPA more than once: neither value can be trusted."""


def _long_csv(path):
    """Rows of a submission's TPA, Measure, Value file as {(tpa, measure): value}. Raises RepeatedMeasure when a TPA
    carries a measure twice (two source rows that read as the same TPA), so that no row is dropped unseen."""
    out = {}
    with open(path, newline="", encoding="utf-8") as f:
        r = csv.DictReader(f)
        for row in r:
            if (row["TPA"], row["Measure"]) in out:
                raise RepeatedMeasure(Path(path).stem)
            out[(row["TPA"], row["Measure"])] = float(row["Value"])
    return out


def _twice(cid, e):
    return Result(cid, fail_level(cid), f"{e} lists a TPA more than once, so its figures cannot be added up or checked")


@check("G1.2")
def g1_2(ctx):
    bad = _missing("G1.2", ctx, "submission_dir")
    if bad:
        return bad
    from .. import export
    cfg = control.load("pool")["g1_2"]
    th = control.threshold("G1.2")
    sub = Path(ctx["submission_dir"])
    man = export.read_manifest(sub)
    problems, details, notes = [], [], []
    if man.get("recon_values_not_numeric", "0") != "0":
        problems.append("a recon value is not a number")
    prem, cl = sub / "recon_premium.csv", sub / "recon_claims.csv"
    try:
        rp = _long_csv(prem) if prem.exists() else {}
        rc = _long_csv(cl) if cl.exists() else {}
    except RepeatedMeasure as e:
        return _twice("G1.2", e)
    fan = {k: v for k, v in rp.items() if k[1].startswith(cfg["fan_diff_prefix"])}
    if not fan:
        problems.append("the premium recon carries no FanDiff measure, so the member-month fan-out cannot be checked")
    over = sorted(k for k, v in fan.items() if not abs(v) < th["fan_diff_abs_max"])
    if over:
        problems.append(f"{len(over)} FanDiff measure(s) at or above {th['fan_diff_abs_max']}")
        details += [{"tpa": t, "measure": m, "kind": "fan-out"} for t, m in over]
    tie = cfg["claims_tie"]
    tpas = sorted({t for t, _ in rc})
    if not tpas:
        problems.append("no claims recon, so the claims tie cannot be checked")
    for t in tpas:
        need = [tie["total"], *tie["parts"]]
        if any((t, m) not in rc for m in need):
            problems.append("the claims recon lacks a measure of the tie (payer share in, paid in, OS in)")
            details.append({"tpa": t, "kind": "claims tie measure missing"})
        elif abs(rc[(t, tie["total"])] - sum(rc[(t, m)] for m in tie["parts"])) > cfg["claims_tie_abs_max"]["value"]:
            problems.append("payer share in differs from paid in plus OS in")
            details.append({"tpa": t, "kind": "claims tie"})
    ign = cfg["stop_codes_ignored"]
    governed = ign["applies_when_built"] in REGISTRY          # R1: only when G1.3 governs the match rate
    ignored = set(ign["codes"]) if governed else set()
    stops, left = {}, {}
    with open(sub / export.EXC_SUMMARY, newline="", encoding="utf-8") as f:
        for row in csv.DictReader(f):
            if row["Severity"] == "Stop":
                tgt = left if row["Code"] in ignored else stops
                tgt[row["Code"]] = tgt.get(row["Code"], 0) + int(row["Rows"])
    if stops:
        held = sorted(set(stops) & set(ign["codes"]))
        problems.append(f"Merit raised Stop finding(s): {', '.join(sorted(stops))}"
                        + (f" ({', '.join(held)} is a Stop here while {ign['applies_when_built']} is not in the build; "
                           f"HANDOVER R1)" if held else ""))
        details += [{"code": c, "rows": n, "kind": "Stop exception"} for c, n in sorted(stops.items())]
    if left:
        notes.append(f"{', '.join(sorted(left))} left to G1.3 (HANDOVER R1)")
    if problems:
        uniq = list(dict.fromkeys(problems))
        return Result("G1.2", fail_level("G1.2"), "; ".join(uniq), value=len(details) or len(uniq), threshold=0,
                      details=details)
    msg = (f"premium fan-out within {th['fan_diff_abs_max']} on {len(fan)} measure(s); claims recon ties for "
           f"{len(tpas)} TPA(s); no Stop finding")
    return Result("G1.2", "PASS", msg + ("; " + "; ".join(notes) if notes else ""), value=0, threshold=0)


def match_band(count_rate, amount_rate, th=None):
    """D-2 banding of a submission's match rate: 'full' / 'restricted' / 'reject'. Count and amount must both reach a
    band."""
    th = th or control.threshold("G1.3")
    low = min(count_rate, amount_rate)
    if low >= th["full_min"]:
        return "full"
    return "restricted" if low >= th["restricted_min"] else "reject"


def _pct(x):
    """A rate as text, cut (never rounded up) to two decimals: 94.999% reads 94.99%, not 95.00%."""
    return f"{math.floor(x * 10000 + 1e-9) / 100:.2f}%"


def _down(x):
    """A rate cut to six decimals for the report, never rounded up to a band it does not reach."""
    return math.floor(x * 1e6 + 1e-6) / 1e6


def match_rates(rc, cfg, measures=("count", "amount")):
    """The match rate of pool.json g1_3 on a submission's claims recon {(tpa, measure): value}.
    Returns (whole, by_tpa, missing): whole = {'count': rate, 'amount': rate} over every TPA added up, a rate None
    when its denominator is not above zero; by_tpa = the same per TPA; missing = the measures a TPA lacks."""
    tpas = sorted({t for t, _ in rc})
    need = {m: cfg[m]["numerator"] + cfg[m]["denominator"] for m in measures}
    missing = sorted({(t, c) for t in tpas for cols in need.values() for c in cols if (t, c) not in rc})
    if missing or not tpas:
        return None, {}, missing

    def rate(m, over):
        num = sum(rc[(t, c)] for t in over for c in cfg[m]["numerator"])
        den = sum(rc[(t, c)] for t in over for c in cfg[m]["denominator"])
        return num / den if den > 0 else None
    whole = {m: rate(m, tpas) for m in need}
    return whole, {t: {m: rate(m, [t]) for m in need} for t in tpas}, []


def _merit_stops(sub, codes):
    """TPAs for which Merit itself raised one of its match-rate Stop codes (the submission's exceptions summary)."""
    from .. import export
    out = set()
    with open(Path(sub) / export.EXC_SUMMARY, newline="", encoding="utf-8") as f:
        for row in csv.DictReader(f):
            if row["Severity"] == "Stop" and row["Code"] in codes:
                out.add(row["TPA"])
    return out


@check("G1.3")
def g1_3(ctx):
    bad = _missing("G1.3", ctx, "submission_dir")
    if bad:
        return bad
    P = control.load("pool")
    cfg = P["g1_3"]
    th = control.threshold("G1.3")
    if cfg["level"] != "submission":
        return Result("G1.3", fail_level("G1.3"), "pool.json g1_3 names a level this release does not measure "
                                                  "(only 'submission': every TPA of the run added up)")
    cl = Path(ctx["submission_dir"]) / "recon_claims.csv"
    try:
        rc = _long_csv(cl) if cl.exists() else {}
    except RepeatedMeasure as e:
        return _twice("G1.3", e)
    whole, by_tpa, missing = match_rates(rc, cfg, th["measures"])
    if missing:
        return Result("G1.3", fail_level("G1.3"), f"the claims recon lacks {len({c for _, c in missing})} measure(s) of the match "
                                                  f"rate ({', '.join(sorted({c for _, c in missing}))}), so it cannot be measured",
                      value=len(missing), threshold=0, details=[{"tpa": t, "measure": c, "kind": "measure missing"}
                                                                for t, c in missing])
    if whole is None:
        return Result("G1.3", fail_level("G1.3"), "no claims recon, so the match rate cannot be measured")
    unmeasured = sorted(m for m, v in whole.items() if v is None or not math.isfinite(v))
    if unmeasured:
        return Result("G1.3", fail_level("G1.3"), "the match rate cannot be measured: the run reports no claims received "
                                                  f"above zero by {' or by '.join(unmeasured)}",
                      details=[{"measure": m, "kind": "nothing received"} for m in unmeasured])
    over = sorted(t for t, r in by_tpa.items() if r["count"] is not None and r["count"] > 1)
    if whole["count"] > 1 or over:           # Merit's line statuses add up to the lines received: this recon does not
        return Result("G1.3", fail_level("G1.3"), "the claims recon reports more claim lines linked to a member than claim "
                                                  "lines received, so it does not add up and the match rate cannot be trusted",
                      details=[{"tpa": t, "kind": "more lines linked than received"} for t in over])
    band = match_band(whole["count"], whole["amount"], th)
    low = min(whole.values())
    details = [{"kind": "submission", "band": band, "count_rate": _down(whole["count"]),
                "amount_rate": _down(whole["amount"])}]
    weak, blind = [], []
    for t, r in by_tpa.items():
        own = "not measurable" if None in r.values() else match_band(r["count"], r["amount"], th)
        details.append({"kind": "TPA", "tpa": t, "band": own,
                        "count_rate": None if r["count"] is None else _down(r["count"]),
                        "amount_rate": None if r["amount"] is None else _down(r["amount"])})
        if own == "not measurable":
            blind.append(t)
        elif own != "full":
            weak.append(t)
    full, low_ = f"{th['full_min']:.0%}", f"{th['restricted_min']:.0%}"
    said = (f"{_pct(whole['count'])} of claim lines and {_pct(whole['amount'])} of payer share are linked to a member "
            f"({len(by_tpa)} TPA(s) added up)")
    note = (f"; below {full} on its own: {', '.join(weak)}" if weak else "") \
        + (f"; no rate of its own (nothing received above zero): {', '.join(blind)}" if blind else "")
    if whole["amount"] > 1:
        note += "; more payer share is linked than was received: the lines not linked are net reversals"
    if band == "reject":
        return Result("G1.3", fail_level("G1.3"), f"{said}: below {low_}, the run is rejected (D-2)",
                      value=_down(low), threshold=th["restricted_min"], details=details)
    # Merit's own match-rate Stop (the code G1.2 leaves to this check) on a TPA whose rates here do not explain it:
    # Merit also tests the absolute payer share, which its recon does not carry
    rule = cfg["merit_stop_unexplained"]
    odd = sorted(t for t in _merit_stops(ctx["submission_dir"], P["g1_2"]["stop_codes_ignored"]["codes"])
                 if t not in weak and t not in blind)
    if odd and rule["action"] == "stop":
        return Result("G1.3", fail_level("G1.3"),
                      f"{said}, yet Merit raised its match-rate Stop for {', '.join(odd)}, which these two rates do not "
                      f"explain. Merit also tests the payer share without regard to sign, which its recon does not "
                      f"report (reversals among the claims not linked). The run is not loaded ({rule['status']} rule, "
                      f"HANDOVER Q31)", value=_down(low), threshold=th["full_min"],
                      details=details + [{"tpa": t, "kind": "Merit match-rate Stop not explained"} for t in odd])
    if band == "restricted":
        return Result("G1.3", "INFO", f"restricted: {said}; at least one of the two is under {full} and neither is under "
                                      f"{low_}. Use: {cfg['uses']['restricted']}" + note,
                      value=_down(low), threshold=th["full_min"], details=details)
    return Result("G1.3", "PASS", f"{said}: used fully" + note, value=_down(low), threshold=th["full_min"],
                  details=details)


def submission_use(results):
    """'full' or 'restricted' as G1.3 banded the submission; '' when G1.3 did not band it (not run, or a Stop)."""
    for r in results:
        if r.check_id == "G1.3" and r.status in ("PASS", "INFO"):
            return next((d["band"] for d in r.details if d.get("kind") == "submission"), "")
    return ""


def _dec_sum(col):
    return f"sum(CAST(CAST(NULLIF(trim(CAST({col} AS VARCHAR)), '') AS DOUBLE) AS DECIMAL(38,10)))"


@check("G1.5")
def g1_5(ctx):
    bad = _missing("G1.5", ctx, "submission_dir")
    if bad:
        return bad
    from .. import export
    tabs = control.load("pool")["tables"]
    sub = Path(ctx["submission_dir"])
    con = K.connect()
    diffs, checked = [], 0
    try:
        for t, spec in tabs.items():
            src = K.find_table(ctx["run_dir"], t)
            out = sub / f"{t}.parquet"
            if src is None or not out.exists():
                diffs.append({"table": t, "what": "table missing on one side"})
                continue
            have = K.materialise(con, src, name="a")
            con.execute("CREATE OR REPLACE TEMP TABLE b AS SELECT * FROM read_parquet(?)", [str(out)])
            source_of = {c[0]: c[2] for c in spec["columns"]}
            ms = [m for m in spec["measures"] if source_of[m] in have]
            qa = ", ".join(["count(*)"] + [_dec_sum('"%s"' % source_of[m].replace('"', '""')) for m in ms])
            qb = ", ".join(["count(*)"] + [_dec_sum('"%s"' % m.replace('"', '""')) for m in ms])
            ra = K.one_row(con.execute(f"SELECT {qa} FROM a"))
            rb = K.one_row(con.execute(f"SELECT {qb} FROM b"))
            checked += len(ra)
            for name, x, y in zip(["rows"] + ms, ra, rb):
                if x != y:
                    diffs.append({"table": t, "what": name})
    finally:
        con.close()
    if diffs:
        return Result("G1.5", fail_level("G1.5"), f"{len(diffs)} total(s) differ between the Merit run and its "
                                                  f"anonymised submission", value=len(diffs), threshold=0, details=diffs)
    return Result("G1.5", "PASS", f"rows and {checked - len(tabs)} amount totals of {len(tabs)} tables are the same "
                                  f"before and after anonymisation (to 10 decimals)", value=0, threshold=0)


@check("G1.6")
def g1_6(ctx):
    bad = _missing("G1.6", ctx, "submission", "pool_dir")
    if bad:
        return bad
    from .. import pool
    h = ctx["submission"]["submission_hash"]
    hits = [r["folder"] for r in pool.accepted(ctx["pool_dir"]) if r["submission_hash"] == h]
    if hits:
        return Result("G1.6", fail_level("G1.6"), "this submission is already in the pool (same file hashes)",
                      value=len(hits), threshold=0, details=[{"folder": x} for x in hits])
    return Result("G1.6", "PASS", "not in the pool yet", value=0, threshold=0)


@check("G1.7")
def g1_7(ctx):
    bad = _missing("G1.7", ctx, "submission", "pool_dir")
    if bad:
        return bad
    from .. import pool
    s = ctx["submission"]
    hits = [r["folder"] for r in pool.live(ctx["pool_dir"])
            if r["pool_id"] == s["pool_id"] and r["valuation_date"] == s["valuation_date"]]
    if hits:
        return Result("G1.7", fail_level("G1.7"), f"a run of {s['pool_id']} at valuation {s['valuation_date']} is "
                                                  f"already in the pool; accepting this one replaces it",
                      value=len(hits), threshold=0, details=[{"replaces": x} for x in hits])
    return Result("G1.7", "PASS", f"first run of {s['pool_id']} at valuation {s['valuation_date']}", value=0,
                  threshold=0)


@check("G1.8")
def g1_8(ctx):
    bad = _missing("G1.8", ctx, "submission_dir", "submission")
    if bad:
        return bad
    con = K.connect()
    try:
        uwy = K.one_row(con.execute('SELECT max("UWY") FROM read_parquet(?)',
                                    [str(Path(ctx["submission_dir"]) / "dim_life.parquet")]))[0]
    finally:
        con.close()
    v = ctx["submission"]["valuation_date"]
    if uwy is None or not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", v):
        return Result("G1.8", "INFO", "no UW year or valuation date to measure maturity from")
    months = (int(v[:4]) - int(uwy)) * 12 + int(v[5:7])
    return Result("G1.8", "INFO", f"latest UW year {uwy}: {months} month(s) from its 1 January to the valuation "
                                  f"month {v[:7]} (the valuation month counted)", value=months)

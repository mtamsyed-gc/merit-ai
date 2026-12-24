"""Pool quality and comparability (SPEC Stream 2): the analysis base tables every later stream reads.

build() works on one snapshot's CURRENT submissions (the latest valuation of each cedant), so no cedant-month is
counted twice, and writes to <pool>/base/<snapshot id>/:
  exposure.parquet        member-month x factors (pool vocabulary applied, maturity of the month)
  claims.parquet          one row per claim line with its developed amount, incurred month, benefit, provider, diagnosis
  month_maturity.parquet  submission x TPA x month: lag, completion factor, mature or not and why
  factor_status.csv       per cedant and factor: share unmapped, share not available, status (G2.3, G2.4)
  comparability.csv       per cedant: key metrics against the pool on a robust scale (median, MAD) (G2.5)
  dominance.parquet       per cell: exposure, cedants, the largest cedant's share (G2.6)
  basis_register.csv      the basis each submission declared (G2.2)
  base_manifest.json      snapshot, control versions, row counts, file hashes, the proposed and open rules in use, and
                          data_use per cedant: 'full' or 'restricted' (D-2: restricted = level benchmarks only)

Nothing is dropped: every member-month and every claim line of the current submissions is in the base tables, with
flags (mature, in experience, match status), so the totals tie to the snapshot exactly (G2.1).
Deterministic: rows are written in a fixed order and no clock time is stored.
"""
import csv
import json
import statistics
from pathlib import Path

from . import VERSION
from . import contract as K
from . import control, export, pool

FILES = ["exposure.parquet", "claims.parquet", "month_maturity.parquet", "factor_status.csv", "comparability.csv",
         "dominance.parquet", "dominance_shares.parquet", "basis_register.csv"]
MIDX = "(year({d}) * 12 + month({d}) - 1)"


def _lit(s):
    return "'" + str(s).replace("'", "''") + "'"


def _na_list():
    return ", ".join(_lit(x) for x in control.load("pool")["factors"]["not_available"])


def _factor(expr):
    """A factor value: blank / Not Available as one label; a value that left its run unlisted as Unmapped."""
    pre = _lit(control.load("pool")["vocabulary"]["unlisted_prefix"])
    v = f"coalesce(trim(CAST({expr} AS VARCHAR)), '')"
    return (f"CASE WHEN upper({v}) IN ({_na_list()}) THEN 'Not Available' WHEN starts_with({v}, {pre}) THEN 'Unmapped' "
            f"ELSE CAST({expr} AS VARCHAR) END")


def _crosswalk_tables(con):
    cw = control.load("crosswalk")
    net = cw["network"]
    con.execute("CREATE OR REPLACE TEMP TABLE xw_network (tpa VARCHAR, network VARCHAR, tier VARCHAR, pooled VARCHAR, "
                "rollup VARCHAR)")
    for tpa, m in sorted(net["by_tpa"].items()):
        for raw, tier in sorted(m.items()):
            con.execute("INSERT INTO xw_network VALUES (?, ?, ?, ?, ?)",
                        [tpa, raw, tier, net.get("pooled_as", {}).get(tier, tier), net["rollup"][tier]])
    con.execute("CREATE OR REPLACE TEMP TABLE xw_fob (fob VARCHAR, benefit VARCHAR)")
    for fob, b in sorted(cw["benefit"]["from_fob"].items()):
        con.execute("INSERT INTO xw_fob VALUES (?, ?)", [fob, b])
    con.execute("CREATE OR REPLACE TEMP TABLE xw_basic (tpa VARCHAR, network VARCHAR)")
    for tpa, nw in cw["segments"]["mandatory_basic"].get("networks", []):
        con.execute("INSERT INTO xw_basic VALUES (?, ?)", [tpa, nw])


def _maturity(con):
    """Submission x TPA x month: the completion factor Merit applied, and whether the month is used for calibration."""
    P = control.load("pool")
    M, mc = P["maturity"], P["method_classes"]
    thr = control.threshold("G2.7")["cf_maturity_min"]
    assumed = M["exclude_assumed_months"]
    classes = ", ".join(_lit(c) for c in assumed["classes"]) if assumed.get("status") in ("proposed", "decided") else "''"
    mi = MIDX.format
    con.execute(f"""
        CREATE OR REPLACE TEMP TABLE month_maturity AS
        WITH u AS (SELECT submission_id, "TPA" AS tpa, "IncurredMonth" AS month, min("CF_Used") AS cf_used,
                          count(*) > count("CF_Used") AS cf_missing, bool_or("MethodClass" IN ({classes})) AS assumed,
                          bool_or("MethodClass" = {_lit(mc['blank'])}) AS nofactor,
                          bool_or("MethodClass" = {_lit(mc['else'])}) AS unknown,
                          bool_or("MethodClass" = 'paid_basis') AS paid, max({mi(d='"IncurredMonth"')} + "Lag") AS r
                   FROM cur_ultimates GROUP BY 1, 2, 3),
        ref AS (SELECT submission_id, max(r) AS r FROM u GROUP BY 1),
        tb AS (SELECT submission_id, tpa, CASE WHEN bool_or(paid) THEN 'IBNP' ELSE 'IBNR' END AS basis FROM u GROUP BY 1, 2),
        cf AS (SELECT submission_id, "TPA" AS tpa, "Basis" AS basis, "Lag" AS lag, max("CF_Used") AS cf FROM cur_cf_selected
               WHERE "Measure" = {_lit(M['factor']['measure'])} GROUP BY 1, 2, 3, 4),
        cfmax AS (SELECT submission_id, tpa, basis, max(lag) AS maxlag FROM cf GROUP BY 1, 2, 3),
        months AS (SELECT DISTINCT submission_id, pool_id, "TPA" AS tpa, "MonthStart" AS month FROM cur_fact_member_month
                   UNION SELECT DISTINCT submission_id, pool_id, "TPA", "IncurredMonth" FROM cur_fact_claims
                   WHERE "IncurredMonth" IS NOT NULL),
        x AS (SELECT m.submission_id, m.pool_id, m.tpa, m.month, ref.r - {mi(d='m.month')} AS lag, u.cf_used,
                     u.month IS NOT NULL AS has_ult, coalesce(u.cf_missing, false) AS cf_missing,
                     coalesce(u.assumed, false) AS assumed, coalesce(u.nofactor, false) AS nofactor,
                     coalesce(u.unknown, false) AS unrecognised, coalesce(tb.basis, 'IBNR') AS basis
              FROM months m LEFT JOIN ref USING (submission_id)
              LEFT JOIN u ON u.submission_id = m.submission_id AND u.tpa = m.tpa AND u.month = m.month
              LEFT JOIN tb ON tb.submission_id = m.submission_id AND tb.tpa = m.tpa),
        y AS (SELECT x.*, cfmax.maxlag, cf.cf AS cf_tab FROM x
              LEFT JOIN cfmax ON cfmax.submission_id = x.submission_id AND cfmax.tpa = x.tpa AND cfmax.basis = x.basis
              LEFT JOIN cf ON cf.submission_id = x.submission_id AND cf.tpa = x.tpa AND cf.basis = x.basis AND cf.lag = x.lag),
        z AS (SELECT *, CASE WHEN has_ult THEN CASE WHEN cf_missing THEN NULL ELSE cf_used END
                             WHEN lag IS NULL THEN NULL WHEN lag < 0 THEN 0.0 WHEN maxlag IS NULL THEN NULL
                             WHEN lag > maxlag THEN 1.0 ELSE cf_tab END AS cf FROM y)
        SELECT submission_id, pool_id, tpa AS "TPA", month, CAST(lag AS BIGINT) AS lag, cf, basis AS factor_basis, assumed,
               nofactor OR cf IS NULL AS no_factor, unrecognised,
               cf IS NOT NULL AND cf >= {thr} AND NOT assumed AND NOT nofactor AND NOT unrecognised AS mature,
               CASE WHEN unrecognised THEN 'method not recognised'
                    WHEN assumed THEN 'assumed loss ratio (BF / Benktander)'
                    WHEN nofactor OR cf IS NULL THEN 'no development factor'
                    WHEN cf < {thr} THEN 'completion factor below threshold' ELSE 'mature' END AS reason
        FROM z ORDER BY pool_id, tpa, month""")


def _build_tables(con, out):
    cw = control.load("crosswalk")
    ph = cw["benefit"]["pharmacy_rule"]
    use_ph = ph.get("status") in ("proposed", "decided")
    reg = export._regulator_sql("d")
    seg = control.load("pool")["segments"]["labels"]
    nw = "upper(coalesce(trim(d.\"Network\"), ''))"
    con.execute(f"""
        CREATE OR REPLACE TEMP TABLE exposure AS
        SELECT m.pool_id, m.submission_id, m.market, m.valuation_date, m."TPA", m."UWY", m."MonthStart" AS month,
               m."LifeID", m.life_token, d.member_token, d.policy_token, d.policyholder_token, d.plan_token,
               m."AgeAtMonth" AS age, {_factor('d."AgeBand"')} AS age_band, {_factor('d."Gender"')} AS gender,
               {_factor('d."Gender Group"')} AS gender_group, {_factor('d."Relation"')} AS relation,
               CASE WHEN d."LifeID" IS NULL THEN 'Not Available' ELSE {reg} END AS regulator,
               CASE WHEN {nw} IN ({_na_list()}) THEN 'Not Available' WHEN x.tier IS NULL THEN 'Unmapped' ELSE x.tier END AS network_tier,
               CASE WHEN {nw} IN ({_na_list()}) THEN 'Not Available' WHEN x.tier IS NULL THEN 'Unmapped' ELSE x.pooled END AS network_tier_pooled,
               CASE WHEN {nw} IN ({_na_list()}) THEN 'Not Available' WHEN x.tier IS NULL THEN 'Unmapped' ELSE x.rollup END AS network_rollup,
               {_factor('d."PolicyTypeUsed"')} AS policy_type, {_factor('d."GroupSizeBand"')} AS group_size_band,
               {_factor('d."Nationality Group"')} AS nationality_group,
               CASE WHEN b.tpa IS NOT NULL THEN {_lit(seg['mandatory_basic'])} ELSE {_lit(seg['other'])} END AS segment,
               d."NewRenewal" AS new_renewal,
               m."EarnedLY_Gross", m."EarnedLY_Net", m."EarnedPrem_Gross", m."EarnedPrem_Net", m."WrittenLY_Gross",
               m."WrittenLY_Net", m."WrittenPrem_Gross", m."WrittenPrem_Net", mt.cf AS month_cf,
               coalesce(mt.mature, false) AS mature
        FROM cur_fact_member_month m
        LEFT JOIN cur_dim_life d ON d.submission_id = m.submission_id AND d."LifeID" = m."LifeID"
        LEFT JOIN xw_network x ON x.tpa = upper(trim(m."TPA")) AND x.network = {nw}
        LEFT JOIN xw_basic b ON b.tpa = upper(trim(m."TPA")) AND b.network = {nw}
        LEFT JOIN month_maturity mt ON mt.submission_id = m.submission_id AND mt."TPA" = m."TPA" AND mt.month = m."MonthStart"
        ORDER BY m.pool_id, m."LifeID", m."MonthStart" """)
    fob = "upper(coalesce(trim(c.\"FOB\"), ''))"
    pt = "upper(coalesce(trim(c.\"Provider Type\"), ''))"
    pharm = (f"WHEN {fob} = {_lit(ph['fob'])} AND {pt} = {_lit(ph['provider_type'])} THEN {_lit(ph['to'])} "
             f"WHEN {fob} = {_lit(ph['fob'])} AND NOT coalesce(hp.has, false) THEN {_lit(ph['if_tpa_has_no_pharmacy'])} "
             if use_ph else "")
    con.execute(f"""
        CREATE OR REPLACE TEMP TABLE claims AS
        WITH hp AS (SELECT submission_id, "TPA" AS tpa, bool_or(upper(coalesce(trim("Provider Type"), '')) =
                    {_lit(ph['provider_type'])}) AS has FROM cur_fact_claims GROUP BY 1, 2)
        SELECT c.pool_id, c.submission_id, c.market, c.valuation_date, c."TPA", c."UWY", c.claim_line_token, c.claim_token,
               c."LifeID", c.life_token, c.claimant_token, c."IncurredMonth" AS incurred_month, c."ReportedMonth" AS reported_month,
               c."PaidMonth" AS paid_month, c."MatchStatus" AS match_status, c."InCover" AS in_cover,
               c."InExperience" AS in_experience, c."StatusClass" AS status_class, c."Claim Type" AS claim_type,
               c."FOB" AS fob, c."FOC" AS foc,
               CASE WHEN {fob} IN ({_na_list()}) THEN 'Not Available' {pharm}
                    WHEN f.benefit IS NOT NULL THEN f.benefit ELSE 'Unmapped' END AS benefit,
               c.provider_id, {_factor('c."Provider Type"')} AS provider_type, c."Provider Region Group" AS provider_region_group,
               c."ICD Code" AS icd_code, {_factor('c."ICD Chapter"')} AS icd_chapter,
               c."PayerShare" AS reported_amount, c."Paid" AS paid_amount, c."OS" AS os_amount,
               c."UltimateAmount" AS ultimate_amount, c."UltimateAmount_IBNP" AS ultimate_amount_ibnp,
               c."CountFlag" AS count_flag, c."UltimateCount" AS ultimate_count, c."CF_Amount" AS cf_amount,
               c."DevLag" AS dev_lag, c."VisitPayerShare" AS visit_payer_share, mt.cf AS month_cf,
               coalesce(mt.mature, false) AS mature
        FROM cur_fact_claims c
        LEFT JOIN hp ON hp.submission_id = c.submission_id AND hp.tpa = c."TPA"
        LEFT JOIN xw_fob f ON f.fob = {fob}
        LEFT JOIN month_maturity mt ON mt.submission_id = c.submission_id AND mt."TPA" = c."TPA" AND mt.month = c."IncurredMonth"
        ORDER BY c.pool_id, c.claim_line_token""")
    for t in ("exposure", "claims", "month_maturity"):
        target = str(out / f"{t}.parquet").replace("'", "''")
        con.execute(f"COPY (SELECT * FROM {t} ORDER BY ALL) TO '{target}' (FORMAT PARQUET, COMPRESSION ZSTD)")


def robust_z(value, values):
    """Modified z-score of a value against a list: 0.6745 x (value - median) / MAD. None when it cannot be formed."""
    vals = [v for v in values if v is not None]
    if value is None or not vals:
        return None, None, None
    med = statistics.median(vals)
    mad = statistics.median([abs(v - med) for v in vals])
    k = control.load("pool")["comparability"]["robust_z"]["constant"]
    if mad == 0:
        z = 0.0 if value == med else (float("inf") if value > med else float("-inf"))
    else:
        z = k * (value - med) / mad
    return z, med, mad


def _factor_status(con, out):
    F = control.load("pool")["factors"]
    th3, th4 = control.threshold("G2.3"), control.threshold("G2.4")
    rows = []
    for side, table, weights in (("exposure", "exposure", [("life-years", '"EarnedLY_Gross"')]),
                                 ("claims", "claims", [("claim amount", "abs(reported_amount)"), ("claim lines", "1")])):
        for fac in F[side]:
            for wname, w in weights:
                got = con.execute(f"SELECT pool_id, sum({w}), sum(CASE WHEN {fac} = 'Unmapped' THEN {w} ELSE 0 END), "
                                  f"sum(CASE WHEN {fac} = 'Not Available' THEN {w} ELSE 0 END) FROM {table} "
                                  f"GROUP BY 1 ORDER BY 1").fetchall()
                for pid, tot, un, na in got:
                    tot = float(tot or 0)
                    su = float(un or 0) / tot if tot else 0.0
                    sn = float(na or 0) / tot if tot else 0.0
                    st = "pass" if su <= th3["pass_max"] else "flag" if su <= th3["flag_max"] else "excluded from models"
                    rows.append([pid, fac, side, wname, repr(round(tot, 6)), repr(round(su, 8)), repr(round(sn, 8)), st,
                                 "flag" if sn > th4["flag_above"] else "pass"])
    with open(out / "factor_status.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f, lineterminator="\n")
        w.writerow(["pool_id", "factor", "side", "weight", "total", "unmapped_share", "not_available_share",
                    "unmapped_status", "not_available_status"])
        w.writerows(rows)


def _comparability(con, out):
    """Per cedant: key metrics, and burning cost per LY by policy type, each against the pool's median and MAD."""
    q = con.execute("""
        WITH e AS (SELECT pool_id, sum("EarnedLY_Gross") AS ly, sum("EarnedPrem_Gross") AS pg, sum("EarnedPrem_Net") AS pn,
                          sum(age * "EarnedLY_Gross") / nullif(sum(CASE WHEN age IS NOT NULL THEN "EarnedLY_Gross" END), 0) AS mean_age,
                          sum(CASE WHEN mature THEN "EarnedLY_Gross" END) AS ly_m,
                          sum(CASE WHEN mature THEN "EarnedPrem_Gross" END) AS pg_m,
                          sum(CASE WHEN mature THEN "EarnedPrem_Net" END) AS pn_m FROM exposure GROUP BY 1),
        c AS (SELECT pool_id, sum(CASE WHEN mature AND in_experience = 1 THEN ultimate_amount END) AS ult_m
              FROM claims GROUP BY 1)
        SELECT e.pool_id, mean_age, pg / nullif(ly, 0), pn / nullif(ly, 0), ult_m / nullif(ly_m, 0),
               ult_m / nullif(pg_m, 0), ult_m / nullif(pn_m, 0) FROM e LEFT JOIN c USING (pool_id) ORDER BY 1""").fetchall()
    names = control.load("pool")["comparability"]["metrics"]
    rows = []
    for j, name in enumerate(names, 1):
        vals = [None if r[j] is None else float(r[j]) for r in q]
        for r, v in zip(q, vals):
            z, med, mad = robust_z(v, vals)
            rows.append([r[0], "all", name, v, med, mad, z, len([x for x in vals if x is not None])])
    # age mix and Not Available shares (SPEC Stream 2 step 5), each against the pool
    shares = {}
    for band, pid, v in con.execute("""
            SELECT age_band, pool_id, sum("EarnedLY_Gross") / sum(sum("EarnedLY_Gross")) OVER (PARTITION BY pool_id)
            FROM exposure GROUP BY 1, 2 ORDER BY 1, 2""").fetchall():
        shares.setdefault(f"age_share_{band}", {})[pid] = float(v)
    for fac in control.load("pool")["factors"]["exposure"]:
        for pid, v in con.execute(f"""SELECT pool_id, sum(CASE WHEN {fac} = 'Not Available' THEN "EarnedLY_Gross" ELSE 0 END)
                                       / nullif(sum("EarnedLY_Gross"), 0) FROM exposure GROUP BY 1 ORDER BY 1""").fetchall():
            shares.setdefault(f"not_available_share_{fac}", {})[pid] = float(v or 0)
    pids = [r[0] for r in q]
    for name in sorted(shares):
        vals = [shares[name].get(p, 0.0) for p in pids]
        for p, v in zip(pids, vals):
            z, med, mad = robust_z(v, vals)
            rows.append([p, "all", name, v, med, mad, z, len(vals)])
    bc = con.execute("""
        WITH e AS (SELECT pool_id, market, policy_type, submission_id, "LifeID", sum(CASE WHEN mature THEN "EarnedLY_Gross" END) AS ly
                   FROM exposure GROUP BY 1, 2, 3, 4, 5),
        l AS (SELECT submission_id, "LifeID", sum(CASE WHEN mature AND in_experience = 1 THEN ultimate_amount END) AS ult
              FROM claims WHERE "LifeID" IS NOT NULL GROUP BY 1, 2)
        SELECT e.pool_id, e.market, e.policy_type, sum(e.ly), sum(l.ult) FROM e
        LEFT JOIN l ON l.submission_id = e.submission_id AND l."LifeID" = e."LifeID"
        GROUP BY 1, 2, 3 ORDER BY 2, 3, 1""").fetchall()
    groups = {}
    for pid, mkt, ptype, ly, ult in bc:
        v = float(ult or 0) / float(ly) if ly else None
        groups.setdefault((mkt, ptype), []).append((pid, v))
    for (mkt, ptype), items in sorted(groups.items()):
        vals = [v for _, v in items]
        for pid, v in items:
            z, med, mad = robust_z(v, vals)
            rows.append([pid, f"{mkt} x {ptype}", "burning_cost_per_ly", v, med, mad, z,
                         len([x for x in vals if x is not None])])
    with open(out / "comparability.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f, lineterminator="\n")
        w.writerow(["pool_id", "group", "metric", "value", "pool_median", "pool_mad", "robust_z", "submissions"])
        for r in sorted(rows, key=lambda x: (x[0], x[2], x[1])):
            w.writerow([r[0], r[1], r[2]] + ["" if x is None else repr(round(x, 10)) if isinstance(x, float) else x
                                             for x in r[3:]])


def _dominance(con, out):
    """Per cell (one combination of the exposure dimensions): every cedant's share of the exposure, and the largest."""
    dims = control.load("pool")["factors"]["exposure"]
    d = ", ".join(dims)
    con.execute(f"""
        CREATE OR REPLACE TEMP TABLE dom AS
        WITH c AS (SELECT {d}, pool_id, sum("EarnedLY_Gross") AS ly FROM exposure GROUP BY ALL)
        SELECT {d}, pool_id, ly, sum(ly) OVER w AS cell_ly, count(*) OVER w AS cedants, max(ly) OVER w AS top_ly
        FROM c WINDOW w AS (PARTITION BY {d})""")
    for name, sql in (
            ("dominance_shares", f"SELECT {d}, pool_id, ly, cell_ly, cedants, CASE WHEN cell_ly > 0 THEN ly / cell_ly END AS share FROM dom"),
            ("dominance", f"SELECT {d}, any_value(cell_ly) AS cell_ly, any_value(cedants) AS cedants, "
                          f"min(pool_id) FILTER (WHERE ly = top_ly) AS top_pool_id, "
                          f"CASE WHEN any_value(cell_ly) > 0 THEN any_value(top_ly) / any_value(cell_ly) END AS top_share "
                          f"FROM dom GROUP BY {d}")):
        target = str(out / f"{name}.parquet").replace("'", "''")
        con.execute(f"COPY (SELECT * FROM ({sql}) ORDER BY ALL) TO '{target}' (FORMAT PARQUET, COMPRESSION ZSTD)")


def _basis_register(pool_dir, snap, con, out, exclude=()):
    B = control.load("pool")["basis"]
    cur = {f for p, f in snap["current"].items() if p not in set(exclude)}
    rows = []
    for s in snap["submissions"]:
        if s["folder"] not in cur:
            continue
        man = export.read_manifest(Path(pool_dir) / s["path"])
        cc = con.execute('SELECT count(DISTINCT coalesce("Currency", \'\')), count(DISTINCT coalesce("Country", \'\')), '
                         'min(coalesce("Currency", \'\')), min(coalesce("Country", \'\')) FROM cur_dim_life WHERE pool_id = ?',
                         [s["pool_id"]]).fetchall()[0]
        one = cc[0] == 1 and cc[1] == 1 and cc[2] == B["currency"]["required"] and cc[3] == B["currency"]["country"]
        rows.append([s["pool_id"], s["folder"], s["valuation_date"]] + [man.get(f"basis_{f}", "") for f in B["fields"]]
                    + [man.get("default_premium_basis", ""), "yes" if one else "no"])
    with open(out / "basis_register.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f, lineterminator="\n")
        w.writerow(["pool_id", "submission", "valuation_date"] + list(B["fields"])
                   + ["merit_default_premium_basis", "all_lives_aed_uae"])
        w.writerows(rows)


def rules_by_status():
    """{'proposed': [...], 'open': [...]}: every rule of pool.json and crosswalk.json that carries that status."""
    out = {"proposed": [], "open": []}

    def walk(node, path):
        if isinstance(node, dict):
            if node.get("status") in out:
                out[node["status"]].append(".".join(path))
            for k, v in node.items():
                walk(v, path + [k])
    for name in ("pool", "crosswalk"):
        walk(control.load(name), [name])
    return {k: sorted(v) for k, v in out.items()}


def _not_published(pool_dir, snapshot_id):
    """The base tables under a published benchmark version are the ones it was built on: they are not built again."""
    from . import bench
    if any(r["snapshot_id"] == snapshot_id for r in bench.read_register(pool_dir)):
        raise pool.PoolError(f"the benchmarks of snapshot {snapshot_id} are published on these base tables: withdraw "
                             f"that version before the base tables are built again")


def build(pool_dir, snapshot_id=None, exclude=()):
    """Build the base tables of a snapshot, without the cedants in exclude. Returns (base manifest, folder).
    Use build_gated(): it runs gate G2 and leaves out a cedant that G2 stops."""
    pool_dir = Path(pool_dir)
    snap = pool.load_snapshot(pool_dir, snapshot_id)
    _not_published(pool_dir, snap["snapshot_id"])
    bad = pool.verify_snapshot(pool_dir, snap)
    if bad:
        raise pool.PoolError(f"{len(bad)} submission folder(s) of snapshot {snap['snapshot_id']} changed since it was taken")
    out = pool_dir / "base" / snap["snapshot_id"]
    out.mkdir(parents=True, exist_ok=True)
    for f in FILES + ["base_manifest.json"]:
        (out / f).unlink(missing_ok=True)
    con = pool.connect(pool_dir, snap, exclude=exclude)
    try:
        _crosswalk_tables(con)
        _maturity(con)
        _build_tables(con, out)
        _factor_status(con, out)
        _comparability(con, out)
        _dominance(con, out)
        _basis_register(pool_dir, snap, con, out, exclude)
        rows = {t: int(K.one_row(con.execute(f"SELECT count(*) FROM {t}"))[0])
                for t in ("exposure", "claims", "month_maturity")}
    finally:
        con.close()
    P = control.load("pool")
    st = rules_by_status()
    man = {"snapshot_id": snap["snapshot_id"], "incomplete_gate": snap["incomplete_gate"],
           "current_submissions": {p: f for p, f in snap["current"].items() if p not in set(exclude)},
           "data_use": {s["pool_id"]: s.get("use", "") for s in snap["submissions"]
                        if s["folder"] in snap["current"].values() and s["pool_id"] not in set(exclude)},
           "left_out": sorted(exclude), "g2": "not run", "meritai_version": VERSION,
           "control": {n: control.load(n)["version"] for n in ("pool", "crosswalk", "thresholds", "gates")},
           "rows": rows, "files": {f: export.sha256_file(out / f) for f in FILES},
           "benefit_design": P["readings"]["benefit_design"],
           "proposed_rules_in_use": st["proposed"], "open_rules": st["open"]}
    (out / "base_manifest.json").write_text(json.dumps(man, indent=1, sort_keys=True) + "\n", encoding="utf-8", newline="\n")
    return man, out


def build_gated(pool_dir, snapshot_id=None, signoffs=None):
    """Base tables with gate G2 in the way (SPEC: nothing leaves a stream unchecked). Builds, runs G2 for every
    cedant, and builds again without any cedant G2 stops ('Stop for that submission'), until none is stopped.
    The manifest records each cedant's G2 outcome; an unsigned Flag is for the pool owner before a later stream reads
    the tables. Returns (manifest, folder, [GateRun per cedant])."""
    from . import gates
    pool_dir = Path(pool_dir)
    snap = pool.load_snapshot(pool_dir, snapshot_id)
    _not_published(pool_dir, snap["snapshot_id"])
    runs, stopped = {}, []
    while True:
        left = [p for p in sorted(snap["current"]) if p not in stopped]
        if not left:
            out = pool_dir / "base" / snap["snapshot_id"]
            for f in FILES:
                (out / f).unlink(missing_ok=True)
            man = {"snapshot_id": snap["snapshot_id"], "current_submissions": {}, "left_out": sorted(stopped), "rows": {},
                   "files": {}}
            break
        man, out = build(pool_dir, snap["snapshot_id"], exclude=stopped)
        for p in left:
            runs[p] = gates.run_gate("G2", {"pool_dir": pool_dir, "snapshot": snap, "base_dir": out, "pool_id": p}, p,
                                     signoffs=signoffs or [])
        new = [p for p in left if runs[p].outcome == "STOP"]
        if not new:
            break
        stopped += new
    man["g2"] = {p: runs[p].outcome for p in sorted(runs)}
    man["left_out"] = sorted(stopped)
    (out / "base_manifest.json").write_text(json.dumps(man, indent=1, sort_keys=True) + "\n", encoding="utf-8", newline="\n")
    ordered = [runs[p] for p in sorted(runs)]
    gates.write_report(ordered, out, "G2")
    return man, out, ordered

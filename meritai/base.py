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
  base_manifest.json      snapshot, control versions, row counts, file hashes, the proposed and open rules in use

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
         "dominance.parquet", "basis_register.csv"]
MIDX = "(year({d}) * 12 + month({d}) - 1)"


def _lit(s):
    return "'" + str(s).replace("'", "''") + "'"


def _na_list():
    return ", ".join(_lit(x) for x in control.load("pool")["factors"]["not_available"])


def _factor(expr):
    """A factor value with blank / Not Available folded into one label."""
    return f"CASE WHEN upper(coalesce(trim(CAST({expr} AS VARCHAR)), '')) IN ({_na_list()}) THEN 'Not Available' ELSE CAST({expr} AS VARCHAR) END"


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
    P = control.load("pool")["maturity"]
    thr = control.threshold("G2.7")["cf_maturity_min"]
    assumed = P["exclude_assumed_months"]
    classes = ", ".join(_lit(c) for c in assumed["classes"]) if assumed.get("status") in ("proposed", "decided") else "''"
    none = _lit(control.load("pool")["method_classes"]["blank"])
    mi = MIDX.format
    con.execute(f"""
        CREATE OR REPLACE TEMP TABLE month_maturity AS
        WITH ref AS (SELECT submission_id, max({mi(d='"IncurredMonth"')} + "Lag") AS r FROM cur_ultimates GROUP BY 1),
        cf AS (SELECT submission_id, "TPA" AS tpa, "Lag" AS lag, max("CF_Used") AS cf FROM cur_cf_selected
               WHERE "Basis" = {_lit(P['factor']['basis'])} AND "Measure" = {_lit(P['factor']['measure'])} GROUP BY 1, 2, 3),
        cfmax AS (SELECT submission_id, tpa, max(lag) AS maxlag FROM cf GROUP BY 1, 2),
        months AS (SELECT DISTINCT submission_id, pool_id, "TPA" AS tpa, "MonthStart" AS month FROM cur_fact_member_month
                   UNION SELECT DISTINCT submission_id, pool_id, "TPA", "IncurredMonth" FROM cur_fact_claims
                   WHERE "IncurredMonth" IS NOT NULL),
        ult AS (SELECT submission_id, "TPA" AS tpa, "IncurredMonth" AS month,
                       bool_or("MethodClass" IN ({classes})) AS assumed, bool_or("MethodClass" = {none}) AS nofactor
                FROM cur_ultimates GROUP BY 1, 2, 3),
        x AS (SELECT m.submission_id, m.pool_id, m.tpa, m.month, ref.r - {mi(d='m.month')} AS lag, cfmax.maxlag,
                     cf.cf AS cf_at_lag, coalesce(ult.assumed, false) AS assumed,
                     coalesce(ult.nofactor, false) OR cfmax.maxlag IS NULL AS no_factor
              FROM months m LEFT JOIN ref USING (submission_id)
              LEFT JOIN cfmax ON cfmax.submission_id = m.submission_id AND cfmax.tpa = m.tpa
              LEFT JOIN cf ON cf.submission_id = m.submission_id AND cf.tpa = m.tpa AND cf.lag = ref.r - {mi(d='m.month')}
              LEFT JOIN ult ON ult.submission_id = m.submission_id AND ult.tpa = m.tpa AND ult.month = m.month),
        y AS (SELECT *, CASE WHEN lag IS NULL THEN NULL WHEN lag < 0 THEN 0.0 WHEN maxlag IS NULL OR lag > maxlag THEN 1.0
                             ELSE coalesce(cf_at_lag, 1.0) END AS cf FROM x)
        SELECT submission_id, pool_id, tpa AS "TPA", month, CAST(lag AS BIGINT) AS lag, cf, assumed, no_factor,
               coalesce(cf >= {thr}, false) AND NOT assumed AS mature,
               CASE WHEN cf IS NULL THEN 'no development data' WHEN assumed THEN 'assumed loss ratio (BF / Benktander)'
                    WHEN cf < {thr} THEN 'completion factor below threshold'
                    WHEN no_factor THEN 'mature by default: Merit applied no development factor (CF = 1)'
                    ELSE 'mature' END AS reason
        FROM y ORDER BY pool_id, tpa, month""")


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
        con.execute(f"COPY (SELECT * FROM {t}) TO '{target}' (FORMAT PARQUET, COMPRESSION ZSTD)")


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
                    has_list = fac in F["with_pool_list"]
                    st = ("no pool list" if not has_list else "pass" if su <= th3["pass_max"]
                          else "flag" if su <= th3["flag_max"] else "excluded from models")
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
    dims = control.load("pool")["factors"]["exposure"]
    d = ", ".join(dims)
    target = str(out / "dominance.parquet").replace("'", "''")
    con.execute(f"""
        COPY (WITH c AS (SELECT {d}, pool_id, sum("EarnedLY_Gross") AS ly FROM exposure GROUP BY ALL),
              t AS (SELECT {d}, sum(ly) AS cell_ly, count(*) AS cedants, max(ly) AS top_ly,
                           arg_max(pool_id, ly) AS top_pool_id FROM c GROUP BY ALL)
              SELECT {d}, cell_ly, cedants, top_pool_id, CASE WHEN cell_ly > 0 THEN top_ly / cell_ly END AS top_share
              FROM t ORDER BY {d})
        TO '{target}' (FORMAT PARQUET, COMPRESSION ZSTD)""")


def _basis_register(pool_dir, snap, con, out):
    B = control.load("pool")["basis"]
    cur = set(snap["current"].values())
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


def build(pool_dir, snapshot_id=None):
    """Build the base tables of a snapshot. Returns the base manifest (also written as base_manifest.json)."""
    pool_dir = Path(pool_dir)
    snap = pool.load_snapshot(pool_dir, snapshot_id)
    bad = pool.verify_snapshot(pool_dir, snap)
    if bad:
        raise pool.PoolError(f"{len(bad)} submission folder(s) of snapshot {snap['snapshot_id']} changed since it was taken")
    out = pool_dir / "base" / snap["snapshot_id"]
    out.mkdir(parents=True, exist_ok=True)
    for f in FILES + ["base_manifest.json"]:
        (out / f).unlink(missing_ok=True)
    con = pool.connect(pool_dir, snap)
    try:
        _crosswalk_tables(con)
        _maturity(con)
        _build_tables(con, out)
        _factor_status(con, out)
        _comparability(con, out)
        _dominance(con, out)
        _basis_register(pool_dir, snap, con, out)
        rows = {t: int(K.one_row(con.execute(f"SELECT count(*) FROM {t}"))[0])
                for t in ("exposure", "claims", "month_maturity")}
    finally:
        con.close()
    P = control.load("pool")
    man = {"snapshot_id": snap["snapshot_id"], "incomplete_gate": snap["incomplete_gate"],
           "current_submissions": snap["current"], "meritai_version": VERSION,
           "control": {n: control.load(n)["version"] for n in ("pool", "crosswalk", "thresholds", "gates")},
           "rows": rows, "files": {f: export.sha256_file(out / f) for f in FILES},
           "benefit_design": P["readings"]["benefit_design"],
           "proposed_rules_in_use": sorted(
               ["maturity.exclude_assumed_months (R5)", "benefit pharmacy rule and FOB map (Q2, Q3)",
                "segments.mandatory_basic networks (Q5)", "basis.currency (R4)", "tags.merit_version (R3)",
                "g1_2.stop_codes_ignored (R1)"]),
           "open_rules_not_applied": sorted(
               ["G1.3 match rate (R2): no restricted band; Merit's own match-rate Stop rejects a run under 95%",
                "months with no development factor (Q21): CF = 1, so they count as mature",
                "government-funded schemes (Q4): no row excluded", "basis conversion (Q18): nothing converted",
                "data tier (R3): not tagged", "pool lists of the factors without one (Q19)"])}
    (out / "base_manifest.json").write_text(json.dumps(man, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    return man, out

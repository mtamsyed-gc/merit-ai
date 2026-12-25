"""Data for the models of Stream 4 (P4).

prepare()  the member-months and the claim lines of one snapshot's base tables, each line carrying the attributes of its
           member in the month it was incurred, as two DuckDB temp tables (mx, mc);
frames()   those tables as cells (pandas), at the grain the models fit on;
sample()   a synthetic sample at the same grain, drawn from the planted model of synth/plant.json with no hidden
           effect beyond the cedant's, so that a model has a known answer to find (SPEC Stream 4 step 2, gate G4.1).

Rules are read from control/models.json and control/bench.json; nothing here holds a threshold."""
import math

from . import bench, control
from . import synth

MONTH = "(year({d}) * 12 + month({d}) - 1)"     # a month as an index: 12 x year + month - 1


def spec(model=None):
    m = control.load("models")
    return m if model is None else m[model]


def factor_columns():
    """Every member attribute a model may use: the M2 candidates, the M1 mix and the population column."""
    s = spec()
    cols = list(s["M2"]["factors"]["candidates"])
    cols += [c for c in s["M1"]["method"]["mix"] if c not in cols and c != "pool_id"]
    cols += [v["column"] for k, v in sorted(s["M2"]["population"].items()) if isinstance(v, dict) and v["column"] not in cols]
    return cols


def _pq(path):
    return "read_parquet('" + str(path).replace("'", "''") + "')"


def prepare(con, base_dir, man):
    """Temp tables mx (member-months) and mc (claim lines in experience), full-use flag on both.
    A line takes its member's attributes in the month it was incurred; where the member has no exposure row in that
    month, those of the member's first month in the submission; a line with no member at all is not linked."""
    B = bench.cfg()
    E = B["experience"]
    fc = factor_columns()
    full = B["restricted"]["full"]
    con.execute("CREATE OR REPLACE TEMP TABLE m_uses (pool_id VARCHAR, full_use BOOLEAN)")
    for p, u in sorted(man["data_use"].items()):
        con.execute("INSERT INTO m_uses VALUES (?, ?)", [p, u == full])
    con.execute(f"CREATE OR REPLACE TEMP TABLE m_e0 AS SELECT * FROM {_pq(base_dir / 'exposure.parquet')}")
    con.execute(f"CREATE OR REPLACE TEMP TABLE m_c0 AS SELECT * FROM {_pq(base_dir / 'claims.parquet')}")
    # SPEC G2.3: a factor with more than 10% of a cedant's exposure unmapped is excluded from models (for that cedant:
    # spec common.unmapped_factor). All its rows take the unmapped label, so its values of that factor are not read.
    U = spec()["common"]["unmapped_factor"]
    over = control.threshold("G2.3")["flag_max"]
    left = []
    for c in fc:
        for (p,) in con.execute(f"""SELECT pool_id FROM m_e0 GROUP BY 1
                                    HAVING sum(CASE WHEN {c} = ? THEN {E['ly']} ELSE 0 END) > ? * sum({E['ly']})
                                    ORDER BY 1""", [U["label"], over]).fetchall():
            left.append({"pool_id": p, "factor": c})
    for x in left:
        con.execute(f"UPDATE m_e0 SET {x['factor']} = ? WHERE pool_id = ?", [U["label"], x["pool_id"]])
    att = ["market", "segment", "policyholder_token"] + fc
    pc = spec("M3")["premium"]["column"]
    has = pc in [r[0] for r in con.execute("DESCRIBE m_e0").fetchall()]
    prem = f'e."{pc}"' if has else "CAST(NULL AS DOUBLE)"
    con.execute(f"""CREATE OR REPLACE TEMP TABLE mx AS
        SELECT e.pool_id, e.submission_id, e."UWY" AS uwy, {MONTH.format(d='e.month')} AS midx, e.mature,
               coalesce(u.full_use, false) AS full_use, {', '.join('e.' + c for c in att)}, e.{E['ly']} AS ly, {prem} AS prem
        FROM m_e0 e LEFT JOIN m_uses u USING (pool_id)""")
    con.execute(f"""CREATE OR REPLACE TEMP TABLE m_lm AS
        SELECT submission_id, "LifeID", month, {', '.join(f'arg_max({c}, {E["ly"]}) AS {c}' for c in att)}
        FROM m_e0 GROUP BY 1, 2, 3""")
    con.execute(f"""CREATE OR REPLACE TEMP TABLE m_l1 AS
        SELECT submission_id, "LifeID", {', '.join(f'arg_min({c}, month) AS {c}' for c in att)}
        FROM m_lm GROUP BY 1, 2""")
    cap = control.load("thresholds")["large_claim"]["provisional_threshold_aed"]
    cy = B["credibility"]["claimant_year"]
    con.execute(f"""CREATE OR REPLACE TEMP TABLE m_capf AS
        SELECT {', '.join(cy)}, CASE WHEN sum({E['amount']}) > {cap} THEN {cap} / sum({E['amount']}) ELSE 1.0 END AS f
        FROM m_c0 WHERE in_experience = 1 AND claimant_token IS NOT NULL GROUP BY ALL""")       # D-7: on developed cost
    on = " AND ".join(f"k.{c} = c.{c}" for c in cy)
    con.execute(f"""CREATE OR REPLACE TEMP TABLE mc AS
        SELECT c.pool_id, c.submission_id, c."UWY" AS uwy, {MONTH.format(d='c.incurred_month')} AS midx, c.mature,
               coalesce(u.full_use, false) AS full_use, l."LifeID" IS NOT NULL AS linked,
               {', '.join(f'coalesce(m.{c}, l.{c}) AS {c}' for c in att)},
               c.benefit, c.claimant_token, c.{E['count']} AS cnt, c.{E['amount']} AS amount,
               c.{E['amount']} * coalesce(k.f, 1.0) AS capped,
               CASE WHEN c.{E['observed']} = 1 THEN coalesce(c.visit_payer_share, c.{E['reported']}) * coalesce(k.f, 1.0) END AS sev
        FROM m_c0 c
        LEFT JOIN m_lm m ON m.submission_id = c.submission_id AND m."LifeID" = c."LifeID" AND m.month = c.incurred_month
        LEFT JOIN m_l1 l ON l.submission_id = c.submission_id AND l."LifeID" = c."LifeID"
        LEFT JOIN m_capf k ON {on}
        LEFT JOIN m_uses u ON u.pool_id = c.pool_id
        WHERE coalesce(c.in_experience, 0) = 1""")
    return {"cap_aed": cap, "factor_columns": fc, "premium": has, "factors_left_out": left}


KEYS = ["market", "segment", "pool_id", "uwy", "midx", "policyholder_token"]


def frames(con, immature=False):
    """(exposure cells, claim cells) of the full-use runs' mature months: one row per market, segment, cedant, UW year,
    month, policyholder and combination of attributes; claims also per benefit. Sorted, so a fit is repeatable.
    immature=True (monitoring only: SPEC Stream 2 step 3) adds the months below the maturity threshold, with a column
    'mature' that tells them apart; no model is fitted on such a table."""
    fc = factor_columns()
    k = ", ".join(KEYS + (["mature"] if immature else []) + fc)
    rows = "full_use" if immature else "full_use AND mature"
    e = con.execute(f"""SELECT {k}, sum(ly) AS ly FROM mx WHERE {rows}
                        GROUP BY ALL HAVING sum(ly) > 0 ORDER BY ALL""").fetchdf()
    c = con.execute(f"""SELECT {k}, benefit, sum(cnt) AS cnt, sum(amount) AS amount, sum(capped) AS capped,
                               count(sev) AS sv_n, coalesce(sum(sev), 0) AS sv_1, coalesce(sum(sev * sev), 0) AS sv_2 FROM mc
                        WHERE {rows} AND linked GROUP BY ALL ORDER BY ALL""").fetchdf()
    for d in (e, c):
        for col in KEYS[:3] + [KEYS[5]] + fc + (["benefit"] if "benefit" in d else []):
            d[col] = d[col].astype("object").where(d[col].notna(), "").astype(str)
    return e, c


def premium(con):
    """Earned premium (spec M3 premium) per policyholder and UW year over the same member-months as frames(): the
    full-use runs' mature months. NaN where the base tables hold none."""
    d = con.execute("""SELECT market, segment, pool_id, policyholder_token, uwy,
                              CASE WHEN count(*) FILTER (WHERE prem IS NULL AND ly > 0) = 0 THEN sum(prem) END AS prem FROM mx
                       WHERE full_use AND mature GROUP BY ALL HAVING sum(ly) > 0 ORDER BY ALL""").fetchdf()
    for col in ("market", "segment", "pool_id", "policyholder_token"):
        d[col] = d[col].astype("object").where(d[col].notna(), "").astype(str)
    d["prem"] = d["prem"].astype("float64")
    return d


# ------------------------------------------------------------------------------------------------ synthetic sample
def planted(plant=None):
    """The planted effects a model must find, in the model's own terms: annual trends, month-of-year factors and, per
    benefit, the frequency and severity relativity of every level of every planted factor (base = 1 is the caller's)."""
    P = plant or synth.load_plant()
    name = {"age_band": "age_band", "gender": "gender", "tier": "network_tier_pooled", "regulator": "regulator",
            "policy_type": "policy_type"}
    rel = {}
    for b in sorted(P["benefits"]):
        excl = set(P["rel_excludes"].get(b, []))
        rel[b] = {"frequency": {name[f]: dict(v) for f, v in sorted(P["freq_rel"].items()) if f not in excl},
                  "severity": {name[f]: dict(v) for f, v in sorted(P["sev_rel"].items()) if f not in excl}}
    s = [float(x) for x in P["seasonality"]]
    g = math.exp(math.fsum(math.log(x) for x in s) / len(s))
    gone = set(control.load("crosswalk")["network"]["pooled_as"])
    for b_ in rel:
        for comp in rel[b_]:
            if "network_tier_pooled" in rel[b_][comp]:
                rel[b_][comp]["network_tier_pooled"] = {k: v for k, v in rel[b_][comp]["network_tier_pooled"].items() if k not in gone}
    sg = float(P["heterogeneity"]["policyholder_sigma"])        # a lognormal effect with mean 1: its spread is its CV
    return {"frequency_pa": P["trend"]["freq_pa"], "severity_pa": P["trend"]["sev_pa"],
            "seasonality": [x / g for x in s], "relativities": rel, "plant_version": P["version"],
            "policyholder_sigma": sg, "policyholder_spread": round(math.sqrt(math.exp(sg * sg) - 1.0), 6),
            "size_sigma": float(P["members"]["policy_size_lognormal"][1])}


def sample(life_years, seed, plant=None, months=None, policyholders=200, cell_id=False, policyholder_sigma=0.0,
           cedant_effect=True, premium=False, size_sigma=0.0):
    """A synthetic sample at the models' grain: (exposure cells, claim cells, truth). Counts are Poisson on the planted
    frequency (relativities x cedant effect x trend x season), cost is Gamma around the planted severity with the
    planted spread. Attributes with no planted effect (group size, nationality, relation) are drawn independently, so
    their true relativity is 1. No large losses. By default no policyholder effect: the answer is exactly the plant's.
    policyholder_sigma > 0 plants a lognormal frequency effect with mean 1 per policyholder (for M3: the spread between
    policyholders that credibility must find); cedant_effect=False leaves the cedant's own effect out; premium=True adds
    an earned premium per row (the planted cost of its mix / a target loss ratio drawn per policyholder); size_sigma > 0
    spreads the policyholders' sizes lognormally (small and large groups side by side). These draw from a second random
    stream, so the sample without them is bit for bit what it was."""
    import numpy as np
    import pandas as pd
    P = plant or synth.load_plant()
    rng = np.random.default_rng(seed)
    rng2 = np.random.default_rng([int(seed), 3])              # policyholder effects and premium: their own stream
    y0 = min(P["dates"]["uw_years"])
    n_m = months or 12 * len(P["dates"]["uw_years"])
    ced = P["cedants"]
    fr, sr = P["freq_rel"], P["sev_rel"]
    ages = sorted(fr["age_band"])
    age_p = np.array([0.02, 0.2, 0.1, 0.27, 0.27, 0.1, 0.04][:len(ages)], float)
    age_p = age_p / age_p.sum()
    sizes, nats, rels = ["5-20", "21-50", "51-150", "151-200"], sorted(set(P["nationality"]["groups"].values())), ["Principal", "Dependant"]
    elig = sorted({v["eligible"] for v in P["benefits"].values() if v.get("eligible")})[0]
    n_pol = int(policyholders)                               # policyholders per cedant: the bootstrap's unit
    rows = []
    total = math.fsum(c["lives_2023"] for c in ced)
    for ci, c in enumerate(ced):
        pid = f"P{ci + 1:03d}"
        cfx = float(np.exp(rng.normal(-0.5 * P["heterogeneity"]["cedant_sigma"] ** 2, P["heterogeneity"]["cedant_sigma"])))
        if not cedant_effect:
            cfx = 1.0
        lr_lo, lr_hi = P["premium"]["loss_ratio_target_range"]
        pooled = control.load("crosswalk")["network"]["pooled_as"]
        tw = {}
        for k_, v_ in sorted(c["tiers"].items()):            # a tier pooled into another is drawn as that tier
            tw[pooled.get(k_, k_)] = tw.get(pooled.get(k_, k_), 0.0) + v_
        tiers, tp = zip(*sorted(tw.items()))
        regs, rp = zip(*sorted(c["regulators"].items()))
        for pol in range(n_pol):
            tier = tiers[rng.choice(len(tiers), p=np.array(tp) / sum(tp))]
            reg = regs[rng.choice(len(regs), p=np.array(rp) / sum(rp))]
            ptype = "SME" if rng.random() < c["sme_share"] else "GROUP"
            size = sizes[rng.integers(len(sizes))]
            pfx = float(np.exp(rng2.normal(-0.5 * policyholder_sigma ** 2, policyholder_sigma))) if policyholder_sigma > 0 else 1.0
            lr_t = float(rng2.uniform(lr_lo, lr_hi))
            big = float(np.exp(rng2.normal(0.0, size_sigma))) if size_sigma > 0 else 1.0
            for a_i in rng.choice(len(ages), size=6, replace=False, p=age_p):
                for gender in ("Male", "Female"):
                    rows.append((pid, f"{pid}-H{pol:04d}", ages[a_i], gender, tier, reg, ptype, size,
                                 nats[rng.integers(len(nats))], rels[rng.integers(len(rels))], cfx * pfx,
                                 age_p[a_i] * c["lives_2023"] / total * rng.uniform(0.5, 1.5) * big, cfx * pfx, lr_t))
    L = pd.DataFrame(rows, columns=["pool_id", "policyholder_token", "age_band", "gender", "network_tier_pooled",
                                    "regulator", "policy_type", "group_size_band", "nationality_group", "relation",
                                    "cfx", "w", "fx_all", "lr_t"])
    if cell_id:
        L["cell"] = np.arange(len(L))                        # one line of the sample = one "life" of a demonstration pool
    L["gender_group"] = np.where((L["gender"] == "Female") & L["age_band"].isin(ages[2:5]), elig, L["gender"])
    L["ly_m"] = L["w"] / L["w"].sum() * life_years / n_m     # life-years per month of each row
    season = np.array(P["seasonality"], float)
    ex, cl = [], []
    for m in range(n_m):
        t = (m + 0.5) / 12.0
        e = L.drop(columns=["cfx", "w", "fx_all", "lr_t"]).rename(columns={"ly_m": "ly"}).copy()
        e["midx"], e["uwy"] = y0 * 12 + m, y0 + m // 12
        ex.append(e)
        cost_m = np.zeros(len(L))                             # planted cost of the row's mix this month, effects left out
        for b, B in sorted(P["benefits"].items()):
            excl = set(P["rel_excludes"].get(b, []))
            lam = L["ly_m"].to_numpy() * B["freq"] * L["cfx"].to_numpy() * season[m % 12] * (1 + P["trend"]["freq_pa"]) ** t
            lam = lam * L["network_tier_pooled"].map(fr["tier"]).to_numpy() * L["regulator"].map(fr["regulator"]).to_numpy() \
                * L["policy_type"].map(fr["policy_type"]).to_numpy()
            if "age_band" not in excl:
                lam = lam * L["age_band"].map(fr["age_band"]).to_numpy()
            if "gender" not in excl:
                lam = lam * L["gender"].map(fr["gender"]).to_numpy()
            if B.get("eligible"):
                lam = lam * (L["gender_group"] == B["eligible"]).to_numpy()
            n = rng.poisson(lam)
            mean = B["sev_mean"] * (1 + P["trend"]["sev_pa"]) ** t * L["network_tier_pooled"].map(sr["tier"]).to_numpy() \
                * L["regulator"].map(sr["regulator"]).to_numpy()
            cv2 = math.exp(B["sev_sigma"] ** 2) - 1
            amt = np.where(n > 0, rng.gamma(np.maximum(n, 1) / cv2, mean * cv2), 0.0)
            cost_m += lam / L["fx_all"].to_numpy() / season[m % 12] * mean
            hit = n > 0
            d = L.loc[hit].drop(columns=["cfx", "w", "ly_m", "fx_all", "lr_t"]).copy()
            d["midx"], d["uwy"], d["benefit"] = y0 * 12 + m, y0 + m // 12, b
            d["cnt"], d["amount"], d["capped"] = n[hit].astype(float), amt[hit], amt[hit]
            d["sv_n"], d["sv_1"] = n[hit].astype(float), amt[hit]
            d["sv_2"] = n[hit] * (mean[hit] ** 2) * (1 + cv2)   # the planted second moment: the sample holds no single visits
            cl.append(d)
        if premium:
            e["prem"] = cost_m / L["lr_t"].to_numpy()
    e, c = pd.concat(ex, ignore_index=True), pd.concat(cl, ignore_index=True)
    for d in (e, c):
        d["market"], d["segment"] = "Synthetic", "Sample"
    return e, c, planted(P)

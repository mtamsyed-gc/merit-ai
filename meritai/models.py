"""A model version from fit to release (SPEC Stream 4 steps 1 to 7, Stream 5 steps 4 to 6), for M1 to M5.
M3 is read from the files of M1 and M2 fitted on the same snapshot (a later model uses an earlier one's output).
M4 (reserve ranges, P6) reads the claim triangles of the base tables and no other model.
M5 (large loss and tail, P6) reads the claimant-years and the life-years of the base tables and no other model.

  recover()       the model fitted on a synthetic sample with planted effects (gate G4.1's evidence)
  build()         the model fitted on one snapshot's base tables: tables, fitted cells, holdouts, manifest
  build_gated()   build, then gates G4 and G5, the model card and the inventory entry
  review()        the independent reviewer's sign-off (D-9)
  release()       owner, risk rating and next review date entered in the inventory; released when G4 and G5 pass
                  and the model's spec is signed

A version lives in <pool>/models/<snapshot>/<model>/ and is frozen once released: it is not built again in place."""
import csv
import datetime as dt
import json
import math
import shutil
from pathlib import Path

from . import VERSION, control, export, m1, m2, m3, m4, m5, modeldata, pool
from . import contract as K
from .glm import sig

MODELS = ("M1", "M2", "M3")                  # the rating chain: member data, the client prediction reads all three
BUILT = MODELS + ("M4", "M5")                    # every model this release fits
FIT = {"M1": "m1_fit", "M2": "m2_fit", "M3": "m3_fit", "M4": "m4_fit", "M5": "m5_fit"}
READS = {"M1": ("m1_fit", "m1_trend", "m1_season"), "M2": ("m2_fit", "m2_relativities")}     # what M3 reads
CONTROL = ("models", "thresholds", "bench", "crosswalk", "gates", "pool")
TAIL = ["model_version", "spec", "snapshot_id"]
SEG = ["market", "segment"]
TABLES = {
    "M1": {
        "m1_fit": SEG + ["group", "status", "months", "months_of_year", "converged", "actual_visits", "fitted_visits",
                         "actual_cost", "fitted_cost", "scale_frequency", "scale_severity", "claims_without_exposure_cell",
                         "visits_without_exposure_cell", "estimator_check"],
        "m1_trend": SEG + ["group", "component", "annual_rate", "lo", "hi", "width_pts", "raw_rate", "months"],
        "m1_season": SEG + ["group", "month_of_year", "factor"],
        "m1_projection": SEG + ["group", "base_from", "base_to", "base_pmpm", "base_visits", "target_from", "target_months",
                                "years", "annual_rate", "season_factor", "projected_pmpm", "lo", "hi"],
        "m1_holdout": SEG + ["group", "kind", "subject", "ly", "visits", "actual", "expected", "expected_no_trend",
                             "expected_default", "z", "unseen_ly", "note"],
        "m1_coefficients": SEG + ["group", "model", "term", "estimate", "se", "kept"],
    },
    "M2": {
        "m2_fit": SEG + ["benefit", "status", "cedants", "ly", "visits", "cells", "converged", "actual_cost", "fitted_visits",
                         "fitted_cost_unbalanced", "balance_factor", "fitted_cost", "min_level_share", "frequency_factors",
                         "severity_factors", "scale_frequency", "scale_severity", "bootstrap_resamples",
                         "claims_without_exposure_row", "estimator_check"],
        "m2_relativities": SEG + ["benefit", "part", "factor", "level", "group", "relativity", "se_log", "lo", "hi",
                                  "exposure_share", "one_way", "status"],
        "m2_coefficients": SEG + ["benefit", "model", "term", "estimate", "se", "kept"],
        "m2_holdout": SEG + ["kind", "subject", "benefit", "ly", "actual", "expected", "expected_one_way", "expected_pool",
                             "z", "note"],
        "m2_levels": SEG + ["factor", "level", "ly", "actual", "expected", "z"],
        "m2_lift": SEG + ["holdout", "measure", "part", "ly", "actual", "model", "one_way"],
        "m2_notes": SEG + ["note"],
    },
    "M3": {
        "m3_fit": SEG + ["status", "policyholders", "policyholders_in_k", "ly", "actual", "expected", "epv", "vhm", "k", "k_lo",
                         "k_hi", "spread", "mean_ratio", "median_ly", "z_at_median", "z_at_median_lo", "z_at_median_hi",
                         "bootstrap_resamples", "index_from"],
        "m3_bases": SEG + ["benefit", "base_rate", "actual", "expected", "frequency_trend", "severity_trend",
                           "claims_without_exposure_row"],
        "m3_watch": SEG + ["pool_id", "policyholder_token", "latest_uwy", "uw_years", "ly", "latest_ly", "own_ratio", "z",
                           "badge", "blended_ratio", "pool_expectation", "expected_cost", "premium", "expected_lr", "lr_lo",
                           "lr_hi", "status"],
        "m3_holdout": SEG + ["kind", "subject", "policyholders", "ly", "actual", "expected_blend", "expected_pool",
                             "expected_own", "error_blend", "error_pool", "error_own", "k", "note"],
        "m3_levels": SEG + ["factor", "level", "policyholders", "ly", "actual", "expected", "z"],
        "m3_scored": SEG + ["kind", "subject", "pool_id", "policyholder_token", "ly", "actual_ratio", "own_ratio", "z"],
        "m3_notes": SEG + ["note"],
    },
    "M4": {
        "m4_fit": m4.HEAD + ["status", "valuation", "cedants", "cohorts", "open_cohorts", "reported", "reserve", "ultimate",
                             "mack_se", "mack_lo", "mack_hi", "boot_mean", "boot_sd", "lo", "hi", "scale", "cells", "parameters",
                             "resamples", "resamples_used", "note"],
        "m4_development": m4.HEAD + ["lag", "link_ratio", "cohorts", "completion", "sigma2"],
        "m4_cohorts": m4.HEAD + ["month", "lag", "reported", "completion", "ultimate", "reserve", "mack_se", "lo", "hi"],
        "m4_backtest": m4.HEAD + ["kind", "as_of", "cohorts", "reported", "predicted", "lo", "hi", "mack_lo", "mack_hi", "actual",
                                  "lines", "z", "inside", "inside_mack", "predicted_own", "predicted_share", "note"],
        "m4_notes": ["market", "tpa", "benefit", "note"],
    },
    "M5": m5.TABLES,
}
CELLS = {"M1": "m1_cells.parquet", "M2": "m2_cells.parquet", "M3": "m3_cells.parquet", "M4": "m4_cells.parquet",
         "M5": "m5_cells.parquet"}
RECOVERY, MANIFEST, CARD, REVIEW = "recovery.json", "model_manifest.json", "model_card.md", "review.json"
INVENTORY = "inventory.csv"
INVENTORY_COLS = ["model", "version", "snapshot_id", "spec_version", "status", "owner", "risk_rating", "next_review",
                  "g4", "g5", "released", "meritai_version", "manifest_sha256", "withdrawn", "reason"]


class ModelError(Exception):
    pass


def files(model):
    return [f"{t}.csv" for t in TABLES[model]] + [CELLS[model], RECOVERY]


def reviewed(model):
    """The files a review covers and a release freezes: the tables, the cells, the recovery report and the card."""
    return files(model) + [CARD]


def folder(pool_dir, snapshot_id, model):
    return Path(pool_dir) / "models" / snapshot_id / model


def signed(model):
    s = modeldata.spec(model)
    return bool(str(s.get("signed_by", "")).strip() and str(s.get("signed_on", "")).strip())


def stamp(model):
    s = modeldata.spec(model)
    return s["spec_version"] if signed(model) else f"{s['spec_version']} ({modeldata.spec()['unsigned']['stamp']})"


def version_id(model, snapshot_id):
    return f"{model}-{snapshot_id}-{modeldata.spec(model)['spec_version'].split()[-1]}"


def proposed_rules(model):
    """Every rule of the model's spec that is a reading, not a decision (written to the manifest)."""
    out = []

    def walk(prefix, node):
        if isinstance(node, dict):
            if "proposed" in str(node.get("status", "")):
                out.append(prefix)
            for k, v in sorted(node.items()):
                walk(f"{prefix}.{k}", v)
    walk(f"models.{model}", modeldata.spec(model))
    walk("models.common", modeldata.spec()["common"])
    for k in ("unsigned", "inventory", "review"):
        walk(f"models.{k}", modeldata.spec()[k])
    return out


# ----------------------------------------------------------------------------------------------------- recovery
_RECOVERED = {}


def recover(model, progress=None):
    """Fit the model on a synthetic sample drawn from the planted effects and list, item by item, what was planted
    and what was found (G4.1 judges the list). The same code and spec that fit the pool. Cached per process."""
    A = modeldata.spec(model)["acceptance"]["G4.1"]
    key = (model, control.load("models")["version"], VERSION, json.dumps(A, sort_keys=True))
    if key in _RECOVERED:
        return json.loads(_RECOVERED[key])
    if model == "M5":
        # claimant-years drawn straight from the plant: the tail has no member attributes to find
        items = m5.recover_items(A)
        if progress:
            progress(f"planted effects, M5: {len(items)} item(s)")
        out = {"model": model, "spec_version": modeldata.spec(model)["spec_version"], "meritai_version": VERSION,
               "sample": {"life_years": A["sample_life_years"], "seed": A["sample_seed"],
                          "plant_version": modeldata.planted()["plant_version"]},
               "items": items}
        out["compared"] = len([i for i in items if i["basis"] not in ("not compared", "fitted")])
        out["outside"] = len(outside(model, out))
        _RECOVERED[key] = json.dumps(out)
        return out
    if model == "M3":
        # the spread between policyholders is the planted effect; the cedants' own effects are left out of the sample and
        # the planted relativities and trend are given as M1's and M2's answer, so that the spread is the only unknown
        pl = modeldata.planted()
        e, c, truth = modeldata.sample(A["sample_life_years"], A["sample_seed"], policyholders=A["sample_policyholders"],
                                       policyholder_sigma=pl["policyholder_sigma"], cedant_effect=False,
                                       size_sigma=pl["size_sigma"])
    else:
        e, c, truth = modeldata.sample(A["sample_life_years"], A["sample_seed"], policyholders=A["sample_policyholders"])
    items = []
    if model == "M4":
        items = m4.recover_items(c, A)
        if progress:
            progress(f"planted effects, M4: {len(items)} reporting shares")
    elif model == "M3":
        r = m3.fit_segment(e, c, m3.prior_from_truth(truth, sorted(c["benefit"].unique())), None, with_bootstrap=False)
        f = r["fit"]
        if f["status"] != "fitted":
            items.append({"group": m3.ALL, "kind": "fit", "what": "fit", "planted": None, "found": None, "basis": "fitted",
                          "note": f["status"]})
        else:
            items.append({"group": m3.ALL, "kind": "spread", "what": "spread between policyholders (root of the variance "
                          "of their true cost ratios)", "planted": truth["policyholder_spread"], "found": round(f["spread"], 6),
                          "basis": "points", "k": f["k"], "policyholders": f["policyholders_in_k"]})
        if progress:
            progress(f"planted effects, M3: {f['status']}")
    elif model == "M1":
        groups = [m1.ALL] + sorted(b for b in c["benefit"].unique() if b not in modeldata.spec("M1")["by"]["exclude"])
        for g in groups:
            r = m1.fit_group(e, c, g, holdouts=False)
            if not r["trend"]:
                items.append({"group": g, "kind": "fit", "what": "fit", "planted": None, "found": None, "basis": "fitted",
                              "note": r["fit"][0]["status"]})
                continue
            tr = {x["component"]: x["annual_rate"] for x in r["trend"]}
            for comp, pl in (("frequency", truth["frequency_pa"]), ("severity", truth["severity_pa"])):
                items.append({"group": g, "kind": "trend", "component": comp, "what": f"annual {comp} trend",
                              "planted": pl, "found": tr[comp], "basis": "points"})
            for x, pl in zip(r["season"], truth["seasonality"]):
                items.append({"group": g, "kind": "season", "month": x["month_of_year"],
                              "what": f"month-of-year factor {x['month_of_year']}", "planted": round(pl, 6),
                              "found": x["factor"], "basis": "relative"})
            if progress:
                progress(f"planted effects, M1 {g}: fitted")
    else:
        zq = m1._z()
        ex, cl, key_ = m2.master(e, c)
        for b in sorted(cl["benefit"].unique()):
            rows, _lost = m2.benefit_rows(ex, cl, key_, b)
            cand = m2.candidates(b)
            thin = {f: m2.thin_merge(rows, f) for f in cand}
            for f in cand:
                rows[f] = rows[f].map(thin[f])
            cells = m2.aggregate(rows, cand)
            st = {p: {"factors": list(cand), "maps": {f: {v: v for v in sorted(set(thin[f].values()))} for f in cand}}
                  for p in m2.PARTS}
            m = m2.Model(st).fit(cells, reported=True)
            if not m.ok:
                items.append({"group": b, "kind": "fit", "what": "fit", "planted": None, "found": None, "basis": "fitted",
                              "note": m.reason})
                continue
            tot = float(rows["ly"].sum())
            for p in m2.PARTS:
                for f in cand:
                    tv = truth["relativities"][b][p].get(f, {})
                    base = m.fits[p].design.levels[f"{p}:{f}"][0]
                    for lv in sorted(set(thin[f].values())):
                        if lv == base:
                            continue
                        it = {"group": b, "kind": "relativity", "part": p, "factor": f, "level": lv, "base": base,
                              "what": f"{p} relativity, {f} = {lv} (base {base})"}
                        if m2.JOIN in lv or m2.JOIN in base:
                            items.append({**it, "planted": None, "found": None, "basis": "not compared",
                                          "note": "merged for thinness"})
                            continue
                        bb, se, _s = m2._beta(m, p, f, lv)
                        share = float(rows.loc[rows[f] == lv, "ly"].sum()) / tot
                        items.append({**it, "planted": round(tv.get(lv, 1.0) / tv.get(base, 1.0), 6),
                                      "found": round(math.exp(bb), 6), "share": round(share, 6),
                                      "lo": round(math.exp(bb - zq * se), 6), "hi": round(math.exp(bb + zq * se), 6),
                                      "basis": "relative" if share >= A["min_share"] else "relative or interval"})
            if progress:
                progress(f"planted effects, M2 {b}: fitted")
    out = {"model": model, "spec_version": modeldata.spec(model)["spec_version"], "meritai_version": VERSION,
           "sample": {"life_years": A["sample_life_years"], "seed": A["sample_seed"], "policyholders": A["sample_policyholders"],
                      "plant_version": truth["plant_version"],
                      "life_years_drawn": sig(float(e["ly"].sum()))},
           "items": items}
    bad = outside(model, out)
    out["compared"] = len([i for i in items if i["basis"] not in ("not compared", "fitted")])
    out["outside"] = len(bad)
    _RECOVERED[key] = json.dumps(out)
    return out


def outside(model, rec):
    """The items of a recovery report that miss the spec's tolerance, judged on the report's own figures (the build's
    reading of it; gate G4.1 judges again against the plant file)."""
    A = modeldata.spec(model)["acceptance"]["G4.1"]
    tol = control.threshold("G4.1")["relativity_tolerance"]
    bad = []
    for i in rec["items"]:
        if i["basis"] == "not compared":
            continue
        f, p = i.get("found"), i.get("planted")
        if i["kind"] == "fit" or f is None or p is None:
            bad.append(i)
        elif i["kind"] == "trend":
            if abs(f - p) * 100 > A["trend_tolerance_pts"]:
                bad.append(i)
        elif i["kind"] == "season":
            if abs(f / p - 1) > A["season_tolerance"]:
                bad.append(i)
        elif i["kind"] == "spread":
            if abs(f - p) * 100 > A["spread_tolerance_pts"]:
                bad.append(i)
        elif i["kind"] == "completion":
            if abs(f - p) * 100 > A["completion_tolerance_pts"]:
                bad.append(i)
        elif i["kind"] == "threshold":
            if f != p:
                bad.append(i)
        elif i["kind"] == "shape":
            if abs(f - p) > A["shape_tolerance"]:
                bad.append(i)
        elif i["kind"] == "cost":
            if abs(f / p - 1) > A["cost_tolerance"]:
                bad.append(i)
        elif abs(f / p - 1) > tol and not (i["share"] < A["min_share"] and i["lo"] <= p <= i["hi"]):
            bad.append(i)
    return bad


# -------------------------------------------------------------------------------------------------------- build
def _csv(out, name, cols, rows, tail):
    with open(out / f"{name}.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f, lineterminator="\n")
        w.writerow(cols + TAIL)
        for r in rows:
            w.writerow(["" if r.get(c) is None else r.get(c) for c in cols] + tail)
    return len(rows)


def _parquet(con, out, name, df, tail):
    import pandas as pd
    df = df.copy()
    for c, v in zip(TAIL, tail):
        df[c] = pd.Series([v] * len(df), dtype="str")
    con.register("w_df", df)
    target = str(out / name).replace("'", "''")
    con.execute(f"COPY (SELECT * FROM w_df ORDER BY ALL) TO '{target}' (FORMAT PARQUET, COMPRESSION ZSTD)")
    con.unregister("w_df")
    return len(df)


def read_inventory(pool_dir, live=True):
    p = Path(pool_dir) / "models" / INVENTORY
    if not p.exists():
        return []
    with open(p, newline="", encoding="utf-8") as f:
        rows = [dict(r) for r in csv.DictReader(f)]
    return [r for r in rows if not r.get("withdrawn")] if live else rows


def _write_inventory(pool_dir, rows):
    p = Path(pool_dir) / "models" / INVENTORY
    p.parent.mkdir(parents=True, exist_ok=True)
    with open(p, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=INVENTORY_COLS, lineterminator="\n")
        w.writeheader()
        for r in rows:
            w.writerow({c: r.get(c, "") for c in INVENTORY_COLS})


def entry(pool_dir, model, snapshot_id):
    hit = [r for r in read_inventory(pool_dir) if r["model"] == model and r["snapshot_id"] == snapshot_id]
    return hit[-1] if hit else None


def _base(pool_dir, snapshot_id):
    snap = pool.load_snapshot(pool_dir, snapshot_id)
    base = Path(pool_dir) / "base" / snap["snapshot_id"]
    mf = base / "base_manifest.json"
    if not mf.exists():
        raise ModelError(f"snapshot {snap['snapshot_id']} has no base tables yet: build them first")
    man = json.loads(mf.read_text(encoding="utf-8"))
    g2 = man.get("g2")
    if not isinstance(g2, dict) or not man.get("current_submissions"):
        raise ModelError("the base tables did not go through gate G2: build them with the base step")
    open_ = sorted(p for p in man["current_submissions"] if g2.get(p) != "PASS")
    if open_:
        raise ModelError(f"gate G2 is not passed for {', '.join(open_)}: a Flag needs the pool owner's sign-off before "
                         f"a model reads the base tables")
    for f, h in sorted(man["files"].items()):
        if not (base / f).exists() or export.sha256_file(base / f) != h:
            raise ModelError(f"base table {f} changed since it was built")
    return snap, base, man


def _reads(pool_dir, snapshot_id):
    """What M3 is read from: the tables of the models its spec names, as fitted on the same snapshot. Returns
    ({model: {model_version, spec, files: {table: sha256}}}, {(market, segment): prior})."""
    got, tabs = {}, {}
    for dep in modeldata.spec("M3")["minimum"]["needs"]:
        d = folder(pool_dir, snapshot_id, dep)
        mf = d / MANIFEST
        if not mf.exists():
            raise ModelError(f"M3 is read from the files of {dep}: fit {dep} on snapshot {snapshot_id} first")
        dm = json.loads(mf.read_text(encoding="utf-8"))
        _unchanged(d, dm)
        got[dep] = {"model_version": dm["model_version"], "spec": dm["spec"],
                    "files": {f"{t}.csv": dm["files"][f"{t}.csv"] for t in READS[dep]}}
        for t in READS[dep]:
            tabs[t] = _read(d, t)
    return got, m3.prior_from_tables(tabs["m1_trend"], tabs["m1_season"], tabs["m1_fit"], tabs["m2_relativities"], tabs["m2_fit"])


def reads_changed(pool_dir, mm):
    """The models M3 was read from whose files are no longer the ones it read (refitted, withdrawn or changed)."""
    out = []
    for dep, rd in sorted((mm.get("reads") or {}).items()):
        d = folder(pool_dir, mm["snapshot_id"], dep)
        for f, h in sorted(rd["files"].items()):
            if not (d / f).exists() or export.sha256_file(d / f) != h:
                out.append(dep)
                break
    return out


def _fit_m4(out, snap, base, man, fitted_by, progress, with_bootstrap, inv):
    """M4: every triangle of the snapshot fitted and written into out. Returns the manifest (not yet gated)."""
    import pandas as pd
    model, sid = "M4", snap["snapshot_id"]
    S = modeldata.spec(model)
    out.mkdir(parents=True, exist_ok=True)
    for f in files(model) + [MANIFEST, CARD, REVIEW, "G4.xlsx", "G4.md", "G5.xlsx", "G5.md"]:
        (out / f).unlink(missing_ok=True)
    ver = version_id(model, sid)
    tail = [ver, stamp(model), sid]
    rec = recover(model, progress)
    (out / RECOVERY).write_text(json.dumps(rec, indent=1, sort_keys=True) + "\n", encoding="utf-8", newline="\n")
    rows, cells = {t: [] for t in TABLES[model]}, []
    con = K.connect()
    try:
        full = sorted(p for p, u in man["data_use"].items() if u == control.load("bench")["restricted"]["full"])
        tris, odd = m4.read(con, base, set(full))
        for key in sorted(tris):
            r = m4.fit_key(key, tris[key], with_bootstrap, progress)
            for t_, k in (("m4_fit", "fit"), ("m4_development", "development"), ("m4_cohorts", "cohorts"), ("m4_backtest", "backtest")):
                rows[t_] += r[k]
            rows["m4_notes"] += [{"market": key[0], "tpa": key[1], "benefit": key[2], "note": n} for n in r["notes"]]
            cells += r["cells"]
        rows["m4_notes"] += [{"market": "", "tpa": "", "benefit": "", "note": S["odd_lines"][k].format(n=n)}
                             for k, n in sorted(odd.items()) if n]
        counts = {t: _csv(out, t, cols, rows[t], tail) for t, cols in TABLES[model].items()}
        allc = pd.concat(cells, ignore_index=True) if cells else pd.DataFrame({"market": pd.Series([], dtype="str")})
        counts[CELLS[model]] = _parquet(con, out, CELLS[model], allc, tail)
    finally:
        con.close()
    mm = {"model": model, "name": S["name"], "model_version": ver, "spec_version": S["spec_version"],
          "spec_signed": signed(model), "spec": stamp(model), "snapshot_id": sid, "meritai_version": VERSION,
          "fitted_by": " ".join(str(fitted_by).split()), "g4": "not run", "g5": "not run",
          "inventory": {k: " ".join(str(inv.get(k, "")).split()) for k in modeldata.spec()["inventory"]["required"]},
          "control": {n: control.load(n)["version"] for n in CONTROL},
          "base_files": man["files"], "data_use": man["data_use"], "cedants": full,
          "odd_lines": odd, "target": None,
          "seeds": {"sample": S["acceptance"]["G4.1"]["sample_seed"], "bootstrap": S["bootstrap"]["seed"]},
          "bootstrap": bool(with_bootstrap), "rows": counts,
          "proposed_rules_in_use": proposed_rules(model) + man.get("proposed_rules_in_use", []),
          "open_rules": man.get("open_rules", [])}
    (out / CARD).write_text(card(model, mm, out), encoding="utf-8", newline="\n")
    mm["files"] = {f: export.sha256_file(out / f) for f in reviewed(model)}
    (out / MANIFEST).write_text(json.dumps(mm, indent=1, sort_keys=True) + "\n", encoding="utf-8", newline="\n")
    return mm


def _fit_m5(out, snap, base, man, fitted_by, progress, with_bootstrap, inv):
    """M5: the tail of every market of the snapshot fitted and written into out. Returns the manifest (not yet gated)."""
    import pandas as pd
    from . import bench
    model, sid = "M5", snap["snapshot_id"]
    S = modeldata.spec(model)
    out.mkdir(parents=True, exist_ok=True)
    for f in files(model) + [MANIFEST, CARD, REVIEW, "G4.xlsx", "G4.md", "G5.xlsx", "G5.md"]:
        (out / f).unlink(missing_ok=True)
    ver = version_id(model, sid)
    tail = [ver, stamp(model), sid]
    rec = recover(model, progress)
    (out / RECOVERY).write_text(json.dumps(rec, indent=1, sort_keys=True) + "\n", encoding="utf-8", newline="\n")
    rows, cells = {t: [] for t in TABLES[model]}, []
    con = K.connect()
    try:
        modeldata.prepare(con, base, man)
        data, odd = m5.read(con)
        for market in sorted(data):
            C, L = data[market]
            r = m5.fit_market(market, C, L, with_bootstrap, progress)
            for t in TABLES[model]:
                rows[t] += r[t]
            cells += [(market, s, p, w, int(c), x) for s, p, w, c, x in C]
        O = S["odd_lines"]
        if odd["no_token"]:
            rows["m5_notes"].append({"market": "", "note": O["no_token"].format(n=odd["no_token"], share=odd["no_token_cost_share"])})
        if odd["unlinked"]:
            rows["m5_notes"].append({"market": "", "note": O["unlinked"].format(n=odd["unlinked"], share=odd["unlinked_cost_share"])})
        counts = {t: _csv(out, t, cols, rows[t], tail) for t, cols in TABLES[model].items()}
        allc = pd.DataFrame({"market": pd.Series([c[0] for c in cells], dtype="str"),
                             "segment": pd.Series([c[1] for c in cells], dtype="str"),
                             "pool_id": pd.Series([c[2] for c in cells], dtype="str"),
                             "uwy": pd.Series([c[3] for c in cells], dtype="int64"),
                             "in_fit": pd.Series([c[4] for c in cells], dtype="int64"),
                             "cost": pd.Series([c[5] for c in cells], dtype="float64")})
        counts[CELLS[model]] = _parquet(con, out, CELLS[model], allc, tail)
    finally:
        con.close()
    full = bench.cfg()["restricted"]["full"]
    mm = {"model": model, "name": S["name"], "model_version": ver, "spec_version": S["spec_version"],
          "spec_signed": signed(model), "spec": stamp(model), "snapshot_id": sid, "meritai_version": VERSION,
          "fitted_by": " ".join(str(fitted_by).split()), "g4": "not run", "g5": "not run",
          "inventory": {k: " ".join(str(inv.get(k, "")).split()) for k in modeldata.spec()["inventory"]["required"]},
          "control": {n: control.load(n)["version"] for n in CONTROL},
          "base_files": man["files"], "data_use": man["data_use"],
          "cedants": sorted(p for p, u in man["data_use"].items() if u == full),
          "odd_lines": odd, "target": None, "lowest_candidate": m5.candidates()[0],
          "seeds": {"sample": S["acceptance"]["G4.1"]["sample_seed"], "bootstrap": S["bootstrap"]["seed"]},
          "bootstrap": bool(with_bootstrap), "rows": counts,
          "proposed_rules_in_use": proposed_rules(model) + man.get("proposed_rules_in_use", []),
          "open_rules": man.get("open_rules", [])}
    (out / CARD).write_text(card(model, mm, out), encoding="utf-8", newline="\n")
    mm["files"] = {f: export.sha256_file(out / f) for f in reviewed(model)}
    (out / MANIFEST).write_text(json.dumps(mm, indent=1, sort_keys=True) + "\n", encoding="utf-8", newline="\n")
    return mm


def _fit(pool_dir, model, out, snap, base, man, fitted_by, target, progress, with_bootstrap, inv):
    """Fit and write every file of the model into out. Returns the manifest (not yet gated)."""
    if model == "M4":
        return _fit_m4(out, snap, base, man, fitted_by, progress, with_bootstrap, inv)
    if model == "M5":
        return _fit_m5(out, snap, base, man, fitted_by, progress, with_bootstrap, inv)
    sid = snap["snapshot_id"]
    reads, priors = _reads(pool_dir, sid) if model == "M3" else (None, None)
    out.mkdir(parents=True, exist_ok=True)
    for f in files(model) + [MANIFEST, CARD, REVIEW, "G4.xlsx", "G4.md", "G5.xlsx", "G5.md"]:
        (out / f).unlink(missing_ok=True)
    say = progress or (lambda m: None)
    ver = version_id(model, sid)
    tail = [ver, stamp(model), sid]
    rec = recover(model, progress)
    (out / RECOVERY).write_text(json.dumps(rec, indent=1, sort_keys=True) + "\n", encoding="utf-8", newline="\n")
    con = K.connect()
    rows = {t: [] for t in TABLES[model]}
    cells, tgt = [], None
    try:
        info = modeldata.prepare(con, base, man)
        e, c = modeldata.frames(con)
        val = con.execute(f"SELECT max({modeldata.MONTH.format(d='valuation_date')}) FROM m_e0").fetchall()[0][0]
        prem = modeldata.premium(con) if model == "M3" else None
        if model == "M1":
            P = modeldata.spec("M1")["projection"]
            if target:
                y, mth = str(target[0]).split("-")
                tgt = (int(y) * 12 + int(mth) - 1, int(target[1]))
            else:
                tgt = (int(val) + 1, P["default_target_months"])
        for (mk, sg), es in e.groupby(SEG, sort=True):
            cs = c[(c["market"] == mk) & (c["segment"] == sg)]
            head = {"market": mk, "segment": sg}
            if model == "M1":
                groups = [m1.ALL] + sorted(b for b in cs["benefit"].unique() if b not in modeldata.spec("M1")["by"]["exclude"])
                for g in groups:
                    r = m1.fit_group(es, cs, g, target=tgt)
                    for t_, key in (("m1_fit", "fit"), ("m1_trend", "trend"), ("m1_season", "season"),
                                    ("m1_projection", "projection"), ("m1_holdout", "holdout"), ("m1_coefficients", "coefficients")):
                        rows[t_] += [{**head, "group": g, **x} for x in r[key]]
                    if len(r["cells"]):
                        d = r["cells"].copy()
                        d.insert(0, "group", g)
                        d.insert(0, "segment", sg)
                        d.insert(0, "market", mk)
                        cells.append(d)
                    say(f"M1 {mk} / {sg} / {g}: {r['fit'][0]['status']}")
            elif model == "M3":
                ps = None
                if info["premium"]:
                    ps = prem[(prem["market"] == mk) & (prem["segment"] == sg)]
                r = m3.fit_segment(es, cs, priors.get((mk, sg)), ps, with_bootstrap, progress)
                rows["m3_fit"].append({**head, **r["fit"]})
                for t_, key in (("m3_bases", "bases"), ("m3_watch", "watch"), ("m3_holdout", "holdout"), ("m3_levels", "levels"),
                                 ("m3_scored", "scored")):
                    rows[t_] += [{**head, **x} for x in r[key]]
                rows["m3_notes"] += [{**head, "note": n} for n in r["notes"]]
                if r["cells"] is not None:
                    cells.append(m3.long_cells(r["cells"], r["benefits"], r["rates"]))
                say(f"M3 {mk} / {sg}: {r['fit']['status']}")
            else:
                r = m2.fit_segment(es, cs, with_bootstrap, progress)
                for t_, key in (("m2_fit", "fit"), ("m2_relativities", "relativities"), ("m2_coefficients", "coefficients"),
                                ("m2_holdout", "holdout"), ("m2_levels", "levels"), ("m2_lift", "lift")):
                    rows[t_] += [{**head, **x} for x in r[key]]
                rows["m2_notes"] += [{**head, "note": n} for n in r["notes"]]
                if r["cells"] is not None:
                    d = r["cells"].copy()
                    d.insert(0, "segment", sg)
                    d.insert(0, "market", mk)
                    cells.append(d)
        counts = {t: _csv(out, t, cols, rows[t], tail) for t, cols in TABLES[model].items()}
        import pandas as pd
        if cells:
            allc = pd.concat(cells, ignore_index=True)
            for col in allc.columns:
                if allc[col].dtype == object or str(allc[col].dtype).startswith("str"):
                    allc[col] = allc[col].fillna("")
        else:
            allc = pd.DataFrame({"market": pd.Series([], dtype="str")})
        counts[CELLS[model]] = _parquet(con, out, CELLS[model], allc, tail)
    finally:
        con.close()
    S = modeldata.spec(model)
    mm = {"model": model, "name": S["name"], "model_version": ver, "spec_version": S["spec_version"],
          "spec_signed": signed(model), "spec": stamp(model), "snapshot_id": sid, "meritai_version": VERSION,
          "fitted_by": " ".join(str(fitted_by).split()), "g4": "not run", "g5": "not run",
          "inventory": {k: " ".join(str(inv.get(k, "")).split()) for k in modeldata.spec()["inventory"]["required"]},
          "control": {n: control.load(n)["version"] for n in CONTROL},
          "base_files": man["files"], "data_use": man["data_use"],
          "cedants": sorted(p for p, u in man["data_use"].items() if u == "full"),
          "factors_left_out": info["factors_left_out"],
          "large_claim_cap": {"aed": info["cap_aed"], "status": "provisional (D-7: until the large-claim study sets the level)",
                              "used_for": "M2 severity and the spread behind Z; not inside the M1 trend"},
          "target": {"from": m1.month_name(tgt[0]), "months": tgt[1]} if tgt else None,
          "seeds": {"sample": S["acceptance"]["G4.1"]["sample_seed"],
                    "bootstrap": S["bootstrap"]["seed"] if model != "M1" else None},
          "bootstrap": bool(with_bootstrap) if model != "M1" else None,
          "rows": counts,
          "proposed_rules_in_use": proposed_rules(model) + man.get("proposed_rules_in_use", []),
          "open_rules": man.get("open_rules", [])}
    if reads is not None:
        mm["reads"] = reads
        mm["premium"] = bool(info["premium"])
        mm["large_claim_cap"]["used_for"] = S["experience"]["rule"]
    (out / CARD).write_text(card(model, mm, out), encoding="utf-8", newline="\n")
    mm["files"] = {f: export.sha256_file(out / f) for f in reviewed(model)}
    (out / MANIFEST).write_text(json.dumps(mm, indent=1, sort_keys=True) + "\n", encoding="utf-8", newline="\n")
    return mm


def build(pool_dir, model, snapshot_id=None, fitted_by="", target=None, progress=None, with_bootstrap=True,
          owner="", risk_rating="", next_review=""):
    """Fit the model on a snapshot's base tables and enter it in the inventory. Returns (manifest, folder).
    target: (first month 'YYYY-MM', months) of M1's projection, or None for the spec's default."""
    if model not in BUILT:
        raise ModelError(f"unknown model {model}: this release builds {', '.join(BUILT)}")
    if not str(fitted_by).strip():
        raise ModelError("fitting a model needs the name of the person who fits it")
    I = modeldata.spec()["inventory"]
    if str(risk_rating).strip() and str(risk_rating).strip() not in I["risk_ratings"]:
        raise ModelError(f"the risk rating is one of: {', '.join(I['risk_ratings'])}")
    if str(next_review).strip():
        try:
            next_review = dt.date.fromisoformat(str(next_review).strip()).isoformat()
        except ValueError:
            raise ModelError("the next review date is written as YYYY-MM-DD") from None
    pool_dir = Path(pool_dir)
    snap, base, man = _base(pool_dir, snapshot_id)
    sid = snap["snapshot_id"]
    e0 = entry(pool_dir, model, sid)
    if e0 and e0["status"] == I["statuses"]["released"]:
        raise ModelError(f"{e0['version']} is released: a released version is frozen. New data makes a new snapshot; "
                         f"to fit this one again, withdraw the released version first")
    out = folder(pool_dir, sid, model)
    inv = {"owner": owner, "risk_rating": risk_rating, "next_review": next_review}
    mm = _fit(pool_dir, model, out, snap, base, man, fitted_by, target, progress, with_bootstrap, inv)
    _enter(pool_dir, mm, out)
    return mm, out


def _enter(pool_dir, mm, out, released=""):
    """Write the model version's row of the inventory (one live row per model and snapshot)."""
    I = modeldata.spec()["inventory"]
    keep = [r for r in read_inventory(pool_dir, live=False)
            if r.get("withdrawn") or not (r["model"] == mm["model"] and r["snapshot_id"] == mm["snapshot_id"])]
    row = {"model": mm["model"], "version": mm["model_version"], "snapshot_id": mm["snapshot_id"], "spec_version": mm["spec"],
           "status": I["statuses"]["released" if released else "fitted"], **mm["inventory"], "g4": mm["g4"], "g5": mm["g5"],
           "released": released, "meritai_version": mm["meritai_version"],
           "manifest_sha256": export.sha256_file(Path(out) / MANIFEST) if released else "", "withdrawn": "", "reason": ""}
    _write_inventory(pool_dir, keep + [row])
    return row


# --------------------------------------------------------------------------------------------------------- card
def _read(out, table):
    with open(Path(out) / f"{table}.csv", newline="", encoding="utf-8") as f:
        return [dict(r) for r in csv.DictReader(f)]


def _pct(x, signed_=True):
    try:
        return format(float(x), "+.1%" if signed_ else ".1%")
    except (TypeError, ValueError):
        return "not available"


def _n(x, fmt=",.0f"):
    try:
        return format(float(x), fmt)
    except (TypeError, ValueError):
        return "not available"


def card(model, mm, out):
    """The model card (SPEC Stream 5 step 5) as markdown, written from the fitted tables and the spec's own words."""
    S, C, T = modeldata.spec(model), modeldata.spec()["common"], modeldata.spec()["texts"]
    K_ = T["card"]
    sec = T["card_sections"]
    seg = lambda r: f"{r['market']} / {r['segment']}"      # noqa: E731
    L = [f"# {T['card_title'].format(model=model, name=S['name'])}", "",
         K_["version"].format(version=mm["model_version"], snapshot=mm["snapshot_id"], spec=mm["spec"], meritai=mm["meritai_version"])]
    if not mm["spec_signed"]:
        L += ["", T["not_signed"].format(spec=mm["spec_version"])]
    data = [K_["m4_data"].format(cedants=len(mm["cedants"]))] if model == "M4" else [
        K_["m5_data"].format(cedants=len(mm["cedants"]), all=len(mm["data_use"]))] if model == "M5" else [
        K_["data"].format(cedants=len(mm["cedants"]), all=len(mm["data_use"]), rule=C["data"]["rule"]), "",
        K_["cap"].format(cap=mm["large_claim_cap"]["aed"], used=mm["large_claim_cap"]["used_for"])]
    L += ["", f"## {sec[0]}", "", S["approved_use"], "", f"## {sec[1]}", "", S["prohibited_use"], "", f"## {sec[2]}", ""] + data + [
        "", f"## {sec[3]}", ""]
    for k in K_["method"][model]:
        node = S[k]
        txt = node.get("rule") or "; ".join(f"{a}: {b}" for a, b in node.items() if a != "status")
        L.append(f"- {txt}")
    L += ["", f"## {sec[4]}", ""] + [f"- {x}" for x in T["limitations"][model]]
    n_prop = len([r for r in mm["proposed_rules_in_use"] if r.startswith(f"models.{model}")])
    if n_prop:
        L.append(f"- {K_['proposed'].format(n=n_prop)}")
    fit = _read(out, FIT[model])
    if model == "M4":
        L.append("- " + K_["m4_triangles"].format(fitted=len([r for r in fit if r["status"] == "fitted"]),
                                                  left=len([r for r in fit if r["status"] != "fitted"])))
        L += [f"- {n['note']}" for n in _read(out, "m4_notes")]
    if model == "M5":
        L += [f"- {K_['not_fitted'].format(what=r['market'] + ': ' + r['status'][12:])}" for r in fit if r["status"] != "fitted"]
        L += [f"- {(n['market'] + ': ') if n['market'] else ''}{n['note']}" for n in _read(out, "m5_notes")]
    for r in fit if model not in ("M4", "M5") else []:
        if r["status"] != "fitted":
            name = seg(r) + {"M1": " / " + r.get("group", ""), "M2": " / " + r.get("benefit", ""), "M3": ""}[model]
            L.append(f"- {K_['not_fitted'].format(what=name + ': ' + r['status'][12:])}")
    if model == "M3":
        rd = mm["reads"]
        L.append("- " + K_["m3_reads"].format(models="; ".join(f"{v['model_version']}, spec {v['spec']}" for _d, v in sorted(rd.items()))))
        if not mm["premium"]:
            L.append(f"- {K_['m3_no_premium']}")
        for n in _read(out, "m3_notes"):
            L.append(f"- {seg(n)}: {n['note']}")
    L += ["", f"## {sec[5]}", ""]
    rec = json.loads((Path(out) / RECOVERY).read_text(encoding="utf-8"))
    L.append(f"- {K_['recovery'].format(n=rec['compared'], bad=rec['outside'])}")
    if model == "M4":
        from . import bench
        for r in fit:
            if r["status"] == "fitted" and r["level"] == m4.POOL and r["benefit"] == bench.cfg()["all"]:
                L.append("- " + K_["m4_fit"].format(name=f"{r['market']} / {r['tpa']}, pooled, all benefits", month=r["valuation"],
                                                    reported=_n(r["reported"]), reserve=_n(r["reserve"]), lo=_n(r["lo"]), hi=_n(r["hi"]),
                                                    mlo=_n(r["mack_lo"]), mhi=_n(r["mack_hi"]), months=r["cohorts"], open=r["open_cohorts"]))
        bt = [r for r in _read(out, "m4_backtest") if r["kind"] == "out_of_time" and r["inside"] != ""]
        if bt:
            part = lambda lv: "{} of {}".format(len([r for r in bt if r["level"] == lv and r["inside"] == "True"]),      # noqa: E731
                                                len([r for r in bt if r["level"] == lv]))
            ins = len([r for r in bt if r["inside"] == "True"])
            L.append("- " + K_["m4_backtest"].format(inside=ins, n=len(bt), share=_pct(ins / len(bt), False), pool=part(m4.POOL),
                                                     cedant=part(m4.CEDANT)))
    elif model == "M5":
        cap = control.load("thresholds")["large_claim"]["provisional_threshold_aed"]
        ret = _read(out, "m5_retentions")
        for r in fit:
            if r["status"] != "fitted":
                continue
            L.append("- " + K_["m5_fit"].format(market=r["market"], u=_n(r["threshold"]), basis=r["threshold_basis"], n=_n(r["claimants"]),
                                                ly=_n(r["life_years"]), rate=_n(r["rate_per_1000"], ".3f"), xi=_n(r["xi"], ".3f"),
                                                sigma=_n(r["sigma"]), cost=_n(r["cost_per_ly"], ",.2f"), lo=_n(r["cost_lo"], ",.2f"),
                                                hi=_n(r["cost_hi"], ",.2f")))
            for q in ret:
                if q["market"] == r["market"] and q["segment"] == m5.ALL and float(q["retention"]) == float(cap):
                    L.append("- " + K_["m5_retention"].format(market=r["market"], r=_n(q["retention"]), rate=_n(q["rate_per_1000"], ".3f"),
                                                              cost=_n(q["cost_per_ly"], ",.2f"), basis=q["basis"]))
        for r in _read(out, "m5_holdout"):
            if r["kind"] == "out_of_time" and r["expected_claimants"]:
                L.append("- " + K_["m5_holdout"].format(market=r["market"], year=r["level"], an=_n(r["actual_claimants"]),
                                                        en=_n(r["expected_claimants"], ",.1f"), ac=_n(r["actual_cost"]),
                                                        ec=_n(r["expected_cost"])))
    elif model == "M3":
        for r in fit:
            if r["status"] == "fitted":
                L.append("- " + K_["m3_fit"].format(seg=seg(r), k=_n(r["k"]), lo=_n(r["k_lo"]), hi=_n(r["k_hi"]), n=_n(r["policyholders_in_k"]),
                                                    spread=_pct(r["spread"], False), ly=_n(r["median_ly"]), z=_n(r["z_at_median"], ".2f")))
        hs = _read(out, "m3_holdout")
        for r in hs:
            if r["kind"] == m3.OOT and r["error_blend"]:
                L.append("- " + K_["m3_holdout"].format(seg=seg(r), subject=r["subject"], n=_n(r["policyholders"]), eb=_n(r["error_blend"], ".4f"),
                                                        ep=_n(r["error_pool"], ".4f"), eo=_n(r["error_own"], ".4f")))
        oc = [r for r in hs if r["kind"] == m3.OOC and r["error_blend"]]
        if oc:
            L.append("- " + K_["m3_ooc"].format(n=len(oc), pool=len([r for r in oc if float(r["error_blend"]) <= float(r["error_pool"])]),
                                                own=len([r for r in oc if float(r["error_blend"]) <= float(r["error_own"])])))
        w = _read(out, "m3_watch")
        if w:
            L.append("- " + K_["m3_watch"].format(n=len(w), high=len([r for r in w if r["badge"] == "High"]),
                                                  medium=len([r for r in w if r["badge"] == "Medium"]),
                                                  low=len([r for r in w if r["badge"] == "Low"]),
                                                  lr=len([r for r in w if r["expected_lr"] != ""])))
    elif model == "M1":
        tr = _read(out, "m1_trend")
        by = {}
        for r in tr:
            by.setdefault((seg(r), r["group"]), {})[r["component"]] = r
        for (sg, g), c in sorted(by.items()):
            if "pmpm" in c:
                L.append("- " + K_["m1_trend"].format(seg=sg, group=g, pmpm=_pct(c["pmpm"]["annual_rate"]), lo=_pct(c["pmpm"]["lo"]),
                                                      hi=_pct(c["pmpm"]["hi"]), freq=_pct(c.get("frequency", {}).get("annual_rate")),
                                                      sev=_pct(c.get("severity", {}).get("annual_rate"))))
        for r in _read(out, "m1_projection"):
            L.append("- " + K_["m1_projection"].format(seg=seg(r), group=r["group"], value=_n(r["projected_pmpm"], ",.2f"), lo=_n(r["lo"], ",.2f"),
                                                       hi=_n(r["hi"], ",.2f"), months=r["target_months"], start=r["target_from"]))
        for r in _read(out, "m1_holdout"):
            if r["kind"] == "out_of_time":
                a = float(r["actual"]) if r["actual"] else None
                ae = lambda k: _n(a / float(r[k]), ".3f") if a and r[k] and float(r[k]) > 0 else "not available"     # noqa: E731
                L.append("- " + K_["m1_holdout"].format(seg=seg(r), group=r["group"], subject=r["subject"], ae=ae("expected"),
                                                        ae0=ae("expected_no_trend"), ae1=ae("expected_default")))
    else:
        for r in fit:
            if r["status"] == "fitted":
                L.append("- " + K_["m2_fit"].format(seg=seg(r), benefit=r["benefit"], ly=_n(r["ly"]), visits=_n(r["visits"]),
                                                    ff=r["frequency_factors"] or "none", sf=r["severity_factors"] or "none",
                                                    bf=_n(r["balance_factor"], ".4f")))
        for r in _read(out, "m2_holdout"):
            if r["kind"] == "out_of_time":
                a = float(r["actual"]) if r["actual"] else None
                ae = lambda k: _n(a / float(r[k]), ".3f") if a and r[k] and float(r[k]) > 0 else "not available"     # noqa: E731
                L.append("- " + K_["m2_holdout"].format(seg=seg(r), benefit=r["benefit"], subject=r["subject"], ae=ae("expected"),
                                                        ae1=ae("expected_one_way"), ae2=ae("expected_pool")))
        for r in _read(out, "m2_lift"):
            if r["measure"] == "gini":
                L.append("- " + K_["m2_lift"].format(seg=seg(r), where=K_["m2_lift_where"][r["holdout"]], gm=_n(r["model"], ".4f"),
                                                     go=_n(r["one_way"], ".4f")))
    I = mm["inventory"]
    blank = "not given"
    L += ["", K_["gates"], "", f"## {sec[6]}", "",
          K_["owner"].format(owner=I["owner"] or blank, risk=I["risk_rating"] or blank, next=I["next_review"] or blank, by=mm["fitted_by"]),
          "", K_["review"], ""]
    return "\n".join(L)


# -------------------------------------------------------------------------------------------------------- gates
def _manifest(pool_dir, model, snapshot_id=None):
    snap = pool.load_snapshot(pool_dir, snapshot_id)
    out = folder(pool_dir, snap["snapshot_id"], model)
    mf = out / MANIFEST
    if model not in BUILT:
        raise ModelError(f"unknown model {model}: this release builds {', '.join(BUILT)}")
    if not mf.exists():
        raise ModelError(f"{model} is not fitted on snapshot {snap['snapshot_id']}: fit it first")
    return snap, out, json.loads(mf.read_text(encoding="utf-8"))


def passed(run, model):
    """A gate counts as passed for this model when its outcome is PASS, or when the only checks not built are the
    ones the gate table writes for another model (models.json common.gate_scope)."""
    if run.outcome == "PASS":
        return True
    scope = modeldata.spec()["common"]["gate_scope"]
    rest = [r for r in run.results if r.status == "NOT_BUILT"]
    if not rest or any(model in scope.get(r.check_id, [model]) for r in rest):
        return False
    return not any(r.status == "STOP" or (r.status == "FLAG" and not r.signed) for r in run.results)


def outcome(run, model):
    if run.outcome != "PASS" and passed(run, model):
        return "PASS"
    return run.outcome


def gate(pool_dir, model, snapshot_id=None, signoffs=None):
    """Run gates G4 and G5 on the model version as fitted (no fit is made). Returns (manifest, folder, [G4, G5])."""
    from . import gates
    pool_dir = Path(pool_dir)
    snap, out, mm = _manifest(pool_dir, model, snapshot_id)
    ctx = {"pool_dir": pool_dir, "snapshot": snap, "base_dir": pool_dir / "base" / snap["snapshot_id"], "model": model,
           "model_dir": out}
    runs = [gates.run_gate(g, ctx, mm["model_version"], signoffs=signoffs or [], allow_incomplete=True) for g in ("G4", "G5")]
    if released(pool_dir, model, mm["snapshot_id"]):
        return mm, out, runs        # a released version is frozen: the gates are run, nothing is written
    mm["g4"], mm["g5"] = outcome(runs[0], model), outcome(runs[1], model)
    (out / MANIFEST).write_text(json.dumps(mm, indent=1, sort_keys=True) + "\n", encoding="utf-8", newline="\n")
    for g, run in zip(("G4", "G5"), runs):
        gates.write_report([run], out, g)
    if entry(pool_dir, model, mm["snapshot_id"]):
        _enter(pool_dir, mm, out)
    return mm, out, runs


def released(pool_dir, model, snapshot_id):
    """True when the inventory holds a released version of the model on the snapshot."""
    e = entry(pool_dir, model, snapshot_id)
    return bool(e) and e["status"] == modeldata.spec()["inventory"]["statuses"]["released"]


_is_released = released          # release() has a parameter of that name


def _same(a, b):
    return " ".join(str(a).split()).lower() == " ".join(str(b).split()).lower()


def build_gated(pool_dir, model, snapshot_id=None, fitted_by="", target=None, signoffs=None, progress=None,
                with_bootstrap=True, owner="", risk_rating="", next_review=""):
    """Fit with gates G4 and G5 in the way. Returns (manifest, folder, [G4, G5])."""
    build(pool_dir, model, snapshot_id, fitted_by, target, progress, with_bootstrap, owner, risk_rating, next_review)
    return gate(pool_dir, model, snapshot_id, signoffs)


def _unchanged(out, mm):
    for f, h in sorted(mm["files"].items()):
        if not (out / f).exists() or export.sha256_file(out / f) != h:
            raise ModelError(f"model file {f} changed since it was fitted: fit the model again")


def review(pool_dir, model, reviewer, snapshot_id=None, signoffs=None, date=None, progress=None):
    """The independent reviewer's sign-off (SPEC Stream 5 step 4, D-9): the model is fitted again from the same snapshot,
    every file must come out identical, then the review is recorded and the gates are run again."""
    pool_dir = Path(pool_dir)
    snap, out, mm = _manifest(pool_dir, model, snapshot_id)
    who = " ".join(str(reviewer).split())
    if not who:
        raise ModelError("a review names the reviewer")
    if released(pool_dir, model, mm["snapshot_id"]):
        raise ModelError(f"{mm['model_version']} is released and frozen: it is not reviewed again (withdraw it, with a reason, to change it)")
    if _same(who, mm["fitted_by"]):
        raise ModelError("the reviewer is a GC actuary outside the build: not the person who fitted the model (D-9)")
    if _same(who, mm["inventory"].get("owner", "")):
        raise ModelError("the reviewer is a GC actuary outside the build: not the model's owner (D-9)")
    _unchanged(out, mm)
    again = None
    if modeldata.spec()["review"]["rerun"]:
        _s, base, man = _base(pool_dir, snap["snapshot_id"])
        tmp = out.parent / f"{model}.rerun"
        shutil.rmtree(tmp, ignore_errors=True)
        try:
            tg = (mm["target"]["from"], mm["target"]["months"]) if mm.get("target") else None
            m2_ = _fit(pool_dir, model, tmp, snap, base, man, mm["fitted_by"], tg, progress, bool(mm.get("bootstrap", True)), mm["inventory"])
            diff = sorted(f for f in mm["files"] if m2_["files"].get(f) != mm["files"][f])
        finally:
            shutil.rmtree(tmp, ignore_errors=True)
        if diff:
            raise ModelError(f"fitted again from the same snapshot, these files came out different: {', '.join(diff)}. "
                             f"The review is not recorded")
        again = "identical"
    (out / REVIEW).write_text(json.dumps({"reviewer": who, "role": control.load("gates")["gates"]["G5"]["signer"],
                                          "date": date or dt.date.today().isoformat(), "model_version": mm["model_version"],
                                          "rerun": again, "files": {f: mm["files"][f] for f in reviewed(model)}},
                                         indent=1, sort_keys=True) + "\n", encoding="utf-8", newline="\n")
    return gate(pool_dir, model, snap["snapshot_id"], signoffs)


def release(pool_dir, model, snapshot_id=None, signoffs=None, released=None):
    """Release the model version: spec signed, G4 and G5 passed with every Flag signed, files as reviewed. The gates
    are run again here, so a release never rests on an old report. Returns the inventory row."""
    pool_dir = Path(pool_dir)
    snap, out, mm = _manifest(pool_dir, model, snapshot_id)
    I = modeldata.spec()["inventory"]
    e = entry(pool_dir, model, mm["snapshot_id"])
    if e and e["status"] == I["statuses"]["released"]:
        raise ModelError(f"{e['version']} is already released")
    if not mm["spec_signed"] or not signed(model) or mm["spec_version"] != modeldata.spec(model)["spec_version"]:
        raise ModelError(modeldata.spec()["texts"]["not_signed"].format(spec=modeldata.spec(model)["spec_version"]))
    _unchanged(out, mm)
    _s, base, man = _base(pool_dir, snap["snapshot_id"])
    if man["files"] != mm["base_files"]:
        raise ModelError("the base tables are not the ones the model was fitted on: fit the model again")
    mm, out, runs = gate(pool_dir, model, snap["snapshot_id"], signoffs)
    for g, run in zip(("G4", "G5"), runs):
        if not passed(run, model):
            raise ModelError(f"gate {g} is {run.outcome}: only a version that passes, every Flag signed, is released")
    # models.json review.independence: who may sign what
    rv = json.loads((out / REVIEW).read_text(encoding="utf-8"))
    need = {"G4": ("the owner named in the inventory", mm["inventory"].get("owner", "")), "G5": ("the reviewer", rv.get("reviewer", ""))}
    for g, run in zip(("G4", "G5"), runs):
        for r in run.results:
            if r.status == "FLAG" and r.signed and not _same(r.signed["signer"], need[g][1]):
                raise ModelError(f"the Flag of {r.check_id} is not signed by {need[g][0]}: for a release, Flags of G4 are signed "
                                 f"by the model's owner and Flags of G5 by the independent reviewer (D-9)")
    for dep in modeldata.spec(model).get("minimum", {}).get("needs", []):
        if not _is_released(pool_dir, dep, mm["snapshot_id"]):
            raise ModelError(f"{model} is read from {dep}: it is released only when {dep} is released on the same snapshot")
    stale = reads_changed(pool_dir, mm)
    if stale:
        raise ModelError(f"the files of {', '.join(stale)} are not the ones {model} was read from: fit {model} again")
    from . import monitor                         # SPEC Stream 5 step 8 (spec monitoring.challenger.release_rule)
    wait = monitor.held(pool_dir, model, snap)
    if wait:
        raise ModelError(wait)
    return _enter(pool_dir, mm, out, released or dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"))


def withdraw(pool_dir, model, reason, snapshot_id=None):
    """Mark the model version of a snapshot withdrawn in the inventory, with the reason, and set its files aside
    (kept, never deleted). The model can then be fitted again on that snapshot."""
    pool_dir = Path(pool_dir)
    snap = pool.load_snapshot(pool_dir, snapshot_id)
    why = " ".join(str(reason).split())
    if not why:
        raise ModelError("a withdrawal needs its reason")
    rows = read_inventory(pool_dir, live=False)
    hit = [i for i, r in enumerate(rows) if not r.get("withdrawn") and r["model"] == model and r["snapshot_id"] == snap["snapshot_id"]]
    if not hit:
        raise ModelError(f"{model} has no version on snapshot {snap['snapshot_id']} in the inventory")
    for other in MODELS:
        if model in modeldata.spec(other).get("minimum", {}).get("needs", []) and released(pool_dir, other, snap["snapshot_id"]):
            raise ModelError(f"{other} is released on this snapshot and is read from {model}: withdraw {other} first")
    out = folder(pool_dir, snap["snapshot_id"], model)
    n = 1
    while (out.parent / "withdrawn" / f"{model}-{n}").exists():
        n += 1
    rows[hit[-1]]["withdrawn"] = dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    rows[hit[-1]]["reason"] = why
    if out.exists():
        (out.parent / "withdrawn").mkdir(parents=True, exist_ok=True)
        out.rename(out.parent / "withdrawn" / f"{model}-{n}")
    _write_inventory(pool_dir, rows)
    return rows[hit[-1]]

"""M2, multivariate relativities (SPEC Stream 4, model ladder and steps 4 to 5; spec control/models.json M2).

For one market segment: per benefit group a frequency model (Poisson, life-years as exposure) and a severity model
(Gamma, weighted by visits, capped cost), with the cedant and the calendar year as controls. Thin levels are merged
first, neighbouring levels of an ordered factor are merged while they do not differ, a factor leaves a model when the
out-of-time holdout fits no worse without it. Then: the balancing factor, one-way relativities, bootstrap intervals
and the two holdouts of Stream 5 with the baselines the model has to beat. Everything is returned as rows and frames;
meritai/models.py writes the files."""
import math
import re

from . import bench, control, glm
from .glm import sig
from .modeldata import spec

PARTS = ("frequency", "severity")
VALS = ["cnt", "capped", "sv_n", "sv_1", "sv_2"]
ALL = "All"
JOIN = " + "
OUT = "not in the model"      # status of a factor neither model kept: relativity 1, no interval
NIL = "no visits"             # status of a level with life-years and no visit at all: frequency taken as nil (glm)


def _S():
    return spec("M2")


def controls():
    return list(_S()["controls"]["columns"])


TIME = "t"            # the time term: calendar year less the origin of the spec (controls.time)


def master(e, c):
    """(exposure rows, claim rows, key) of one segment at the grain everything else is built from: cedant,
    policyholder, UW year, calendar year, the population columns and every candidate factor."""
    S = _S()
    pop = sorted({v["column"] for v in S["population"].values() if isinstance(v, dict)})
    cand = list(S["factors"]["candidates"])
    key = ["pool_id", "policyholder_token", "uwy", "year"] + [p for p in pop if p not in cand] + cand
    e = e.assign(year=(e["midx"] // 12).astype(int).astype(str))
    c = c[~c["benefit"].isin(S["by"]["exclude"])]
    c = c.assign(year=(c["midx"] // 12).astype(int).astype(str))
    ex = e.groupby(key, sort=True, as_index=False)["ly"].sum()
    cl = c.groupby(key + ["benefit"], sort=True, as_index=False)[VALS].sum()
    return ex, cl, key


def benefit_rows(ex, cl, key, benefit):
    """The benefit's rows at the master grain: its population's exposure with its claims beside it.
    Returns (rows, capped cost of claim rows that found no exposure row)."""
    S = _S()
    pop = S["population"].get(benefit)
    d = ex
    if isinstance(pop, dict):
        d = d[d[pop["column"]] == pop["equals"]]
    cb = cl[cl["benefit"] == benefit].drop(columns=["benefit"])
    out = d.merge(cb, on=key, how="left")
    out[VALS] = out[VALS].fillna(0.0)
    return out.reset_index(drop=True), math.fsum(cb["capped"]) - math.fsum(out["capped"])


def candidates(benefit):
    S = _S()
    pop = S["population"].get(benefit)
    drop = set(pop.get("drop_factors", [])) if isinstance(pop, dict) else set()
    return [f for f in S["factors"]["candidates"] if f not in drop]


# ------------------------------------------------------------------------------------------------------- levels
def order(factor, levels):
    """The levels of an ordered factor in their order, or None for an unordered factor."""
    how = _S()["factors"]["ordered"].get(factor)
    if how is None:
        return None
    if "crosswalk" in how:
        seq = control.load("crosswalk")["network"]["tiers"]
        return sorted(levels, key=lambda v: (seq.index(v) if v in seq else len(seq), v))

    def low(v):
        m = re.match(r"\s*(\d+)", v)
        return (int(m.group(1)) if m else 10 ** 9, v)
    return sorted(levels, key=low)


def rollup(factor):
    """{level: roll-up parent} of a factor whose thin levels fall back to a decided roll-up (D-1), else None."""
    if factor not in _S()["factors"].get("rollup", {}):
        return None
    return dict(control.load("crosswalk")["network"]["rollup"])


def _first(label):
    return label.split(JOIN)[0]


def kept_apart(factor):
    """The levels of a factor that are never merged with another (spec M2 thin_levels kept_apart: the owner's decision
    of 2026-12-24 on newborns)."""
    return set(_S()["thin_levels"]["kept_apart"]["levels"].get(factor, []))


def thin_merge(d, factor):
    """{level: label} after merging every level under the G4.2 share of life-years (spec M2 thin_levels). A level
    kept apart is neither merged away nor merged into."""
    mn = control.threshold("G4.2")["level_exposure_min_share"]
    keep = kept_apart(factor)
    w = d.groupby(factor, sort=True)["ly"].sum()
    tot = float(w.sum())
    lv = list(w.index)
    od = order(factor, lv)
    up = rollup(factor)
    if up is not None:
        # D-1: a thin tier falls back to its roll-up (all tiers of that roll-up become one level); a level with no
        # roll-up follows the rule of an unordered factor. Tiers are never merged on a test (group_levels).
        thin = sorted(v for v in lv if float(w[v]) / tot < mn)
        seq = control.load("crosswalk")["network"]["tiers"]
        fall = sorted({up[v] for v in thin if v in up})
        groups = [sorted((v for v in lv if up.get(v) == par), key=lambda v: (seq.index(v) if v in seq else len(seq), v)) for par in fall]
        taken = {v for g in groups for v in g}
        rest = [v for v in thin if v not in taken]
        groups += [[v] for v in sorted(lv) if v not in taken and v not in rest]
        if rest and groups:
            if math.fsum(float(w[v]) for v in rest) / tot >= mn:
                groups.append(rest)
            else:
                big = max(range(len(groups)), key=lambda k: (math.fsum(float(w[v]) for v in groups[k]), -k))
                groups[big] = groups[big] + rest
        elif rest:
            groups = [rest]
    elif od is not None:
        groups = [[v] for v in od]
        while len(groups) > 1:
            sh = [math.fsum(float(w[v]) for v in g) / tot for g in groups]
            free = [k for k in range(len(groups)) if not set(groups[k]) & keep]
            pair = None
            for i in sorted((k for k in free if sh[k] < mn), key=lambda k: (sh[k], k)):      # thinnest first
                nb = [k for k in (i - 1, i + 1) if k in free]
                if nb:
                    pair = (i, min(nb, key=lambda k: (sh[k], k)))
                    break
            if pair is None:           # nothing thin, or a thin level whose only neighbours are kept apart (G4.2 then stops)
                break
            a, b = min(pair), max(pair)
            groups[a:b + 1] = [groups[a] + groups[b]]
    else:
        thin = sorted(v for v in lv if float(w[v]) / tot < mn)
        groups = [[v] for v in sorted(lv) if v not in thin]
        if thin and groups:
            if math.fsum(float(w[v]) for v in thin) / tot >= mn:
                groups.append(thin)
            else:
                big = max(range(len(groups)), key=lambda k: (float(w[groups[k][0]]), -k))
                groups[big] = groups[big] + thin
        elif thin:
            groups = [thin]
    return {v: JOIN.join(g) for g in groups for v in g}


# -------------------------------------------------------------------------------------------------------- model
class Model:
    """A structure (per part: its factors and, per factor, {level: group}) with its two fits."""

    def __init__(self, struct):
        self.struct = struct
        self.fits = {}
        self.balance = 1.0
        self.reason = ""
        self.cedant_mean = {p: 0.0 for p in PARTS}
        self.no_visit_cedants = 0

    def frame(self, d):
        d = d.copy()
        for part in PARTS:
            for f in self.struct[part]["factors"]:
                d[f"{part}:{f}"] = d[f].map(self.struct[part]["maps"][f]).fillna(d[f])
        d[TIME] = d["year"].astype(int) - _S()["controls"]["time"]["origin"]
        return d

    def cols(self, part):
        return controls() + [f"{part}:{f}" for f in self.struct[part]["factors"]]

    def fit(self, cells, reported=False, start=None, designs=None):
        d = self.frame(cells)
        for part in PARTS:
            D = designs[part] if designs else glm.Design.of(d, self.cols(part), numeric=[TIME])
            f = glm.fit(D, d, quasi=True, amount="capped", which=(part,), reported=reported,
                        start=None if start is None else start.fits[part])
            if not f.ok:
                self.reason = f.reason
                return self
            self.fits[part] = f
        g = cells.groupby("pool_id", sort=True)[["ly", "cnt"]].sum()
        # spec new_cedant: the mean is over the cedants with visits in the benefit. One with life-years and no visit
        # has a term of nil (common.estimator.no_visits), which would take the mean, and any new cedant, to nil.
        live = [p for p in g.index if float(g.loc[p, "cnt"]) > 0]
        self.no_visit_cedants = len(g) - len(live)
        tot = math.fsum(float(g.loc[p, "ly"]) for p in live)
        for part in PARTS:
            D, q = self.fits[part].design, getattr(self.fits[part], part)
            self.cedant_mean[part] = math.fsum(
                float(g.loc[p, "ly"]) / tot * (float(q.params[D.index("pool_id", p)]) if p in D.levels["pool_id"][1:] else 0.0)
                for p in live)
        return self

    @property
    def ok(self):
        return not self.reason and len(self.fits) == 2

    def part(self, name):
        return getattr(self.fits[name], name)

    def predict(self, cells, new_cedant=False):
        """(expected visits, expected capped cost per visit, life-years on a level the fit did not see). A calendar
        year beyond the fitted ones follows the model's own time term; new_cedant: the cedant term is the
        life-year-weighted mean of the fitted cedants' (the model applied to a cedant it has not seen)."""
        import numpy as np
        d = self.frame(cells)
        out, unseen = [], np.zeros(len(d), dtype=bool)
        for part in PARTS:
            D, q = self.fits[part].design, self.part(part)
            X, u = D.matrix(d)
            if new_cedant:
                for p in D.levels["pool_id"][1:]:
                    X[:, D.index("pool_id", p)] = 0.0
            else:
                unseen |= u
            eta = X @ q.params + (self.cedant_mean[part] if new_cedant else 0.0)
            out.append(np.exp(eta))
        n = d["ly"].to_numpy(dtype="float64") * out[0]
        return n, out[1], float(d["ly"].to_numpy(dtype="float64")[unseen].sum())

    def cost(self, cells, new_cedant=False):
        n, s, _u = self.predict(cells, new_cedant)
        return n * s * self.balance


def aggregate(rows, factors):
    """Cells: the master rows summed over policyholders, on the given factors."""
    k = ["pool_id", "uwy", "year"] + list(factors)
    return rows.groupby(k, sort=True, as_index=False)[["ly"] + VALS].sum()


def _groups(struct, part, factor):
    """Group labels of a factor in level order."""
    labels = sorted(set(struct[part]["maps"][factor].values()))
    firsts = order(factor, [_first(x) for x in labels])
    return labels if firsts is None else sorted(labels, key=lambda x: firsts.index(_first(x)))


def _wald(model, part, factor, a, b):
    """p-value of 'groups a and b have the same coefficient' in one part."""
    import numpy as np
    D, q = model.fits[part].design, model.part(part)
    col = f"{part}:{factor}"
    v = np.zeros(len(D.names))
    for lab, sgn in ((a, 1.0), (b, -1.0)):
        if lab in D.levels[col][1:]:
            j = D.index(col, lab)
            if j not in q.kept:
                return None
            v[j] = sgn
    diff, var = float(v @ q.params), float(v @ q.cov @ v)
    if var <= 0:
        return None
    return math.erfc(abs(diff) / math.sqrt(var) / math.sqrt(2.0))


def group_levels(cells, struct, notes):
    """Merge neighbouring groups of ordered factors, least different first, while they do not differ (spec grouping)."""
    alpha = _S()["grouping"]["significance"]
    for _ in range(200):
        m = Model(struct).fit(cells)
        if not m.ok:
            return struct
        best = None
        for part in PARTS:
            for f in struct[part]["factors"]:
                if order(f, [f]) is None:
                    continue
                g = _groups(struct, part, f)
                keep = kept_apart(f)
                for a, b in zip(g, g[1:]):
                    if a in keep or b in keep:          # the owner's decision: this level stays on its own
                        continue
                    p = _wald(m, part, f, a, b)
                    if p is not None and p > alpha and (best is None or p > best[0]):
                        best = (p, part, f, a, b)
        if best is None:
            return struct
        p, part, f, a, b = best
        mp = struct[part]["maps"][f]
        for k, v in list(mp.items()):
            if v in (a, b):
                mp[k] = a + JOIN + b
        notes.append(f"{part}: {f} levels '{a}' and '{b}' merged (no difference at the {alpha:.0%} level, p = {p:.3f})")
    return struct


def _split(cells):
    years = sorted(int(x) for x in cells["uwy"].unique())
    if len(years) < 2:
        return None, None, None
    E = years[-1]
    return cells[cells["uwy"] < E], cells[cells["uwy"] == E], E


def _holdout_deviance(train, test, struct, part):
    import numpy as np
    m = Model(struct).fit(train)
    if not m.ok:
        return None
    n, s, _u = m.predict(test)
    cnt = test["cnt"].to_numpy(dtype="float64")
    if part == "frequency":
        return glm.poisson_deviance(cnt, n)
    with np.errstate(all="ignore"):
        y = np.where(cnt > 0, test["capped"].to_numpy(dtype="float64") / np.where(cnt > 0, cnt, 1.0), 0.0)
    return glm.gamma_deviance(y, s, cnt)


def _without(struct, part, factor):
    s = {p: {"factors": list(struct[p]["factors"]), "maps": {f: dict(v) for f, v in struct[p]["maps"].items()}} for p in PARTS}
    s[part]["factors"].remove(factor)
    return s


def select_factors(cells, struct, notes):
    """Each part gives up a factor, least useful first, while its out-of-time holdout fits no worse without it."""
    train, test, E = _split(cells)
    if train is None or float(test["cnt"].sum()) <= 0:
        notes.append("factor selection not run: no second UW year to hold out")
        return struct
    for part in PARTS:
        cur = _holdout_deviance(train, test, struct, part)
        while cur is not None and struct[part]["factors"]:
            trial = []
            for f in struct[part]["factors"]:
                dv = _holdout_deviance(train, test, _without(struct, part, f), part)
                if dv is not None:
                    trial.append((dv, f))
            if not trial:
                break
            dv, f = min(trial)
            if dv > cur:
                break
            struct = _without(struct, part, f)
            notes.append(f"{part}: {f} left out (holdout UW year {E} fits no worse without it: deviance {sig(dv, 8)} against {sig(cur, 8)})")
            cur = dv
    return struct


# --------------------------------------------------------------------------------------------------- one benefit
def fit_benefit(rows, benefit, with_bootstrap=True, progress=None):
    """Structure, final fit, relativities and bootstrap of one benefit. rows: benefit_rows(). Returns a dict with
    model (or None), fit (one row), relativities, coefficients, notes."""
    S = _S()
    rd = spec()["common"]["round"]
    cd = spec()["common"]["coefficient_decimals"]
    notes = []
    out = {"model": None, "relativities": [], "coefficients": [], "notes": notes}
    cand = candidates(benefit)
    rows = rows.copy()
    base = {"cells": 0, "ly": sig(float(rows["ly"].sum())), "visits": sig(float(rows["cnt"].sum())),
            "actual_cost": sig(float(rows["capped"].sum()))}
    thin = {f: thin_merge(rows, f) for f in cand}
    for f in cand:
        rows[f] = rows[f].map(thin[f])
    cells = aggregate(rows, cand)
    struct = {p: {"factors": list(cand), "maps": {f: {v: v for v in sorted(set(thin[f].values()))} for f in cand}} for p in PARTS}
    first = Model(struct).fit(cells)
    if not first.ok:
        out["fit"] = {**base, "status": f"not fitted: {first.reason}", "converged": False}
        return out
    struct = group_levels(cells, struct, notes)
    struct = select_factors(cells, struct, notes)
    kept = [f for f in cand if any(f in struct[p]["factors"] for p in PARTS)]
    cells = aggregate(rows, kept)
    model = Model(struct).fit(cells, reported=True)
    if not model.ok:
        out["fit"] = {**base, "status": f"not fitted: {model.reason}", "converged": False}
        return out
    n, s, _u = model.predict(cells)
    raw = float((n * s).sum())
    act = float(cells["capped"].sum())
    model.balance = act / raw if raw > 0 else float("nan")
    if model.no_visit_cedants:
        notes.append(f"{model.no_visit_cedants} cedant(s) have life-years and no visit in this benefit: left out of the "
                     f"mean cedant term a new cedant is given")
    out["model"], out["cells"], out["rows"], out["thin"], out["kept"] = model, cells, rows, thin, kept
    share_min = {}
    for part in PARTS:
        d = model.frame(cells)
        for f in struct[part]["factors"]:
            w = d.groupby(f"{part}:{f}", sort=True)["ly"].sum()
            share_min[f"{part}:{f}"] = float(w.min() / w.sum())
    out["fit"] = {**base, "status": "fitted", "cells": len(cells),
                  "converged": all(model.part(p).converged for p in PARTS),
                  "fitted_visits": sig(float(n.sum())), "fitted_cost_unbalanced": sig(raw),
                  "balance_factor": sig(model.balance), "fitted_cost": sig(raw * model.balance),
                  "min_level_share": sig(min(share_min.values())) if share_min else None,
                  "frequency_factors": ", ".join(struct["frequency"]["factors"]),
                  "severity_factors": ", ".join(struct["severity"]["factors"]),
                  "scale_frequency": sig(model.part("frequency").scale), "scale_severity": sig(model.part("severity").scale),
                  "estimator_check": "; ".join(x for p in PARTS for x in model.fits[p].notes)}
    for part in PARTS:
        D, q = model.fits[part].design, model.part(part)
        for j, nm in enumerate(D.names):
            out["coefficients"].append({"model": part, "term": nm, "estimate": round(float(q.params[j]), cd), "se": round(q.se(j), cd),
                                        "kept": j in q.kept})
    boot = bootstrap(model, rows, kept, progress) if with_bootstrap else {}
    out["relativities"] = _relativities(model, rows, cand, thin, boot, rd)
    out["bootstrap_valid"] = boot.get("_valid", 0) if boot else 0
    return out


def _beta(model, part, factor, level):
    """(log relativity against the part's base group, its standard error) of a thin-merged level; (0, 0) when the
    factor is not in the part."""
    st = model.struct[part]
    if factor not in st["factors"]:
        return 0.0, 0.0, OUT
    D, q = model.fits[part].design, model.part(part)
    col, g = f"{part}:{factor}", st["maps"][factor][level]
    if g == D.levels[col][0]:
        return 0.0, 0.0, "base"
    j = D.index(col, g)
    if j in q.nil:
        if q.shift[j] < 0:
            return float(q.params[j]), 0.0, NIL
        return 0.0, 0.0, "not estimable"      # the base group has no visit in these cells (a resample): nothing to measure against
    if j not in q.kept:
        return 0.0, 0.0, "not estimable"
    return float(q.params[j]), q.se(j), "fitted"


def _reference(rows, factor):
    """The level the cost relativities are measured against: the most life-years among the levels with visits."""
    w = rows.groupby(factor, sort=True)[["ly", "cnt"]].sum()
    names = sorted(w.index, key=lambda k: (-float(w.loc[k, "ly"]), k))
    return ([k for k in names if float(w.loc[k, "cnt"]) > 0] or names)[0]


def _relativities(model, rows, cand, thin, boot, rd):
    """Rows per part and per factor level; 'cost' = frequency x severity against the level with the most life-years,
    with the one-way relativity beside it (capped cost per life-year, same reference)."""
    out = []
    tot = float(rows["ly"].sum())
    for f in cand:
        w = rows.groupby(f, sort=True).agg(ly=("ly", "sum"), capped=("capped", "sum"))
        ref = _reference(rows, f)
        members = {}
        for orig, lab in sorted(thin[f].items()):
            members.setdefault(lab, []).append(orig)
        lv = order(f, list(w.index)) or sorted(w.index)
        if order(f, list(w.index)) is not None:
            firsts = order(f, [_first(x) for x in w.index])
            lv = sorted(w.index, key=lambda x: firsts.index(_first(x)))
        cost_ref = 0.0
        for part in PARTS:
            cost_ref += _beta(model, part, f, ref)[0]
        for level in lv:
            share = float(w.loc[level, "ly"]) / tot
            logc, nil = 0.0, False
            for part in PARTS:
                b, se, status = _beta(model, part, f, level)
                logc += b
                nil = nil or status == NIL
                lo, hi = boot.get((part, f, level), (None, None))
                grp = model.struct[part]["maps"][f][level] if f in model.struct[part]["factors"] else ""
                out.append({"part": part, "factor": f, "level": level, "group": grp, "relativity": round(math.exp(b), rd),
                            "se_log": round(se, rd), "lo": lo, "hi": hi, "exposure_share": round(share, rd),
                            "one_way": None, "status": status})
            ow = None
            if float(w.loc[ref, "capped"]) > 0 and float(w.loc[level, "ly"]) > 0:
                ow = (float(w.loc[level, "capped"]) / float(w.loc[level, "ly"])) / (float(w.loc[ref, "capped"]) / float(w.loc[ref, "ly"]))
            lo, hi = boot.get(("cost", f, level), (None, None))
            used = any(f in model.struct[part]["factors"] for part in PARTS)
            out.append({"part": "cost", "factor": f, "level": level, "group": "", "relativity": round(math.exp(logc - cost_ref), rd),
                        "se_log": None, "lo": lo if used else None, "hi": hi if used else None, "exposure_share": round(share, rd),
                        "one_way": round(ow, rd) if ow is not None else None,
                        "status": OUT if not used else "reference" if level == ref else NIL if nil else "fitted"})
    return out


def bootstrap(model, rows, kept, progress=None):
    """{(part, factor, level): (lo, hi)} and ('cost', ...) likewise: policyholders are resampled with replacement
    inside each cedant, the structure is refitted, and the interval is the percentile range (spec bootstrap)."""
    import numpy as np
    S = _S()["bootstrap"]
    rd = spec()["common"]["round"]
    lvl = spec()["common"]["interval_level"]
    rng = np.random.default_rng(S["seed"])
    k = ["pool_id", "uwy", "year"] + list(kept)
    cells = aggregate(rows, kept)
    cid = rows[k].merge(cells[k].reset_index().rename(columns={"index": "_cell"}), on=k, how="left")["_cell"].to_numpy()
    ph = rows[S["within"]].astype(str) + "|" + rows[S["unit"]].astype(str)
    codes, uniq = ph.factorize(sort=True)
    ced = np.array([u.split("|", 1)[0] for u in uniq])
    vals = {c: rows[c].to_numpy(dtype="float64") for c in ["ly"] + VALS}
    designs = {p: model.fits[p].design for p in PARTS}
    cand = sorted({f for p in PARTS for f in model.struct[p]["factors"]})
    levels = {f: sorted(set(rows[f])) for f in cand}
    refs = {f: _reference(rows, f) for f in cand}
    draws = {}
    valid = 0
    for b in range(S["resamples"]):
        w = np.zeros(len(uniq))
        for c in sorted(set(ced)):
            idx = np.flatnonzero(ced == c)
            w[idx] = np.bincount(rng.integers(0, len(idx), len(idx)), minlength=len(idx))
        rw = w[codes]
        bc = cells[k].copy()
        for c, v in vals.items():
            bc[c] = np.bincount(cid, weights=rw * v, minlength=len(cells))
        bc = bc[bc["ly"] > 0]
        m = Model(model.struct).fit(bc, start=model, designs=designs)
        if not m.ok:
            continue
        valid += 1
        for f in cand:
            rb = [_beta(m, p, f, refs[f]) for p in PARTS]
            cref = sum(x[0] for x in rb)
            ref_ok = all(x[2] not in (NIL, "not estimable") for x in rb)
            for level in levels[f]:
                tot, good = 0.0, ref_ok
                for p in PARTS:
                    bb, _se, status = _beta(m, p, f, level)
                    if status in (NIL, "not estimable"):       # no visit on the level in this resample: the draw says nothing of it
                        good = False
                        continue
                    tot += bb
                    if f in m.struct[p]["factors"]:
                        draws.setdefault((p, f, level), []).append(bb)
                if good:
                    draws.setdefault(("cost", f, level), []).append(tot - cref)
        if progress and (b + 1) % 50 == 0:
            progress(f"bootstrap {b + 1} of {S['resamples']}")
    out = {"_valid": valid}
    q = [(1 - lvl) / 2 * 100, (1 + lvl) / 2 * 100]
    for key, v in draws.items():
        if len(v) >= max(S["min_valid"], S["min_valid_share"] * S["resamples"]):
            lo, hi = np.percentile(np.asarray(v), q)
            out[key] = (round(math.exp(float(lo)), rd), round(math.exp(float(hi)), rd))
    return out


# ------------------------------------------------------------------------------------------------- one segment
def gini(rate, actual, ly):
    """Gini of a ranking: cells ordered by predicted cost per life-year, cheapest first; 1 - 2 x the area under the
    curve of cumulative actual cost against cumulative life-years. Higher = the ranking separates cheap from dear."""
    import numpy as np
    # cells with the same predicted rate are one step of the curve: the result does not turn on the order inside a tie,
    # which the last bit of a float decides differently from one machine to the next (laptop run 7)
    key, inv = np.unique(rank_key(rate), return_inverse=True)
    lk, ak = np.bincount(inv, weights=ly, minlength=len(key)), np.bincount(inv, weights=actual, minlength=len(key))
    x = np.concatenate([[0.0], np.cumsum(lk) / lk.sum()])
    y = np.concatenate([[0.0], np.cumsum(ak) / ak.sum()])
    return float(1.0 - 2.0 * (((y[1:] + y[:-1]) / 2.0) * (x[1:] - x[:-1])).sum())


RANK_DIGITS = 12


def rank_key(x):
    """x rounded to RANK_DIGITS significant digits: what a ranking sorts on, so that two figures that differ only in
    the last bits of a float count as equal on every machine."""
    import numpy as np
    x = np.asarray(x, dtype="float64")
    with np.errstate(all="ignore"):
        mag = np.where((x != 0) & np.isfinite(x), 10.0 ** (RANK_DIGITS - 1 - np.floor(np.log10(np.abs(x)))), 1.0)
        return np.where(np.isfinite(x), np.round(x * mag) / mag, x)


def double_lift(model, base, actual, ly, n):
    """Cells ordered by model / baseline prediction and cut into n parts of equal life-years: per part the actual
    cost and the two predictions. Returns [(part, ly, actual, model, baseline)]."""
    import numpy as np
    with np.errstate(all="ignore"):
        ratio = np.where(base > 0, model / base, np.inf)
    o = np.lexsort((np.arange(len(ratio)), rank_key(ratio)))
    mid = (np.cumsum(ly[o]) - ly[o] / 2.0) / ly.sum()
    part = np.minimum((mid * n).astype(int), n - 1)
    return [(k + 1, float(ly[o][part == k].sum()), float(actual[o][part == k].sum()), float(model[o][part == k].sum()),
             float(base[o][part == k].sum())) for k in range(n)]


def _one_way(train, cand):
    """The one-way baseline fitted on train (common rows with ly and total): overall cost per life-year, one
    relativity per level of every candidate factor, and the factor that brings its total back to the actual."""
    base = float(train["total"].sum()) / float(train["ly"].sum())
    rel = {}
    for f in cand:
        g = train.groupby(f, sort=True).agg(ly=("ly", "sum"), total=("total", "sum"))
        rel[f] = {k: (float(r["total"]) / float(r["ly"])) / base for k, r in g.iterrows() if float(r["ly"]) > 0}
    ow = {"base": base, "rel": rel, "balance": 1.0}
    p = float(_one_way_predict(ow, train, cand).sum())
    ow["balance"] = float(train["total"].sum()) / p if p > 0 else 1.0
    return ow


def _one_way_predict(ow, d, cand):
    import numpy as np
    out = d["ly"].to_numpy(dtype="float64") * ow["base"] * ow["balance"]
    for f in cand:
        out = out * d[f].map(ow["rel"][f]).fillna(1.0).to_numpy(dtype="float64")
    return out


def _zc(d, suffix=""):
    z, _cv = bench.credibility(float(d["cnt" + suffix].sum()), float(d["sv_n" + suffix].sum()), float(d["sv_1" + suffix].sum()),
                               float(d["sv_2" + suffix].sum()))
    return round(z, 6)


def fit_segment(e, c, with_bootstrap=True, progress=None):
    """M2 for one market segment. Returns a dict: fit, relativities, coefficients, holdout, levels, lift (row lists),
    cells (the fitted cells of every benefit, one frame) and notes."""
    import numpy as np
    import pandas as pd
    S = _S()
    say = progress or (lambda m: None)
    out = {k: [] for k in ("fit", "relativities", "coefficients", "holdout", "levels", "lift", "notes")}
    out["cells"] = None
    ex, cl, key = master(e, c)
    mn = control.load("thresholds")["model_minimums"]["M2"]
    ly, nc = float(ex["ly"].sum()), int(ex["pool_id"].nunique())
    if ly < mn["life_years"] or nc < mn["cedants"]:
        out["fit"].append({"benefit": ALL, "ly": sig(ly), "cedants": nc,
                           "status": f"not fitted: {ly:,.0f} life-years from {nc} full-use cedant(s); "
                                     f"{mn['life_years']:,} life-years and {mn['cedants']} cedants needed (D-3)"})
        return out
    res = {}
    frames = []
    for b in sorted(cl["benefit"].unique()):
        rows, lost = benefit_rows(ex, cl, key, b)
        r = fit_benefit(rows, b, with_bootstrap, progress)
        out["fit"].append({"benefit": b, "cedants": nc, "claims_without_exposure_row": sig(lost), **r["fit"],
                           "bootstrap_resamples": r.get("bootstrap_valid", 0)})
        for x in r["relativities"]:
            out["relativities"].append({"benefit": b, **x})
        for x in r["coefficients"]:
            out["coefficients"].append({"benefit": b, **x})
        out["notes"] += [f"{b}: {n}" for n in r["notes"]]
        if r["model"] is not None:
            res[b] = r
            n, s, _u = r["model"].predict(r["cells"])
            f = r["cells"].copy()
            f["fitted_visits"] = [sig(float(v)) for v in n]                      # rounded: the same on every machine
            f["fitted_cost"] = [sig(float(v)) for v in n * s * r["model"].balance]
            f.insert(0, "benefit", b)
            frames.append(f)
        say(f"M2 {b}: {r['fit']['status']}")
    if frames:
        out["cells"] = pd.concat(frames, ignore_index=True)
    if not res:
        return out
    # the common rows: every modelled benefit's actual and prediction side by side, so that totals can be judged
    k = [x for x in key if x != S["bootstrap"]["unit"]]
    cand = list(S["factors"]["candidates"])
    T = ex.groupby(k, sort=True, as_index=False)["ly"].sum()
    for b in res:
        a = cl[cl["benefit"] == b].groupby(k, sort=True, as_index=False)[VALS].sum()
        a = a.rename(columns={v: f"{v}|{b}" for v in VALS})
        T = T.merge(a, on=k, how="left")
    T = T.fillna({c_: 0.0 for c_ in T.columns if "|" in c_})
    T["total"] = sum(T[f"capped|{b}"] for b in res)
    for v in ("cnt", "sv_n", "sv_1", "sv_2"):
        T[v + "|all"] = sum(T[f"{v}|{b}"] for b in res)

    def predict(models, d, new_cedant=False):
        """Total predicted capped cost of the modelled benefits on common rows d, and per benefit."""
        tot, per = np.zeros(len(d)), {}
        for b, m in models.items():
            pop = S["population"].get(b)
            inpop = (d[pop["column"]] == pop["equals"]).to_numpy() if isinstance(pop, dict) else np.ones(len(d), dtype=bool)
            x = d.copy()
            for f in candidates(b):
                x[f] = x[f].map(res[b]["thin"][f]).fillna(x[f])
            per[b] = np.where(inpop, m.cost(x, new_cedant), 0.0)
            tot += per[b]
        return tot, per

    def refit(keep):
        """The fitted structures estimated again on the cells that pass keep(cells)."""
        ms = {}
        for b, r in res.items():
            cells = r["cells"][keep(r["cells"])]
            m = Model(r["model"].struct).fit(cells)
            if not m.ok:
                return None, f"{b}: {m.reason}"
            n, s, _u = m.predict(cells)
            raw = float((n * s).sum())
            m.balance = float(cells["capped"].sum()) / raw if raw > 0 else 1.0
            ms[b] = m
        return ms, ""

    years = sorted(int(x) for x in T["uwy"].unique())
    if len(years) < 2:
        out["holdout"].append({"kind": "out_of_time", "subject": str(years[-1]), "benefit": ALL, "note": "not run: one UW year only"})
    else:
        E = years[-1]
        ms, why = refit(lambda cdf: cdf["uwy"] < E)
        if ms is None:
            out["holdout"].append({"kind": "out_of_time", "subject": str(E), "benefit": ALL, "note": f"not run: {why}"})
        else:
            tr, te = T[T["uwy"] < E], T[T["uwy"] == E].reset_index(drop=True)
            tot, per = predict(ms, te)
            ow = _one_way(tr, cand)
            p_ow = _one_way_predict(ow, te, cand)
            p_pool = te["ly"].to_numpy(dtype="float64") * float(tr["total"].sum()) / float(tr["ly"].sum())
            act, lyv = te["total"].to_numpy(dtype="float64"), te["ly"].to_numpy(dtype="float64")
            out["holdout"].append({"kind": "out_of_time", "subject": str(E), "benefit": ALL, "ly": sig(float(lyv.sum())),
                                   "actual": sig(float(act.sum())), "expected": sig(float(tot.sum())),
                                   "expected_one_way": sig(float(p_ow.sum())), "expected_pool": sig(float(p_pool.sum())),
                                   "z": _zc(te, "|all"), "note": ""})
            for b in res:
                out["holdout"].append({"kind": "out_of_time", "subject": str(E), "benefit": b, "ly": sig(float(lyv.sum())),
                                       "actual": sig(float(te[f"capped|{b}"].sum())), "expected": sig(float(per[b].sum())),
                                       "z": _zc(te, f"|{b}"), "note": ""})
            te = te.assign(_p=tot)
            for f in cand:
                for lv, g in te.groupby(f, sort=True):
                    out["levels"].append({"factor": f, "level": lv, "ly": sig(float(g["ly"].sum())),
                                          "actual": sig(float(g["total"].sum())), "expected": sig(float(g["_p"].sum())),
                                          "z": _zc(g, "|all")})
            if float(act.sum()) > 0:
                # spec G5.4, same cedants a year on: the model as fitted (cedant term kept; the one-way tables carry the
                # cedants' level through their mix). Both predictions are scaled to the holdout's actual total: the
                # table judges the ranking, the level is G5.1's
                _lift(out, OOT, tot, p_ow, act, lyv, tot * float(act.sum()) / float(tot.sum()),
                      p_ow * float(act.sum()) / float(p_ow.sum()), S["acceptance"]["G5.4"]["tenths"])
    seen = {k_: [] for k_ in ("ly", "act", "model", "one_way", "model_scaled", "one_way_scaled")}
    for p in sorted(T["pool_id"].unique()):
        ms, why = refit(lambda cdf: cdf["pool_id"] != p)
        row = {"kind": "out_of_cedant", "subject": p, "benefit": ALL}
        if ms is None:
            out["holdout"].append({**row, "note": f"not scored: {why}"})
            continue
        rest, own = T[T["pool_id"] != p], T[T["pool_id"] == p].reset_index(drop=True)
        tot, _per = predict(ms, own, new_cedant=True)
        ow = _one_way(rest, cand)
        p_ow = _one_way_predict(ow, own, cand)
        act = own["total"].to_numpy(dtype="float64")
        if float(act.sum()) > 0 and float(tot.sum()) > 0 and float(p_ow.sum()) > 0:
            for k_, v_ in (("ly", own["ly"].to_numpy(dtype="float64")), ("act", act), ("model", tot), ("one_way", p_ow),
                           ("model_scaled", tot * float(act.sum()) / float(tot.sum())),
                           ("one_way_scaled", p_ow * float(act.sum()) / float(p_ow.sum()))):
                seen[k_].append(v_)
        out["holdout"].append({**row, "ly": sig(float(own["ly"].sum())), "actual": sig(float(own["total"].sum())),
                               "expected": sig(float(tot.sum())),
                               "expected_one_way": sig(float(p_ow.sum())),
                               "expected_pool": sig(float(own["ly"].sum()) * float(rest["total"].sum()) / float(rest["ly"].sum())),
                               "z": _zc(own, "|all"), "note": ""})
        say(f"M2 out-of-cedant: {p} done")
    if seen["ly"]:
        # spec G5.4, a cedant neither has seen: the model as it is applied (cedant term at its mean) against one-way
        # tables built without that cedant, all cedants left out taken together. Gini on the predictions as they are;
        # the double-lift table with each cedant's two predictions scaled to that cedant's actual total
        z = {k_: np.concatenate(v_) for k_, v_ in seen.items()}
        _lift(out, OOC, z["model"], z["one_way"], z["act"], z["ly"], z["model_scaled"], z["one_way_scaled"],
              S["acceptance"]["G5.4"]["tenths"])
    return out


OOT, OOC = "out_of_time", "out_of_cedant"


def _lift(out, holdout, model, one_way, actual, ly, model_scaled, one_way_scaled, tenths):
    """Gini and the double-lift table of one holdout, appended to out['lift']."""
    import numpy as np
    gd = spec()["common"]["gini_decimals"]      # the tenth digit of a Gini turns on near-ties and on the machine (laptop run 10)
    with np.errstate(all="ignore"):
        out["lift"].append({"holdout": holdout, "measure": "gini", "part": 0, "model": round(gini(model / ly, actual, ly), gd),
                            "one_way": round(gini(one_way / ly, actual, ly), gd)})
    for part, l_, a_, m_, b_ in double_lift(model_scaled, one_way_scaled, actual, ly, tenths):
        out["lift"].append({"holdout": holdout, "measure": "double_lift", "part": part, "ly": sig(l_), "actual": sig(a_),
                            "model": sig(m_), "one_way": sig(b_)})

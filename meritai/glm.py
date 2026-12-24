"""The two generalised linear models every model of Stream 4 rests on, fitted with pinned statsmodels (D-8):
frequency (Poisson, log link, life-years as exposure) and severity (Gamma, log link, weighted by visits).

A Design turns cells into a matrix of main effects: per factor its levels with the base level left out, then any
numeric columns. The same Design is used to fit and to predict, so a prediction never meets a column the fit did not
have; a level the fit did not see takes the base level's value and is counted."""
import math
import warnings
from dataclasses import dataclass, field

from . import control


def sig(x, digits=10):
    """A float rounded to significant digits (the same on every machine)."""
    if x is None or not math.isfinite(x):
        return None
    return float(f"{x:.{digits}g}")


class Design:
    def __init__(self, levels, numeric=()):
        self.levels = {f: list(v) for f, v in levels.items()}      # factor -> [base, other levels ...] in a fixed order
        self.numeric = list(numeric)
        self.names = ["const"] + [f"{f}={v}" for f, lv in self.levels.items() for v in lv[1:]] + self.numeric

    @classmethod
    def of(cls, d, factors, numeric=(), weight="ly", live="cnt"):
        """Levels as found in d; the base level is the one with the most weight among the levels that have visits (all
        levels when none has, or d has no such column), ties by name. models.json common.estimator.no_visits: a level
        with no visit is never the one the others are measured against."""
        lv = {}
        for f in factors:
            s = d[f].astype(str)
            w = d.groupby(s, sort=True)[weight].sum()
            names = sorted(w.index, key=lambda k: (-float(w[k]), k))
            if live in d.columns:
                n = d.groupby(s, sort=True)[live].sum()
                with_visits = [k for k in names if float(n[k]) > 0]
                names = with_visits[:1] + [k for k in names if k not in with_visits[:1]]
            lv[f] = [names[0]] + sorted(names[1:])
        return cls(lv, numeric)

    def matrix(self, d):
        """(X, life-years or rows on a level the design does not hold)."""
        import numpy as np
        cols = [np.ones(len(d))]
        unseen = np.zeros(len(d), dtype=bool)
        for f, lv in self.levels.items():
            s = d[f].astype(str).to_numpy()
            for v in lv[1:]:
                cols.append((s == v).astype("float64"))
            unseen |= ~np.isin(s, lv)
        for c in self.numeric:
            cols.append(d[c].to_numpy(dtype="float64"))
        return np.column_stack(cols), unseen

    def index(self, factor, level):
        return self.names.index(f"{factor}={level}")


def independent(X, tol=1e-9):
    """Indices of the columns of X that are not a combination of the columns before them (a level with no row,
    two attributes that always go together). Worked on X'X, column by column."""
    import numpy as np
    G = X.T @ X
    keep = []
    for j in range(G.shape[0]):
        g = float(G[j, j])
        if g <= 0:
            continue
        if keep:
            y = np.linalg.solve(np.linalg.cholesky(G[np.ix_(keep, keep)]), G[keep, j])
            r2 = g - float(y @ y)
        else:
            r2 = g
        if r2 > tol * g:
            keep.append(j)
    return keep


def no_visit_levels(design, d, cnt):
    """({factor: [its levels that have rows and no visit at all]}, the rows on such a level). models.json
    common.estimator.no_visits: for such a level the frequency model has no finite solution (the best fit is a rate of
    nil), so its rows are left out of the fit and the level is written as nil afterwards (_nil)."""
    import numpy as np
    found, rows = {}, np.zeros(len(d), dtype=bool)
    for f, lv in design.levels.items():
        s = d[f].astype(str).to_numpy()
        for v in lv:
            r = s == v
            if r.any() and float(cnt[r].sum()) <= 0:
                found.setdefault(f, []).append(v)
                rows |= r
    return found, rows


def _nil(design, found):
    """What is added to the solution of the fit without the no-visit rows, so that every such level reads as nil and
    no other row changes: minus the shift on the level's own column; for a base level, minus the shift on the constant
    and plus the shift on every other level of the factor that has visits. Design.of never makes a level without
    visits the base, so the base case arises only where a design is kept for other cells (a bootstrap resample)."""
    import numpy as np
    shift = float(control.load("models")["common"]["estimator"]["no_visits"]["log_shift"])
    delta = np.zeros(len(design.names))
    for f, vs in found.items():
        lv = design.levels[f]
        if lv[0] in vs:
            delta[0] -= shift
            for v in lv[1:]:
                if v not in vs:
                    delta[design.index(f, v)] += shift
        else:
            for v in vs:
                delta[design.index(f, v)] -= shift
    return delta


@dataclass
class Part:
    params: object            # full length; 0 where a column was left out as dependent
    cov: object               # full size; 0 rows and columns likewise
    kept: list
    scale: float
    converged: bool
    deviance: float = None
    shift: object = None      # frequency only: what _nil added for levels with no visit (None when there is none)

    @property
    def nil(self):
        """Columns that carry a no-visit shift: their value is set by the rule, not estimated."""
        return set() if self.shift is None else {j for j, x in enumerate(self.shift) if x != 0 and j != 0}

    def unshifted(self):
        """The solution of the fit itself, without the no-visit shift (the place to start another fit from)."""
        return self.params if self.shift is None else self.params - self.shift

    def se(self, j):
        return math.sqrt(max(float(self.cov[j, j]), 0.0))


@dataclass
class Fit:
    design: Design
    frequency: Part
    severity: Part
    reason: str = ""          # why there is no fit ('' when there is one)
    notes: list = field(default_factory=list)

    @property
    def ok(self):
        return not self.reason


def _part(res, kept, p):
    import numpy as np
    b = np.zeros(p)
    cov = np.zeros((p, p))
    b[kept] = np.asarray(res.params, dtype="float64")
    cov[np.ix_(kept, kept)] = np.asarray(res.cov_params(), dtype="float64")
    return Part(b, cov, list(kept), float(res.scale), bool(res.converged), float(res.deviance))


def irls(X, y, w, offset, family, quasi=True, start=None, maxiter=None, tol=None, polish=False):
    """Log-link GLM by iteratively reweighted least squares on the normal equations (in-house: used for the many
    refits of the holdouts and the bootstrap, and to start statsmodels close to the answer; tests/test_models.py holds
    it to statsmodels' result). family 'poisson': y counts, offset log(exposure), w = 1. family 'gamma': y mean cost
    per visit, w = visits. Returns (params, covariance, scale, converged, deviance).
    polish: once the deviance has settled, go on until the estimates themselves stand still (models.json
    common.estimator.polish), so that where the steps stop does not depend on the last digit of a deviance.
    A fit whose deviance has settled while an estimate still moves by more than common.estimator.wandering is not
    converged: that estimate is on its way to minus infinity."""
    import numpy as np
    est = control.load("models")["common"]["estimator"]
    maxiter = est["max_iterations"] if maxiter is None else maxiter
    tol = est["tolerance"] if tol is None else tol
    n, p = X.shape
    if start is None:
        b = np.zeros(p)
        with np.errstate(all="ignore"):
            b[0] = math.log(max(float((w * y).sum()), 1e-300) / float((w * np.exp(offset)).sum()))
    else:
        b = np.asarray(start, dtype="float64").copy()
    dev_old, conv, dev, step = None, False, None, 0.0
    for _ in range(maxiter):
        eta = X @ b + offset
        mu = np.exp(eta)
        W = w * mu if family == "poisson" else w
        z = (eta - offset) + (y - mu) / mu
        A = (X * W[:, None]).T @ X
        was = b
        b = np.linalg.solve(A, X.T @ (W * z))
        step = float(np.abs(b - was).max())
        mu = np.exp(X @ b + offset)
        dev = poisson_deviance(y, mu) if family == "poisson" else gamma_deviance(y, mu, w)
        if not math.isfinite(dev):
            return b, None, None, False, dev
        if dev_old is not None and abs(dev - dev_old) <= tol * (abs(dev) + 0.1):
            conv = True
            break
        dev_old = dev
    if conv and not step <= est["wandering"]["last_step_above"]:
        # the deviance has settled and an estimate is still on the move: the data do not hold it (a combination of
        # levels with life-years and no visit, which no single level shows). models.json common.estimator.wandering
        conv = False
    if conv and polish:
        P, last = est["polish"], None
        for _ in range(P["max_steps"]):
            eta = X @ b + offset
            mu = np.exp(eta)
            W = w * mu if family == "poisson" else w
            new = np.linalg.solve((X * W[:, None]).T @ X, X.T @ (W * ((eta - offset) + (y - mu) / mu)))
            if not all(math.isfinite(float(v)) for v in new):
                break
            move = float(np.abs(new - b).max())
            if last is not None and move >= last:      # no longer closing in: the rest is rounding
                break
            b, last = new, move
            if move <= P["param_tolerance"]:
                break
        mu = np.exp(X @ b + offset)
        dev = poisson_deviance(y, mu) if family == "poisson" else gamma_deviance(y, mu, w)
    W = w * mu if family == "poisson" else w
    A = (X * W[:, None]).T @ X
    pearson = float((w * (y - mu) ** 2 / (mu if family == "poisson" else mu * mu)).sum())
    scale = pearson / max(n - p, 1) if (quasi or family == "gamma") else 1.0
    return b, np.linalg.inv(A) * scale, scale, conv, dev


def _own(X, kept, y, w, offset, family, quasi, start, polish=False):
    import numpy as np
    b, cov, scale, conv, dev = irls(X[:, kept], y, w, offset, family, quasi, None if start is None else start[kept], polish=polish)
    p = X.shape[1]
    bb, cc = np.zeros(p), np.zeros((p, p))
    bb[kept] = b
    if cov is not None:
        cc[np.ix_(kept, kept)] = cov
    return Part(bb, cc, list(kept), float(scale) if scale is not None else float("nan"), bool(conv),
                float(dev) if dev is not None else float("nan"))


def fit(design, d, quasi=True, amount="amount", start=None, which=("frequency", "severity"), reported=True):
    """Fit both models on cells d (columns of the design, ly, cnt and the amount column). Returns a Fit; a model that
    cannot be fitted is reported with its reason, never guessed.
    reported=True: the estimates, their covariance, the scale and the convergence flag are statsmodels' (D-8), started
    from the in-house solution, which is first taken to where its estimates stand still. The two must agree within
    models.json common.estimator.agreement, or the model counts as not fitted.
    reported=False (a refit inside a holdout or the bootstrap): the in-house solution alone.
    A level with life-years and no visit at all is left out of the frequency fit and written as nil (no_visit_levels)."""
    import numpy as np
    X, _ = design.matrix(d)
    ly, cnt, amt = (d[c].to_numpy(dtype="float64") for c in ("ly", "cnt", amount))
    pos = cnt > 0
    p = X.shape[1]
    if cnt.sum() <= 0 or pos.sum() <= p:
        return Fit(design, None, None, "too few cells with claims")
    if "severity" in which and bool((amt[pos] <= 0).any()):
        # models.json common.non_positive_cost: the plan is silent, so the cost model is not fitted and says why
        return Fit(design, None, None, control.load("models")["common"]["non_positive_cost"]["reason"])
    parts = {"frequency": None, "severity": None}
    notes = []
    est = control.load("models")["common"]["estimator"]
    found, gone = no_visit_levels(design, d, cnt) if "frequency" in which else ({}, None)
    try:
        with warnings.catch_warnings(), np.errstate(all="ignore"):
            warnings.simplefilter("ignore")
            jobs = []
            if "frequency" in which:
                Xf, cf, lf = (X[~gone], cnt[~gone], ly[~gone]) if found else (X, cnt, ly)
                jobs.append(("frequency", Xf, independent(Xf), cf, np.ones(len(cf)), np.log(lf), "poisson"))
            if "severity" in which:
                Xp = X[pos]
                jobs.append(("severity", Xp, independent(Xp), amt[pos] / cnt[pos], cnt[pos], np.zeros(int(pos.sum())), "gamma"))
            for name, Xj, kept, y, w, off, fam in jobs:
                st = None if start is None else getattr(start, name).unshifted()
                own = _own(Xj, kept, y, w, off, fam, quasi, st, polish=reported)
                parts[name] = own
                if reported and own.converged:
                    import statsmodels.api as sm
                    if fam == "poisson":
                        res = sm.GLM(y, Xj[:, kept], family=sm.families.Poisson(), offset=off).fit(
                            scale="X2" if quasi else None, start_params=own.params[kept])
                    else:
                        res = sm.GLM(y, Xj[:, kept], family=sm.families.Gamma(link=sm.families.links.Log()),
                                     var_weights=w).fit(scale="X2", start_params=own.params[kept])
                    parts[name] = _part(res, kept, p)
                    tol = est["agreement"]["tolerance"]
                    if not float(np.abs(parts[name].params - own.params).max()) <= tol:
                        return Fit(design, None, None, f"the {name} model is not pinned down by the data: statsmodels and the "
                                                       f"in-house solution differ by more than {tol:g}")
                    notes.append(f"{name}: statsmodels and the in-house solution agree within {tol:g}")
            if found and parts["frequency"] is not None:
                q = parts["frequency"]
                q.shift = _nil(design, found)
                q.params = q.params + q.shift
                notes.append("frequency: life-years and no visit at all on " + ", ".join(
                    f"{f}={v}" for f, vs in found.items() for v in vs) + ": taken as nil")
    except Exception as e:
        return Fit(design, None, None, f"the model could not be fitted ({type(e).__name__})")
    for k in which:
        q = parts[k]
        if not q.converged or not all(math.isfinite(float(x)) for x in q.params):
            return Fit(design, parts["frequency"], parts["severity"], f"the {k} model did not converge")
    return Fit(design, parts["frequency"], parts["severity"], notes=notes)


def predict(f, d, set_numeric=None):
    """(expected visits, expected cost per visit, rows on a level the fit did not see) for cells d.
    set_numeric: {numeric column: value} to predict at instead of the cell's own (a frozen time, for a baseline)."""
    import numpy as np
    if set_numeric:
        d = d.copy()
        for k, v in set_numeric.items():
            d[k] = v
    X, unseen = f.design.matrix(d)
    ly = d["ly"].to_numpy(dtype="float64")
    return ly * np.exp(X @ f.frequency.params), np.exp(X @ f.severity.params), unseen


def poisson_deviance(y, mu):
    import numpy as np
    with np.errstate(all="ignore"):
        t = np.where(y > 0, y * np.log(y / mu), 0.0)
    return float(2.0 * (t - (y - mu)).sum())


def gamma_deviance(y, mu, w):
    """Weighted Gamma deviance of observed means y (weights w = visits) against mu, on the rows with visits."""
    import numpy as np
    ok = w > 0
    with np.errstate(all="ignore"):
        return float(2.0 * (w[ok] * ((y[ok] - mu[ok]) / mu[ok] - np.log(y[ok] / mu[ok]))).sum())

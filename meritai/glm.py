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
    def of(cls, d, factors, numeric=(), weight="ly"):
        """Levels as found in d; the base level is the one with the most weight, ties by name."""
        lv = {}
        for f in factors:
            w = d.groupby(d[f].astype(str), sort=True)[weight].sum()
            names = sorted(w.index, key=lambda k: (-float(w[k]), k))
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


@dataclass
class Part:
    params: object            # full length; 0 where a column was left out as dependent
    cov: object               # full size; 0 rows and columns likewise
    kept: list
    scale: float
    converged: bool
    deviance: float = None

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


def irls(X, y, w, offset, family, quasi=True, start=None, maxiter=None, tol=None):
    """Log-link GLM by iteratively reweighted least squares on the normal equations (in-house: used for the many
    refits of the holdouts and the bootstrap, and to start statsmodels close to the answer; tests/test_models.py holds
    it to statsmodels' result). family 'poisson': y counts, offset log(exposure), w = 1. family 'gamma': y mean cost
    per visit, w = visits. Returns (params, covariance, scale, converged, deviance)."""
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
    dev_old, conv, dev = None, False, None
    for _ in range(maxiter):
        eta = X @ b + offset
        mu = np.exp(eta)
        W = w * mu if family == "poisson" else w
        z = (eta - offset) + (y - mu) / mu
        A = (X * W[:, None]).T @ X
        b = np.linalg.solve(A, X.T @ (W * z))
        mu = np.exp(X @ b + offset)
        dev = poisson_deviance(y, mu) if family == "poisson" else gamma_deviance(y, mu, w)
        if not math.isfinite(dev):
            return b, None, None, False, dev
        if dev_old is not None and abs(dev - dev_old) <= tol * (abs(dev) + 0.1):
            conv = True
            break
        dev_old = dev
    W = w * mu if family == "poisson" else w
    A = (X * W[:, None]).T @ X
    pearson = float((w * (y - mu) ** 2 / (mu if family == "poisson" else mu * mu)).sum())
    scale = pearson / max(n - p, 1) if (quasi or family == "gamma") else 1.0
    return b, np.linalg.inv(A) * scale, scale, conv, dev


def _own(X, kept, y, w, offset, family, quasi, start):
    import numpy as np
    b, cov, scale, conv, dev = irls(X[:, kept], y, w, offset, family, quasi, None if start is None else start[kept])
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
    from the in-house solution so that it settles in a step or two; the largest gap between the two is noted.
    reported=False (a refit inside a holdout or the bootstrap): the in-house solution alone."""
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
    try:
        with warnings.catch_warnings(), np.errstate(all="ignore"):
            warnings.simplefilter("ignore")
            jobs = []
            if "frequency" in which:
                jobs.append(("frequency", X, independent(X), cnt, np.ones(len(cnt)), np.log(ly), "poisson"))
            if "severity" in which:
                Xp = X[pos]
                jobs.append(("severity", Xp, independent(Xp), amt[pos] / cnt[pos], cnt[pos], np.zeros(int(pos.sum())), "gamma"))
            for name, Xj, kept, y, w, off, fam in jobs:
                st = None if start is None else getattr(start, name).params
                own = _own(Xj, kept, y, w, off, fam, quasi, st)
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
                    notes.append(f"{name}: largest gap between statsmodels and the in-house solution "
                                 f"{float(np.abs(parts[name].params - own.params).max()):.3g}")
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

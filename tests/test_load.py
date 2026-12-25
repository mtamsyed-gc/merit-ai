"""P6: the large-loss load of the client prediction (SPEC Stream 6 step 6; spec client large_loss). A pool whose claim
lines name the claimant, the client's prior with M1, M2, M3 and M5 on it, and the load read from the released M5:
its figure, its text, and gate G6 with fail-on-purpose cases of its own (the other cases of G6 are in
test_gate_cases.py, on a pool without M5). Synthetic data only; the specs are signed in memory for the test."""
import csv
import json
import shutil

import pandas as pd
from helpers import done, ok, sign_flags, tmpdir

from meritai import client, control, export, gates, m5, modeldemo, models, pack
from meritai.glm import sig
import meritai.checks  # noqa: F401

MD = control.load("models")
import helpers as _helpers  # noqa: E402
SIGNED_IN_FILE = _helpers.draft_specs()     # the suite starts from drafts, whatever the control file holds
S = MD["client"]
LL = S["large_loss"]
OWNER, REVIEWER = control.load("gates")["gates"]["G4"]["signer"], control.load("gates")["gates"]["G5"]["signer"]
CAP = float(control.load("thresholds")["large_claim"]["provisional_threshold_aed"])
POOL = tmpdir("meritai_load_") / "pool"
SID, _t = modeldemo.build(POOL, life_years=600000, policyholders=60, large=True)
for _m in models.BUILT:
    MD[_m]["signed_by"], MD[_m]["signed_on"] = "Owner One", "2026-12-24"
CLI = "P003"
PRIOR = modeldemo.leave_out(POOL, SID, CLI)
SO = POOL / "signoffs.json"
KW = dict(prepared_by="Actuary One", as_of="2027-01-15", when="2027-01-15T00:00:00Z")


def fit(m, release=True):
    mm, out, runs = models.build_gated(POOL, m, PRIOR, fitted_by="Fitter One", owner="Owner One", risk_rating="Medium",
                                       next_review="2027-04-30", with_bootstrap=m != "M2")
    sign_flags([runs[0]], SO, OWNER, "Owner One")
    so = sign_flags([runs[1]], SO, REVIEWER, "Reviewer Two")
    mm, out, runs = models.review(POOL, m, "Reviewer Two", PRIOR, so, date="2026-12-25")
    so = sign_flags([runs[1]], SO, REVIEWER, "Reviewer Two")
    so = sign_flags([runs[0]], SO, OWNER, "Owner One")
    if release:
        models.release(POOL, m, PRIOR, so, released="2026-12-26T00:00:00Z")
    return mm, out, so


def rows(d):
    with open(d / "prediction.csv", newline="", encoding="utf-8") as f:
        return [r for r in csv.DictReader(f) if r["status"] == "predicted"]


def g6(run):
    return {x.check_id: x for x in run.results}


for _m in models.MODELS:
    fit(_m)

# ---- no M5 on the prior snapshot: the load is nil and every output says why
man0, d0, run0 = client.predict(POOL, CLI, PRIOR, SID, scenario="no_m5", **KW)
r0 = rows(d0)
md0 = (d0 / "prediction.md").read_text(encoding="utf-8")
ok(len(r0) >= 1 and all(float(r["large_loss_load"]) == 0.0 and r["large_loss_per_ly"] == "" and r["large_loss_why"] == "none" for r in r0)
   and "M5" not in man0["models"] and man0["large_loss"] == {"model": None, "why": "none"}
   and man0["not_included"]["large_loss"] == LL["texts"]["not_included"]
   and all(LL["texts"]["none"].format(seg=f"{r['market']} / {r['segment']}", model="M5") in md0 for r in r0)
   and g6(run0)["G6.5"].status == "PASS" and "no M5 is released on the prior snapshot (not fitted)" in g6(run0)["G6.5"].message,
   "no M5 on the prior snapshot: the load is 0, the result, each row and the manifest say so, and G6.5 agrees")
ok(all(S["texts"]["result"].format(seg=f"{r['market']} / {r['segment']}", start=r["target_from"], result=client._money(r["result"]),
                                   lo=client._money(r["result_lo"]), hi=client._money(r["result_hi"])) in md0 for r in r0)
   and "expected capped cost" in md0 and "the cost above the large-claim cap is not in it" in md0,
   "without a load the headline calls the result a capped cost and says the cost above the cap is not in it")

# ---- M5 fitted on the prior snapshot and not released: still not read
mm5, out5, so5 = fit("M5", release=False)
man1, d1, run1 = client.predict(POOL, CLI, PRIOR, SID, scenario="m5_not_released", **KW)
ok(all(float(r["large_loss_load"]) == 0.0 and r["large_loss_why"] == "not_released" for r in rows(d1)) and man1["large_loss"]["why"] == "not_released"
   and "fitted on the prior snapshot and not released" in (d1 / "prediction.md").read_text(encoding="utf-8")
   and g6(run1)["G6.5"].status == "PASS" and g6(run1)["G6.2"].status == "PASS"
   and "fitted and not released" in g6(run1)["G6.5"].message,
   "an M5 that is fitted and not released is not read: the load is 0 and the result says the model is not released")
old = gates.REGISTRY["G6.5"]({"pool_dir": POOL, "pool_id": CLI, "prediction_dir": d0})
ok(old.status == "STOP" and "another reason for a load of 0" in old.message,
   f"a prediction that says M5 is not fitted, once M5 is fitted and not released, gives a reason that no longer holds: G6.5 stops "
   f"(got {old.status}: {old.message[:110]})")

# ---- M5 released: the load is its cost above the cap per life-year on the client's life-years
models.release(POOL, "M5", PRIOR, so5, released="2026-12-26T00:00:00Z")
stale = gates.REGISTRY["G6.5"]({"pool_dir": POOL, "pool_id": CLI, "prediction_dir": d1})
ok(stale.status == "STOP" and "did not read it" in stale.message,
   "a prediction made before M5 was released no longer passes G6.5: it is to be run again")
man, d, run = client.predict(POOL, CLI, PRIOR, SID, **KW)
R = rows(d)
ret = {(r["market"], r["segment"]): r for r in models._read(out5, "m5_retentions") if float(r["retention"]) == CAP}
md = (d / "prediction.md").read_text(encoding="utf-8")
c6 = g6(run)
ok(len(R) >= 1 and all((r["market"], r["segment"]) in ret for r in R)
   and all(float(r["large_loss_per_ly"]) == float(ret[(r["market"], r["segment"])]["cost_per_ly"]) for r in R)
   and all(float(r["large_loss_load"]) == sig(float(r["large_loss_per_ly"]) * float(r["window_ly"])) > 0 and r["large_loss_why"] == "" for r in R)
   and all(float(r["result"]) == float(r["pool_expectation"]) * float(r["client_adjustment"]) + float(r["large_loss_load"]) for r in R),
   f"M5 released on the prior: load = M5's cost above the cap per life-year x the window's life-years "
   f"({float(R[0]['large_loss_per_ly']):,.2f} x {float(R[0]['window_ly']):,.0f} = {float(R[0]['large_loss_load']):,.0f}), and it is in the result")
b0 = {(r["market"], r["segment"]): r for r in r0}
ok(all(float(r["pool_expectation"]) == float(b0[(r["market"], r["segment"])]["pool_expectation"])
       and float(r["client_adjustment"]) == float(b0[(r["market"], r["segment"])]["client_adjustment"])
       and abs(float(r["result"]) - float(b0[(r["market"], r["segment"])]["result"]) - float(r["large_loss_load"])) < 1e-6 * float(r["result"])
       and abs((float(r["result_hi"]) - float(r["result_lo"])) - (float(b0[(r["market"], r["segment"])]["result_hi"])
                                                                  - float(b0[(r["market"], r["segment"])]["result_lo"]))) < 1e-6 * float(r["result"])
       for r in R),
   "the load is added as it is: pool expectation, client adjustment and the width of the range are those of the run without it")
ok(all(abs(float(r[k]) - float(b0[(r["market"], r["segment"])][k]) - float(r["large_loss_load"])) < 1e-6 * float(r["result"])
       for r in R for k in ("result_lo", "result_hi"))
   and all(r["projected_lr"] != "" and abs(float(r["projected_lr"]) - float(r["result"]) / float(r["projected_premium"])) < 1e-6
           and float(r["projected_lr"]) > float(b0[(r["market"], r["segment"])]["projected_lr"]) for r in R),
   "the low and the high end each move by the load, and the loss ratio is the result with the load over the projected premium")
ok(all(S["texts"]["result_with_load"].format(seg=f"{r['market']} / {r['segment']}", start=r["target_from"], result=client._money(r["result"]),
                                             lo=client._money(r["result_lo"]), hi=client._money(r["result_hi"])) in md for r in R)
   and "expected capped cost" not in md and "large-loss load for the cost above the large-claim cap included" in md,
   "with the load in it the headline no longer calls the result a capped cost")
PKT = control.load("pack")["prediction"]
ok("capped" not in [x for x in PKT["rows"] if x[0] == "result"][0][1] and "capped" not in PKT["narrative_with_load"]
   and "capped" in PKT["narrative"] and "no released" not in PKT["not_included"]["large_loss"].split(":")[0]
   and "holds no figure for that segment" in PKT["not_included"]["large_loss"],
   "the pack's words: the figure is not labelled capped, the sentence with a load does not call it capped, and the note on a nil load "
   "covers a released model that holds no figure for the segment")
ok(man["models"]["M5"]["model_version"] == mm5["model_version"] and man["large_loss"] == {"model": mm5["model_version"], "why": ""}
   and "large_loss" not in man["not_included"] and LL["rule"] in md and mm5["model_version"] in md
   and all(client.large_loss_line(r, man) in md and "per life-year above the large-claim cap of" in client.large_loss_line(r, man)
           and "(provisional, D-7)" in client.large_loss_line(r, man) for r in R)
   and "all benefit groups together" in LL["rule"] and "list of policyholders carries no load" in LL["rule"],
   "the manifest names the M5 it read, and the result prints the load with its source, the cap as provisional and the rule (all "
   "benefit groups; no load in the list of policyholders)")
ok(all(c6[k].status == "PASS" for k in ("G6.1", "G6.2", "G6.3", "G6.5", "G6.7", "G6.8")) and mm5["model_version"] in c6["G6.2"].message
   and mm5["model_version"] in c6["G6.5"].message and "those of the base tables" in c6["G6.5"].message
   and "life-years behind M5's cost above the cap" in c6["G6.7"].message,
   f"gate G6 with the load: M5 is held to release and review date like the other models (G6.2), and G6.5 works the load out again "
   f"(got { {k: v.status for k, v in c6.items()} })")


# ---- fail on purpose (each on a copy of the prediction, or with the pool changed and put back)
def _ct(fn):
    def change(x):
        f = x / "prediction.csv"
        fn_ = pd.read_csv(f, dtype=str, keep_default_na=False)
        fn(fn_)
        fn_.to_csv(f, index=False, lineterminator="\n")
    return change


def _cman(fn):
    def change(x):
        m = json.loads((x / client.MANIFEST).read_text(encoding="utf-8"))
        fn(m)
        (x / client.MANIFEST).write_text(json.dumps(m, indent=1, sort_keys=True) + "\n", encoding="utf-8", newline="\n")
    return change


def _cmd(fn):
    def change(x):
        f = x / "prediction.md"
        f.write_text(fn(f.read_text(encoding="utf-8")), encoding="utf-8", newline="\n")
        _cman(lambda m: m["files"].update({"prediction.md": export.sha256_file(f)}))(x)
    return change


def _both(x):
    """The load doubled and carried into the result, so that the decomposition still adds up."""
    p = x["status"] == "predicted"
    load = x.loc[p, "large_loss_load"].astype(float)
    x.loc[p, "result"] = [repr(float(a) * float(b) + 2 * float(c)) for a, b, c in
                          zip(x.loc[p, "pool_expectation"], x.loc[p, "client_adjustment"], load)]
    x.loc[p, "large_loss_load"] = [repr(2 * float(c)) for c in load]


def _per(x):
    p = x["status"] == "predicted"
    x.loc[p, "large_loss_per_ly"] = [repr(float(v) * 1.5) for v in x.loc[p, "large_loss_per_ly"]]


def _inventory(status):
    """M5's row of the inventory set to another status; returns the undo."""
    f = POOL / "models" / "inventory.csv"
    keep = f.read_bytes()
    inv = pd.read_csv(f, dtype=str, keep_default_na=False)
    hit = (inv["model"] == "M5") & (inv["snapshot_id"] == PRIOR)
    assert hit.any()
    inv.loc[hit, "status"] = status
    inv.to_csv(f, index=False, lineterminator="\n")
    return lambda: f.write_bytes(keep)


def _m5_table():
    """One figure of M5's retention table changed after the release; returns the undo."""
    f = out5 / "m5_retentions.csv"
    keep = f.read_bytes()
    t = pd.read_csv(f, dtype=str, keep_default_na=False)
    t["cost_per_ly"] = [repr(float(v) * 1.1) for v in t["cost_per_ly"]]
    t.to_csv(f, index=False, lineterminator="\n")
    return lambda: f.write_bytes(keep)


def _window(x):
    """The window's life-years doubled, and the load and the result with them, so that every sum still holds."""
    p = x["status"] == "predicted"
    x.loc[p, "window_ly"] = [repr(2 * float(v)) for v in x.loc[p, "window_ly"]]
    _both(x)


def _review_date(date):
    """M5's next review date in the inventory set to another day (the other models keep theirs); returns the undo."""
    f = POOL / "models" / "inventory.csv"
    keep = f.read_bytes()
    inv = pd.read_csv(f, dtype=str, keep_default_na=False)
    hit = (inv["model"] == "M5") & (inv["snapshot_id"] == PRIOR)
    assert hit.any()
    inv.loc[hit, "next_review"] = date
    inv.to_csv(f, index=False, lineterminator="\n")
    return lambda: f.write_bytes(keep)


def _m5_manifest(fn):
    """M5's manifest on the prior changed; returns the undo."""
    f = out5 / models.MANIFEST
    keep = f.read_bytes()
    m = json.loads(keep.decode("utf-8"))
    fn(m)
    f.write_text(json.dumps(m, indent=1, sort_keys=True) + "\n", encoding="utf-8", newline="\n")
    return lambda: f.write_bytes(keep)


def _m5_exposure(fn):
    """M5's table of life-years changed; returns the undo."""
    f = out5 / "m5_exposure.csv"
    keep = f.read_bytes()
    t = pd.read_csv(f, dtype=str, keep_default_na=False)
    fn(t).to_csv(f, index=False, lineterminator="\n")
    return lambda: f.write_bytes(keep)


def _patched(fn):
    """client.large_loss answering as fn makes it; returns the undo."""
    keep = client.large_loss
    client.large_loss = lambda *a, **k: fn(*keep(*a, **k))
    return lambda: setattr(client, "large_loss", keep)


ONE = sorted({r["pool_id"] for r in models._read(out5, "m5_exposure")})[0]
NOT_RELEASED = MD["inventory"]["statuses"]["fitted"]
line0 = client.large_loss_line(R[0], man)
CASES = [
    ("G6.5", "the load as M5 gives it, worked out again -> PASS", None, "PASS", None, "worked out again"),
    ("G6.5", "a load twice M5's, carried into the result so that the sum still holds -> STOP", _ct(_both), "STOP", None,
     "the large-loss load is not M5's cost above the cap per life-year x the window's life-years"),
    ("G6.5", "a cost above the cap per life-year that is not the one in M5's table -> STOP", _ct(_per), "STOP", None,
     "is not the one M5's table gives"),
    ("G6.5", "the window's life-years doubled, with the load and the result, so that every sum holds -> STOP", _ct(_window), "STOP", None,
     "the life-years of the window are not those of the client's base tables"),
    ("G6.5", "the source of the load reworded in the table -> STOP",
     _ct(lambda x: x.__setitem__("large_loss_basis", ["empirical; the market's line" if v else v for v in x["large_loss_basis"]])),
     "STOP", None, "is not the line M5's table gives"),
    ("G6.5", "a reason for a nil load written beside a load -> STOP",
     _ct(lambda x: x.__setitem__("large_loss_why", ["no_tail" if s == "predicted" else "" for s in x["status"]])), "STOP", None,
     "the reason given for the large-loss load is not the one"),
    ("G6.5", "the manifest no longer says it read M5, although one is released on the prior -> STOP",
     _cman(lambda m: m["models"].pop("M5")), "STOP", None, "did not read it"),
    ("G6.5", "M5 no longer released after the prediction: the load rests on a model that is not released -> STOP", None, "STOP",
     lambda: _inventory(NOT_RELEASED), "which is not released on the prior snapshot"),
    ("G6.5", "the released M5 now holds a tail for the market and no line at the cap in force -> STOP", None, "STOP",
     lambda: _patched(lambda rec, lines, why, tails: (rec, {}, why, tails)), "no line at the large-claim cap in force"),
    ("G6.5", "the released M5 now holds no tail for the market, and the prediction carries a load -> STOP", None, "STOP",
     lambda: _patched(lambda rec, lines, why, tails: (rec, {}, why, set())), "the reason given for the large-loss load"),
    ("G6.2", "every model used is released, M5 among them -> PASS", None, "PASS", None, mm5["model_version"]),
    ("G6.2", "M5 no longer released after the prediction -> STOP", None, "STOP", lambda: _inventory(NOT_RELEASED),
     f"{mm5['model_version']} is not released"),
    ("G6.2", "a figure of M5's table changed after its release -> STOP", None, "STOP", _m5_table, mm5["model_version"]),
    ("G6.2", "M5 alone past its review date -> STOP", None, "STOP", lambda: _review_date("2027-01-01"),
     f"{mm5['model_version']} is past its review date"),
    ("G6.2", "every model past its review date on a later day -> STOP", _cman(lambda m: m["form"].update(as_of="2027-06-01")), "STOP", None,
     "is past its review date"),
    ("G6.2", "the released M5 holds no line at the cap the client's experience was capped at -> STOP", None, "STOP",
     lambda: _patched(lambda rec, lines, why, tails: (rec, {}, why, tails)), "it was fitted at another cap"),
    ("G6.3", "M5 was fitted on the prior snapshot, without the client -> PASS", None, "PASS", None, "every model used"),
    ("G6.3", "M5's manifest lists the client among its cedants -> STOP", None, "STOP",
     lambda: _m5_manifest(lambda m: m.__setitem__("cedants", sorted(set(m.get("cedants", [])) | {CLI}))),
     f"{mm5['model_version']} was fitted on data that holds the client"),
    ("G6.7", "the life-years behind M5's figure meet the disclosure class -> PASS", None, "PASS", None,
     "life-years behind M5's cost above the cap"),
    ("G6.7", "M5's figure rests on one cedant only -> STOP", None, "STOP",
     lambda: _m5_exposure(lambda t: t[t["pool_id"] == ONE]), "do not meet the loss_cost disclosure class (1 cedant(s)"),
    ("G6.7", "M5's life-years hold the client itself -> STOP", None, "STOP",
     lambda: _m5_exposure(lambda t: t.assign(pool_id=[CLI if p == ONE else p for p in t["pool_id"]])),
     "rests on life-years of the client itself"),
    ("G6.8", "the result prints where the load comes from -> PASS", None, "PASS", None, "printed"),
    ("G6.8", "the line on the large-loss load is not printed -> STOP", _cmd(lambda s: s.replace(line0, "")), "STOP", None,
     "where the large-loss load comes from is not printed"),
    ("G6.8", "the version of M5 is printed nowhere -> STOP", _cmd(lambda s: s.replace(mm5["model_version"], "M5")), "STOP", None,
     "the version of M5 is not printed"),
]
ok(len(CASES) == 24 and sum(1 for c in CASES if c[3] != "PASS") == 19, "24 cases on the prediction with a load, 19 of them fail-on-purpose")
for cid, label, change, expect, pre, needs in CASES:
    x = d
    if change:
        x = tmpdir("meritai_loadpred_") / "base"
        shutil.copytree(d, x)
        change(x)
    undo = pre() if pre else None
    try:
        try:
            res = gates.REGISTRY[cid]({"pool_dir": POOL, "pool_id": CLI, "prediction_dir": x})
        except Exception as ex:                                                            # noqa: BLE001
            res = None
            ok(False, f"{cid}: {label}  (raised {type(ex).__name__}: {str(ex)[:120]})")
    finally:
        if undo:
            undo()
    if res is not None:
        ok(res.status == expect and needs in res.message, f"{cid}: {label}  (got {res.status}: {res.message[:150]})")
again = client.predict(POOL, CLI, PRIOR, SID, **KW)
ok({k: v.status for k, v in g6(again[2]).items()} == {k: v.status for k, v in c6.items()}
   and again[0]["files"] == man["files"],
   "after every case the pool is as it was: the same run gives the same files and the same gate")

# ---- a released M5 that gives no line: no tail for the market (load 0, said), or fitted at another cap (no prediction)
undo = _patched(lambda rec, lines, why, tails: (rec, {}, why, set()))
try:
    man2, d2, run2 = client.predict(POOL, CLI, PRIOR, SID, scenario="no_tail", **KW)
finally:
    undo()
r2, md2 = rows(d2), (d2 / "prediction.md").read_text(encoding="utf-8")
c2 = {k: v for k, v in g6(run2).items()}
ok(all(float(r["large_loss_load"]) == 0.0 and r["large_loss_per_ly"] == "" and r["large_loss_why"] == "no_tail" for r in r2)
   and all(LL["texts"]["no_tail"].format(seg=f"{r['market']} / {r['segment']}", model=mm5["model_version"]) in md2 for r in r2)
   and "expected capped cost" in md2 and man2["not_included"]["large_loss"] == LL["texts"]["not_included"]
   and man2["models"]["M5"]["model_version"] == mm5["model_version"] and man2["large_loss"] == {"model": mm5["model_version"], "why": ""}
   and all(abs(float(r["result"]) - float(b0[(r["market"], r["segment"])]["result"])) < 1e-9 * float(r["result"]) for r in r2),
   "a released M5 with no tail for the client's market: the load is 0, each row and the text say that it holds no tail, the headline "
   "says capped, and the result is the one of the run without M5")
undo = _patched(lambda rec, lines, why, tails: (rec, {}, why, set()))
try:
    res2 = {k: gates.REGISTRY[k]({"pool_dir": POOL, "pool_id": CLI, "prediction_dir": d2}) for k in ("G6.2", "G6.5", "G6.7", "G6.8")}
finally:
    undo()
ok(all(v.status == "PASS" for v in res2.values()) and "holds no tail for the market of any segment" in res2["G6.5"].message
   and "worked out again" not in res2["G6.5"].message and "M5's cost above the cap" not in res2["G6.7"].message,
   f"gate G6 on it: G6.5 passes and says the load is 0 because M5 holds no tail, never that a load was worked out "
   f"(got { {k: v.status for k, v in res2.items()} }: {res2['G6.5'].message[-90:]})")
pk = pack.prediction_notes(man2, [dict(r, **{"market": r["market"]}) for r in r2])
ok(control.load("pack")["prediction"]["not_included"]["large_loss"] in pk and mm5["model_version"] in pk[0],
   "the pack's note on a nil load stands true beside the line of models that lists M5")
undo = _patched(lambda rec, lines, why, tails: (rec, {}, why, tails))
try:
    try:
        client.predict(POOL, CLI, PRIOR, SID, scenario="other_cap", **KW)
        got = "a prediction was made"
    except client.ClientError as ex:
        got = str(ex)
finally:
    undo()
ok("no line at today's large-claim cap" in got and "fitted at another cap" in got and S["cap"]["rule"] in got
   and not (client.folder(POOL, SID, CLI, "other_cap") / client.MANIFEST).exists(),
   f"a released M5 that holds a tail for the market and no line at today's cap: no prediction is made, as for a model fitted at "
   f"another cap ({got[-110:]})")
th = control.load("thresholds")["large_claim"]
keep = th["provisional_threshold_aed"]
rec_, lines, why_, tails_ = client.large_loss(POOL, PRIOR, keep + 1)
ok(lines == {} and client.load_of(lines, R[0]["market"], R[0]["segment"], 1000.0) == (None, 0.0, "")
   and client.why_of(rec_, why_, lines, tails_, R[0]["market"], R[0]["segment"]) == "other_cap"
   and client.why_of(rec_, why_, lines, set(), R[0]["market"], R[0]["segment"]) == "no_tail"
   and client.why_of(None, "not_released", {}, set(), R[0]["market"], R[0]["segment"]) == "not_released"
   and th["provisional_threshold_aed"] == keep,
   "read at a cap M5's table holds no line for, the released M5 gives no line and the reason is 'another cap'; with no tail for the "
   "market the reason is 'no tail'; with no released M5 it is the inventory's")
ok(client.load_of({(R[0]["market"], m5.ALL): {"cost_per_ly": "2.5", "basis": "fitted tail"}}, R[0]["market"], "a segment M5 has not seen", 1000.0)
   == (2.5, 2500.0, "fitted tail; the market's line"),
   "a segment M5 has no line for takes the market's line, and says so")
# ---- what the page is given of this pool's predictions (read from each prediction's manifest and its G6 report)
from helpers import page  # noqa: E402
PG, gate = page(POOL)
mine = [c for c in PG["clients"] if c["pool_id"] == CLI]
preds = [p for c in mine for p in c["predictions"]]
own = lambda p: json.loads((POOL / p["folder"] / client.MANIFEST).read_text(encoding="utf-8"))["g6"]
g6s = gate("G6")
ok(preds and all(p["g6"] == own(p) for p in preds) and "no_m5" in {p["scenario"] for p in preds}
   and all(len(s["checks"]) == sum(c["gate"] == "G6" for c in control.checks().values()) for s in g6s if s["checks"])
   and any(s["checks"] for s in g6s) and all(s["reason"] for s in g6s if not s["checks"]),
   f"the page lists each prediction with the gate outcome its manifest holds ({len(preds)} scenarios), and gate G6 check by check")
done("test_load")

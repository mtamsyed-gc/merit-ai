"""P7: monitoring after release, the quarterly publication window, and the champion and challenger log (SPEC Stream 5
steps 7 and 8, 'Monitoring triggers (after release)', D-10; spec control/models.json 'monitoring').
One small demonstration pool: M1, M2 and M3 released on its first snapshot (the champion), then later snapshots of the
same sample design with a planted change each. The matching trigger must find it; which other triggers fire with it is
asserted and said (a change of level reads as trend too; a mix change moves nothing else).
Synthetic data only; the specs are signed in memory for the test."""
import csv
import json
import shutil

from helpers import done, ok, sign_flags, tmpdir

import numpy as np
import pandas as pd

from meritai import bench, control, m3, modeldata, modeldemo, models, monitor, pool, refresh
import meritai.checks  # noqa: F401
import run as RUN

MD = control.load("models")
import helpers as _helpers  # noqa: E402
SIGNED_IN_FILE = _helpers.draft_specs()     # the suite starts from drafts, whatever the control file holds
S = MD["monitoring"]
T = S["texts"]
L = control.load("thresholds")["monitoring"]
OWNER, REVIEWER = control.load("gates")["gates"]["G4"]["signer"], control.load("gates")["gates"]["G5"]["signer"]
for _m in models.BUILT:
    MD[_m]["signed_by"], MD[_m]["signed_on"] = "Owner One", "2026-12-24"
POOL = tmpdir("meritai_monitor_") / "pool"
SO = POOL.parent / "signoffs.json"
KW = dict(life_years=300000, policyholders=60)
NEWC = "P006"                                             # the cedant that joins after the champion was fitted
WHEN = "2027-03-15T00:00:00Z"
A, _t = modeldemo.build(POOL, absent=[NEWC], **KW)


def fit(m, sid, release=True):
    mm, out, runs = models.build_gated(POOL, m, sid, fitted_by="Fitter One", owner="Owner One", risk_rating="Medium",
                                       next_review="2027-04-30", with_bootstrap=m != "M2")
    sign_flags([runs[0]], SO, OWNER, "Owner One")
    so = sign_flags([runs[1]], SO, REVIEWER, "Reviewer Two")
    mm, out, runs = models.review(POOL, m, "Reviewer Two", sid, so, date="2026-12-25")
    so = sign_flags([runs[1]], SO, REVIEWER, "Reviewer Two")
    so = sign_flags([runs[0]], SO, OWNER, "Owner One")
    if release:
        models.release(POOL, m, sid, so, released="2026-12-26T00:00:00Z")
    return so


def table(out, name):
    with open(out / f"{name}.csv", newline="", encoding="utf-8") as f:
        return [dict(r) for r in csv.DictReader(f)]


def trig(out, trigger, subject=None):
    return [r for r in table(out, "monitor_triggers") if r["trigger"] == trigger and (subject is None or r["subject"] == subject)]


def later(**plant):
    sid, _x = modeldemo.build(POOL, later=plant, **KW)
    return sid


def run(sid, as_of="2027-03-15"):
    return monitor.run(POOL, sid, as_of=as_of, run_by="Monitor One", when=WHEN)


# ---- before a champion exists
try:
    monitor.run(POOL, A, run_by="Monitor One")
    ok(False, "no released M1, M2 and M3: nothing to monitor")
except monitor.MonitorError as e:
    ok(str(e) == T["no_champion"], "no released M1, M2 and M3: monitoring says there is nothing to monitor yet")
ok(monitor.champion(POOL) is None and monitor.whole_snapshots(POOL) == [A], "a pool with one snapshot and no release has no champion")

for _m in models.MODELS:
    SOF = fit(_m, A)
ok(monitor.champion(POOL) == A and monitor.challenger(POOL, A) is None, "the champion is the snapshot with M1, M2 and M3 released")

# ---- the champion's own snapshot: nothing it has not seen
man, out = run(A)
ok(man["notes"] == ["nothing_new"] and table(out, "monitor_ae") == [] and T["nothing_new"].format(snapshot=A) in (out / "monitoring.md").read_text(encoding="utf-8")
   and man["triggers"]["fired"] == 0 and trig(out, "Annual recalibration")[0]["status"] == "due",
   "monitoring of the champion's own snapshot: no reading, and the year's recalibration shown as due")

# ---- a clean refresh: six more months, nothing planted
CLEAN = later(months=6)
man, out = run(CLEAN)
ae = table(out, "monitor_ae")
ok(man["champion_snapshot"] == A and len(ae) == 2 and all(r["months"] == "3" and r["status"] == T["ok"] for r in ae)
   and all(L["ae_min"] <= float(r["ae"]) <= L["ae_max"] for r in ae) and trig(out, "A/E")[0]["status"] == T["ok"],
   f"a clean refresh: both new quarters inside the band (A/E {', '.join(r['ae'] for r in ae)})")
ok(all(r["status"] == T["ok"] for r in trig(out, "PSI")) and len(trig(out, "PSI")) >= 4,
   f"a clean refresh: no factor's mix moved (largest index {max(float(r['reading']) for r in trig(out, 'PSI')):.4f})")
tr = [r for r in table(out, "monitor_trend") if r["group"] == monitor.ALL][0]
ok(tr["status"] == T["ok"] and tr["new_months"] == "6" and abs(float(tr["gap_pts"])) <= L["trend_gap_pts"] and float(tr["chance_pts"]) > 0
   and "Chance alone gives" in trig(out, "Trend", monitor.ALL)[0]["note"],
   f"a clean refresh: realised trend within the limit of projected ({float(tr['gap_pts']):+.2f} points a year; chance alone "
   f"+/- {float(tr['chance_pts']):.2f})")
groups = [r for r in table(out, "monitor_trend") if r["group"] != monitor.ALL]
ok(len(groups) >= 3 and sorted(r["group"] for r in groups) == sorted(r["subject"] for r in trig(out, "Trend") if r["subject"] != monitor.ALL)
   and all(r["gap_pts"] != "" and r["projected_pa"] != "" for r in groups),
   f"each benefit group's trend is shown beside all groups together ({len(groups)} groups, each with its gap and M1's projected rate)")
ced = table(out, "monitor_cedants")
new = [r for r in ced if r["known_to_champion"] == "no"]
ok([r["pool_id"] for r in new] == [NEWC] and 0 < float(new[0]["share"]) < L["new_cedant_share_max"]
   and trig(out, "New cedants")[0]["status"] == T["ok"] and man["cedants_known"] == sorted(r["pool_id"] for r in ced if r["known_to_champion"] == "yes"),
   f"a cedant that joined after the fit is counted as new ({float(new[0]['share']):.1%} of the life-years, under the limit)")
ok(man["not_tested"] == sum(1 for r in table(out, "monitor_triggers") if r["status"] == T["not_tested"])
   and man["snapshots_not_monitored"] == [] and table(out, "monitor_notes") == [] and man["left_out"] == 0,
   f"the manifest counts what could not be judged ({man['not_tested']} reading(s)) and what the readings leave out (nothing here)")
ok(man["triggers"]["fired"] == 0 and man["tickets_opened"] == [] and monitor.tickets(POOL) == []
   and len(monitor._rows(POOL / "monitoring" / "log.csv")) == man["triggers"]["rows"] + len(table(monitor.folder(POOL, A), "monitor_triggers")),
   "no trigger, no ticket; every reading of both runs is in the log")
ok(man["spec"].endswith(")") and not man["spec_signed"] and len(man["proposed_rules_in_use"]) >= 8 and "M6" in man["not_built"]
   and all(k in man["limits"] for k in ("psi_max", "ae_min", "ae_max", "ae_quarters", "trend_gap_pts", "new_cedant_share_max", "z_min")),
   "the manifest carries the unsigned spec, the rules in use, the limits and what is not built")
again, out2 = run(CLEAN)
ok({f: h for f, h in again["files"].items()} == man["files"], "the same run again writes the same files")

# ---- the limit on new cedants, read from the control file
keep = L["new_cedant_share_max"]
L["new_cedant_share_max"] = float(new[0]["share"]) / 2
man5, out5 = run(CLEAN)
L["new_cedant_share_max"] = keep
t5 = trig(out5, "New cedants")[0]
tk = monitor.tickets(POOL)
ok(t5["status"] == T["fired"] and t5["action"] == S["new_cedants"]["action"] and man5["tickets_opened"] == ["T0001"]
   and tk[0]["status"] == monitor.OPEN and tk[0]["action"] == "Re-run G5.3 before use" and set(tk[0]["models"].split()) >= set(models.MODELS),
   "with the limit under the new cedant's share the trigger fires and a review ticket is opened: Re-run G5.3 before use")
run(CLEAN)                                                 # back under the real limit: the ticket stays open
ok(len(monitor.tickets(POOL)) == 1 and monitor.tickets(POOL, open_only=True)[0]["ticket"] == "T0001",
   "a reading back inside its limit leaves the ticket open")
for bad in (("", "done"), ("Owner One", "")):
    try:
        monitor.close_ticket(POOL, "T0001", *bad)
        ok(False, "closing a ticket needs a name and what was done")
    except monitor.MonitorError:
        pass
row = monitor.close_ticket(POOL, "T0001", "Owner One", "G5.3 run again on the new snapshot: passed", when=WHEN)
ok(row["status"] == monitor.CLOSED and row["closed_by"] == "Owner One" and monitor.tickets(POOL, open_only=True) == [],
   "a ticket is closed by a named person with what was done")
try:
    monitor.close_ticket(POOL, "T0001", "Owner One", "again")
    ok(False, "a closed ticket cannot be closed again")
except monitor.MonitorError as e:
    ok("was closed" in str(e), "a closed ticket cannot be closed again")

# ---- planted: the cost level of the new months 15% up
LEVEL = later(months=6, level=1.15)
man, out = run(LEVEL)
ae = table(out, "monitor_ae")
t = trig(out, "A/E")[0]
ok(all(r["status"] == T["outside"] and float(r["ae"]) > L["ae_max"] for r in ae) and t["status"] == T["fired"]
   and t["action"] == "Recalibrate" and len(man["tickets_opened"]) >= 1,
   f"planted 15% on the level: both new quarters outside the band (A/E {', '.join(r['ae'] for r in ae)}), trigger: Recalibrate")
ok(all(r["status"] == T["ok"] for r in trig(out, "PSI")), "planted 15% on the level: the factor mix did not move, and no PSI trigger fires")
tl = trig(out, "Trend", monitor.ALL)[0]
fired_now = sorted((r["trigger"], r["subject"]) for r in table(out, "monitor_triggers") if r["status"] == T["fired"])
ok(tl["status"] == T["fired"] and fired_now == [("A/E", ""), ("Trend", monitor.ALL)] and len(man["tickets_opened"]) == 2,
   f"planted 15% on the level: it reads as trend too ({tl['reading']}), as the spec says: A/E and Trend fire, and nothing else")
n_open = len(monitor.tickets(POOL, open_only=True))
run(LEVEL)
ok(len(monitor.tickets(POOL, open_only=True)) == n_open, "the same breach again opens no second ticket")

# ---- planted: one quarter only outside (three new months): a watch, not a trigger
ONEQ = later(months=3, level=1.15)
man, out = run(ONEQ)
t = trig(out, "A/E")[0]
ok(len(table(out, "monitor_ae")) == 1 and t["status"] == T["watch"] and t["action"] == "",
   "one quarter outside the band is a watch: the trigger needs two")

# ---- planted: twelve points a year more trend, over twelve new months
TREND = later(months=12, trend=0.12)
man, out = run(TREND)
tr = [r for r in table(out, "monitor_trend") if r["group"] == monitor.ALL][0]
t = trig(out, "Trend", monitor.ALL)[0]
EXPECT = (1.12 ** (6.5 / 12.0)) ** (1.0 / float(tr["years_between"])) - 1.0      # what the reading is built to show of it
ok(tr["status"] == T["fired"] and abs(float(tr["gap_pts"]) - 100 * EXPECT) < 2 * float(tr["chance_pts"]) and float(tr["chance_pts"]) < 2.5
   and t["action"] == "Refit M1" and tr["new_months"] == "12" and 0.9 < float(tr["years_between"]) < 1.1,
   f"planted 12 points a year of trend from the last fitted month on: the new year stands {float(tr['gap_pts']):+.2f} points above "
   f"projected against the year before it (the reading is built to show {100 * EXPECT:.2f} of the 12, as the change is half a year "
   f"old on average; chance alone +/- {float(tr['chance_pts']):.2f}), trigger: Refit M1")
ok(all(r["status"] == T["ok"] for r in trig(out, "PSI")) and trig(out, "New cedants")[0]["status"] == T["ok"],
   f"planted trend: no PSI and no new-cedant trigger; A/E of the quarters {', '.join(r['ae'] for r in table(out, 'monitor_ae'))} "
   f"({trig(out, 'A/E')[0]['status']}: the level drifts out with the trend)")
ok(all(r["status"] != T["fired"] for r in trig(out, "Trend") if r["subject"] != monitor.ALL)
   and any(r["status"] == T["watch"] and S["trend"]["one_group"] in r["note"] for r in trig(out, "Trend")),
   "the benefit groups that moved with it are watches: the ticket is for all groups together")
ok(NEWC not in man["cedants_known"] and float(tr["z_new"]) >= man["limits"]["z_min"],
   "the trend is read on the cedants the champion knew")

# ---- planted: one network tier three times as large in the new months
TIER, SHARE = sorted((r["level"], float(r["fitted_share"])) for r in table(monitor.folder(POOL, CLEAN), "monitor_psi")
                     if r["factor"] == "network_tier_pooled" and r["level"] != monitor.ALL_LEVELS and 0.08 < float(r["fitted_share"]) < 0.3)[0]
TIMES = next(k for k in range(2, 60) if monitor.psi({"a": SHARE, "b": 1 - SHARE}, {"a": k * SHARE, "b": 1 - SHARE}, 0.0001)[0] > 0.4)
MIX = later(months=6, mix={"column": "network_tier_pooled", "level": TIER, "times": TIMES})
man, out = run(MIX)
p = {r["subject"]: r for r in trig(out, "PSI")}
ok(p["network_tier_pooled"]["status"] == T["fired"] and float(p["network_tier_pooled"]["reading"]) > L["psi_max"]
   and p["network_tier_pooled"]["action"] == S["psi"]["action"]
   and all(r["status"] == T["ok"] for k, r in p.items() if k != "network_tier_pooled"),
   f"planted mix: tier {TIER} ({SHARE:.0%} of the fitted life-years) {TIMES} times as large: PSI {p['network_tier_pooled']['reading']} on the network tier, and on no other factor")
ae = table(out, "monitor_ae")
ok(all(r["status"] == T["ok"] for r in ae) and p["network_tier_pooled"]["note"] == S["psi"]["not_also"],
   f"planted mix: the relativities hold, so A/E stays inside (A/E {', '.join(r['ae'] for r in ae)}) and the ticket says review")
ok(sorted((r["trigger"], r["subject"]) for r in table(out, "monitor_triggers") if r["status"] == T["fired"]) == [("PSI", "network_tier_pooled")],
   f"planted mix: the PSI trigger and no other (trend {trig(out, 'Trend', monitor.ALL)[0]['reading']})")
v, rows_ = monitor.psi({"a": 50.0, "b": 50.0}, {"a": 50.0, "c": 50.0}, S["psi"]["floor"])
ok(abs(monitor.psi({"a": 1.0, "b": 3.0}, {"a": 2.0, "b": 6.0}, 0.0001)[0]) < 1e-12 and v > 5 and len(rows_) == 3,
   "the index is 0 for the same shares and finite when a level appears or disappears")

# ---- months not yet developed are in, and labelled
IMM = later(months=6, immature_months=2)
man, out = run(IMM)
ae = table(out, "monitor_ae")
ok(len(ae) == 2 and float(ae[0]["immature_share"]) == 0.0 and 0.6 < float(ae[1]["immature_share"]) < 0.72,
   f"months below the maturity threshold count in monitoring and are labelled ({float(ae[1]['immature_share']):.0%} of the latest quarter)")

# ---- the year's recalibration (D-10)
st = []
for day in ("2026-12-30", "2027-04-30", "2027-05-01", "2028-02-01"):   # each run writes the same folder: read it before the next
    m3_, o3 = run(CLEAN, as_of=day)
    st.append({**trig(o3, "Annual recalibration")[0], "opened": m3_["tickets_opened"]})
ok(st[0]["status"] == T["ok"] and st[1]["status"] == T["due"] and st[1]["action"] == ""
   and st[2]["status"] == T["fired"] and st[2]["action"] == S["annual"]["action"] and len(st[2]["opened"]) == 1,
   "annual recalibration: done in the year of the release, due until the end of April, a ticket from 1 May"
   f" [{st[0]['status']} / {st[1]['status']} / {st[2]['status']} / opened {st[2]['opened']}]")
ok(st[3]["status"] == T["fired"] and st[3]["note"] == T["missed_year"].format(year=2027) and len(st[3]["opened"]) == 1,
   "annual recalibration: in February of the year after, with last year's never done, the ticket is opened at once and says so")

# ---- what a reading may not judge, and what it leaves out, on frames where the answer is known
e_, c_, truth = modeldata.sample(60000, 7, months=54, policyholders=30)
e_["mature"], c_["mature"] = True, True
seg = (e_["market"].iloc[0], e_["segment"].iloc[0])
m_0 = int(e_["midx"].min())
pr_ = m3.prior_from_truth(truth, sorted(c_["benefit"].unique()))
f3_ = {seg: {"status": "fitted", "index_from": m3.month_name(m_0)}}


def reading(nfit, nnew, level=1.0, change=None, known=None):
    """evaluate() on the first nfit months as the champion's and nnew more, their cost x level. known: the cedants the
    champion was fitted on (default: all)."""
    last0 = m_0 + nfit - 1
    e, c = e_[e_["midx"] <= last0 + nnew].copy(), c_[c_["midx"] <= last0 + nnew].copy()
    new = (c["midx"] > last0).to_numpy()
    for col in ("amount", "capped", "sv_1"):
        c[col] = np.where(new, c[col] * level, c[col])
    c["sv_2"] = np.where(new, c["sv_2"] * level * level, c["sv_2"])
    eA, cA = e[e["midx"] <= last0], c[c["midx"] <= last0]
    if known is not None:
        eA, cA = eA[eA["pool_id"].isin(known)], cA[cA["pool_id"].isin(known)]
    Tm, _i = m3.policyholder_years(eA, cA, pr_)
    if change:
        e, c = change(e, c, last0)
    return monitor.evaluate(eA, cA, e, c, {seg: pr_}, {seg: m3.base_rates(Tm, pr_["benefits"])}, f3_,
                            set(e_["pool_id"].unique()) if known is None else known, "2027-03-15", "2027-01-02T00:00:00Z")[0]


def of(tabs, trigger):
    return [r for r in tabs["monitor_triggers"] if r["trigger"] == trigger]


LAST3 = next(n for n in range(40, 46) if (m_0 + n) % 3 == 0)          # the champion's last fitted month ends a quarter
tb = reading(LAST3 - 1, 4, level=1.15)                    # four new months: the last of a quarter, a whole quarter... no: 1 + 3
st_ = [(r["months"], r["status"]) for r in tb["monitor_ae"]]
ok(st_ == [(1, T["part_quarter"]), (3, T["outside"])] and of(tb, "A/E")[0]["status"] == T["watch"],
   "a part of a quarter is shown and not judged: one month and a whole quarter 15% up are one quarter outside, a watch")
tb = reading(LAST3 - 2, 4, level=1.15)                    # two months in each of two quarters
ok([(r["months"], r["status"]) for r in tb["monitor_ae"]] == [(2, T["part_quarter"]), (2, T["part_quarter"])]
   and of(tb, "A/E")[0]["status"] == T["not_tested"] and of(tb, "A/E")[0]["note"] == T["no_quarter"]
   and all(r["status"] == T["not_tested"] for r in of(tb, "PSI")) and not any(r["status"] == T["fired"] for r in tb["monitor_triggers"]),
   "two part quarters 15% up fire nothing (SPEC counts quarters): A/E and the mix are 'not tested', with the reason")
tb = reading(LAST3, 7, level=1.15)                        # two whole quarters outside, then one good... a part quarter after them
ok([r["months"] for r in tb["monitor_ae"]] == [3, 3, 1] and of(tb, "A/E")[0]["status"] == T["fired"],
   "a part quarter after two whole quarters outside does not reset the count: the trigger fires")


def odd(e, c, last0):
    """The new months carry a benefit group the champion does not hold, costing as much again, and a level M2 does not know."""
    extra = c[c["midx"] > last0].copy()
    extra["benefit"] = "NewBenefit"
    e = e.copy()
    flip = (e["midx"] > last0).to_numpy() & (np.random.default_rng(1).random(len(e)) < 0.03)
    e["network_tier_pooled"] = np.where(flip, "ZZ", e["network_tier_pooled"].astype(object))
    return e, pd.concat([c, extra], ignore_index=True)


tb0, tb = reading(LAST3, 6), reading(LAST3, 6, change=odd)
kinds = {(r["kind"], r["subject"]): r["value"] for r in tb["monitor_notes"]}
ok(tb0["monitor_notes"] == [] and kinds[("benefit group", "NewBenefit")] > 0 and any(k == "unknown level" and v > 0 for (k, _s), v in kinds.items())
   and abs(kinds[("benefit group", "NewBenefit")] / sum(r["actual"] for r in tb["monitor_ae"]) - 1) < 1e-6,
   "a benefit group the champion does not hold and life-years on a level M2 does not know are listed with their size, not dropped quietly")


def history(e, c, last0):
    """Nothing new but the history of a cedant the champion was not fitted on."""
    return e[e["midx"] <= last0], c[c["midx"] <= last0]


tb = reading(LAST3, 6, change=history, known=set(e_["pool_id"].unique()) - {"P006"})
ok([(r["status"], r["note"]) for r in of(tb, "A/E")] == [(T["not_tested"], T["only_history"])] and tb["monitor_ae"] == [],
   "a segment whose only new rows are a new cedant's history gives a line 'not tested' with the reason, not silence")

# ---- champion and challenger: the comparison itself, on frames where the answer is known
eA_, cA_ = e_[e_["midx"] < m_0 + 48], c_[c_["midx"] < m_0 + 48]
T_, _i = m3.policyholder_years(eA_, cA_, pr_)
exact = m3.base_rates(T_, pr_["benefits"])
tabs, _n = monitor.evaluate(eA_, cA_, e_, c_, {seg: pr_}, {seg: {b: v * 0.9 for b, v in exact.items()}}, f3_,
                            set(e_["pool_id"].unique()), "2027-03-15", "2026-12-26T00:00:00Z",
                            also=({seg: pr_}, {seg: exact}, f3_, e_[e_["midx"] < m_0 + 51]))
cc = tabs["champion_challenger"]
ok(len(cc) == 1 and cc[0]["months"] == 3 and cc[0]["closer"] == "challenger" and 1.05 < cc[0]["champion_ae"] < 1.17
   and abs(cc[0]["challenger_ae"] - 1) < 0.05 and cc[0]["challenger_error"] < cc[0]["champion_error"]
   and cc[0]["counts"] == monitor.YES and cc[0]["why_not"] == "",
   f"a champion whose rates are 10% low against a challenger with the planted rates, on the three months neither has seen: "
   f"A/E {cc[0]['champion_ae']:.3f} against {cc[0]['challenger_ae']:.3f}, and the challenger is named as closer")

tabs, _n = monitor.evaluate(eA_, cA_, e_, c_, {seg: pr_}, {seg: exact}, f3_, set(e_["pool_id"].unique()), "2027-03-15",
                            "2026-12-26T00:00:00Z", also=({seg: pr_}, {seg: exact}, f3_, e_[e_["midx"] < m_0 + 52]))
cc = tabs["champion_challenger"]
ok(len(cc) == 1 and cc[0]["months"] == 2 and cc[0]["counts"] == monitor.NO and cc[0]["why_not"] == monitor.SHORT
   and S["challenger"]["min_months"] == 3,
   "two months that neither has seen are logged and do not count as a cycle (a cycle is at least a quarter)")

# ---- champion and challenger on the pool
CHAL = later(months=6, level=1.0)                           # a challenger is fitted on the next snapshot
for _m in models.MODELS:
    so_c = fit(_m, CHAL, release=False)
ok(monitor.challenger(POOL, A) == CHAL and monitor.champion(POOL) == A, "M1, M2 and M3 fitted on a later snapshot are the challenger")
man, out = run(CHAL)
ok(man["challenger_snapshot"] == CHAL and table(out, "champion_challenger") == [] and "next snapshot" in man["challenger_note"]
   and monitor.cycles(POOL) == [],
   "a challenger fitted on the snapshot being monitored has seen it: its cycle is the next snapshot")
snapC = pool.load_snapshot(POOL, CHAL)
HT = S["challenger"]["texts"]
ok(HT["no_cycle"] in monitor.held(POOL, "M1", snapC) and monitor.held(POOL, "M4", snapC) == "" and monitor.held(POOL, "M1", pool.load_snapshot(POOL, A)) == "",
   "before a cycle a new version of M1 is held; M4 and the first version are not")
try:
    models.release(POOL, "M1", CHAL, so_c, released="2027-03-20T00:00:00Z")
    ok(False, "a challenger is not released before its cycle")
except models.ModelError as e:
    ok("challenger" in str(e) and "cycle" in str(e), "a challenger is not released before it has run one cycle beside the champion")
NEXT = later(months=12)
man, out = run(NEXT)
cc = table(out, "champion_challenger")
log = monitor.cycles(POOL)
ok(len(cc) == 1 and cc[0]["months"] == "6" and cc[0]["cedants"] == "6" and cc[0]["counts"] == monitor.YES
   and float(cc[0]["z"]) >= man["limits"]["z_min"] and man["cycle"] == {"rows": 1, "counting": 1} and man["challenger_snapshot"] == CHAL
   and all(0.9 < float(cc[0][k]) < 1.1 for k in ("champion_ae", "challenger_ae")),
   f"one cycle on the six months neither has seen, nothing planted: champion A/E {cc[0]['champion_ae']}, challenger {cc[0]['challenger_ae']}; "
   f"errors {float(cc[0]['champion_error']):.1%} and {float(cc[0]['challenger_error']):.1%}; closer: {cc[0]['closer']}")
ok(len(log) == 1 and log[0]["champion_snapshot"] == A and log[0]["challenger_snapshot"] == CHAL and log[0]["snapshot_id"] == NEXT
   and "M1-" in log[0]["champion_versions"] and "M3-" in log[0]["challenger_versions"]
   and log[0]["challenger_files"] == " ".join(f"{m}:{monitor.files_id(POOL, CHAL, m)}" for m in models.MODELS) and log[0]["spec_signed"] == monitor.NO,
   "the champion and challenger log keeps the cycle, with both sets of versions and a fingerprint of the challenger's files")
ok(HT["unsigned"].format(spec=S["spec_version"]) in monitor.held(POOL, "M1", snapC),
   "a cycle run with the monitoring spec not signed does not count for a release")
S["signed_by"], S["signed_on"] = "Owner One", "2027-06-01"
run(NEXT)
S["signed_by"], S["signed_on"] = "", ""
log = monitor.cycles(POOL)
ok(len(log) == 2 and log[1]["spec_signed"] == monitor.YES and all(monitor.held(POOL, m, snapC) == "" for m in models.MODELS),
   "after its cycle, run with the spec signed, the challenger may be released (the decision is the owner's)")
CCP = POOL / "monitoring" / "champion_challenger_log.csv"


def held_if(change):
    """What the hold says of M1 when the log's lines read otherwise (the file is put back)."""
    keep = CCP.read_bytes()
    monitor._write(CCP, monitor.CC_COLS, [r for r in (change(dict(r)) for r in monitor.cycles(POOL)) if r])
    try:
        return monitor.held(POOL, "M1", snapC)
    finally:
        CCP.write_bytes(keep)


ok(HT["refitted"] in held_if(lambda r: {**r, "challenger_files": r["challenger_files"].replace("M1:", "M1:0")})
   and held_if(lambda r: {**r, "challenger_files": r["challenger_files"].replace("M2:", "M2:0")}) == "",
   "a version fitted again after its cycle has had none: the hold is on the files that ran (M2's other files do not hold M1)")
ok(HT["too_little"].format(months=3) in held_if(lambda r: {**r, "counts": monitor.NO, "why_not": monitor.SHORT})
   and HT["too_little"].format(months=3) in held_if(lambda r: {**r, "counts": monitor.NO, "why_not": monitor.THIN}),
   "lines that are too short, or all too thin to judge, do not make a cycle")
ok(HT["unsigned"].format(spec=S["spec_version"]) in held_if(lambda r: {**r, "spec_signed": monitor.NO})
   and held_if(lambda r: r if r["spec_signed"] == monitor.YES else None) == "",
   "the signed run counts by itself; were every line unsigned the hold would stand")
ok(HT["no_cycle"] in held_if(lambda r: None) and HT["no_cycle"] in held_if(lambda r: {**r, "champion_snapshot": CLEAN})
   and HT["held"].format(model="M1", champion=A, snapshot=CHAL) in held_if(lambda r: None),
   "no line for the two snapshots, or a line for another champion: held, and the message names the champion")
for _m in models.MODELS:
    models.release(POOL, _m, CHAL, so_c, released="2027-06-20T00:00:00Z")
ok(monitor.champion(POOL) == CHAL and monitor.champion(POOL, CLEAN) == A,
   "once released the challenger is the champion of later snapshots; an earlier snapshot keeps the champion of its time")
ok(monitor.held(POOL, "M1", {"snapshot_id": "Sx", "without": ["P001"]}) == "", "a client's prior is not held to the challenger rule")

# ---- what monitoring refuses
for kw, word in ((dict(run_by=""), "names the person"), (dict(run_by="Monitor One", as_of="15/03/2027"), "YYYY-MM-DD")):
    try:
        monitor.run(POOL, CLEAN, **kw)
        ok(False, f"refused: {word}")
    except monitor.MonitorError as e:
        ok(word in str(e), f"a run without a name, or with a date it cannot read, is refused ({word})")

# ---- the launchers' commands
rc = RUN.main(["monitor", "--pool", str(POOL), "--run-by", "Monitor One", "--snapshot", LEVEL])
mL = json.loads((monitor.folder(POOL, LEVEL) / monitor.MANIFEST).read_text(encoding="utf-8"))
ok(rc == 3 and mL["champion_snapshot"] == A and mL["triggers"]["fired"] >= 2 and mL["challenger_note"] == T["challenger_none"],
   "run.py monitor on the snapshot with the planted level: exit code 3, the champion of its time, no challenger")
rc = RUN.main(["monitor", "--pool", str(POOL), "--run-by", "Monitor One", "--snapshot", A])
mA = json.loads((monitor.folder(POOL, A) / monitor.MANIFEST).read_text(encoding="utf-8"))
ok(rc == (3 if mA["triggers"]["fired"] else 0) and mA["notes"] == ["nothing_new"],
   "run.py monitor on the champion's own snapshot: nothing new, exit code 0 unless the year's recalibration is overdue today")
ok(RUN.main(["monitor", "--pool", str(POOL), "--run-by", "Monitor One", "--snapshot", A, "--as-of", "2999-01-01"]) == 2
   and RUN.main(["window", "--pool", str(POOL), "--decided-by", "Publisher One", "--as-of", "2999-01-01"]) == 2
   and RUN.main(["monitor", "--pool", str(POOL), "--run-by", " ", "--snapshot", A]) == 2,
   "an as-of date after today, or no name, is refused by the commands (exit code 2)")
one = monitor.tickets(POOL, open_only=True)[0]["ticket"]
ok(RUN.main(["ticket-close", one, "--pool", str(POOL), "--closed-by", "Owner One", "--resolution", "reviewed"]) == 0
   and RUN.main(["ticket-close", one, "--pool", str(POOL), "--closed-by", "Owner One", "--resolution", "again"]) == 2
   and one not in [t["ticket"] for t in monitor.tickets(POOL, open_only=True)],
   "run.py ticket-close closes a ticket once (exit code 0, then 2)")

# ---- the publication window (D-10)
ok(refresh.held(POOL, CLEAN) == ("", ""), "nothing published yet: a first benchmark version needs no window")
try:
    refresh.window(POOL, "")
    ok(False, "a window names who records it")
except refresh.RefreshError:
    pass
w0 = refresh.window(POOL, "Publisher One", as_of="2027-01-10", snapshot_id=A, when=WHEN)
ok(w0["decision"] == refresh.NEW and w0["quarter"] == "2027Q1" and w0["label"] == "2027Q1" and "no benchmark version" in w0["reason"],
   "publication window with nothing published yet: a new version is due, labelled by the quarter")
BR = POOL / "bench" / bench.REGISTER
BR.parent.mkdir(parents=True, exist_ok=True)
with open(BR, "w", newline="", encoding="utf-8") as f:
    w = csv.DictWriter(f, fieldnames=bench.REGISTER_COLS, lineterminator="\n")
    w.writeheader()
    w.writerow({"published": "2027-01-11T00:00:00Z", "snapshot_id": A, "label": "2027Q1", "g3": "PASS", "meritai_version": "test",
                "manifest_sha256": "", "withdrawn": "", "reason": ""})
PT = S["publication"]["texts"]
ok(refresh.held(POOL, CLEAN)[0] == PT["hold_no_window"].format(published=A, snapshot=CLEAN),
   "a version is published: another snapshot is not published before its window is recorded")
w1 = refresh.window(POOL, "Publisher One", as_of="2027-04-10", snapshot_id=A, when=WHEN)
ok(w1["decision"] == refresh.CARRIED and w1["label"] == "2027Q1" and w1["quarter"] == "2027Q2",
   "the published version's own snapshot: carried forward under its label")
w2 = refresh.window(POOL, "Publisher One", as_of="2027-04-10", snapshot_id=CLEAN, when=WHEN)
ok(w2["decision"] == refresh.NEW and float(w2["exposure_added"]) > 0.10 and NEWC not in w2["valuations_moved"].split()
   and len(w2["valuations_moved"].split()) == 5 and "later valuation date" in w2["reason"],
   f"a refresh that adds {float(w2['exposure_added']):.0%} of life-years and moves five valuations on: a new version is due")
keepc = dict(control.load("thresholds")["cadence"])
control.load("thresholds")["cadence"].update({"publish_if_exposure_added_min": 0.9, "publish_if_valuation_moves": False})
w3 = refresh.window(POOL, "Publisher One", as_of="2027-04-10", snapshot_id=CLEAN, when=WHEN)
control.load("thresholds")["cadence"].update(keepc)
ok(w3["decision"] == refresh.CARRIED and "under 90%" in w3["reason"] and len(refresh.windows(POOL)) == 4
   and "carried forward" in refresh.words(w3) and "new benchmark version is due" in refresh.words(w2),
   "under the exposure limit and with valuations not counted: carried forward; every window is in the register")
ok(refresh.held(POOL, CLEAN)[0] == PT["hold_carried"].format(quarter="2027Q2", reason=w3["reason"]),
   "the latest window carried the published version forward: the snapshot is not published this quarter")
# benchmarks of CLEAN stood in by a manifest that passes gate G3 with no files: what is tested is publish()'s hold
(POOL / "bench" / CLEAN).mkdir(parents=True, exist_ok=True)
(POOL / "bench" / CLEAN / "bench_manifest.json").write_text(json.dumps({"g3": "PASS", "files": {}, "base_files": {}}), encoding="utf-8")
try:
    bench.publish(POOL, CLEAN, label="2027Q2", published="2027-04-11T00:00:00Z")
    ok(False, "publish() is held to the window")
except bench.BenchError as e:
    ok(str(e) == PT["hold_carried"].format(quarter="2027Q2", reason=w3["reason"]), "the publish step itself refuses it (launcher 09)")
w4 = refresh.window(POOL, "Publisher One", as_of="2027-04-10", snapshot_id=CLEAN, when=WHEN)
ok(w4["decision"] == refresh.NEW and refresh.held(POOL, CLEAN) == ("", "2027Q2")
   and refresh.held(POOL, CLEAN, "spring issue")[0] == PT["hold_label"].format(label="2027Q2"),
   "a window that says 'new version' lets the snapshot be published, under the quarter's label and no other")
rowp = bench.publish(POOL, CLEAN, published="2027-04-11T00:00:00Z")
ok(rowp["label"] == "2027Q2" and bench.read_register(POOL)[-1]["snapshot_id"] == CLEAN, "published with the window's label")
w5 = refresh.window(POOL, "Publisher One", as_of="2027-05-20", snapshot_id=NEXT, when=WHEN)
ok(w5["decision"] == refresh.CARRIED and w5["reason"] == PT["quarter_done"].format(quarter="2027Q2", published=CLEAN)
   and refresh.held(POOL, NEXT)[0] == PT["hold_carried"].format(quarter="2027Q2", reason=w5["reason"]),
   "one version per quarter: a later window in the same quarter carries the published version forward, whatever the new snapshot adds")
w6 = refresh.window(POOL, "Publisher One", as_of="2027-07-05", snapshot_id=NEXT, when=WHEN)
ok(w6["decision"] == refresh.NEW and w6["label"] == "2027Q3" and w6["published_snapshot"] == CLEAN and refresh.held(POOL, NEXT) == ("", "2027Q3"),
   "the next quarter's window gives the next version its label")
ok(RUN.main(["window", "--pool", str(POOL), "--decided-by", "Publisher One", "--snapshot", NEXT]) == 0 and len(refresh.windows(POOL)) == 8,
   "run.py window records a window (exit code 0)")

# ---- what the page is given of this pool: models, monitoring, tickets, windows (read from the registers, no rule of its own)
from helpers import page  # noqa: E402
PG, gate = page(POOL)
inv = models.read_inventory(POOL, live=False)
tk = monitor.tickets(POOL)
n_of = lambda g: sum(c["gate"] == g for c in control.checks().values())
ok([(r["model"], r["version"], r["g4"], r["g5"], r["released"]) for r in PG["models"]] == [(r["model"], r["version"], r["g4"], r["g5"], r["released"]) for r in inv]
   and PG["stages"]["models"] == "ok" and all(r["card"].endswith("model_card.md") for r in PG["models"]),
   "the page lists the models as the inventory has them, each with its card")
g4, g5 = gate("G4"), gate("G5")
ok(g4 and all(len(s["checks"]) == n_of("G4") for s in g4) and all(len(s["checks"]) == n_of("G5") for s in g5)
   and {s["id"] for s in g4} == {r["version"] for r in inv if not r["withdrawn"]},
   "gates G4 and G5 on the page: every check of each model's report")
ok(PG["monitoring"]["open"] == sum(t["status"] == "open" for t in tk) > 0 and PG["stages"]["monitoring"] == "flag"
   and [t["ticket"] for t in PG["monitoring"]["tickets"]] == [t["ticket"] for t in tk]
   and PG["monitoring"]["runs"][-1]["snapshot"] == monitor.whole_snapshots(POOL)[-1] and len(PG["monitoring"]["cycles"]) == len(monitor.cycles(POOL)),
   "monitoring on the page: the latest run, the tickets and the champion and challenger log as written; an open ticket shows as a Flag")
ok([w["label"] for w in PG["windows"]] == [w["label"] for w in refresh.windows(POOL)][-12:] and PG["published_now"]["label"] == rowp["label"] == "2027Q2"
   and PG["published_now"]["snapshot_id"] == CLEAN and PG["stages"]["bench"] == "ok",
   "the publication windows and the version published now (the one of the second quarter: the third's window is recorded, not yet published), as the registers have them")

done("test_monitor")

"""Fail-on-purpose cases: every BUILT gate check has planted failures it must catch and clean cases it must pass.
The registry test at the end fails if a built check has no cases here (CLAUDE.md rule).
"""
import hashlib
import json
import math
import hmac
import shutil

import pandas as pd
from helpers import (BASIS, as_csv, copy_run, done, edit_table, edit_parquet, ok, pack, read_table, staged,
                     test_keys, tmpdir, variety_pool)

from meritai import contract as K
from meritai import gates, pool
from meritai.checks.g1 import match_band, submission_use

EID = "784-1990-1234567-1"
SIX = ["Claim_Report_Status", "Treatment Country", "Activity Type", "COpt_1", "COpt_2", "COpt_3"]   # IP4-15


def _file(run, table):
    return K.find_table(run, table)


def _set(run, table, col, row, value):
    def fn(x):
        x.loc[row, col] = value
        return x
    edit_table(run, table, fn)


def _drop(run, table, *cols):
    edit_table(run, table, lambda x: x.drop(columns=list(cols)))


def _add_col(run, table, name, value):
    edit_table(run, table, lambda x: x.assign(**{name: value}))


MANIFESTS = ("run_manifest_premium", "run_manifest_claims")


def _unstamp(run):
    for t in MANIFESTS:
        edit_table(run, t, lambda x: x[x["Key"] != "contract_version"])


def _restamp(run, table, version):
    edit_table(run, table, lambda x: x.assign(Value=x["Value"].where(x["Key"] != "contract_version", version)))


def _restamp_all(run, version):
    for t in MANIFESTS:
        _restamp(run, t, version)


def _earlier(run, version, *absent):
    """The run as an earlier Merit wrote it: CSV tables, its stamp, without the fact_claims columns added since."""
    as_csv(run)
    _restamp_all(run, version)
    if absent:
        _drop(run, "fact_claims", *absent)


def _ragged(run, table, extra):
    as_csv(run)
    with open(_file(run, table), "a", encoding="utf-8") as f:
        f.write(extra + "\n")


def _cut(run, table):
    """A Parquet file whose copy stopped half way."""
    p = _file(run, table)
    p.write_bytes(p.read_bytes()[:-200])


def _hash_keys(run):
    def fn(x):
        for c in ("MemKey", "PolKey", "LifeKey", "ClaimantKey"):
            if c in x:
                x[c] = [hmac.new(b"synthetic-secret", v.encode(), hashlib.sha256).hexdigest() for v in x[c]]
        return x
    for t in ("dim_life", "fact_claims"):
        edit_table(run, t, fn)


def _empty_csv(run, table, keep_header):
    p = _file(as_csv(run), table)
    p.write_text(p.read_text(encoding="utf-8").splitlines()[0] + "\n" if keep_header else "", encoding="utf-8")


def run_check(cid, run, **ctx):
    gates.built()
    return gates.REGISTRY[cid]({"run_dir": run, **ctx})


d, truth = pack()

CASES = {
    "G1.1": [
        ("stamped with the pinned version (Merit v7.3.2+) -> PASS", lambda r: None, "PASS"),
        ("unstamped (Merit before v7.3.2) -> FLAG (interim rule, HANDOVER Q1)", lambda r: _unstamp(r), "FLAG"),
        ("stamped with another version -> STOP", lambda r: _restamp(r, "run_manifest_premium", "IP4-7"), "STOP"),
        ("conflicting stamps across manifests -> STOP", lambda r: _restamp(r, "run_manifest_claims", "IP4-7"),
         "STOP"),
        ("column missing -> STOP", lambda r: _drop(r, "fact_claims", "PayerShare"), "STOP"),
        ("date not yyyy-mm-dd -> STOP", lambda r: _set(r, "fact_member_month", "MonthStart", 0, "2026-7-1"), "STOP"),
        ("date with a time -> STOP", lambda r: _set(r, "dim_life", "CovStart", 0, "2026-07-01 13:45:00"), "STOP"),
        ("decimal in an integer column -> STOP", lambda r: _set(r, "dim_life", "UWY", 1, "2025.5"), "STOP"),
        ("hex in an integer column -> STOP", lambda r: _set(r, "dim_life", "CovDays", 1, "0x7E9"), "STOP"),
        ("infinite double -> STOP", lambda r: _set(r, "fact_claims", "PayerShare", 0, "inf"), "STOP"),
        ("table missing -> STOP", lambda r: _file(r, "cf_selected").unlink(), "STOP"),
        ("manifest missing -> STOP", lambda r: [_file(r, t).unlink() for t in MANIFESTS], "STOP"),
        ("exceptions file lacks a contract column -> STOP", lambda r: _drop(r, "exceptions", "Message"), "STOP"),
        ("a run of the previous pin (IP4-15, CSV files) -> INFO (default in use, Q27)", lambda r: _earlier(r, "IP4-15"), "INFO"),
        ("IP4-15 and lacking one of its columns -> STOP", lambda r: _earlier(r, "IP4-15", "COpt_2"), "STOP"),
        ("IP4-15 stamp on Parquet files -> INFO", lambda r: _restamp_all(r, "IP4-15"), "INFO"),
        ("the pinned version's tables exported as CSV -> PASS", as_csv, "PASS"),
        ("stamped IP4-14, none of the six claims fields -> INFO (default in use, Q15)",
         lambda r: _earlier(r, "IP4-14", *SIX), "INFO"),
        ("stamped IP4-14 with the six claims fields present anyway -> INFO",
         lambda r: _earlier(r, "IP4-14"), "INFO"),
        ("stamped IP4-14 and lacking the visit payer share (an IP4-14 column) -> STOP",
         lambda r: _earlier(r, "IP4-14", *SIX, "VisitPayerShare"), "STOP"),
        ("stamped IP4-13, no visit payer share and none of the six claims fields -> INFO (owner 2026-11-30, Q14)",
         lambda r: _earlier(r, "IP4-13", *SIX, "VisitPayerShare"), "INFO"),
        ("stamped IP4-13 and lacking another contract column -> STOP",
         lambda r: _earlier(r, "IP4-13", *SIX, "VisitPayerShare", "PayerShare"), "STOP"),
        ("stamped IP4-12 (not accepted) -> STOP", lambda r: _earlier(r, "IP4-12"), "STOP"),
        ("stamped with an older pin (IP4-11) -> STOP", lambda r: _earlier(r, "IP4-11"), "STOP"),
        ("exceptions lacks its premium amount (IP4-12) -> STOP",
         lambda r: _drop(r, "exceptions", "Gross Premium"), "STOP"),
        ("exceptions_claims lacks its payer share (IP4-12) -> STOP",
         lambda r: _drop(r, "exceptions_claims", "Payer Share"), "STOP"),
        ("dim_life lacks an optional field column (IP4-12) -> STOP", lambda r: _drop(r, "dim_life", "Opt_3"), "STOP"),
        ("dim_life lacks the reinsured share (IP4-13) -> STOP", lambda r: _drop(r, "dim_life", "ReinsuredPct"), "STOP"),
        ("fact_claims lacks the visit payer share (IP4-14) -> STOP",
         lambda r: _drop(r, "fact_claims", "VisitPayerShare"), "STOP"),
        ("fact_claims lacks one of the six claims fields (IP4-15) -> STOP",
         lambda r: _drop(r, "fact_claims", "COpt_2"), "STOP"),
        ("fact_claims lacks the report status (IP4-15) -> STOP",
         lambda r: _drop(r, "fact_claims", "Claim_Report_Status"), "STOP"),
        ("visit payer share not a number -> STOP", lambda r: _set(r, "fact_claims", "VisitPayerShare", 0, "n/a"), "STOP"),
        ("reinsured share not a number -> STOP", lambda r: _set(r, "dim_life", "ReinsuredPct", 0, "100%"), "STOP"),
        ("ragged row -> STOP", lambda r: _ragged(r, "fact_member_month", f"1,2,3,{EID}"), "STOP"),
        ("empty CSV file -> STOP", lambda r: _empty_csv(r, "ultimates", False), "STOP"),
        ("header-only CSV table reads (no rows) -> PASS", lambda r: _empty_csv(r, "ultimates", True), "PASS"),
        ("empty Parquet file -> STOP", lambda r: _file(r, "ultimates").write_bytes(b""), "STOP"),
        ("Parquet file cut short -> STOP", lambda r: _cut(r, "fact_claims"), "STOP"),
        ("recon Parquet file cut short -> STOP", lambda r: _cut(r, "recon_claims"), "STOP"),
        ("Parquet table with no rows -> PASS", lambda r: edit_table(r, "ultimates", lambda x: x.iloc[:0]), "PASS"),
    ],
    "G1.4": [
        ("clean -> PASS", lambda r: None, "PASS"),
        ("keys replaced by keyed hashes -> PASS (no false positive on hex tokens)", _hash_keys, "PASS"),
        ("long decimals and codes are not identifiers -> PASS",
         lambda r: (_set(r, "dim_life", "Contract Name", 3, "13.068493151"),
                    _set(r, "dim_life", "Plan / Category", 4, "0.7841990123456712"),
                    _set(r, "fact_claims", "ICD Code", 0, "S72.001A")), "PASS"),
        ("Emirates ID in a text column -> STOP", lambda r: _set(r, "dim_life", "Contract Name", 3, EID), "STOP"),
        ("Emirates ID without dashes -> STOP", lambda r: _set(r, "fact_claims", "ICD Description", 1, "784199012345671"),
         "STOP"),
        ("Emirates ID after a label -> STOP", lambda r: _set(r, "dim_life", "Plan / Category", 2, f"EID No.{EID}"),
         "STOP"),
        ("Emirates ID in a numeric column -> STOP", lambda r: _set(r, "fact_claims", "SrcOrder", 0, "784199012345671"),
         "STOP"),
        ("Emirates ID as a column header -> STOP", lambda r: _add_col(r, "dim_life", EID, ""), "STOP"),
        ("e-mail address -> STOP", lambda r: _set(r, "dim_life", "Distribution", 5, "someone@example.com"), "STOP"),
        ("UAE mobile, spaced -> STOP", lambda r: _set(r, "fact_claims", "Provider Name", 2, "050 123 4567"), "STOP"),
        ("UAE mobile after 'Tel.' -> STOP", lambda r: _set(r, "fact_claims", "Provider Name", 2, "Tel.0501234567"),
         "STOP"),
        ("UAE mobile, 971 without + -> STOP", lambda r: _set(r, "fact_claims", "Provider Name", 2, "971501234567"),
         "STOP"),
        ("UAE mobile, +971 (0) form -> STOP", lambda r: _set(r, "dim_life", "Contract Name", 1, "+971 (0)50 123 4567"),
         "STOP"),
        ("identifier in an optional field (Opt_2, raw cedant text) -> STOP",
         lambda r: _set(r, "dim_life", "Opt_2", 0, EID), "STOP"),
        ("identifier in a claims optional field (COpt_1, raw source text, IP4-15) -> STOP",
         lambda r: _set(r, "fact_claims", "COpt_1", 0, EID), "STOP"),
        ("phone number in the treatment country (raw source text, IP4-15) -> STOP",
         lambda r: _set(r, "fact_claims", "Treatment Country", 1, "050 123 4567"), "STOP"),
        ("identifier in an exceptions message -> STOP",
         lambda r: _set(r, "exceptions", "Message", 0, "member +971501234567 not found"), "STOP"),
        ("identifier in a recon value -> STOP", lambda r: _set(r, "recon_premium", "rows_in", 0, "784199012345671"), "STOP"),
        ("identifier in an extra recon column -> STOP", lambda r: _add_col(r, "recon_claims", "note", "050 123 4567"),
         "STOP"),
        ("identifier in a manifest value -> STOP",
         lambda r: _set(r, "run_manifest_premium", "Value", 0, "contact 0501234567"), "STOP"),
        ("identifier in a CSV table (Merit before v13) -> STOP", lambda r: _set(as_csv(r), "cf_selected", "Source", 0, EID), "STOP"),
        ("unreadable table -> STOP", lambda r: _ragged(r, "exceptions", f"a,b,c,d,e,f,g,{EID}"), "STOP"),
    ],
}

LEAKS = (EID, "784199012345671", "@example", "0501234567", "050 123 4567", "784-1990")
for cid, cases in CASES.items():
    for label, mutate, expect in cases:
        run = copy_run(d)
        mutate(run)
        res = run_check(cid, run)
        ok(res.status == expect, f"{cid}: {label} (got {res.status}: {res.message[:70]})")
        blob = res.message + " " + " ".join(str(x) for x in res.details)
        ok(not any(s in blob for s in LEAKS), f"{cid}: {label}: no value or unknown header echoed")
        g = gates.run_gate("G1", {"run_dir": run}, "X", allow_incomplete=True)
        xl, md = gates.write_report([g], run.parent / "rep", "r")
        ok(not any(s in md.read_text(encoding="utf-8") for s in LEAKS), f"{cid}: {label}: report free of values")

run = copy_run(d)
res = run_check("G1.4", run, allowed_columns={"dim_life": ["LifeID"]})
ok(res.status == "STOP" and "outside the allowed list" in res.message, "G1.4: column outside the allow-list -> STOP")


# =====================================================================================================================
# P2: the checks that run on the anonymised submission of a run and on the pool (G1.2, G1.4 with the allow-list,
# G1.5 - G1.8). A case = (label, set up the pool or None, change the run or None, change the submission or None, expect).
# =====================================================================================================================
KEYS = test_keys(truth)
NAMES = tuple(c["name"] for c in truth["cedants"].values())


def _measure(table, measure, value):
    return lambda r: _set(r, table, measure, 0, value)


def _wide(col, fn):
    return lambda r: edit_table(r, "recon_claims", lambda x: x.assign(**{col: [fn(v) for v in x[col]]}))


def _exception(code, severity="Stop", table="exceptions"):
    def fn(x):
        row = {c: "" for c in x.columns}
        row.update({"Code": code, "Severity": severity, "TPA": "NAS", "Message": f"member {EID} of 0501234567 not found"})
        return pd.concat([x, pd.DataFrame([row])])
    return lambda r: edit_table(r, table, fn)


def _in_pool(valuation=None):
    """Put C01's run into the pool first (optionally as an earlier valuation)."""
    def fn(pl):
        run = copy_run(d)
        if valuation:
            for f in ("run_manifest_premium", "run_manifest_claims"):
                edit_table(run, f, lambda x: x.assign(Value=x["Value"].where(x["Key"] != "valuation_date", valuation)))
        r = pool.ingest(run, pl, "P001", KEYS, basis=BASIS, approved_by="test", allow_incomplete=True,
                        ingest_time="2026-01-01T00:00:00Z")
        assert r["decision"] == "accepted", r["reason_codes"]
    return fn


def _match(lines=None, share=None, out_of_cover=0, only=None, drop=None, received=1000):
    """Rewrite the claims recon so that each TPA (or only the n-th) reports `received` claim lines and a payer share of
    `received`, of which `lines` lines and `share` payer share are linked to a member, `out_of_cover` of the lines as
    out-of-cover. The claims tie of G1.2 is kept (all paid, nothing outstanding)."""
    def fn(x):
        for i in range(len(x)):
            if only is not None and i != only:
                continue
            x.loc[i, ["claim_lines_in", "payer_share_in", "paid_in", "os_in"]] = [str(float(received))] * 3 + ["0.0"]
            if lines is not None:
                x.loc[i, ["matched_lines", "out_of_cover_lines", "unmatched_lines"]] = [
                    str(float(lines - out_of_cover)), str(float(out_of_cover)), str(float(received - lines))]
            if share is not None:
                x.loc[i, "matched_share"] = str(float(share))
        return x.drop(columns=drop or [])
    return lambda r: edit_table(r, "recon_claims", fn)


def _twice_tpa(r):
    """A second claims-recon row for the first TPA, written in lower case: the pool reads both as the same TPA."""
    edit_table(r, "recon_claims", lambda x: pd.concat([x.iloc[:1].assign(TPA=x["TPA"].iloc[0].lower(), matched_lines="0.0",
                                                                         matched_share="0.0"), x]).reset_index(drop=True))


def _sub(table, sql):
    return lambda c: edit_parquet(c["submission_dir"] / f"{table}.parquet", sql)


CASES2 = {
    "G1.2": [
        ("clean run -> PASS", None, None, None, "PASS"),
        ("fan-out difference 0.02 on one measure -> STOP", None, _measure("recon_premium", "FanDiff_EarnedLY_Gross", "0.02"), None, "STOP"),
        ("fan-out difference of exactly 0.01 (must be under) -> STOP", None, _measure("recon_premium", "FanDiff_EarnedPrem_Net", "-0.01"), None, "STOP"),
        ("fan-out difference 0.009 -> PASS", None, _measure("recon_premium", "FanDiff_EarnedPrem_Net", "0.009"), None, "PASS"),
        ("no FanDiff measure in the premium recon -> STOP", None,
         lambda r: edit_table(r, "recon_premium", lambda x: x.drop(columns=[c for c in x if c.startswith("FanDiff_")])), None, "STOP"),
        ("payer share in differs from paid in + OS in -> STOP", None, _wide("paid_in", lambda v: repr(float(v) + 5.0)), None, "STOP"),
        ("claims recon lacks OS in -> STOP", None,
         lambda r: edit_table(r, "recon_claims", lambda x: x.drop(columns=["os_in"])), None, "STOP"),
        ("a recon value that is not a number -> STOP", None, _wide("matched_lines", lambda v: "n/a"), None, "STOP"),
        ("Merit Stop finding E-FANOUT (its message holds identifiers) -> STOP", None, _exception("E-FANOUT"), None, "STOP"),
        ("Merit Stop finding in the claims file -> STOP", None, _exception("E-CF-RANGE", table="exceptions_claims"), None, "STOP"),
        ("a code that is not a Merit code, Severity Stop -> STOP", None, _exception("see 050 123 4567"), None, "STOP"),
        ("Merit's match-rate Stop E-CL-MATCHRATE: left to G1.3, which bands the rate (R1) -> PASS", None,
         _exception("E-CL-MATCHRATE", table="exceptions_claims"), None, "PASS"),
        ("Merit's Stop below 50% linked, E-CL-MATCHLOW: not left to G1.3 -> STOP", None,
         _exception("E-CL-MATCHLOW", table="exceptions_claims"), None, "STOP"),
        ("a Flag finding -> PASS", None, _exception("W-RI-NOTLISTED", "Flag"), None, "PASS"),
        ("two recon rows that read as the same TPA -> STOP (the tie cannot be checked)", None, _twice_tpa, None, "STOP"),
    ],
    "G1.3": [
        ("clean run, 98% planted -> PASS (full use)", None, None, None, "PASS"),
        ("exactly 95% of lines and of payer share linked -> PASS (full use)", None, _match(950, 950), None, "PASS"),
        ("94.9% of lines, all payer share -> INFO (restricted)", None, _match(949, 1000), None, "INFO"),
        ("all lines, 94.9% of payer share: count and amount must both pass -> INFO (restricted)", None,
         _match(1000, 949), None, "INFO"),
        ("exactly 85% of both -> INFO (restricted)", None, _match(850, 850), None, "INFO"),
        ("84.9% of lines -> STOP (rejected)", None, _match(849, 1000), None, "STOP"),
        ("84.9% of payer share -> STOP (rejected)", None, _match(1000, 849), None, "STOP"),
        ("out-of-cover lines count as linked (95% with 200 of them out of cover) -> PASS", None,
         _match(950, 950, out_of_cover=200), None, "PASS"),
        ("one TPA at 80%, the run as a whole at 96%: banded on the whole run -> PASS, the TPA is named", None,
         lambda r: (_match(4000, 4000, received=4000, only=0)(r), _match(800, 800, only=1)(r)), None, "PASS"),
        ("one TPA drags the whole run to 90% -> INFO (restricted)", None,
         lambda r: (_match(1000, 1000, only=0)(r), _match(800, 800, only=1)(r)), None, "INFO"),
        ("the recon lacks the out-of-cover lines measure -> STOP", None, _match(1000, 1000, drop=["out_of_cover_lines"]), None,
         "STOP"),
        ("the recon lacks the linked payer share -> STOP", None, _match(1000, 1000, drop=["matched_share"]), None, "STOP"),
        ("a linked-lines value that is not a number -> STOP", None, _wide("matched_lines", lambda v: "n/a"), None, "STOP"),
        ("no claim line received -> STOP (cannot be measured)", None, _match(0, 0, received=0), None, "STOP"),
        ("payer share received is negative (reversals outweigh) -> STOP (cannot be measured)", None,
         lambda r: (_match(1000, 1000)(r), _wide("payer_share_in", lambda v: "-5.0")(r)), None, "STOP"),
        ("no claims recon in the run -> STOP", None,
         lambda r: K.find_table(r, "recon_claims").unlink(), None, "STOP"),
        ("more lines linked than received (a recon that does not add up) -> STOP", None,
         lambda r: (_match(1000, 1000)(r), _wide("out_of_cover_lines", lambda v: "1000.0")(r)), None, "STOP"),
        ("one TPA with more lines linked than received, hidden in a run that adds up to 99% -> STOP", None,
         lambda r: (_match(3900, 4000, received=4000, only=0)(r), _match(1050, 1000, only=1)(r)), None, "STOP"),
        ("more payer share linked than received (the lines not linked are net reversals) -> PASS, said in the result", None,
         _match(1000, 1200), None, "PASS"),
        ("two recon rows that read as the same TPA -> STOP (neither is dropped unseen)", None, _twice_tpa, None, "STOP"),
        ("one TPA with no claims of its own, the other fully linked -> PASS, the TPA is named as not measured", None,
         lambda r: (_match(1000, 1000, only=0)(r), _match(0, 0, received=0, only=1)(r)), None, "PASS"),
        ("Merit's match-rate Stop on a TPA whose two rates are in the full band (Merit's absolute-share test) -> STOP", None,
         lambda r: (_match(960, 1000)(r), _exception("E-CL-MATCHRATE", table="exceptions_claims")(r)), None, "STOP"),
        ("Merit's match-rate Stop on a TPA that is under 95% on its own, the run at 96% -> PASS (explained)", None,
         lambda r: (_match(4000, 4000, received=4000, only=1)(r), _match(800, 800, only=0)(r),
                    _exception("E-CL-MATCHRATE", table="exceptions_claims")(r)), None, "PASS"),
    ],
    "G1.4": [
        ("clean submission, allow-list applied -> PASS", None, None, None, "PASS"),
        ("identifiers only in columns that do not leave the run (contract name, optional field, date of birth) -> PASS", None,
         lambda r: (_set(r, "dim_life", "Contract Name", 3, EID), _set(r, "dim_life", "Opt_2", 0, "someone@example.com"),
                    _set(r, "fact_claims", "COpt_1", 0, "050 123 4567"), _set(r, "fact_claims", "ICD Description", 1, EID)),
         None, "PASS"),
        ("identifiers typed into text columns the pool keeps (Network, FOC): held back as unlisted -> PASS", None,
         lambda r: (_set(r, "dim_life", "Network", 2, EID), _set(r, "fact_claims", "FOC", 5, "Tel.0501234567")), None, "PASS"),
        ("e-mail in a manifest value: written as 'invalid' -> PASS", None,
         lambda r: _set(r, "run_manifest_premium", "Value", 2, "someone@example.com"), None, "PASS"),
        ("Emirates ID in a manifest value the submission copies (digits and dashes pass its shape) -> STOP", None,
         lambda r: _set(r, "run_manifest_premium", "Value", 2, EID), None, "STOP"),
        ("Emirates ID as a number in a recon value -> STOP", None,
         _measure("recon_premium", "rows_in", "784199012345671"), None, "STOP"),
        ("an identifier written into the submission after the export -> STOP", None, None,
         _sub("dim_life", "SELECT * REPLACE ('050 123 4567' AS \"Relation\") FROM t"), "STOP"),
        ("a column outside the allow-list in the submission -> STOP", None, None,
         _sub("dim_life", "SELECT *, 'x' AS \"Member Name\" FROM t"), "STOP"),
    ],
    "G1.5": [
        ("clean -> PASS", None, None, None, "PASS"),
        ("a claim line missing from the submission -> STOP", None, None,
         _sub("fact_claims", "SELECT * FROM t WHERE claim_line_token <> (SELECT min(claim_line_token) FROM t)"), "STOP"),
        ("a payer share changed by one fils in the submission -> STOP", None, None,
         _sub("fact_claims", "SELECT * REPLACE (CASE WHEN claim_line_token = (SELECT min(claim_line_token) FROM t) "
                             "THEN \"PayerShare\" + 0.01 ELSE \"PayerShare\" END AS \"PayerShare\") FROM t"), "STOP"),
        ("life-years of one member-month changed in the ninth decimal -> STOP", None, None,
         _sub("fact_member_month", "SELECT * REPLACE (CASE WHEN \"LifeID\" = 1 THEN \"EarnedLY_Gross\" + 0.000000002 "
                                   "ELSE \"EarnedLY_Gross\" END AS \"EarnedLY_Gross\") FROM t"), "STOP"),
        ("a member-month doubled in the submission -> STOP", None, None,
         _sub("fact_member_month", "SELECT * FROM t UNION ALL SELECT * FROM t WHERE \"LifeID\" = 1"), "STOP"),
        ("a table missing from the submission -> STOP", None, None,
         lambda c: (c["submission_dir"] / "cf_selected.parquet").unlink(), "STOP"),
    ],
    "G1.6": [
        ("first time in the pool -> PASS", None, None, None, "PASS"),
        ("the same submission is already in the pool -> STOP", _in_pool(), None, None, "STOP"),
        ("the same cedant with other content -> PASS (G1.7 flags it)", _in_pool(),
         lambda r: _set(r, "fact_claims", "FOC", 0, "Accident"), None, "PASS"),
    ],
    "G1.7": [
        ("first run of the cedant -> PASS", None, None, None, "PASS"),
        ("an earlier valuation of the cedant is in the pool -> PASS", _in_pool("2025-12-31"), None, None, "PASS"),
        ("the cedant's run at this valuation is in the pool, other content -> FLAG", _in_pool(),
         lambda r: _set(r, "fact_claims", "FOC", 0, "Accident"), None, "FLAG"),
    ],
    "G1.8": [
        ("maturity of the latest UW year is reported -> INFO", None, None, None, "INFO"),
        ("an earlier valuation date -> INFO", None,
         lambda r: [edit_table(r, f, lambda x: x.assign(Value=x["Value"].where(x["Key"] != "valuation_date", "2026-02-28")))
                    for f in ("run_manifest_premium", "run_manifest_claims")], None, "INFO"),
    ],
}

for cid, cases in CASES2.items():
    for label, setup, before, after, expect in cases:
        pl = tmpdir("meritai_pool_")
        if setup:
            setup(pl)
        run = copy_run(d)
        if before:
            before(run)
        ctx = staged(run, KEYS, pool_dir=pl)
        if after:
            after(ctx)
        gates.built()
        res = gates.REGISTRY[cid](ctx)
        ok(res.status == expect, f"{cid}: {label} (got {res.status}: {res.message[:70]})")
        g = gates.run_gate("G1", ctx, ctx["submission"]["submission_id"], allow_incomplete=True)
        xl, md = gates.write_report([g], pl / "rep", "r")
        blob = res.message + " " + " ".join(str(x) for x in res.details) + md.read_text(encoding="utf-8")
        ok(not any(s in blob for s in LEAKS + NAMES), f"{cid}: {label}: no value, name or unknown header in the result or the report")

r8 = gates.REGISTRY["G1.8"](staged(copy_run(d), KEYS))
last = int(read_table(d / "C01" / "04_Outputs", "dim_life")["UWY"].astype(int).max())
ok(r8.value == (2026 - last) * 12 + 6, f"G1.8: months from 1 January {last} to the valuation month 2026-06 = {r8.value}")
for cid in ("G1.2", "G1.3", "G1.5", "G1.6", "G1.7", "G1.8"):
    res = gates.REGISTRY[cid]({"run_dir": copy_run(d)})
    ok(res.status == "STOP" and "not given" in res.message, f"{cid}: run without its anonymised submission -> STOP, said plainly")
ok(match_band(0.97, 0.96) == "full" and match_band(0.97, 0.90) == "restricted"
   and match_band(0.85, 0.99) == "restricted" and match_band(0.849, 0.99) == "reject"
   and match_band(0.95, 0.95) == "full", "G1.3 banding (D-2): count and amount must both pass")
ok("G1.3" in gates.built(), "G1.3 is built: the rate of pool.json g1_3 on Merit's recon columns")
# what G1.3 says, and the tag later streams read
run = copy_run(d)
(_match(1000, 1000, only=0)(run), _match(800, 800, only=1)(run))
r13 = gates.REGISTRY["G1.3"](staged(run, KEYS))
ok(r13.value == 0.9 and r13.threshold == 0.95 and "90.00% of claim lines and 90.00% of payer share" in r13.message
   and "level benchmarks only" in r13.message, f"G1.3: the restricted result names both rates and the use ({r13.message[:90]})")
tp = [x for x in r13.details if x["kind"] == "TPA"]
ok([x["band"] for x in tp] == ["full", "reject"] and tp[1]["count_rate"] == 0.8 and tp[1]["tpa"] in r13.message
   and tp[0]["tpa"] not in r13.message.split("on its own:")[1], "G1.3: each TPA's own rate is in the details; the weak one is named")
ok(submission_use([r13]) == "restricted", "G1.3: the submission is tagged restricted")
run = copy_run(d)
(_match(4000, 4000, received=4000, only=0)(run), _match(800, 800, only=1)(run))
r13 = gates.REGISTRY["G1.3"](staged(run, KEYS))
tp = [x for x in r13.details if x["kind"] == "TPA"]
ok(r13.status == "PASS" and "used fully; below 95% on its own: " + tp[1]["tpa"] in r13.message and tp[1]["band"] == "reject",
   f"G1.3: a run in the full band names the TPA that is not ({r13.message[-60:]})")
run = copy_run(d)
(_match(1000, 1000, only=0)(run), _match(0, 0, received=0, only=1)(run))
r13 = gates.REGISTRY["G1.3"](staged(run, KEYS))
tp = [x for x in r13.details if x["kind"] == "TPA"]
ok(tp[1]["band"] == "not measurable" and "no rate of its own" in r13.message and "below 95%" not in r13.message,
   "G1.3: a TPA with nothing received is named as not measured, not as weak")
run = copy_run(d)
_match(1000, 1200)(run)
r13 = gates.REGISTRY["G1.3"](staged(run, KEYS))
ok("net reversals" in r13.message and "120.00% of payer share" in r13.message, "G1.3: a payer share above 100% is said, with its cause")
run = copy_run(d)
(_match(960, 1000)(run), _exception("E-CL-MATCHRATE", table="exceptions_claims")(run))
c13 = staged(run, KEYS)
r13 = gates.REGISTRY["G1.3"](c13)
ok(r13.status == "STOP" and "do not" in r13.message and "without regard to sign" in r13.message and submission_use([r13]) == ""
   and gates.REGISTRY["G1.2"](c13).status == "PASS",
   "G1.3: Merit's match-rate Stop that the two rates do not explain stops the run here, since G1.2 left it to this check")
run = copy_run(d)
_match(9499996, 10000000, received=10000000)(run)
r13 = gates.REGISTRY["G1.3"](staged(run, KEYS))
ok(r13.status == "INFO" and r13.value < r13.threshold == 0.95, f"G1.3: the value shown beside the threshold is never rounded up to it ({r13.value})")
run = copy_run(d)
_match(94999, 100000, received=100000)(run)
r13 = gates.REGISTRY["G1.3"](staged(run, KEYS))
ok(r13.status == "INFO" and "94.99% of claim lines" in r13.message and "95.00% of claim" not in r13.message,
   "G1.3: a rate just under a band is never shown rounded up to it")
r13 = gates.REGISTRY["G1.3"](staged(copy_run(d), KEYS))
ok(submission_use([r13]) == "full" and submission_use([]) == "", "G1.3: a full-use submission is tagged full; no G1.3 result, no tag")
run = copy_run(d)
_match(849, 1000)(run)
r13 = gates.REGISTRY["G1.3"](staged(run, KEYS))
ok(r13.status == "STOP" and submission_use([r13]) == "" and "rejected" in r13.message, "G1.3: a rejected run carries no use tag")
want = truth["cedants"]["C01"]
r13 = gates.REGISTRY["G1.3"](staged(copy_run(d), KEYS))
sub13 = [x for x in r13.details if x["kind"] == "submission"][0]
ok(abs(sub13["count_rate"] - want["lines_matched"] / want["lines_reported"]) < 1e-6
   and abs(sub13["amount_rate"] - want["amount_matched"] / want["amount_reported"]) < 1e-6,
   "G1.3: the measured rates are the rates the generator drew (truth.json), by lines and by payer share")
# R1: G1.3 governs the match rate, so G1.2 leaves Merit's match-rate Stop to it; without G1.3 the code is a Stop again
run = copy_run(d)
_exception("E-CL-MATCHRATE", table="exceptions_claims")(run)
c13 = staged(run, KEYS)
r12 = gates.REGISTRY["G1.2"](c13)
ok(r12.status == "PASS" and "left to G1.3" in r12.message, "G1.2: with G1.3 built, E-CL-MATCHRATE is left to it (HANDOVER R1)")
impl13 = gates.REGISTRY.pop("G1.3")
r12 = gates.REGISTRY["G1.2"](c13)
gates.REGISTRY["G1.3"] = impl13
ok(r12.status == "STOP", "G1.2: were G1.3 out of the build, E-CL-MATCHRATE would be a Stop: nothing else guards the match rate")
# the whole gate on a run in each band: the planted runs of the pack
for label, change, outcome, decision, use in (
        ("full", None, "PASS", "accepted", "full"),
        ("restricted (with Merit's match-rate Stop on it, as Merit writes below 95%)",
         lambda r: (_match(900, 900)(r), _exception("E-CL-MATCHRATE", table="exceptions_claims")(r)), "PASS", "accepted", "restricted"),
        ("rejected", lambda r: (_match(800, 800)(r), _exception("E-CL-MATCHRATE", table="exceptions_claims")(r)), "STOP", "rejected", None)):
    run, pl = copy_run(d), tmpdir("meritai_pool_")
    if change:
        change(run)
    r = pool.ingest(run, pl, "P001", KEYS, basis=BASIS, approved_by="test", ingest_time="2026-01-01T00:00:00Z")
    ok(r["gate"].outcome == outcome and r["decision"] == decision and r.get("use") == use
       and (decision == "accepted" or r["reason_codes"] == ["G1.3"]),
       f"gate G1 on a {label} run -> {outcome}, {decision} (got {r['gate'].outcome}, {r['reason_codes']})")
    ok(pool.read_register(pl)[-1]["use"] == (use or ""), f"the ingest register carries the use of a {label} run")

# =====================================================================================================================
# P2: gate G2 on a pool whose cedants each carry one planted condition (helpers.variety_pool).
# A case = (label, cedant, change a copy of the base tables or None, expect).
# =====================================================================================================================
VPOOL, SNAP, BASE, _ = variety_pool()


def _base(table, sql):
    return lambda b: edit_parquet(b / f"{table}.parquet", sql)


def _drop_rows(file, pid, metric):
    def fn(b):
        x = pd.read_csv(b / file, dtype=str, keep_default_na=False)
        x[~((x["pool_id"] == pid) & (x["metric"] == metric))].to_csv(b / file, index=False)
    return fn


def _blank_z(pid):
    def fn(b):
        x = pd.read_csv(b / "comparability.csv", dtype=str, keep_default_na=False)
        hit = (x["pool_id"] == pid) & (x["metric"] == "burning_cost_per_ly")
        x.loc[hit, ["value", "robust_z"]] = ""
        x.to_csv(b / "comparability.csv", index=False)
    return fn


CASES3 = {
    "G2.1": [
        ("base tables as built -> PASS", "P001", None, "PASS"),
        ("a member-month missing from the exposure table -> STOP", "P001",
         _base("exposure", "SELECT * FROM t WHERE NOT (pool_id = 'P001' AND \"LifeID\" = 1 AND month = (SELECT min(month) FROM t WHERE pool_id = 'P001' AND \"LifeID\" = 1))"), "STOP"),
        ("earned premium of one member-month changed -> STOP", "P002",
         _base("exposure", "SELECT * REPLACE (CASE WHEN pool_id = 'P002' AND \"LifeID\" = 1 THEN \"EarnedPrem_Gross\" + 0.01 ELSE \"EarnedPrem_Gross\" END AS \"EarnedPrem_Gross\") FROM t"), "STOP"),
        ("an ultimate claim amount changed -> STOP", "P003",
         _base("claims", "SELECT * REPLACE (CASE WHEN claim_line_token = (SELECT min(claim_line_token) FROM t WHERE pool_id = 'P003') THEN ultimate_amount * 1.5 ELSE ultimate_amount END AS ultimate_amount) FROM t"), "STOP"),
        ("claim lines of the cedant doubled -> STOP", "P004",
         _base("claims", "SELECT * FROM t UNION ALL SELECT * FROM t WHERE pool_id = 'P004'"), "STOP"),
        ("another cedant's rows changed -> PASS for this one", "P001",
         _base("claims", "SELECT * FROM t WHERE pool_id <> 'P006'"), "PASS"),
    ],
    "G2.2": [
        ("basis declared, every life AED / UAE -> PASS", "P001", None, "PASS"),
        ("a basis field not declared -> STOP", "P002", None, "STOP"),
        ("a basis value that is not an allowed one -> STOP", "P003", None, "STOP"),
        ("three lives in another currency -> STOP (proposed, HANDOVER R4)", "P004", None, "STOP"),
    ],
    "G2.3": [
        ("unmapped at most 2% on every factor with a pool list -> PASS", "P001", None, "PASS"),
        ("an unknown network on 1 life in 20 -> FLAG", "P004", None, "FLAG"),
        ("an unknown network on 1 life in 5 -> FLAG, factor left out of models", "P005", None, "FLAG"),
        ("a relation outside its closed list on 1 life in 3 (a factor the crosswalk does not map) -> FLAG", "P004", None, "FLAG"),
    ],
    "G2.4": [
        ("no factor above 5% Not Available -> PASS", "P001", None, "PASS"),
        ("gender Not Available on 1 life in 8 -> FLAG", "P003", None, "FLAG"),
    ],
    "G2.5": [
        ("burning cost close to the pool -> PASS", "P001", None, "PASS"),
        ("claims x 30 -> FLAG", "P006", None, "FLAG"),
        ("no burning cost can be formed -> FLAG", "P001", _drop_rows("comparability.csv", "P001", "burning_cost_per_ly"), "FLAG"),
        ("a group with no mature month, so no burning cost and no z -> FLAG", "P001", _blank_z("P001"), "FLAG"),
    ],
    "G2.6": [
        ("the cedant holds most of some cells -> FLAG", "P001", None, "FLAG"),
        ("no cell where the cedant holds more than half -> PASS", "P001",
         _base("dominance", "SELECT * REPLACE (CASE WHEN top_pool_id = 'P001' THEN 0.5 ELSE top_share END AS top_share) FROM t"), "PASS"),
    ],
    "G2.7": [
        ("immature months counted, never dropped -> INFO", "P001", None, "INFO"),
        ("Bornhuetter-Ferguson months counted as assumed -> INFO", "P005", None, "INFO"),
    ],
}

for cid, cases in CASES3.items():
    for label, pid, change, expect in cases:
        b = BASE
        if change:
            b = tmpdir("meritai_base_") / "b"
            shutil.copytree(BASE, b)
            change(b)
        ctx = {"pool_dir": VPOOL, "snapshot": SNAP, "base_dir": b, "pool_id": pid}
        res = gates.REGISTRY[cid](ctx)
        ok(res.status == expect, f"{cid}: {label} (got {res.status}: {res.message[:70]})")
        g = gates.run_gate("G2", ctx, pid)
        xl, md = gates.write_report([g], tmpdir("meritai_rep_"), "r")
        blob = res.message + " " + " ".join(str(x) for x in res.details) + md.read_text(encoding="utf-8")
        ok(not any(s in blob for s in NAMES), f"{cid}: {label}: no cedant name in the result or the report")

ctx = {"pool_dir": VPOOL, "snapshot": SNAP, "base_dir": BASE}
r3 = gates.REGISTRY["G2.3"]({**ctx, "pool_id": "P005"})
ok("left out of models for this cedant: network_tier" in r3.message, "G2.3: above 10% the message names the factor left out of models")
r7 = gates.REGISTRY["G2.7"]({**ctx, "pool_id": "P005"})
ok("(0 TPA-month(s)" not in r7.message and r7.value >= 1, "G2.7: the assumed-loss-ratio months are counted")
ok("have no development factor from Merit" in r7.message and "not recognised" in r7.message
   and "no development factor" not in gates.REGISTRY["G2.7"]({**ctx, "pool_id": "P001"}).message,
   "G2.7: months left out for want of a development factor, or for an unknown method wording, are counted (Q21)")
gp = gates.run_gate("G2", {**ctx, "pool_id": "P001"}, "P001")
ok(gp.outcome == "FLAG" and all(x.status != "NOT_BUILT" for x in gp.results), "gate G2 is complete: every check built; a Flag waits for the pool owner")

# the submission's files changed after the snapshot: G2.1 stops
pl2 = tmpdir("meritai_pool_") / "p"
shutil.copytree(VPOOL, pl2)
s1 = next(s for s in SNAP["submissions"] if s["folder"] == SNAP["current"]["P001"])
f = pl2 / s1["path"] / "recon_premium.csv"
f.write_text(f.read_text(encoding="utf-8") + "X,Y,1.0\n", encoding="utf-8")
res = gates.REGISTRY["G2.1"]({"pool_dir": pl2, "snapshot": SNAP, "base_dir": BASE, "pool_id": "P001"})
ok(res.status == "STOP" and "changed since the snapshot" in res.message, "G2.1: a submission file changed after the snapshot -> STOP")
for cid in CASES3:
    res = gates.REGISTRY[cid]({"pool_dir": VPOOL})
    ok(res.status == "STOP" and "not given" in res.message, f"{cid}: run without a snapshot and base tables -> STOP, said plainly")
res = gates.REGISTRY["G2.1"]({**ctx, "pool_id": "P099"})
ok(res.status == "STOP", "G2.1: a cedant with no current submission -> STOP")

# =====================================================================================================================
# P3: gate G3 on the benchmark tables of a clean pool (helpers.bench_pool).
# A case = (label, change a copy of the benchmark folder or None, expect, extra context or None).
# =====================================================================================================================
from helpers import bench_pool  # noqa: E402
from meritai import bench, control  # noqa: E402

BPOOL, BSNAP, BBASE, _ = bench_pool()
_, BENCH = bench.build(BPOOL)


def _bq(table, sql):
    return lambda b: edit_parquet(b / f"{table}.parquet", sql)


def _trend_rows(fn):
    def change(b):
        x = pd.read_csv(b / "trend.csv", dtype=str, keep_default_na=False)
        fn(x).to_csv(b / "trend.csv", index=False)
    return change


def _narrow(x):
    e = x["status"] == "estimated"
    x.loc[e, "hi"] = (x.loc[e, "lo"].astype(float) + 0.01).map(repr)
    x.loc[e, "width_pts"] = "1.0"
    x.loc[e, "label"] = ""
    return x


def _unlabel(x):
    x.loc[x["label"] == "indicative", "label"] = ""
    return x


def _previous(factor=None, drop=False):
    """A stand-in for the last published version: a copy whose client values are multiplied by factor."""
    d = tmpdir("meritai_prev_") / "prev"
    shutil.copytree(BENCH, d)
    if factor:
        edit_parquet(d / "benchmarks.parquet", f"SELECT * REPLACE (value_client * {factor} AS value_client) FROM t")
    if drop:
        (d / "benchmarks.parquet").unlink()
    return {"previous_dir": d}


def _ranges(r):
    return {"ranges": r}


TOTAL = "(SELECT min(cell_id) FROM t WHERE view = 'total')"
CASES4 = {
    "G3.1": [
        ("benchmark tables as built -> PASS", None, "PASS", None),
        ("the claims of one cell changed in the cube -> STOP",
         _bq("cube", f"SELECT * REPLACE (CASE WHEN cell_id = {TOTAL} THEN amount + 1000 ELSE amount END AS amount) FROM t"), "STOP", None),
        ("a cell missing from a member cut -> STOP",
         _bq("cube", "SELECT * FROM t WHERE NOT (view = 'gender' AND level = 0 AND gender = 'Male')"), "STOP", None),
        ("a whole view missing from every table -> STOP",
         lambda b: [edit_parquet(b / f"{tb}.parquet", "SELECT * FROM t WHERE cell_id NOT LIKE 'rating|%'")
                    for tb in ("cube", "benchmarks", "cell_cedants")], "STOP", None),
        ("the finest level of a cut missing from every table -> STOP",
         lambda b: [edit_parquet(b / f"{tb}.parquet", "SELECT * FROM t WHERE cell_id NOT LIKE 'age_band|0|%'")
                    for tb in ("cube", "benchmarks", "cell_cedants")], "STOP", None),
        ("the per-cedant table no longer adds up to the cube -> STOP",
         _bq("cell_cedants", "SELECT * REPLACE (amount * 3 AS amount) FROM t"), "STOP", None),
        ("one cedant's claims moved to another inside every cell (totals unchanged) -> STOP",
         _bq("cell_cedants", """SELECT * REPLACE (CASE WHEN pool_id = 'P001' THEN 0.0 WHEN pool_id = 'P002'
                                THEN sum(CASE WHEN pool_id IN ('P001', 'P002') THEN amount ELSE 0 END) OVER (PARTITION BY cell_id)
                                ELSE amount END AS amount) FROM t"""), "STOP", None),
        ("a benchmark row for a cell the cube does not hold -> STOP",
         _bq("benchmarks", f"SELECT * REPLACE (CASE WHEN cell_id = {TOTAL} THEN 'total|0|UAE|Nowhere' ELSE cell_id END AS cell_id) FROM t"),
         "STOP", None),
        ("one cedant's visits tripled in the cube and the per-cedant table alike -> STOP",
         lambda b: (edit_parquet(b / "cell_cedants.parquet", "SELECT * REPLACE (CASE WHEN pool_id = 'P001' THEN visits * 3 ELSE visits END AS visits) FROM t"),
                    edit_parquet(b / "cube.parquet", "SELECT * REPLACE (visits * 1.5 AS visits) FROM t")), "STOP", None),
        ("the spread of visit costs behind the credibility changed -> STOP",
         _bq("cell_cedants", "SELECT * REPLACE (severity_sumsq * 50 AS severity_sumsq) FROM t"), "STOP", None),
        ("own values that are not the cell's sums -> STOP",
         _bq("benchmarks", "SELECT * REPLACE (own_value * 1.5 AS own_value) FROM t"), "STOP", None),
        ("a cell whose level above does not exist -> STOP",
         _bq("cube", "SELECT * REPLACE (CASE WHEN view = 'gender' AND level = 0 THEN 'gender|1|UAE|Nowhere|All' ELSE parent_id END AS parent_id) FROM t"),
         "STOP", None),
        ("the left-out months missing from the tie-out -> STOP",
         lambda b: (b / "tieout.csv").write_text("\n".join(x for x in (b / "tieout.csv").read_text(encoding="utf-8").split("\n")
                                                            if "immature" not in x), encoding="utf-8"), "STOP", None),
    ],
    "G3.2": [
        ("benchmark tables as built -> PASS", None, "PASS", None),
        ("a loss-ratio figure marked client-visible on a level one cedant holds more than 25% of -> STOP",
         _bq("benchmarks", "SELECT * REPLACE (CASE WHEN class = 'pricing' AND view = 'total' THEN true ELSE client_visible END AS client_visible) FROM t"),
         "STOP", None),
        ("one cedant holds nearly all of a cell shown to clients -> STOP",
         _bq("cell_cedants", "SELECT * REPLACE (CASE WHEN pool_id = 'P001' THEN ly * 1000 ELSE ly END AS ly) FROM t"), "STOP", None),
        ("a cell shown to clients has two cedants only -> STOP",
         _bq("cell_cedants", "SELECT * FROM t WHERE pool_id IN ('P001', 'P002')"), "STOP", None),
        ("a benefit shown to clients whose claims all come from one cedant -> STOP",
         _bq("cell_cedants", """SELECT * REPLACE (CASE WHEN cell_id LIKE 'benefit|0|%' AND pool_id <> 'P002' THEN 0.0 ELSE amount END AS amount,
                                                  CASE WHEN cell_id LIKE 'benefit|0|%' AND pool_id <> 'P002' THEN 0.0 ELSE visits END AS visits)
                                FROM t"""), "STOP", None),
        ("one cedant has most of the claims of a cell shown to clients, though not of its life-years -> STOP",
         _bq("cell_cedants", "SELECT * REPLACE (CASE WHEN pool_id = 'P001' THEN amount * 50 ELSE amount END AS amount) FROM t"), "STOP", None),
        ("a figure marked client-visible with no value -> STOP",
         _bq("benchmarks", f"SELECT * REPLACE (CASE WHEN cell_id = {TOTAL} AND class = 'loss_cost' THEN NULL ELSE value_client END AS value_client) FROM t"),
         "STOP", None),
        ("a provider's index marked client-visible -> STOP",
         _bq("provider_index", "SELECT * REPLACE (true AS client_visible) FROM t"), "STOP", None),
        ("a completion factor of a TPA with two cedants marked client-visible -> STOP",
         _bq("development", "SELECT * REPLACE (CASE WHEN cedants < 3 THEN true ELSE client_visible END AS client_visible) FROM t"), "STOP", None),
    ],
    "G3.3": [
        ("benchmark tables as built: thin cells take a wider level -> AUTO", None, "AUTO", None),
        ("a thin cell shown with its own value -> STOP",
         _bq("benchmarks", "SELECT * REPLACE (CASE WHEN z < 0.3 THEN false ELSE rolled_up END AS rolled_up) FROM t"), "STOP", None),
        ("a cell with a credibility above 1 -> STOP",
         _bq("cube", f"SELECT * REPLACE (CASE WHEN cell_id = {TOTAL} THEN 1.5 ELSE z END AS z) FROM t"), "STOP", None),
        ("a badge that is not the one its credibility gives -> STOP",
         _bq("benchmarks", "SELECT * REPLACE (CASE WHEN badge = 'Low' THEN 'High' ELSE badge END AS badge) FROM t"), "STOP", None),
        ("a credibility that is not the one the cell's visit costs give -> STOP",
         _bq("cell_cedants", "SELECT * REPLACE (severity_sumsq * 50 AS severity_sumsq) FROM t"), "STOP", None),
        ("a thin cell's own value in the column a client sees -> STOP",
         _bq("benchmarks", "SELECT * REPLACE (CASE WHEN z < 0.3 AND level = 0 AND view = 'age_gender' THEN cell_id ELSE used_cell_id_client END "
                           "AS used_cell_id_client) FROM t"), "STOP", None),
        ("a value said to come from no level -> STOP",
         _bq("benchmarks", f"SELECT * REPLACE (CASE WHEN cell_id = {TOTAL} THEN '' ELSE used_cell_id END AS used_cell_id) FROM t"), "STOP", None),
        ("only the figures that keep their own value -> PASS", _bq("benchmarks", "SELECT * FROM t WHERE NOT rolled_up"), "PASS", None),
    ],
    "G3.4": [
        ("benchmark tables as built: cells driven by one cedant -> FLAG", None, "FLAG", None),
        ("every cedant at the same cost per life-year -> PASS",
         _bq("cell_cedants", "SELECT * REPLACE (ly * 5000.0 AS amount) FROM t"), "PASS", None),
        ("one cedant at ten times the others' cost -> FLAG",
         _bq("cell_cedants", "SELECT * REPLACE (CASE WHEN pool_id = 'P001' THEN ly * 50000.0 ELSE ly * 5000.0 END AS amount) FROM t"), "FLAG", None),
    ],
    "G3.5": [
        ("first version, nothing published before -> PASS", None, "PASS", {"previous_dir": None}),
        ("the same values as the last published version -> PASS", None, "PASS", _previous),
        ("values 30% away from the last published version -> FLAG", None, "FLAG", lambda: _previous(1.3)),
        ("values 15% away from the last published version -> PASS", None, "PASS", lambda: _previous(1.15)),
        ("the last published version's table is gone -> STOP", None, "STOP", lambda: _previous(drop=True)),
    ],
    "G3.6": [
        ("benchmark tables as built: wide trend intervals labelled indicative -> AUTO", None, "AUTO", None),
        ("every trend interval one point wide -> PASS", _trend_rows(_narrow), "PASS", None),
        ("a wide trend interval without its label -> STOP", _trend_rows(_unlabel), "STOP", None),
    ],
    "G3.7": [
        ("no plausibility range set by the owner -> FLAG, nothing was checked", None, "FLAG", None),
        ("every value inside the owner's ranges -> PASS", None, "PASS", _ranges({"severity": [0, 1e9], "ultimate_loss_ratio": [0, 100]})),
        ("values outside the owner's range -> FLAG", None, "FLAG", _ranges({"severity": [0, 1]})),
        ("a value outside the range only in the column a client sees -> FLAG",
         _bq("benchmarks", f"SELECT * REPLACE (CASE WHEN cell_id = {TOTAL} AND measure = 'severity' THEN 2e9 ELSE value_client END AS value_client) FROM t"),
         "FLAG", _ranges({"severity": [0, 1e9]})),
        ("a range whose ends are the wrong way round -> STOP", None, "STOP", _ranges({"severity": [5, 1]})),
        ("a range for a measure that does not exist -> STOP", None, "STOP", _ranges({"sevrity": [0, 1]})),
    ],
}

TH37 = control.load("thresholds")["checks"]["G3.7"]
for cid, cases in CASES4.items():
    for label, change, expect, extra in cases:
        b = BENCH
        if change:
            b = tmpdir("meritai_bench_") / "b"
            shutil.copytree(BENCH, b)
            change(b)
        ctx3 = {"pool_dir": BPOOL, "snapshot": BSNAP, "base_dir": BBASE, "bench_dir": b, "previous_dir": None}
        keep = dict(TH37)
        if isinstance(extra, dict) and "ranges" in extra:
            TH37.update(extra)
        elif extra:
            ctx3.update(extra() if callable(extra) else extra)
        try:
            res = gates.REGISTRY[cid](ctx3)
        finally:
            TH37.clear()
            TH37.update(keep)
        ok(res.status == expect, f"{cid}: {label}  (got {res.status}: {res.message[:110]})")
ctx3 = {"pool_dir": BPOOL, "snapshot": BSNAP, "base_dir": BBASE, "bench_dir": BENCH, "previous_dir": None}
for cid in CASES4:
    res = gates.REGISTRY[cid]({"pool_dir": BPOOL})
    ok(res.status == "STOP" and "not given" in res.message, f"{cid}: run without the benchmark tables -> STOP, said plainly")
empty = tmpdir("meritai_bench_") / "none"
empty.mkdir()
res = gates.REGISTRY["G3.1"]({**ctx3, "bench_dir": empty})
ok(res.status == "STOP" and "missing" in res.message, "G3.1: a benchmark folder without its tables -> STOP")
r32 = gates.REGISTRY["G3.2"](ctx3)
ok("P00" not in json.dumps([r.details for r in gates.run_gate("G3", ctx3, BSNAP["snapshot_id"]).results if r.check_id != "G3.4"]),
   "G3 findings name cells and measures; only the leave-one-out finding names the cedant left out (a pool ID)")
g3 = gates.run_gate("G3", ctx3, BSNAP["snapshot_id"])
ok(g3.outcome == "FLAG" and all(x.status != "NOT_BUILT" for x in g3.results) and r32.status == "PASS",
   "gate G3 is complete: every check built; its Flags wait for the lead actuary")

# =====================================================================================================================
# P3: gate G7 on a client pack of the same pool (meritai/pack.py).
# A case = (label, change a copy of the client folder (the pack is in it) or None, expect, context changes or None).
# =====================================================================================================================
from helpers import sign_flags  # noqa: E402
from meritai import pack, position  # noqa: E402
from openpyxl import load_workbook  # noqa: E402

_, _, g3run = bench.build_gated(BPOOL)
bench.build_gated(BPOOL, signoffs=sign_flags([g3run], tmpdir("meritai_so_") / "g3.json", "Lead actuary"))
bench.publish(BPOOL, label="2026Q2", published="2026-07-01T00:00:00Z")
PMAN, PACK, _ = pack.build(BPOOL, "P005", prepared_by="Preparer One")
CLIENT = PACK.parent
WBN = PMAN["workbook"]


def _wb(fn):
    def change(c):
        wb = load_workbook(c / "pack" / WBN)
        fn(wb)
        wb.save(c / "pack" / WBN)
    return change


def _figs(fn):
    def change(c):
        x = pd.read_csv(c / "pack" / "figures.csv", dtype=str, keep_default_na=False)
        fn(x).to_csv(c / "pack" / "figures.csv", index=False)
    return change


def _fig(col, value, row=0):
    def fn(x):
        x.loc[row, col] = value
        return x
    return _figs(fn)


def _first(sheet="Position"):
    x = pd.read_csv(PACK / "figures.csv", dtype=str, keep_default_na=False)
    return x[x["sheet"] == sheet].iloc[0]


def _cell(sheet, addr, value):
    return _wb(lambda wb: wb[sheet].__setitem__(addr, value))


def _narr(fn):
    def change(c):
        p = c / "pack" / "narrative.md"
        p.write_text(fn(p.read_text(encoding="utf-8")), encoding="utf-8")
    return change


def _as_built(change):
    """A change the BUILD would have made (a fault in the pack code), not a hand edit: the manifest's fingerprints of
    the files as built follow it, so that the check under test is the one that has to catch it."""
    def both(c):
        change(c)
        sha = __import__("meritai.export", fromlist=["x"]).sha256_file
        mf = c / "pack" / "pack_manifest.json"
        man = json.loads(mf.read_text(encoding="utf-8"))
        man["built"] = {f: sha(c / "pack" / f) for f in man["built"]}
        mf.write_text(json.dumps(man), encoding="utf-8")
    return both


def _review(**over):
    def change(c):
        sha = __import__("meritai.export", fromlist=["x"]).sha256_file
        rv = {"reviewer": "Reviewer Two", "role": "Second actuary", "date": "2026-07-02",
              "files": {f: sha(c / "pack" / f) for f in (WBN, "figures.csv", "narrative.md")}}
        rv.update(over)
        (c / "pack" / "peer_review.json").write_text(json.dumps({k: v for k, v in rv.items() if v is not None}), encoding="utf-8")
    return change


def _bench_copy(sql_by_table):
    def make():
        d = tmpdir("meritai_b7_") / "b"
        shutil.copytree(BENCH, d)
        for tb, sql in sql_by_table.items():
            edit_parquet(d / f"{tb}.parquet", sql)
        return {"bench_dir": d}
    return make


def _pool_copy(fn):
    """The same pool with its register of published versions changed."""
    def make():
        d = tmpdir("meritai_p7_") / "p"
        shutil.copytree(BPOOL, d)
        reg = d / "bench" / bench.REGISTER
        x = pd.read_csv(reg, dtype=str, keep_default_na=False)
        fn(x).to_csv(reg, index=False)
        return {"pool_dir": d}
    return make


F1, FB = _first("Position"), _first("Benchmarks")
OTHER = "High" if F1["badge"] != "High" else "Low"
CASES5 = {
    "G7.1": [
        ("the pack as built -> PASS", None, "PASS", None),
        ("a number in the workbook that no table holds -> STOP", _as_built(_cell("Position", "F2", 1234.5)), "STOP", None),
        ("a figure in the workbook that differs from its table -> STOP",
         _as_built(_cell("Position", F1["cell"], float(F1["value"]) * 1.01)), "STOP", None),
        ("text where the list names a figure -> STOP", _as_built(_cell("Position", F1["cell"], "about right")), "STOP", None),
        ("a sentence typed into the finished workbook by hand -> STOP", _cell("Cover", "A20", "A competitor is at ninety percent."), "STOP", None),
        ("the narrative reworded by hand, no number changed -> STOP", _narr(lambda s: s.replace("The basis of preparation", "The basis")), "STOP", None),
        ("a workbook without one of the template's sheets -> STOP", _as_built(_wb(lambda wb: wb.__delitem__("Disclaimer"))), "STOP", None),
        ("a figure listed twice -> STOP", _as_built(_figs(lambda x: pd.concat([x, x.iloc[[0]]], ignore_index=True))), "STOP", None),
        ("an output table changed after the pack was built -> STOP",
         lambda c: (c / "position.csv").write_text((c / "position.csv").read_text(encoding="utf-8") + "\n", encoding="utf-8"), "STOP", None),
        ("the benchmark version of the pack has been withdrawn -> STOP", None, "STOP",
         _pool_copy(lambda x: x.assign(withdrawn="2026-08-01T00:00:00Z", reason="rule changed"))),
        ("the snapshot was published again after the pack was built -> STOP", None, "STOP",
         _pool_copy(lambda x: x.assign(published="2026-09-01T00:00:00Z"))),
        ("the register names another manifest than the one the pack was built on -> STOP", None, "STOP",
         _pool_copy(lambda x: x.assign(manifest_sha256="0" * 64))),
        ("a listed figure that names no row of its table -> STOP", _as_built(_fig("key", "UAE|Nowhere")), "STOP", None),
        ("a listed figure whose value is not the table's -> STOP", _as_built(_fig("value", "1.0")), "STOP", None),
    ],
    "G7.2": [
        ("the pack as built -> PASS", None, "PASS", None),
        ("the badge beside a figure removed from the workbook -> STOP", _cell("Position", F1["badge_cell"], None), "STOP", None),
        ("a badge that is none of High, Medium, Low -> STOP", _fig("badge", "Certain"), "STOP", None),
        ("the basis beside a figure removed from the workbook -> STOP", _cell("Position", F1["basis_cell"], None), "STOP", None),
        ("a figure listed with no basis -> STOP", _fig("basis", ""), "STOP", None),
        ("a badge raised in the workbook and in the list alike, not the output table's -> STOP",
         lambda c: (_fig("badge", OTHER)(c), _cell("Position", F1["badge_cell"], OTHER)(c)), "STOP", None),
        ("a pack with no figure at all -> STOP", _figs(lambda x: x.iloc[0:0]), "STOP", None),
    ],
    "G7.3": [
        ("the pack as built -> PASS", None, "PASS", None),
        ("a number added to the narrative -> STOP", _narr(lambda s: s + "\nThe market grew by 7.5% a year.\n"), "STOP", None),
        ("a figure altered in the narrative -> STOP", _narr(lambda s: s.replace(_first()["shown"], "9,999.9", 1) if _first()["shown"] in s
                                                              else s + " 9,999.9"), "STOP", None),
        ("a narrative with no number -> PASS", _narr(lambda s: "The pack sets out the position."), "PASS", None),
    ],
    "G7.4": [
        ("the pack as built -> PASS", None, "PASS", None),
        ("another cedant of the pool named in the workbook -> STOP", _cell("Basis", "A30", "Compare with P001."), "STOP", None),
        ("another cedant of the pool named in the narrative -> STOP", _narr(lambda s: s + "\nP002 is cheaper.\n"), "STOP", None),
        ("the client has become the majority of the levels shown -> STOP", None, "STOP",
         _bench_copy({"cell_cedants": "SELECT * REPLACE (CASE WHEN pool_id = 'P005' THEN ly * 1000 ELSE ly END AS ly) FROM t"})),
        ("figures that gate G3 did not clear for a client (no longer client-visible) -> STOP", None, "STOP",
         _bench_copy({"benchmarks": "SELECT * REPLACE (false AS client_visible) FROM t"})),
        ("the benchmark table's own values are not the ones in the pack -> STOP", None, "STOP",
         _bench_copy({"benchmarks": "SELECT * REPLACE (own_value * 1.5 AS own_value) FROM t"})),
        ("one cedant has most of the claims of the levels shown -> STOP", None, "STOP",
         _bench_copy({"cell_cedants": "SELECT * REPLACE (CASE WHEN pool_id = 'P001' THEN amount * 50 ELSE amount END AS amount) FROM t"})),
        ("a benefit in the pack whose claims all come from one other cedant -> STOP", None, "STOP",
         _bench_copy({"cell_cedants": """SELECT * REPLACE (CASE WHEN cell_id LIKE 'benefit|0|%' AND pool_id <> 'P002' THEN 0.0 ELSE amount END AS amount,
                                         CASE WHEN cell_id LIKE 'benefit|0|%' AND pool_id <> 'P002' THEN 0.0 ELSE visits END AS visits) FROM t"""})),
        ("a market badge in the pack that is not the cell's -> STOP",
         lambda c: (_figs(lambda x: x.assign(badge=x["badge"].where(x["table"] != "client_benchmarks.csv", "Low")))(c)), "STOP",
         _bench_copy({"cube": "SELECT * REPLACE (1.0::DOUBLE AS z, 'High' AS badge) FROM t"})),
        ("a level shown rests on two cedants only -> STOP", None, "STOP",
         _bench_copy({"cell_cedants": "SELECT * FROM t WHERE pool_id IN ('P001', 'P002')"})),
    ],
    "G7.5": [
        ("not yet reviewed -> STOP", None, "STOP", None),
        ("reviewed by a second actuary -> PASS", _review(), "PASS", None),
        ("reviewed by the person who prepared it -> STOP", _review(reviewer="preparer one"), "STOP", None),
        ("a review record with no date -> STOP", _review(date=None), "STOP", None),
        ("a review record in another role -> STOP", _review(role="Pool owner"), "STOP", None),
        ("the workbook changed after the review -> STOP",
         lambda c: (_review()(c), _cell("Cover", "D9", "late change")(c)), "STOP", None),
        ("the narrative changed after the review -> STOP",
         lambda c: (_review()(c), _narr(lambda s: s + "\nOne more sentence.\n")(c)), "STOP", None),
        ("a review record of the workbook alone (as before 0.4.0) -> STOP",
         lambda c: (c / "pack" / "peer_review.json").write_text(json.dumps({"reviewer": "Reviewer Two", "role": "Second actuary",
                    "date": "2026-07-02", "workbook_sha256": "x"}), encoding="utf-8"), "STOP", None),
        ("a review record that cannot be read -> STOP", lambda c: (c / "pack" / "peer_review.json").write_text("{", encoding="utf-8"), "STOP", None),
    ],
}

for cid, cases in CASES5.items():
    for label, change, expect, extra in cases:
        c = CLIENT
        if change:
            c = tmpdir("meritai_client_") / "c"
            shutil.copytree(CLIENT, c)
            change(c)
        ctx7 = {"pool_dir": BPOOL, "pool_id": "P005", "client_dir": c, "pack_dir": c / "pack", "bench_dir": BENCH}
        if extra:
            ctx7.update(extra())
        res = gates.REGISTRY[cid](ctx7)
        ok(res.status == expect, f"{cid}: {label}  (got {res.status}: {res.message[:110]})")
ctx7 = {"pool_dir": BPOOL, "pool_id": "P005", "client_dir": CLIENT, "pack_dir": PACK, "bench_dir": BENCH}
for cid in CASES5:
    res = gates.REGISTRY[cid]({"pool_dir": BPOOL})
    ok(res.status == "STOP" and "not given" in res.message, f"{cid}: run without a pack -> STOP, said plainly")
res = gates.REGISTRY["G7.1"]({**ctx7, "pack_dir": tmpdir("meritai_nopack_")})
ok(res.status == "STOP" and "manifest" in res.message, "G7.1: a folder that holds no pack -> STOP")
g7 = gates.run_gate("G7", ctx7, "P005")
ok(g7.outcome == "STOP" and all(x.status != "NOT_BUILT" for x in g7.results) and [x.check_id for x in g7.results if x.status == "STOP"] == ["G7.5"],
   "gate G7 is complete: every check built; a new pack stops only for want of its review")

# =====================================================================================================================
# P4 and P5: gates G4 and G5 on the models fitted on the demonstration pool (meritai/modeldemo.py: planted effects).
# A case = (label, model, change a copy of the model's folder or None, expect, extra context or None).
# =====================================================================================================================
from meritai import export, modeldata, modeldemo, models  # noqa: E402

MD = control.load("models")
import helpers as _helpers  # noqa: E402
SIGNED_IN_FILE = _helpers.draft_specs()     # the suite starts from drafts, whatever the control file holds
for _m in models.MODELS:                                      # quick: in memory only
    MD[_m]["acceptance"]["G4.1"]["sample_policyholders"] = 40
MD["M2"]["bootstrap"]["resamples"] = 20
MPOOL = tmpdir("meritai_mpool_") / "pool"
MSID, _ = modeldemo.build(MPOOL, life_years=300000, policyholders=100)
MSNAP = pool.load_snapshot(MPOOL, MSID)
MDIR, MRUN = {}, {}
for _m in models.MODELS:
    _mm, MDIR[_m], MRUN[_m] = models.build_gated(MPOOL, _m, fitted_by="Fitter One", owner="Owner One", risk_rating="Medium",
                                                 next_review="2027-04-30")
REV_ROLE = control.load("gates")["gates"]["G5"]["signer"]
A2 = MD["M2"]["acceptance"]["G4.1"]


def _mt(table, fn):
    def change(d):
        f = d / f"{table}.csv"
        fn(pd.read_csv(f, dtype=str, keep_default_na=False)).to_csv(f, index=False, lineterminator="\n")
    return change


def _put(mask, **cols):
    """Set columns on the rows a mask picks: a value, or a function of the row."""
    def fn(x):
        x = x.copy()
        hit = mask(x)
        assert hit.any(), "the case changes no row"
        for c, v in cols.items():
            x.loc[hit, c] = x[hit].apply(lambda r: repr(float(v(r))) if callable(v) else v, axis=1)
        return x
    return fn


def _mrec(fn):
    def change(d):
        f = d / models.RECOVERY
        r = json.loads(f.read_text(encoding="utf-8"))
        fn(r)
        f.write_text(json.dumps(r, indent=1, sort_keys=True) + "\n", encoding="utf-8", newline="\n")
    return change


def _items(pred, n=None, **cols):
    def fn(r):
        hit = [i for i in r["items"] if pred(i)][:n]
        assert hit, "the case changes no item"
        for i in hit:
            for c, v in cols.items():
                i[c] = v(i) if callable(v) else v
    return fn


def _mcells(model, sql):
    return lambda d: edit_parquet(d / models.CELLS[model], sql)


def _all(*fns):
    return lambda d: [f(d) for f in fns]


def _mreview(model, after=None, **over):
    """The reviewer's record of the folder as it stands (what models.review writes once the second fit agrees)."""
    def change(d):
        man = json.loads((d / models.MANIFEST).read_text(encoding="utf-8"))
        r = {"reviewer": "Reviewer Two", "role": REV_ROLE, "date": "2026-12-25", "model_version": man["model_version"],
             "rerun": "identical", "files": {f: export.sha256_file(d / f) for f in models.reviewed(model) if (d / f).exists()}}
        r.update(over)
        (d / models.REVIEW).write_text(json.dumps(r, indent=1, sort_keys=True) + "\n", encoding="utf-8", newline="\n")
        if after:
            after(d)
    return change


def _inventory(fn):
    def extra():
        pl = tmpdir("meritai_minv_") / "pool"
        (pl / "models").mkdir(parents=True)
        fn(pd.read_csv(MPOOL / "models" / models.INVENTORY, dtype=str, keep_default_na=False)).to_csv(
            pl / "models" / models.INVENTORY, index=False, lineterminator="\n")
        return {"pool_dir": pl}
    return extra


def _mbase(sql):
    def extra():
        b = tmpdir("meritai_mbase_") / MSID
        shutil.copytree(MPOOL / "base" / MSID, b)
        edit_parquet(b / "claims.parquet", sql)
        return {"base_dir": b}
    return extra


def _card(fn):
    return lambda d: (d / models.CARD).write_text(fn((d / models.CARD).read_text(encoding="utf-8")), encoding="utf-8", newline="\n")


_big = lambda i: i["kind"] == "relativity" and i["basis"] == "relative"                      # noqa: E731
_thin = lambda i: i["kind"] == "relativity" and i["basis"] == "relative or interval"        # noqa: E731
_oot = lambda x: (x["kind"] == "out_of_time")                                               # noqa: E731
_ooc = lambda x: (x["kind"] == "out_of_cedant")                                             # noqa: E731
_act = lambda k=1.0: (lambda r: float(r["actual"]) * k)                                     # noqa: E731
_cost = lambda x: (x["part"] == "cost") & (x["status"] == "fitted")                         # noqa: E731
_rel = lambda k: (lambda r: float(r["relativity"]) * k)                                     # noqa: E731
_tight = _mt("m2_relativities", _put(_cost, lo=_rel(0.97), hi=_rel(1.03)))
_first_cost = lambda x: x.index == x[_cost(x)].index[0]                                     # noqa: E731
_lift_ok = _all(_mt("m2_lift", _put(lambda x: x["measure"] == "gini", model="0.30", one_way="0.25")),
                _mt("m2_lift", _put(lambda x: x["measure"] == "double_lift", model=_act(), one_way=_act(1.1))))
_m1_levels_ok = _mt("m1_holdout", _put(lambda x: _oot(x) & (x["group"] != "All"), expected=_act(), z="0.8"))
_m2_levels_ok = _mt("m2_levels", _put(lambda x: x["factor"] != "", expected=_act(), z="0.8"))
_m1_ooc_ok = _mt("m1_holdout", _put(lambda x: _ooc(x) & (x["group"] == "All"), expected=_act(), expected_no_trend=_act(1.1)))
_m2_ooc_ok = _mt("m2_holdout", _put(_ooc, expected=_act(), expected_pool=_act(1.2), expected_one_way=_act(1.1)))

CASES6 = {
    "G4.1": [
        ("M1 as fitted: every planted trend and seasonal factor found -> PASS", "M1", None, "PASS", None),
        ("M2 as fitted: every planted relativity found -> PASS", "M2", None, "PASS", None),
        ("M1: a trend two points from the planted one -> STOP", "M1",
         _mrec(_items(lambda i: i["kind"] == "trend" and i["group"] == "All", 1, found=lambda i: i["found"] + 0.02)), "STOP", None),
        ("M1: a month-of-year factor 5% off -> STOP", "M1",
         _mrec(_items(lambda i: i["kind"] == "season", 1, found=lambda i: i["found"] * 1.05)), "STOP", None),
        ("M2: a relativity of a large level 5% off -> STOP", "M2", _mrec(_items(_big, 1, found=lambda i: i["found"] * 1.05)), "STOP", None),
        ("M2: a thin level 5% off but inside its 90% interval -> PASS", "M2",
         _mrec(_items(_thin, 1, found=lambda i: i["planted"] * 1.05, lo=lambda i: i["planted"] * 0.9, hi=lambda i: i["planted"] * 1.2)),
         "PASS", None),
        ("M2: a thin level outside the tolerance and outside its interval -> STOP", "M2",
         _mrec(_items(_thin, 1, found=lambda i: i["planted"] * 1.3, lo=lambda i: i["planted"] * 1.2, hi=lambda i: i["planted"] * 1.4)),
         "STOP", None),
        ("M2: a large level 5% off is not excused by a wide interval -> STOP", "M2",
         _mrec(_items(_big, 1, found=lambda i: i["planted"] * 1.05, lo=lambda i: i["planted"] * 0.5, hi=lambda i: i["planted"] * 2)),
         "STOP", None),
        ("M2: the report's planted value is not the plant file's (found moved with it) -> STOP", "M2",
         _mrec(_items(_big, 1, planted=lambda i: i["planted"] * 1.5, found=lambda i: i["found"] * 1.5)), "STOP", None),
        ("M2: the lines of one planted effect are missing from the report -> STOP", "M2",
         _mrec(lambda r: r.update(items=[i for i in r["items"] if not (i["group"] == "OP" and i.get("part") == "frequency"
                                                                       and i.get("factor") == "age_band")])), "STOP", None),
        ("M1: the report has no line for all benefits together -> STOP", "M1",
         _mrec(lambda r: r.update(items=[i for i in r["items"] if i["group"] != "All"])), "STOP", None),
        ("M2: a report made under another spec version -> STOP", "M2", _mrec(lambda r: r.update(spec_version="MS-M2 0.0")), "STOP", None),
        ("M2: a sample smaller than the spec's minimum -> STOP", "M2",
         _mrec(lambda r: r["sample"].update(life_years=A2["min_life_years"] - 1)), "STOP", None),
        ("M2: a sample drawn from another plant file -> STOP", "M2", _mrec(lambda r: r["sample"].update(plant_version="X")), "STOP", None),
        ("M2: a benefit group that could not be fitted on the sample -> STOP", "M2",
         _mrec(lambda r: r.update(items=[i for i in r["items"] if i["group"] != "OP"]
                                  + [{"group": "OP", "kind": "fit", "what": "fit", "planted": None, "found": None,
                                      "basis": "fitted", "note": "did not converge"}])), "STOP", None),
        ("M2: a level marked 'not compared' that was not merged -> STOP", "M2",
         _mrec(_items(_big, 1, basis="not compared", planted=None, found=None)), "STOP", None),
        ("M2: an empty report -> STOP", "M2", _mrec(lambda r: r.update(items=[])), "STOP", None),
    ],
    "G4.2": [
        ("M1 as fitted -> PASS", "M1", None, "PASS", None),
        ("M2 as fitted -> PASS", "M2", None, "PASS", None),
        ("M1: a fit that did not converge -> STOP", "M1", _mt("m1_fit", _put(lambda x: x["group"] == "OP", converged="False")), "STOP", None),
        ("M1: a group not fitted because its model did not converge -> STOP", "M1",
         _mt("m1_fit", _put(lambda x: x["group"] == "OP", status="not fitted: the severity model did not converge", converged="False")),
         "STOP", None),
        ("M1: eleven months of the year in the data -> STOP", "M1", _mt("m1_fit", _put(lambda x: x["group"] == "OP", months_of_year="11")), "STOP", None),
        ("M1: one benefit group under the spec's minimum of months is left out, the rest stand -> PASS", "M1",
         _mt("m1_fit", _put(lambda x: x["group"] == "Optical", status="not fitted: 20 developed months, 24 needed (D-3)", converged="")),
         "PASS", None),
        ("M1: all benefits together not fitted -> STOP", "M1",
         _mt("m1_fit", _put(lambda x: x["group"] == "All", status="not fitted: 20 developed months, 24 needed (D-3)", converged="")),
         "STOP", None),
        ("M1: nothing fitted at all -> STOP", "M1", _mt("m1_fit", _put(lambda x: x["group"] != "", status="not fitted: x", converged="")), "STOP", None),
        ("M2: a level of the model under 1% of exposure -> STOP", "M2",
         _mt("m2_relativities", _put(lambda x: (x["benefit"] == "OP") & (x["part"] == "frequency") & (x["factor"] == "age_band")
                                     & (x["group"] == x[(x["benefit"] == "OP") & (x["part"] == "frequency") & (x["factor"] == "age_band")
                                                        & (x["group"] != "")]["group"].iloc[-1]), exposure_share="0.002")), "STOP", None),
        ("M2: newborns at 0.2% of exposure, kept apart by the owner's decision of 24 Dec -> PASS", "M2",
         _mt("m2_relativities", _put(lambda x: (x["factor"] == "age_band") & (x["group"] == "00-01"), exposure_share="0.002")), "PASS", None),
        ("M2: under the D-3 minimum nothing is fitted -> STOP", "M2",
         _mt("m2_fit", lambda x: x.iloc[[0]].assign(benefit="All", status="not fitted: 1,000 life-years from 6 full-use cedant(s)", converged="")),
         "STOP", None),
        ("M2: a benefit group whose model did not converge -> STOP", "M2",
         _mt("m2_fit", _put(lambda x: x["benefit"] == "OP", status="not fitted: the frequency model did not converge", converged="False")),
         "STOP", None),
    ],
    "G4.3": [
        ("M1 as fitted: visits balance and tie to the base tables -> PASS", "M1", None, "PASS", None),
        ("M2 as fitted: visits and balanced cost equal actual -> PASS", "M2", None, "PASS", None),
        ("M1: fitted visits 1% above actual -> STOP", "M1",
         _mcells("M1", """SELECT * REPLACE (CASE WHEN "group" = 'OP' THEN fitted_visits * 1.01 ELSE fitted_visits END AS fitted_visits) FROM t"""),
         "STOP", None),
        ("M1: the fit table's visits are not the cells' -> STOP", "M1",
         _mt("m1_fit", _put(lambda x: x["group"] == "OP", actual_visits=lambda r: float(r["actual_visits"]) * 1.01)), "STOP", None),
        ("M1: fitted cost 2% from actual is shown, not stopped (the projection starts from actual cost) -> PASS", "M1",
         _all(_mcells("M1", """SELECT * REPLACE (CASE WHEN "group" = 'OP' THEN fitted_cost * 1.02 ELSE fitted_cost END AS fitted_cost) FROM t"""),
              _mt("m1_fit", _put(lambda x: x["group"] == "OP", fitted_cost=lambda r: float(r["fitted_cost"]) * 1.02))), "PASS", None),
        ("M1: the cells of one month are missing -> STOP", "M1", _mcells("M1", "SELECT * FROM t WHERE midx <> (SELECT max(midx) FROM t)"), "STOP", None),
        ("M1: the base tables hold a visit the cells do not -> STOP", "M1", None, "STOP",
         _mbase("SELECT * REPLACE (ultimate_count + CASE WHEN claim_no = 1 THEN 5 ELSE 0 END AS ultimate_count) "
                "FROM (SELECT *, row_number() OVER (ORDER BY pool_id, \"LifeID\", incurred_month, benefit) AS claim_no FROM t)")),
        ("M2: fitted cost 1% from actual after the balancing factor -> STOP", "M2",
         _mcells("M2", "SELECT * REPLACE (CASE WHEN benefit = 'OP' THEN fitted_cost * 1.01 ELSE fitted_cost END AS fitted_cost) FROM t"), "STOP", None),
        ("M2: fitted visits 1% from actual -> STOP", "M2",
         _mcells("M2", "SELECT * REPLACE (CASE WHEN benefit = 'OP' THEN fitted_visits * 1.01 ELSE fitted_visits END AS fitted_visits) FROM t"), "STOP", None),
        ("M2: a balancing factor of 1.02, outside the band -> STOP", "M2",
         _mt("m2_fit", _put(lambda x: x["benefit"] == "OP", balance_factor="1.02", fitted_cost_unbalanced=lambda r: float(r["actual_cost"]) / 1.02)),
         "STOP", None),
        ("M2: the recorded factor does not bring the cost to actual -> STOP", "M2",
         _mt("m2_fit", _put(lambda x: x["benefit"] == "OP", balance_factor="1.005")), "STOP", None),
        ("M2: the base tables hold cost the cells do not -> STOP", "M2", None, "STOP",
         _mbase("SELECT * REPLACE (ultimate_amount * 1.01 AS ultimate_amount) FROM t")),
    ],
    "G4.4": [
        ("M1: the owner reads the trends and the seasonal pattern -> FLAG", "M1", None, "FLAG", None),
        ("M2: the owner reads the relativities and their groupings -> FLAG", "M2", None, "FLAG", None),
        ("M1: nothing fitted, nothing to review -> STOP", "M1", _mt("m1_fit", _put(lambda x: x["group"] != "", status="not fitted: x", converged="")), "STOP", None),
    ],
    "G4.5": [
        ("M1 has no one-way table: not applicable -> PASS", "M1", None, "PASS", None),
        ("M2: every relativity at its one-way value -> PASS", "M2", _mt("m2_relativities", lambda x: x.assign(one_way=x["relativity"])), "PASS", None),
        ("M2: one relativity 30% from its one-way value -> FLAG", "M2",
         _all(_mt("m2_relativities", lambda x: x.assign(one_way=x["relativity"])),
              _mt("m2_relativities", _put(_first_cost, one_way=_rel(1 / 1.3)))), "FLAG", None),
        ("M2: a gap of 10% is inside the limit -> PASS", "M2",
         _all(_mt("m2_relativities", lambda x: x.assign(one_way=x["relativity"])),
              _mt("m2_relativities", _put(_first_cost, one_way=_rel(1 / 1.1)))), "PASS", None),
    ],
    "G4.6": [
        ("M1: the trend's interval one point wide -> PASS", "M1", _mt("m1_trend", _put(lambda x: x["component"] == "pmpm", width_pts="1.0")), "PASS", None),
        ("M1: the trend's interval five points wide -> FLAG", "M1",
         _mt("m1_trend", _put(lambda x: (x["component"] == "pmpm") & (x["group"] == "All"), width_pts="5.0")), "FLAG", None),
        ("M1: a wide interval on one benefit group only is shown, not flagged (D-5 is about the market trend) -> PASS", "M1",
         _all(_mt("m1_trend", _put(lambda x: x["component"] == "pmpm", width_pts="1.0")),
              _mt("m1_trend", _put(lambda x: (x["component"] == "pmpm") & (x["group"] == "OP"), width_pts="9.0"))), "PASS", None),
        ("M1: no interval on the market trend -> FLAG", "M1",
         _mt("m1_trend", _put(lambda x: (x["component"] == "pmpm") & (x["group"] == "All"), width_pts="")), "FLAG", None),
        ("M2: every interval 6% of its estimate -> PASS", "M2", _tight, "PASS", None),
        ("M2: one interval 40% of its estimate -> FLAG", "M2",
         _all(_tight, _mt("m2_relativities", _put(_first_cost, lo=_rel(0.8), hi=_rel(1.2)))), "FLAG", None),
        ("M2: a relativity of the model with no interval -> FLAG", "M2",
         _all(_tight, _mt("m2_relativities", _put(_first_cost, lo="", hi=""))), "FLAG", None),
    ],
    "G5.1": [
        ("M1: the held-out year at actual / expected 1.00 -> PASS", "M1",
         _mt("m1_holdout", _put(lambda x: _oot(x) & (x["group"] == "All"), expected=_act())), "PASS", None),
        ("M2: the held-out year at 1.00 -> PASS", "M2", _mt("m2_holdout", _put(lambda x: _oot(x) & (x["benefit"] == "All"), expected=_act())), "PASS", None),
        ("M1: the held-out year at 1.06 -> STOP", "M1",
         _mt("m1_holdout", _put(lambda x: _oot(x) & (x["group"] == "All"), expected=_act(1 / 1.06))), "STOP", None),
        ("M2: the held-out year at 0.94 -> STOP", "M2",
         _mt("m2_holdout", _put(lambda x: _oot(x) & (x["benefit"] == "All"), expected=_act(1 / 0.94))), "STOP", None),
        ("M1: the held-out year could not be scored -> STOP", "M1",
         _mt("m1_holdout", _put(lambda x: _oot(x) & (x["group"] == "All"), expected="")), "STOP", None),
        ("M2: no out-of-time holdout in the table -> STOP", "M2", _mt("m2_holdout", lambda x: x[~_oot(x)]), "STOP", None),
        ("M1: a benefit group off by 20% does not decide the whole holdout -> PASS", "M1",
         _all(_mt("m1_holdout", _put(lambda x: _oot(x) & (x["group"] == "All"), expected=_act())),
              _mt("m1_holdout", _put(lambda x: _oot(x) & (x["group"] == "OP"), expected=_act(1 / 1.2)))), "PASS", None),
    ],
    "G5.2": [
        ("M1: every credible benefit group at 1.00 -> PASS", "M1", _m1_levels_ok, "PASS", None),
        ("M1: a credible benefit group at 1.20 -> FLAG", "M1",
         _all(_m1_levels_ok, _mt("m1_holdout", _put(lambda x: _oot(x) & (x["group"] == "OP"), expected=_act(1 / 1.2)))), "FLAG", None),
        ("M1: a group at 1.20 with Z of 0.3 is not held against the band -> PASS", "M1",
         _all(_m1_levels_ok, _mt("m1_holdout", _put(lambda x: _oot(x) & (x["group"] == "OP"), expected=_act(1 / 1.2), z="0.3"))), "PASS", None),
        ("M2: every credible level at 1.00 -> PASS", "M2", _m2_levels_ok, "PASS", None),
        ("M2: a credible level at 0.85 -> FLAG", "M2",
         _all(_m2_levels_ok, _mt("m2_levels", _put(lambda x: x.index == 0, expected=_act(1 / 0.85)))), "FLAG", None),
        ("M2: a credible level that could not be scored -> FLAG", "M2",
         _all(_m2_levels_ok, _mt("m2_levels", _put(lambda x: x.index == 0, expected=""))), "FLAG", None),
        ("M2: a level at 0.85 with Z of 0.49 -> PASS", "M2",
         _all(_m2_levels_ok, _mt("m2_levels", _put(lambda x: x.index == 0, expected=_act(1 / 0.85), z="0.49"))), "PASS", None),
        ("M2: the table of levels on the held-out year is empty -> STOP", "M2", _mt("m2_levels", lambda x: x.iloc[0:0]), "STOP", None),
        ("M1: no benefit group on the held-out year -> STOP", "M1", _mt("m1_holdout", lambda x: x[~(_oot(x) & (x["group"] != "All"))]), "STOP", None),
    ],
    "G5.3": [
        ("M1: closer than no trend for the cedants left out -> PASS", "M1", _m1_ooc_ok, "PASS", None),
        ("M1: as far off as no trend is not worse -> PASS", "M1",
         _mt("m1_holdout", _put(lambda x: _ooc(x) & (x["group"] == "All"), expected=_act(1.1), expected_no_trend=_act(1.1))), "PASS", None),
        ("M1: further off than no trend -> STOP", "M1",
         _mt("m1_holdout", _put(lambda x: _ooc(x) & (x["group"] == "All"), expected=_act(1.2), expected_no_trend=_act(1.1))), "STOP", None),
        ("M1: no cedant could be scored -> STOP", "M1", _mt("m1_holdout", _put(lambda x: _ooc(x) & (x["group"] == "All"), expected="")), "STOP", None),
        ("M2: closer than the pool average -> PASS", "M2", _m2_ooc_ok, "PASS", None),
        ("M2: further off than the pool average -> STOP", "M2", _mt("m2_holdout", _put(_ooc, expected=_act(1.5), expected_pool=_act(1.2))), "STOP", None),
        ("M2: no cedant was left out -> STOP", "M2", _mt("m2_holdout", lambda x: x[~_ooc(x)]), "STOP", None),
        ("M2: as far off as the pool average is not worse -> PASS", "M2",
         _mt("m2_holdout", _put(_ooc, expected=_act(1.2), expected_pool=_act(1.2), expected_one_way=_act(1.1))), "PASS", None),
        ("M2: closer than the pool average, further off than the one-way tables: shown, not judged (ranking is G5.4's) -> PASS", "M2",
         _mt("m2_holdout", _put(_ooc, expected=_act(1.1), expected_pool=_act(1.2), expected_one_way=_act(1.05))), "PASS", None),
    ],
    "G5.4": [
        ("M1: a smaller error than no trend and than the pricing default -> PASS", "M1",
         _mt("m1_holdout", _put(lambda x: _oot(x) & (x["group"] == "All"), expected=_act(), expected_no_trend=_act(0.9), expected_default=_act(1.02))),
         "PASS", None),
        ("M1: the same error as the pricing default is not strictly better -> STOP", "M1",
         _mt("m1_holdout", _put(lambda x: _oot(x) & (x["group"] == "All"), expected=_act(1.02), expected_no_trend=_act(0.9), expected_default=_act(1.02))),
         "STOP", None),
        ("M1: better than the default, worse than no trend -> STOP", "M1",
         _mt("m1_holdout", _put(lambda x: _oot(x) & (x["group"] == "All"), expected=_act(1.03), expected_no_trend=_act(0.99), expected_default=_act(1.1))),
         "STOP", None),
        ("M2: higher Gini and a smaller error by tenth than the one-way tables -> PASS", "M2", _lift_ok, "PASS", None),
        ("M2: the same Gini is not strictly better -> STOP", "M2",
         _all(_lift_ok, _mt("m2_lift", _put(lambda x: x["measure"] == "gini", model="0.25"))), "STOP", None),
        ("M2: higher Gini but a larger error by tenth -> STOP", "M2",
         _all(_lift_ok, _mt("m2_lift", _put(lambda x: x["measure"] == "double_lift", model=_act(1.2)))), "STOP", None),
        ("M2: no lift table -> STOP", "M2", _mt("m2_lift", lambda x: x.iloc[0:0]), "STOP", None),
        ("M2: better on the held-out year, the same Gini on the cedants left out -> STOP", "M2",
         _all(_lift_ok, _mt("m2_lift", _put(lambda x: (x["measure"] == "gini") & (x["holdout"] == "out_of_cedant"), model="0.25"))), "STOP", None),
        ("M2: better on the cedants left out, a larger error by tenth on the held-out year -> STOP", "M2",
         _all(_lift_ok, _mt("m2_lift", _put(lambda x: (x["measure"] == "double_lift") & (x["holdout"] == "out_of_time"), model=_act(1.2)))), "STOP", None),
        ("M2: no lift table for the cedants left out -> STOP", "M2",
         _all(_lift_ok, _mt("m2_lift", lambda x: x[x["holdout"] != "out_of_cedant"])), "STOP", None),
        ("M2: only one part of the double-lift table could be scored -> STOP", "M2",
         _all(_lift_ok, _mt("m2_lift", _put(lambda x: (x["measure"] == "double_lift") & (x["part"].astype(str) != "1"), actual=""))), "STOP", None),
    ],
    "G5.7": [
        ("M1 as fitted: no review yet -> STOP", "M1", None, "STOP", None),
        ("M1: card, inventory entry and the reviewer's sign-off of these files -> PASS", "M1", _mreview("M1"), "PASS", None),
        ("M2: the same -> PASS", "M2", _mreview("M2"), "PASS", None),
        ("M1: reviewed by the person who fitted it -> STOP", "M1", _mreview("M1", reviewer="fitter ONE"), "STOP", None),
        ("M1: reviewed by the model's owner -> STOP", "M1", _mreview("M1", reviewer="owner  one"), "STOP", None),
        ("M1: a review that does not record an identical second fit -> STOP", "M1", _mreview("M1", rerun=None), "STOP", None),
        ("M1: a sign-off in another role -> STOP", "M1", _mreview("M1", role="Lead actuary"), "STOP", None),
        ("M1: a sign-off with no date -> STOP", "M1", _mreview("M1", date=""), "STOP", None),
        ("M1: a sign-off of another model version -> STOP", "M1", _mreview("M1", model_version="M1-S000000000000-0.1"), "STOP", None),
        ("M2: a table changed after the reviewer signed -> STOP", "M2",
         _mreview("M2", after=lambda d: (d / "m2_relativities.csv").write_text((d / "m2_relativities.csv").read_text(encoding="utf-8") + "\n",
                                                                               encoding="utf-8", newline="\n")), "STOP", None),
        ("M1: the card changed after the reviewer signed -> STOP", "M1", _mreview("M1", after=_card(lambda s: s + "\nA line added.\n")), "STOP", None),
        ("M1: a card without its limitations -> STOP", "M1",
         _all(_card(lambda s: s.replace("## Limitations", "## Notes")), _mreview("M1")), "STOP", None),
        ("M1: no card -> STOP", "M1", _all(lambda d: (d / models.CARD).unlink(), _mreview("M1")), "STOP", None),
        ("M1: the inventory entry names no owner -> STOP", "M1", _mreview("M1"), "STOP", _inventory(lambda x: x.assign(owner=""))),
        ("M1: the inventory entry has no next review date -> STOP", "M1", _mreview("M1"), "STOP", _inventory(lambda x: x.assign(next_review=""))),
        ("M1: no inventory entry for this version -> STOP", "M1", _mreview("M1"), "STOP", _inventory(lambda x: x[x["model"] != "M1"])),
        ("M1: its inventory entry is withdrawn -> STOP", "M1", _mreview("M1"), "STOP",
         _inventory(lambda x: x.assign(withdrawn="2026-12-30T00:00:00Z", reason="spec changed"))),
    ],
}


MHOME = {}                                                    # a model shown on a pool of its own: (pool, snapshot, snapshot id)


def _mctx(M, d=None):
    pl, snap, sid = MHOME.get(M, (MPOOL, MSNAP, MSID))
    return {"pool_dir": pl, "snapshot": snap, "base_dir": pl / "base" / sid, "model": M, "model_dir": d or MDIR[M]}


# ---- P5: the same gates on M3 (read from M1 and M2 of the same snapshot), and its own check G5.5
def _mreads(dep, table, fn):
    """A pool folder whose copy of M1 and M2 has one table changed after M3 was fitted."""
    def extra():
        pl = tmpdir("meritai_mreads_") / "pool"
        for m in ("M1", "M2"):
            shutil.copytree(MPOOL / "models" / MSID / m, pl / "models" / MSID / m)
        _mt(table, fn)(pl / "models" / MSID / dep)
        return {"pool_dir": pl}
    return extra


def _mman(fn):
    def change(d):
        m = json.loads((d / models.MANIFEST).read_text(encoding="utf-8"))
        fn(m)
        (d / models.MANIFEST).write_text(json.dumps(m, indent=1, sort_keys=True) + "\n", encoding="utf-8", newline="\n")
    return change


_any = lambda x: x["market"] != ""                                                          # noqa: E731
_spread = lambda i: i["kind"] == "spread"                                                   # noqa: E731
_m3_k = _mt("m3_fit", _put(_any, status="fitted", k="100.0", k_lo="90.0", k_hi="112.0", policyholders_in_k="150",
                           z_at_median="0.8", z_at_median_lo="0.78", z_at_median_hi="0.82"))
_m3_oot = lambda **c: _mt("m3_holdout", _put(_oot, **c))                                    # noqa: E731
_m3_ooc = lambda **c: _mt("m3_holdout", _put(_ooc, **c))                                    # noqa: E731


def _m3_sc(mask, b, p_, o, ly=1000.0, z=None):
    """The holdout rows the mask picks, each scored on one made-up policyholder whose three errors are b, p_ and o (actual
    ratio 1 + p_, own ratio 1 + p_ + o, Z so that the blend misses by b): table and scored rows agree, so the check
    judges the errors themselves."""
    key = ["market", "segment", "kind", "subject"]

    def change(d):
        h = pd.read_csv(d / "m3_holdout.csv", dtype=str, keep_default_na=False)
        s = pd.read_csv(d / "m3_scored.csv", dtype=str, keep_default_na=False)
        hit = mask(h)
        assert hit.any(), "the case changes no row"
        picked = {tuple(r) for r in h.loc[hit, key].itertuples(index=False)}
        keep = s[[tuple(r) not in picked for r in s[key].itertuples(index=False)]]
        new = h.loc[hit, [c for c in s.columns if c in h.columns]].copy()
        new["pool_id"], new["policyholder_token"], new["ly"] = "P001", "made-up", repr(float(ly))
        new["actual_ratio"], new["own_ratio"] = repr(1 + p_), repr(1 + p_ + o)
        new["z"] = repr((p_ - b) / (p_ + o) if z is None else float(z))
        pd.concat([keep, new[list(s.columns)]], ignore_index=True).to_csv(d / "m3_scored.csv", index=False, lineterminator="\n")
        for c, v in (("error_blend", b), ("error_pool", p_), ("error_own", o), ("ly", ly)):
            h.loc[hit, c] = repr(float(v))
        h.loc[hit, "policyholders"], h.loc[hit, "note"] = "1", ""
        h.to_csv(d / "m3_holdout.csv", index=False, lineterminator="\n")
    return change


M3CASES = {
    "G4.1": [
        ("M3: the planted spread between policyholders found exactly -> PASS", "M3", _mrec(_items(_spread, 1, found=lambda i: i["planted"])), "PASS", None),
        ("M3: found one point away, inside the spec's tolerance -> PASS", "M3", _mrec(_items(_spread, 1, found=lambda i: i["planted"] + 0.01)), "PASS", None),
        ("M3: found two points away -> STOP", "M3", _mrec(_items(_spread, 1, found=lambda i: i["planted"] + 0.02)), "STOP", None),
        ("M3: the report's planted spread is not the plant file's (found moved with it) -> STOP", "M3",
         _mrec(_items(_spread, 1, planted=lambda i: i["planted"] + 0.05, found=lambda i: i["planted"] + 0.05)), "STOP", None),
        ("M3: the sample could not be fitted -> STOP", "M3",
         _mrec(lambda r: r.update(items=[{"group": "All", "kind": "fit", "what": "fit", "planted": None, "found": None, "basis": "fitted",
                                          "note": "not fitted: no variance between policyholders was found, so no K"}])), "STOP", None),
        ("M3: an empty report -> STOP", "M3", _mrec(lambda r: r.update(items=[])), "STOP", None),
        ("M3: a sample of another size than the spec names -> STOP", "M3",
         _all(_mrec(_items(_spread, 1, found=lambda i: i["planted"])), _mrec(lambda r: r["sample"].update(policyholders=5))), "STOP", None),
    ],
    "G4.2": [
        ("M3: a K from 150 policyholders -> PASS", "M3", _m3_k, "PASS", None),
        ("M3: no variance between policyholders was found, so no K -> STOP", "M3",
         _mt("m3_fit", _put(_any, status="not fitted: no variance between policyholders was found, so no K", k="")), "STOP", None),
        ("M3: K rests on 12 policyholders -> STOP", "M3", _all(_m3_k, _mt("m3_fit", _put(_any, policyholders_in_k="12"))), "STOP", None),
        ("M3: a fit row with no K -> STOP", "M3", _all(_m3_k, _mt("m3_fit", _put(_any, k=""))), "STOP", None),
    ],
    "G4.3": [
        ("M3 as fitted: expectation equals cost per benefit group, ties to the base tables, reads as recorded -> PASS", "M3", None, "PASS", None),
        ("M3: the expectation of one benefit group 0.5% above its cost -> STOP", "M3",
         _mcells("M3", "SELECT * REPLACE (CASE WHEN benefit = 'OP' THEN expected * 1.005 ELSE expected END AS expected) FROM t"), "STOP", None),
        ("M3: the table of base rates and the policyholder-years disagree -> STOP", "M3",
         _mt("m3_bases", _put(lambda x: x["benefit"] == "OP", actual=_act(1.01))), "STOP", None),
        ("M3: the policyholder-years of one UW year are missing -> STOP", "M3",
         _mcells("M3", "SELECT * FROM t WHERE uwy <> (SELECT max(uwy) FROM t)"), "STOP", None),
        ("M3: a claim line left out of the base tables' own total -> STOP", "M3", None, "STOP",
         _mbase("SELECT * FROM t WHERE NOT (benefit = 'OP' AND \"LifeID\" = (SELECT min(\"LifeID\") FROM t WHERE benefit = 'OP'))")),
        ("M3: M2's relativities changed after M3 was read from them -> STOP", "M3", None, "STOP",
         _mreads("M2", "m2_relativities", _put(lambda x: x.index == 0, relativity="1.5"))),
        ("M3: M1's trend table changed after M3 was read from it -> STOP", "M3", None, "STOP",
         _mreads("M1", "m1_trend", _put(lambda x: x.index == 0, annual_rate="0.5"))),
        ("M3: the manifest does not say what it was read from -> STOP", "M3", _mman(lambda m: m.pop("reads")), "STOP", None),
    ],
    "G4.4": [
        ("M3: K and the credibility it gives wait for the owner -> FLAG", "M3", _m3_k, "FLAG", None),
    ],
    "G4.5": [
        ("M3: not applicable (no one-way table) -> PASS", "M3", None, "PASS", None),
    ],
    "G4.6": [
        ("M3: Z at the median size 0.80 (0.78 to 0.82) -> PASS", "M3", _m3_k, "PASS", None),
        ("M3: Z at the median size 0.50 (0.40 to 0.60) -> FLAG", "M3",
         _all(_m3_k, _mt("m3_fit", _put(_any, z_at_median="0.5", z_at_median_lo="0.4", z_at_median_hi="0.6"))), "FLAG", None),
        ("M3: no bootstrap interval for K -> FLAG", "M3", _all(_m3_k, _mt("m3_fit", _put(_any, z_at_median_lo="", z_at_median_hi=""))), "FLAG", None),
    ],
    "G5.1": [
        ("M3: the blend's expected cost equals actual on the held-out year -> PASS", "M3", _all(_m3_k, _m3_oot(expected_blend=_act())), "PASS", None),
        ("M3: actual / blended expectation 1.08 -> STOP", "M3", _all(_m3_k, _m3_oot(expected_blend=_act(1 / 1.08))), "STOP", None),
        ("M3: the held-out year was not scored -> STOP", "M3", _all(_m3_k, _m3_oot(expected_blend="", actual="")), "STOP", None),
        ("M3: no out-of-time row -> STOP", "M3", _all(_m3_k, _mt("m3_holdout", lambda x: x[x["kind"] != "out_of_time"])), "STOP", None),
    ],
    "G5.2": [
        ("M3: every credible group-size band within the band -> PASS", "M3", _all(_m3_k, _mt("m3_levels", _put(_any, expected=_act(), z="0.8"))), "PASS", None),
        ("M3: one credible band at 1.15 -> FLAG", "M3",
         _all(_m3_k, _mt("m3_levels", _put(_any, expected=_act(), z="0.8")), _mt("m3_levels", _put(lambda x: x.index == 0, expected=_act(1 / 1.15)))), "FLAG", None),
        ("M3: a band at 1.15 with Z 0.2 is not held against the band -> PASS", "M3",
         _all(_m3_k, _mt("m3_levels", _put(_any, expected=_act(), z="0.8")), _mt("m3_levels", _put(lambda x: x.index == 0, expected=_act(1 / 1.15), z="0.2"))), "PASS", None),
        ("M3: the table by band is empty -> STOP", "M3", _all(_m3_k, _mt("m3_levels", lambda x: x.iloc[0:0])), "STOP", None),
    ],
    "G5.3": [
        ("M3: on the cedants left out the blend errs less than the pool expectation alone -> PASS", "M3",
         _all(_m3_k, _m3_sc(_ooc, 0.10, 0.20, 0.11)), "PASS", None),
        ("M3: the blend errs more than the pool expectation alone -> STOP", "M3", _all(_m3_k, _m3_sc(_ooc, 0.21, 0.20, 0.30)), "STOP", None),
        ("M3: worse in one small cedant, better over all of them -> PASS", "M3",
         _all(_m3_k, _m3_sc(_ooc, 0.10, 0.20, 0.11),
              _m3_sc(lambda x: _ooc(x) & (x["subject"] == "P001"), 0.25, 0.20, 0.11, ly=100.0)), "PASS", None),
        ("M3: one of the cedants left out could not be scored -> STOP", "M3",
         _all(_m3_k, _m3_sc(_ooc, 0.10, 0.20, 0.11),
              _mt("m3_holdout", _put(lambda x: _ooc(x) & (x["subject"] == "P001"), error_blend="", error_pool="", error_own="",
                                     policyholders="0")),
              _mt("m3_scored", lambda x: x[~(_ooc(x) & (x["subject"] == "P001"))])), "STOP", None),
        ("M3: the table's error is not the one the scored policyholders give -> STOP", "M3",
         _all(_m3_k, _m3_sc(_ooc, 0.10, 0.20, 0.11),
              _mt("m3_holdout", _put(lambda x: _ooc(x) & (x["subject"] == "P001"), error_blend="0.05"))), "STOP", None),
        ("M3: no cedant left out could be scored -> STOP", "M3", _all(_m3_k, _m3_ooc(error_blend="", error_pool="")), "STOP", None),
        ("M3: no cedant was left out -> STOP", "M3", _all(_m3_k, _mt("m3_holdout", lambda x: x[x["kind"] != "out_of_cedant"])), "STOP", None),
    ],
    "G5.4": [
        ("M3: not applicable (its measure is G5.5) -> PASS", "M3", None, "PASS", None),
    ],
    "G5.5": [
        ("M1: not applicable, the check is of the blend -> PASS", "M1", None, "PASS", None),
        ("M2: not applicable -> PASS", "M2", None, "PASS", None),
        ("M3: the blend errs less than the pool expectation alone and than own experience alone -> PASS", "M3",
         _all(_m3_k, _m3_sc(_oot, 0.10, 0.20, 0.11)), "PASS", None),
        ("M3: as fitted, the errors worked out again from the scored policyholders are the table's -> PASS", "M3", None, "PASS", None),
        ("M3: the same error as own experience alone (Z = 1) is not strictly better -> STOP", "M3",
         _all(_m3_k, _m3_sc(_oot, 0.11, 0.20, 0.11, z=1.0)), "STOP", None),
        ("M3: better than own experience alone, worse than the pool expectation alone -> STOP", "M3",
         _all(_m3_k, _m3_sc(_oot, 0.21, 0.20, 0.30)), "STOP", None),
        ("M3: the table says the blend wins, the scored policyholders say it does not -> STOP", "M3",
         _all(_m3_k, _m3_sc(_oot, 0.21, 0.20, 0.30), _mt("m3_holdout", _put(_oot, error_blend="0.10"))), "STOP", None),
        ("M3: a scored policyholder was taken out of the list -> STOP", "M3",
         _mt("m3_scored", lambda x: x.drop(index=x[_oot(x)].index[0])), "STOP", None),
        ("M3: a scored policyholder's own ratio was changed -> STOP", "M3",
         _mt("m3_scored", _put(lambda x: x.index == x[_oot(x)].index[0], own_ratio=lambda r: float(r["own_ratio"]) + 0.5)), "STOP", None),
        ("M3: the held-out year scored no policyholder -> STOP", "M3",
         _all(_m3_k, _m3_oot(error_blend="", error_pool="", error_own="", policyholders="0", note="not run: 2 UW year(s), 3 needed")), "STOP", None),
        ("M3: no out-of-time row -> STOP", "M3", _all(_m3_k, _mt("m3_holdout", lambda x: x[x["kind"] != "out_of_time"])), "STOP", None),
        ("M3: nothing fitted -> STOP", "M3", _mt("m3_fit", _put(_any, status="not fitted: x", k="")), "STOP", None),
    ],
    "G5.7": [
        ("M3: card, inventory entry and the reviewer's sign-off of these files -> PASS", "M3", _mreview("M3"), "PASS", None),
        ("M3: a card without its limitations -> STOP", "M3",
         _all(_card(lambda s: s.replace("## Limitations", "## Notes")), _mreview("M3")), "STOP", None),
    ],
}
for _cid, _cs in M3CASES.items():
    CASES6.setdefault(_cid, []).extend(_cs)

# ---- P6: the same gates on M4 (reserve ranges; fitted on the reserves demonstration pool), and its own check G5.6
MD["M4"]["acceptance"]["G4.1"]["sample_life_years"] = 60000   # quick: in memory only
MD["M4"]["acceptance"]["G4.1"]["sample_policyholders"] = 60
RPOOL = tmpdir("meritai_rpool_") / "pool"
RSID, _ = modeldemo.build(RPOOL, life_years=60000, policyholders=60, reserves=True)
MHOME["M4"] = (RPOOL, pool.load_snapshot(RPOOL, RSID), RSID)
_mm, MDIR["M4"], MRUN["M4"] = models.build_gated(RPOOL, "M4", fitted_by="Fitter One", owner="Owner One", risk_rating="Medium",
                                                 next_review="2027-04-30")
_comp = lambda i: i["kind"] == "completion" and i["lag"] == 1                                # noqa: E731
_first_fit = lambda x: x.index == x[x["status"] == "fitted"].index[0]                       # noqa: E731
_pool_all = lambda x: (x["level"] == "pool") & (x["benefit"] == "All")                      # noqa: E731
_pred = lambda k=1.0: (lambda r: float(r["predicted"]) * k)                                 # noqa: E731


def _rbase(sql):
    def extra():
        b = tmpdir("meritai_rbase_") / RSID
        shutil.copytree(RPOOL / "base" / RSID, b)
        edit_parquet(b / "claims.parquet", sql)
        return {"base_dir": b}
    return extra


def _cover(count, lie=0, keep=None):
    """Back-test rows rewritten so that count(n) of the n ranges hold their actual run-off; the first `lie` rows say the
    opposite of their own figures; with keep, only that many rows keep a range."""
    def fn(x):
        x = x.copy()
        idx = [i for i in x.index[(x["kind"] == "out_of_time") & (x["lo"] != "")]
               if (float(x.at[i, "lo"]), float(x.at[i, "hi"])) != (0.0, 0.0)]      # a range of nil to nil is no test of a range
        for i in idx[keep:] if keep is not None else []:
            x.loc[i, ["lo", "hi", "inside"]] = ""
        idx = idx[:keep] if keep is not None else idx
        k = count(len(idx))
        for n_, i in enumerate(idx):
            lo, hi = float(x.at[i, "lo"]), float(x.at[i, "hi"])
            x.at[i, "actual"] = repr((lo + hi) / 2 if n_ < k else hi * 2 + 1)
            x.at[i, "inside"] = str((n_ < k) != (n_ < lie))
        return x
    return _mt("m4_backtest", fn)


def _nil_rows(k):
    """k back-test rows added with nothing expected and nothing reported since: 'inside' a range of nil to nil."""
    def fn(x):
        import pandas as pd
        add = x[(x["kind"] == "out_of_time") & (x["lo"] != "")].head(k).copy()
        for col in ("predicted", "lo", "hi", "actual"):
            add[col] = "0.0"
        add["inside"] = "True"
        return pd.concat([x, add], ignore_index=True)
    return _mt("m4_backtest", fn)


_m4_benefits_ok = _mt("m4_backtest", _put(lambda x: _oot(x) & (x["level"] == "pool") & (x["benefit"] != "All") & (x["predicted"] != ""),
                                         actual=_pred(), z="0.8"))
_one_benefit = lambda x: _oot(x) & (x["level"] == "pool") & (x["benefit"] == "IP") & (x["tpa"] == x["tpa"].min())   # noqa: E731
M4CASES = {
    "G4.1": [
        ("M4: the planted reporting pattern of every TPA found on the synthetic sample -> PASS", "M4", None, "PASS", None),
        ("M4: the share reported by lag 1 found three points off -> STOP", "M4",
         _mrec(_items(_comp, 1, found=lambda i: i["found"] + 0.03)), "STOP", None),
        ("M4: the report's planted share is not the plant file's -> STOP", "M4",
         _mrec(_items(_comp, 1, planted=lambda i: i["planted"] - 0.05, found=lambda i: i["found"] - 0.05)), "STOP", None),
        ("M4: the line of one lag is missing from the report -> STOP", "M4", _mrec(lambda r: r["items"].pop(3)), "STOP", None),
        ("M4: the sample is not the size the spec names -> STOP", "M4", _mrec(lambda r: r["sample"].update(life_years=1000)), "STOP", None),
    ],
    "G4.2": [
        ("M4: every triangle with its months, its link ratios and its range -> PASS", "M4", None, "PASS", None),
        ("M4: a fitted triangle with a link ratio that was not observed -> STOP", "M4",
         _mt("m4_development", _put(lambda x: _pool_all(x) & (x["lag"] == "3"), link_ratio="")), "STOP", None),
        ("M4: a fitted triangle with no range although the bootstrap ran -> STOP", "M4",
         _mt("m4_fit", _put(_first_fit, lo="", hi="")), "STOP", None),
        ("M4: a range that does not hold its own reserve -> STOP", "M4",
         _mt("m4_fit", _put(_first_fit, lo=lambda r: float(r["reserve"]) * 1.01, hi=lambda r: float(r["reserve"]) * 1.2)), "STOP", None),
        ("M4: the pooled triangle of all benefits of one TPA was not fitted -> STOP", "M4",
         _mt("m4_fit", _put(lambda x: _pool_all(x) & (x["tpa"] == x["tpa"].min()), status="not fitted: test")), "STOP", None),
        ("M4: a fitted triangle whose cells hold five months, twelve needed -> STOP", "M4",
         _mcells("M4", "SELECT * FROM t WHERE NOT (level = 'pool' AND benefit = 'All' AND month >= '2023-06')"), "STOP", None),
    ],
    "G4.3": [
        ("M4: the triangles add up to the base tables, the months' reserves to the reserve -> PASS", "M4", None, "PASS", None),
        ("M4: one cell of the cedant triangles is 1% higher than the base tables -> STOP", "M4",
         _mcells("M4", "SELECT * REPLACE (CASE WHEN level = 'cedant' AND lag = 0 AND month = '2024-03' THEN incremental * 1.01 "
                       "ELSE incremental END AS incremental) FROM t"), "STOP", None),
        ("M4: a claim line added to the base tables after the fit -> STOP", "M4", None, "STOP",
         _rbase("SELECT * FROM t UNION ALL SELECT * FROM (SELECT * FROM t WHERE in_experience = 1 LIMIT 1)")),
        ("M4: a reserve 1% higher than reported and ultimate allow -> STOP", "M4",
         _mt("m4_fit", _put(_first_fit, reserve=lambda r: float(r["reserve"]) * 1.01)), "STOP", None),
        ("M4: the months' reserves do not add up to the triangle's reserve -> STOP", "M4",
         _mt("m4_cohorts", _put(lambda x: x.index == x.index[-1], reserve=lambda r: float(r["reserve"]) * 3 + 1e6)), "STOP", None),
        ("M4: a pooled triangle that holds more than its cedants' triangles -> STOP", "M4",
         _mcells("M4", "SELECT * REPLACE (CASE WHEN level = 'pool' THEN incremental * 1.5 ELSE incremental END AS incremental) FROM t"),
         "STOP", None),
    ],
    "G4.4": [
        ("M4: the reporting pattern and the reserve wait for the owner -> FLAG", "M4", None, "FLAG", None),
    ],
    "G4.5": [
        ("M4: not applicable, it has no one-way table -> PASS", "M4", None, "PASS", None),
    ],
    "G4.6": [
        ("M4: not applicable, the width of the range is what G5.6 tests -> PASS", "M4", None, "PASS", None),
    ],
    "G5.1": [
        ("M4: actual / predicted run-off of the pooled triangles within the band -> PASS", "M4", None, "PASS", None),
        ("M4: the actual run-off 20% above the predicted one -> STOP", "M4",
         _mt("m4_backtest", _put(lambda x: _oot(x) & _pool_all(x), actual=_pred(1.2))), "STOP", None),
        ("M4: a pooled triangle that could not be fitted at one cut -> STOP", "M4",
         _mt("m4_backtest", _put(lambda x: _oot(x) & _pool_all(x) & (x.index == x[_oot(x) & _pool_all(x)].index[0]), predicted="",
                                 note="not fitted: test")), "STOP", None),
        ("M4: no back-test on a pooled triangle of all benefits -> STOP", "M4",
         _mt("m4_backtest", lambda x: x[~(_oot(x) & _pool_all(x))]), "STOP", None),
    ],
    "G5.2": [
        ("M4: every pooled benefit triangle with Z of 0.5 or more within 0.90 to 1.10 -> PASS", "M4", _m4_benefits_ok, "PASS", None),
        ("M4: one benefit's run-off 15% above the predicted one, Z 0.8 -> FLAG", "M4",
         _all(_m4_benefits_ok, _mt("m4_backtest", _put(_one_benefit, actual=_pred(1.15)))), "FLAG", None),
        ("M4: the same with Z under 0.5 is not judged -> PASS", "M4",
         _all(_m4_benefits_ok, _mt("m4_backtest", _put(_one_benefit, actual=_pred(1.15), z="0.3"))), "PASS", None),
        ("M4: no benefit triangle with Z of 0.5 or more: nothing to test, and the result says so -> PASS", "M4",
         _mt("m4_backtest", _put(lambda x: _oot(x) & (x["level"] == "pool") & (x["benefit"] != "All"), actual=_pred(1.5), z="0.1")), "PASS", None),
    ],
    "G5.3": [
        ("M4: a cedant's run-off predicted from the other cedants is not worse than no run-off at all -> PASS", "M4", None, "PASS", None),
        ("M4: predicted at three times the actual run-off -> STOP", "M4",
         _mt("m4_backtest", _put(lambda x: _ooc(x) & (x["benefit"] == "All"), predicted=_act(3.0))), "STOP", None),
        ("M4: no cedant could be left out -> STOP", "M4", _mt("m4_backtest", lambda x: x[~_ooc(x)]), "STOP", None),
    ],
    "G5.4": [
        ("M4: not applicable, its measure is the coverage of the range -> PASS", "M4", None, "PASS", None),
    ],
    "G5.5": [
        ("M4: not applicable -> PASS", "M4", None, "PASS", None),
    ],
    "G5.6": [
        ("M1: not applicable, the check is of the reserve range -> PASS", "M1", None, "PASS", None),
        ("M2: not applicable -> PASS", "M2", None, "PASS", None),
        ("M3: not applicable -> PASS", "M3", None, "PASS", None),
        ("M4: just 80% of the past run-offs inside the range -> PASS", "M4", _cover(lambda n: math.ceil(0.8 * n)), "PASS", None),
        ("M4: one fewer than 80% -> FLAG", "M4", _cover(lambda n: math.ceil(0.8 * n) - 1), "FLAG", None),
        ("M4: the same with forty back-tests of nothing to run off added, which are not counted as hits -> FLAG", "M4",
         _all(_cover(lambda n: math.ceil(0.8 * n) - 1), _nil_rows(40)), "FLAG", None),
        ("M4: just under 97% inside -> PASS", "M4", _cover(lambda n: math.floor(0.97 * n)), "PASS", None),
        ("M4: every run-off inside, a range that is too wide -> FLAG", "M4", _cover(lambda n: n), "FLAG", None),
        ("M4: a row that says 'inside' against its own figures -> FLAG", "M4", _cover(lambda n: math.ceil(0.9 * n), lie=1), "FLAG", None),
        ("M4: ten back-tests with a range, twenty needed -> FLAG", "M4", _cover(lambda n: n - 1, keep=10), "FLAG", None),
    ],
    "G5.7": [
        ("M4: card, inventory entry and the reviewer's sign-off of these files -> PASS", "M4", _mreview("M4"), "PASS", None),
    ],
}
for _cid, _cs in M4CASES.items():
    CASES6.setdefault(_cid, []).extend(_cs)


# ---- P6: the same gates on M5 (large loss and tail; fitted on the claimants demonstration pool)
GPOOL = tmpdir("meritai_gpool_") / "pool"
GSID, _ = modeldemo.build(GPOOL, life_years=600000, policyholders=60, large=True)
MHOME["M5"] = (GPOOL, pool.load_snapshot(GPOOL, GSID), GSID)
_mm, MDIR["M5"], MRUN["M5"] = models.build_gated(GPOOL, "M5", fitted_by="Fitter One", owner="Owner One", risk_rating="Medium",
                                                 next_review="2027-04-30")
_kind = lambda k: (lambda i: i["kind"] == k)                                                # noqa: E731
_fq = lambda kind: (lambda x: x["kind"] == kind)                                            # noqa: E731
_times = lambda col, k: (lambda r: float(r[col]) * k)                                       # noqa: E731
_G_ONE = """(SELECT * FROM t WHERE "UWY" = 2024 AND pool_id = 'P001' AND claimant_token IS NOT NULL ORDER BY claimant_token LIMIT 1)"""
_TOP = "SELECT * EXCLUDE (rn) FROM (SELECT *, row_number() OVER (PARTITION BY {part} ORDER BY cost DESC) AS rn FROM t) WHERE {keep}"


def _gbase(table, sql):
    def extra():
        b = tmpdir("meritai_gbase_") / GSID
        shutil.copytree(GPOOL / "base" / GSID, b)
        edit_parquet(b / f"{table}.parquet", sql)
        return {"base_dir": b}
    return extra


def _m5_refit(d):
    """Every table of the folder worked out again from its claimant-years and life-years as they now stand (no
    bootstrap): a model version that is what the model gives on other data."""
    import duckdb
    from meritai import m5
    tail = [pd.read_csv(d / "m5_fit.csv", dtype=str, keep_default_na=False).iloc[0][c] for c in models.TAIL]
    con = duckdb.connect()
    try:
        cells = con.execute("SELECT market, segment, pool_id, uwy, in_fit, cost FROM read_parquet(?) ORDER BY ALL",
                            [str(d / models.CELLS["M5"])]).fetchall()
    finally:
        con.close()
    ex = pd.read_csv(d / "m5_exposure.csv", dtype=str, keep_default_na=False)
    rows = {t: [] for t in m5.TABLES}
    for mk in sorted(set(ex["market"])):
        C = [(s_, p_, int(w), bool(c), float(x)) for m_, s_, p_, w, c, x in cells if m_ == mk]
        L = [(r["segment"], r["pool_id"], int(r["uwy"]), r["in_fit"] == "1", float(r["life_years"])) for _i, r in ex[ex["market"] == mk].iterrows()]
        out = m5.fit_market(mk, C, L, with_bootstrap=False)
        for t in m5.TABLES:
            rows[t] += out[t]
    for t, cols in m5.TABLES.items():
        models._csv(d, t, cols, rows[t], tail)
    _mman(lambda m: m.update(bootstrap=False))(d)


def _seg_rows(fn):
    """The life-years table with its segments renamed row by row."""
    def change(x):
        x = x.copy()
        x["segment"] = [fn(r) for _i, r in x.iterrows()]
        return x.groupby(["market", "segment", "pool_id", "uwy", "in_fit"] + models.TAIL, as_index=False, sort=True).agg(
            life_years=("life_years", lambda v: repr(sum(float(a) for a in v))))[list(x.columns)]
    return _mt("m5_exposure", change)


def _add_segment(x):
    seg = x[x["kind"] == "segment"].iloc[[0]].copy()
    seg["level"], seg["life_years"], seg["claimants"] = "Tiny", repr(float(seg["life_years"].iloc[0]) * 0.005), "1"
    return pd.concat([x, seg], ignore_index=True)


_m5_tight = _all(_mt("m5_fit", _put(_any, cost_lo=_times("cost_per_ly", 0.95), cost_hi=_times("cost_per_ly", 1.05))),
                 _mt("m5_frequency", _put(_fq("segment"), lo=_times("rate_per_1000", 0.95), hi=_times("rate_per_1000", 1.05))))
_big_ced = lambda x: (x["kind"] == "cedant") & (x["level"] == "P006")                      # noqa: E731
_one_year = lambda x: (x["kind"] == "year") & (x["level"] == "2024")                       # noqa: E731


def _m5_year(tn, tc):
    """The held-out year reshaped so that its claimants above the threshold stand at tn times the expected and their
    cost above it at tc times: its life-years scaled, each of its costs above the threshold scaled around the
    threshold, and every table worked out again from the cells."""
    def change(d):
        for _pass in range(6):                 # the rule may move the threshold once the year is reshaped: reshape until it holds
            h = pd.read_csv(d / "m5_holdout.csv", dtype=str, keep_default_na=False)
            r = h[h["kind"] == "out_of_time"].iloc[0]
            u = float(pd.read_csv(d / "m5_fit.csv", dtype=str, keep_default_na=False).iloc[0]["threshold"])
            s = float(r["actual_claimants"]) / float(r["expected_claimants"]) / tn
            k = tc * s / (float(r["actual_cost"]) / float(r["expected_cost"]))
            if abs(s - 1) < 1e-9 and abs(k - 1) < 1e-9:
                return
            _mcells("M5", f"""SELECT * REPLACE (CASE WHEN uwy = {int(r['level'])} AND in_fit = 1 AND cost > {u!r}
                                                  THEN {u!r} + (cost - {u!r}) * {k!r} ELSE cost END AS cost) FROM t""")(d)
            _mt("m5_exposure", _put(lambda x: (x["uwy"] == r["level"]) & (x["in_fit"] == "1"), life_years=_times("life_years", s)))(d)
            _m5_refit(d)
        raise AssertionError("the held-out year could not be reshaped")
    return change
M5CASES = {
    "G4.1": [
        ("M5: the planted threshold, shape and cost above each retention found on the synthetic sample -> PASS", "M5", None, "PASS", None),
        ("M5: the shape found 0.04 off -> STOP", "M5", _mrec(_items(_kind("shape"), 1, found=lambda i: i["found"] + 0.04)), "STOP", None),
        ("M5: the tail fitted from another candidate than the planted threshold -> STOP", "M5",
         _mrec(_items(_kind("threshold"), 1, found=300000.0)), "STOP", None),
        ("M5: the cost above one retention 6% off -> STOP", "M5",
         _mrec(_items(_kind("cost"), 1, found=lambda i: i["found"] * 1.06)), "STOP", None),
        ("M5: the report's planted shape is not the plant file's (found moved with it) -> STOP", "M5",
         _mrec(_items(_kind("shape"), 1, planted=lambda i: i["planted"] + 0.1, found=lambda i: i["planted"])), "STOP", None),
        ("M5: one retention is missing from the report -> STOP", "M5", _mrec(lambda r: r["items"].pop()), "STOP", None),
        ("M5: the sample is not the one the spec names -> STOP", "M5", _mrec(lambda r: r["sample"].update(life_years=1000)), "STOP", None),
        ("M5: the sample could not be fitted -> STOP", "M5",
         _mrec(lambda r: r.update(items=[{"group": "All", "kind": "fit", "what": "fit", "planted": None, "found": None, "basis": "fitted",
                                          "note": "no candidate threshold gives a usable tail"}])), "STOP", None),
    ],
    "G4.2": [
        ("M5: likelihood at its top, shape usable, the minimum of claimant-years, the rule's threshold, a range -> PASS", "M5", None, "PASS", None),
        ("M5: a shape of 1.2, a tail with no mean -> STOP", "M5", _mt("m5_fit", _put(_any, xi="1.2")), "STOP", None),
        ("M5: a scale 5% off the top of the likelihood -> STOP", "M5", _mt("m5_fit", _put(_any, sigma=_times("sigma", 1.05))), "STOP", None),
        ("M5: claimant-years above AED 1m taken out of the cells after the fit -> STOP", "M5",
         _mcells("M5", "SELECT * FROM t WHERE NOT (in_fit = 1 AND cost > 1000000)"), "STOP", None),
        ("M5: forty claimant-years in the cells, fifty needed -> STOP", "M5",
         _mcells("M5", _TOP.format(part="in_fit", keep="in_fit = 0 OR rn <= 40")), "STOP", None),
        ("M5: a lower candidate that the table shows in line, against what the cells give -> STOP", "M5",
         _mt("m5_mean_excess", _put(lambda x: x["threshold"] == "200000.0", out_of_line="")), "STOP", None),
        ("M5: the table marks another candidate as chosen than the rule gives on the cells -> STOP", "M5",
         _all(_mt("m5_mean_excess", _put(lambda x: x["chosen"] == "1", chosen="0")),
              _mt("m5_mean_excess", _put(lambda x: x["threshold"] == "300000.0", chosen="1"))), "STOP", None),
        ("M5: the costs between the planted threshold and AED 300,000 taken out, so the rule gives another threshold -> STOP", "M5",
         _mcells("M5", "SELECT * FROM t WHERE NOT (in_fit = 1 AND cost > 250000 AND cost <= 300000)"), "STOP", None),
        ("M5: the mean-excess table counts five claimant-years more than the cells -> STOP", "M5",
         _mt("m5_mean_excess", _put(lambda x: x["threshold"] == "400000.0", claimants=lambda r: int(r["claimants"]) + 5)), "STOP", None),
        ("M5: no range although the bootstrap ran -> STOP", "M5", _mt("m5_fit", _put(_any, cost_lo="", cost_hi="")), "STOP", None),
        ("M5: a segment with half a percent of the life-years keeps a rate of its own -> STOP", "M5",
         _mt("m5_frequency", _add_segment), "STOP", None),
    ],
    "G4.3": [
        ("M5: claimant-years and life-years as in the base tables, every rate gives back its claimants -> PASS", "M5", None, "PASS", None),
        ("M5: a large claimant added to the base tables after the fit -> STOP", "M5", None, "STOP",
         _gbase("claims", f"SELECT * FROM t UNION ALL SELECT * REPLACE ('T-1' AS claimant_token, 900000.0 AS ultimate_amount) FROM {_G_ONE}")),
        ("M5: the life-years of one cedant doubled in the base tables after the fit -> STOP", "M5", None, "STOP",
         _gbase("exposure", """SELECT * REPLACE (CASE WHEN pool_id = 'P001' THEN "EarnedLY_Gross" * 2 ELSE "EarnedLY_Gross" END AS "EarnedLY_Gross") FROM t""")),
        ("M5: the life-years of the table 1% above the base tables -> STOP", "M5",
         _mt("m5_fit", _put(_any, life_years=_times("life_years", 1.01))), "STOP", None),
        ("M5: a rate that does not give back its claimants -> STOP", "M5",
         _mt("m5_frequency", _put(_fq("segment"), rate_per_1000=_times("rate_per_1000", 1.01))), "STOP", None),
        ("M5: the segments hold three claimants fewer than the market -> STOP", "M5",
         _mt("m5_frequency", _put(_fq("segment"), claimants=lambda r: int(r["claimants"]) - 3)), "STOP", None),
        ("M5: a fitted mean cost above the threshold half as high again as the actual one, outside its sampling range -> STOP", "M5",
         _mt("m5_fit", _put(_any, mean_excess_fitted=_times("mean_excess_actual", 1.5))), "STOP", None),
        ("M5: the table's actual mean cost above the threshold is not what the cells give -> STOP", "M5",
         _mt("m5_fit", _put(_any, mean_excess_actual=_times("mean_excess_actual", 1.01))), "STOP", None),
    ],
    "G4.4": [
        ("M5: the mean-excess table, the threshold and the tail wait for the owner -> FLAG", "M5", None, "FLAG", None),
    ],
    "G4.5": [
        ("M5: not applicable, a tail has no one-way table -> PASS", "M5", None, "PASS", None),
    ],
    "G4.6": [
        ("M5: the cost above the threshold and the segment's rate within 10% of themselves -> PASS", "M5", _m5_tight, "PASS", None),
        ("M5: the cost above the threshold moves over 30% of itself -> FLAG", "M5",
         _all(_m5_tight, _mt("m5_fit", _put(_any, cost_lo=_times("cost_per_ly", 0.85), cost_hi=_times("cost_per_ly", 1.15)))), "FLAG", None),
        ("M5: a segment's own rate moves over 30% of itself -> FLAG", "M5",
         _all(_m5_tight, _mt("m5_frequency", _put(_fq("segment"), lo=_times("rate_per_1000", 0.85), hi=_times("rate_per_1000", 1.15)))),
         "FLAG", None),
        ("M5: no range was worked out -> FLAG", "M5", _all(_m5_tight, _mt("m5_fit", _put(_any, cost_lo="", cost_hi=""))), "FLAG", None),
        ("M5: a segment with a rate of its own and no claimant above the threshold -> FLAG", "M5",
         _all(_m5_tight, _mt("m5_frequency", _put(_fq("segment"), claimants="0", rate_per_1000="0.0", lo="0.0", hi="0.1"))), "FLAG", None),
    ],
    "G5.1": [
        ("M5: the held-out year of the made-up pool, outside the band and inside the range drawn for it -> FLAG", "M5", None, "FLAG", None),
        ("M5: a held-out year with the claimants and the cost the years before it give -> PASS", "M5", _m5_year(1.0, 1.0), "PASS", None),
        ("M5: 4% more claimants and 4% less cost than expected, both inside the band -> PASS", "M5", _m5_year(1.04, 0.96), "PASS", None),
        ("M5: 8% more claimants than expected, inside the range drawn for the year -> FLAG", "M5", _m5_year(1.08, 1.0), "FLAG", None),
        ("M5: half as many claimants again as expected, outside the range too -> STOP", "M5", _m5_year(1.5, 1.5), "STOP", None),
        ("M5: the claimants inside the band, the cost three times the expected -> STOP", "M5", _m5_year(1.0, 3.0), "STOP", None),
        ("M5: the table's range for the year is not the one the recorded seeds give -> STOP", "M5",
         _mt("m5_holdout", _put(_oot, n_lo="0", n_hi="10000", cost_lo="0.0", cost_hi="1e12")), "STOP", None),
        ("M5: the table's held-out claimants are not what the cells give -> STOP", "M5",
         _mt("m5_holdout", _put(_oot, actual_claimants="1")), "STOP", None),
        ("M5: one closed UW year only, nothing to hold out -> STOP", "M5",
         _all(_mcells("M5", "SELECT * REPLACE (CASE WHEN uwy > 2023 THEN 0 ELSE in_fit END AS in_fit) FROM t"),
              _mt("m5_exposure", _put(lambda x: x["uwy"] != "2023", in_fit="0")), _m5_refit), "STOP", None),
    ],
    "G5.2": [
        ("M5: the mean cost above every credible candidate and every credible cedant within 0.90 to 1.10 -> PASS", "M5", None, "PASS", None),
        ("M5: a cedant with Z of 0.5 or more, 15% more claimants than the rates give -> FLAG", "M5",
         _mt("m5_frequency", _put(_big_ced, claimants="115", expected="100.0")), "FLAG", None),
        ("M5: the same on forty claimants, Z under 0.5, is not judged -> PASS", "M5",
         _mt("m5_frequency", _put(_big_ced, claimants="46", expected="40.0")), "PASS", None),
        ("M5: a scale 30% too high, so the fitted mean cost above each candidate is too -> FLAG", "M5",
         _mt("m5_fit", _put(_any, sigma=_times("sigma", 1.3))), "FLAG", None),
        ("M5: a closed UW year with Z of 0.5 or more, 15% more claimants than the rates give (as a cost trend does) -> FLAG", "M5",
         _mt("m5_frequency", _put(_one_year, claimants="115", expected="100.0")), "FLAG", None),
        ("M5: the same year on forty claimants, Z under 0.5, is not judged -> PASS", "M5",
         _mt("m5_frequency", _put(_one_year, claimants="46", expected="40.0")), "PASS", None),
        ("M5: a tail far lighter than the claimant-years, the fitted quantiles outside the range of the actual ones -> FLAG", "M5",
         _mt("m5_fit", _put(_any, xi="0.05")), "FLAG", None),
        ("M5: two claimant-years above the threshold and ten claimants in every cedant and year: nothing can be held against the tail -> FLAG", "M5",
         _all(_mcells("M5", _TOP.format(part="in_fit", keep="in_fit = 0 OR rn <= 2")),
              _mt("m5_frequency", _put(lambda x: x["kind"].isin(["cedant", "year"]), claimants="10", expected="10.0"))), "FLAG", None),
    ],
    "G5.3": [
        ("M5: one segment, so a cedant left out is predicted by the pool average itself -> PASS", "M5", None, "PASS", None),
        ("M5: rates by segment that predict a cedant left out worse than the pool average -> STOP", "M5",
         _all(_mcells("M5", "SELECT * REPLACE (CASE WHEN pool_id = 'P001' THEN 'A' ELSE 'B' END AS segment) FROM t"),
              _seg_rows(lambda r: "A" if r["pool_id"] == "P001" or r["uwy"] == "2023" else "B"), _m5_refit), "STOP", None),
        ("M5: one cedant only, none can be left out -> STOP", "M5",
         _all(_mcells("M5", "SELECT * FROM t WHERE pool_id = 'P006'"), _mt("m5_exposure", lambda x: x[x["pool_id"] == "P006"]), _m5_refit),
         "STOP", None),
        ("M5: the others hold too few claimants to predict the largest cedant -> STOP", "M5",
         _all(_mcells("M5", _TOP.format(part="(pool_id = 'P006')", keep="pool_id = 'P006' OR rn <= 40")), _m5_refit), "STOP", None),
        ("M5: the table's pool average is not what the cells give -> STOP", "M5",
         _mt("m5_holdout", _put(_ooc, pool_claimants="1.0")), "STOP", None),
        ("M5: the table's burning cost of the years before is not what the cells give -> STOP", "M5",
         _mt("m5_holdout", _put(lambda x: x["kind"] == "out_of_time_above", baseline_cost="1.0")), "STOP", None),
    ],
    "G5.4": [
        ("M5: not applicable, a tail ranks no risks -> PASS", "M5", None, "PASS", None),
    ],
    "G5.5": [
        ("M5: not applicable -> PASS", "M5", None, "PASS", None),
    ],
    "G5.6": [
        ("M5: not applicable -> PASS", "M5", None, "PASS", None),
    ],
    "G5.7": [
        ("M5: card, inventory entry and the reviewer's sign-off of these files -> PASS", "M5", _mreview("M5"), "PASS", None),
    ],
}
for _cid, _cs in M5CASES.items():
    CASES6.setdefault(_cid, []).extend(_cs)


for cid, cases in CASES6.items():
    for label, M, change, expect, extra in cases:
        d = MDIR[M]
        if change:
            d = tmpdir("meritai_model_") / M
            shutil.copytree(MDIR[M], d)
            change(d)
        mctx = _mctx(M, d)
        if extra:
            mctx.update(extra())
        res = gates.REGISTRY[cid](mctx)
        ok(res.status == expect, f"{cid}: {label}  (got {res.status}: {res.message[:140]})")
for cid in CASES6:
    res = gates.REGISTRY[cid]({"pool_dir": MPOOL})
    ok(res.status == "STOP" and "not given" in res.message, f"{cid}: run without a fitted model -> STOP, said plainly")
    res = gates.REGISTRY[cid]({**_mctx("M1"), "model": "M9"})
    ok(res.status == "STOP" and "not built" in res.message, f"{cid}: a model this release does not build -> STOP")
    res = gates.REGISTRY[cid]({**_mctx("M1"), "model_dir": tmpdir("meritai_nomodel_")})
    ok(res.status == "STOP" and "missing" in res.message, f"{cid}: a folder that holds no model -> STOP")
f1 = gates.REGISTRY["G4.4"](_mctx("M1")).fingerprint()
d = tmpdir("meritai_model_") / "M1"
shutil.copytree(MDIR["M1"], d)
_mt("m1_trend", _put(lambda x: (x["component"] == "frequency") & (x["group"] == "All"), annual_rate="-0.02"))(d)
r44 = gates.REGISTRY["G4.4"](_mctx("M1", d))
ok(r44.fingerprint() != f1 and "1 trend(s) are negative" in r44.message,
   "G4.4: the owner's sign-off holds for the figures he saw: a changed trend makes a new Flag, and a negative trend is named")
d = tmpdir("meritai_model_") / "M2"
shutil.copytree(MDIR["M2"], d)
_all(_m2_levels_ok, _mt("m2_levels", _put(lambda x: x.index < 14, expected=_act(1 / 0.85))))(d)
r52 = gates.REGISTRY["G5.2"](_mctx("M2", d))
_mt("m2_levels", _put(lambda x: x.index == 13, expected=_act(1 / 0.8)))(d)
r52b = gates.REGISTRY["G5.2"](_mctx("M2", d))
ok(r52.status == "FLAG" and r52.value == 14 and r52b.value == 14 and r52.fingerprint() != r52b.fingerprint(),
   "G5.2: a sign-off covers every level listed, not only the twelve shown: a change in the fourteenth makes a new Flag")
g4, g5 = MRUN["M1"]
ok(all(x.status != "NOT_BUILT" for x in g4.results + g5.results) and [x.status for x in g5.results if x.check_id == "G5.6"] == ["PASS"]
   and not models.passed(g5, "M1") and models.outcome(g4, "M1") == "FLAG",
   "gates G4 and G5 are complete: every check built; the check written for M4 answers 'not applicable' for M1, and a Stop "
   "of its own still stops M1")
r56 = gates.REGISTRY["G5.6"](_mctx("M4"))
ok(r56.status in ("PASS", "FLAG") and "past run-offs" in r56.message and "Mack's range held" in r56.message,
   f"G5.6 on M4 as fitted: {r56.message[:120]}")
_lvl = MD["M4"]["range"]["level"]
MD["M4"]["range"]["level"] = 0.8
try:
    ok(gates.REGISTRY["G5.6"](_mctx("M4")).status == "FLAG", "G5.6: a model whose range is not the 90% the gate is written for -> FLAG")
finally:
    MD["M4"]["range"]["level"] = _lvl
f1 = gates.REGISTRY["G4.4"](_mctx("M4")).fingerprint()
d = tmpdir("meritai_model_") / "M4"
shutil.copytree(MDIR["M4"], d)
_mt("m4_fit", _put(_first_fit, reserve=lambda r: float(r["reserve"]) * 1.1))(d)
ok(gates.REGISTRY["G4.4"](_mctx("M4", d)).fingerprint() != f1,
   "G4.4 for M4: the owner's sign-off holds for the reserves he saw: a changed reserve makes a new Flag")
f1 = gates.REGISTRY["G4.4"](_mctx("M5")).fingerprint()
d = tmpdir("meritai_model_") / "M5"
shutil.copytree(MDIR["M5"], d)
_mt("m5_mean_excess", _put(lambda x: x["chosen"] == "1", mean_excess=_times("mean_excess", 1.1)))(d)
ok(gates.REGISTRY["G4.4"](_mctx("M5", d)).fingerprint() != f1,
   "G4.4 for M5: the owner's sign-off holds for the mean-excess table he saw: a changed line makes a new Flag")
MD["M5"]["threshold"]["override_aed"] = {"Synthetic": 400000}
try:
    r42 = gates.REGISTRY["G4.2"](_mctx("M5"))
    d = tmpdir("meritai_model_") / "M5"
    shutil.copytree(MDIR["M5"], d)
    _m5_refit(d)
    r42b = gates.REGISTRY["G4.2"](_mctx("M5", d))
finally:
    MD["M5"]["threshold"]["override_aed"] = {}
ok(r42.status == "STOP" and "not the one the owner set" in r42.message and r42b.status == "PASS"
   and pd.read_csv(d / "m5_fit.csv", dtype=str).iloc[0]["threshold"] == "400000.0",
   "G4.2 for M5: where the owner sets the threshold, a tail fitted from another one stops, and one fitted from the owner's passes")
f1 = gates.REGISTRY["G4.4"](_mctx("M3")).fingerprint()
d = tmpdir("meritai_model_") / "M3"
shutil.copytree(MDIR["M3"], d)
_m3_k(d)
ok(gates.REGISTRY["G4.4"](_mctx("M3", d)).fingerprint() != f1 and "Z is 0.33 at 50" in gates.REGISTRY["G4.4"](_mctx("M3", d)).message,
   "G4.4 for M3: the owner's sign-off holds for the K he saw (a changed K makes a new Flag), and Z is shown at the spec's sizes")

# =====================================================================================================================
# P5: gate G6 on a client prediction. The client is P003 of the demonstration pool; its prior is the pool without it:
# a snapshot of its own, with M1, M2 and M3 fitted, reviewed and released there (specs signed in memory for the test).
# A case = (label, change a copy of the prediction folder or None, expect, change the pool for one check or None).
# =====================================================================================================================
from meritai import client  # noqa: E402
from meritai.checks import g7 as checks_g7  # noqa: E402

for _m in models.MODELS:
    MD[_m]["signed_by"], MD[_m]["signed_on"] = "Owner One", "2026-12-24"
CLI = "P003"
CPRIOR = modeldemo.leave_out(MPOOL, MSID, CLI)
CSO = MPOOL / "client_signoffs.json"
OWNER_ROLE = control.load("gates")["gates"]["G4"]["signer"]
for _m in models.MODELS:
    _mm, _out, _runs = models.build_gated(MPOOL, _m, CPRIOR, fitted_by="Fitter One", owner="Owner One", risk_rating="Medium",
                                          next_review="2027-04-30", with_bootstrap=_m != "M2")
    sign_flags([_runs[0]], CSO, OWNER_ROLE, "Owner One")
    _so = sign_flags([_runs[1]], CSO, REV_ROLE, "Reviewer Two")
    _mm, _out, _runs = models.review(MPOOL, _m, "Reviewer Two", CPRIOR, _so, date="2026-12-25")
    _so = sign_flags([_runs[1]], CSO, REV_ROLE, "Reviewer Two")
    _so = sign_flags([_runs[0]], CSO, OWNER_ROLE, "Owner One")
    models.release(MPOOL, _m, CPRIOR, _so, released="2026-12-26T00:00:00Z")
CMAN, CDIR, CRUN = client.predict(MPOOL, CLI, CPRIOR, MSID, prepared_by="Actuary One", as_of="2027-01-15", when="2027-01-15T00:00:00Z")
c6 = {x.check_id: x.status for x in CRUN.results}
ok(all(c6[k] == "PASS" for k in ("G6.1", "G6.2", "G6.3", "G6.5", "G6.7", "G6.8")) and c6["G6.4"] in ("PASS", "FLAG") and c6["G6.6"] == "FLAG"
   and CMAN["prior_snapshot"] == CPRIOR and CMAN["client_snapshot"] == MSID,
   f"a client run on a prior without the client, models released: no check stops; Z above 0.9 waits for the client actuary (got {c6})")
G6_ROLE = control.load("gates")["gates"]["G6"]["signer"]
_so6 = sign_flags([CRUN], MPOOL / "g6_signoffs.json", G6_ROLE, "Client Actuary One")
_m6, _d6, CRUN2 = client.predict(MPOOL, CLI, CPRIOR, MSID, prepared_by="Actuary One", as_of="2027-01-15", signoffs=_so6, when="2027-01-15T00:00:00Z")
ok(CRUN2.outcome == "PASS" and _m6["g6"] == "PASS", "... and with its Flags signed by the client actuary, gate G6 passes")
K3 = float(pd.read_csv(MPOOL / "models" / CPRIOR / "M3" / "m3_fit.csv")["k"][0])


def _ct(table, fn):
    def change(d):
        f = d / f"{table}.csv"
        fn(pd.read_csv(f, dtype=str, keep_default_na=False)).to_csv(f, index=False, lineterminator="\n")
    return change


def _cost_out(share):
    """The prediction with this share of the client's cost moved out of the result: the two amounts still add up to the
    client's cost in its base tables, so only the owner's limits (Q84) speak."""
    def fn(x):
        x = x.copy()
        ok = x["status"] == "predicted"
        whole = x.loc[ok, "actual"].astype(float) + x.loc[ok, "cost_not_in_result"].astype(float)
        x.loc[ok, "cost_not_in_result"] = [repr(float(w) * float(share)) for w in whole]
        x.loc[ok, "actual"] = [repr(float(w) * (1.0 - float(share))) for w in whole]
        x.loc[ok, "cost_not_in_result_share"] = share
        x.loc[ok, "benefits_not_in_result"] = "Other"
        return x
    return _ct("prediction", fn)


def _cman(fn):
    def change(d):
        m = json.loads((d / client.MANIFEST).read_text(encoding="utf-8"))
        fn(m)
        (d / client.MANIFEST).write_text(json.dumps(m, indent=1, sort_keys=True) + "\n", encoding="utf-8", newline="\n")
    return change


def _cmd(fn, rehash=True):
    """Change the printed result; with rehash the manifest follows, so that only what is printed is tested."""
    def change(d):
        f = d / "prediction.md"
        f.write_text(fn(f.read_text(encoding="utf-8")), encoding="utf-8", newline="\n")
        if rehash:
            _cman(lambda m: m["files"].update({"prediction.md": export.sha256_file(f)}))(d)
    return change


def _pfile(path, fn):
    """Change one file of the pool for the length of one check; returns the function that puts it back."""
    def pre():
        keep = path.read_bytes()
        fn(path)
        return lambda: path.write_bytes(keep)
    return pre


def _pjson(path, fn):
    def edit(p_):
        j = json.loads(p_.read_text(encoding="utf-8"))
        fn(j)
        p_.write_text(json.dumps(j, indent=1, sort_keys=True) + "\n", encoding="utf-8", newline="\n")
    return _pfile(path, edit)


def _pcsv(path, fn):
    return _pfile(path, lambda p_: fn(pd.read_csv(p_, dtype=str, keep_default_na=False)).to_csv(p_, index=False, lineterminator="\n"))


def _snap_flag():
    """The client's run as if gate G1 had left it with a Flag (the snapshot itself cannot be edited: its ID is its content)."""
    real = pool.load_snapshot

    def fake(pool_dir, snapshot_id=None):
        s = json.loads(json.dumps(real(pool_dir, snapshot_id)))
        for x in s["submissions"]:
            if x["pool_id"] == CLI:
                x["gate_outcome"] = "FLAG"
        return s
    pool.load_snapshot = fake
    return lambda: setattr(pool, "load_snapshot", real)


_pred = lambda x: x["status"] == "predicted"                                                # noqa: E731
# G6.4 holds the table by level against M2's released tables, so a case changes both: M2's Z by level (for the length of
# the check) and the prediction's table, in step.
LEVF = MPOOL / "models" / CPRIOR / "M2" / "m2_levels.csv"
_lv0 = pd.read_csv(LEVF, dtype=str, keep_default_na=False)
LEVSET = {(f, lv) for f, l in zip(_lv0["factor"], _lv0["level"]) for lv in l.split(models.m3.JOIN)}
_dm0 = pd.read_csv(CDIR / "prediction_domain.csv", dtype=str, keep_default_na=False)
AGE0 = _dm0[_dm0["factor"] == "age_band"]["level"].iloc[0]
GRP0 = {lv for f, l in zip(_lv0["factor"], _lv0["level"]) if f == "age_band" and AGE0 in l.split(models.m3.JOIN) for lv in l.split(models.m3.JOIN)} | {AGE0}
PRED0 = pd.read_csv(CDIR / "prediction.csv", dtype=str, keep_default_na=False).iloc[0].to_dict()


def _levels(low):
    """M2's Z by level for one check: 0.9 everywhere, and 0.1 on the first age band of the client's mix when low."""
    return _pcsv(LEVF, lambda x: x.assign(z=["0.1" if low and f == "age_band" and set(l.split(models.m3.JOIN)) & GRP0 else "0.9"
                                             for f, l in zip(x["factor"], x["level"])]))


def _dom(low=False, lie=False, share=None):
    """The prediction's table by level in step with _levels(low); the recorded share follows unless one is given."""
    def change(d):
        f = d / "prediction_domain.csv"
        x = pd.read_csv(f, dtype=str, keep_default_na=False)
        x["z"] = [("0.1" if low and fa == "age_band" and lv in GRP0 else "0.9") if (fa, lv) in LEVSET else ""
                  for fa, lv in zip(x["factor"], x["level"])]
        x["inside"] = ["yes" if it == "yes" and zz == "0.9" else "no" for it, zz in zip(x["in_table"], x["z"])]
        first = (x["factor"] == "age_band") & (x["level"] == AGE0)
        if low:
            x.loc[first, "window_ly"] = "1000000000000.0"
        if lie:
            x.loc[first, "inside"] = "yes"
        x.to_csv(f, index=False, lineterminator="\n")
        worst = 0.0
        for fa in sorted(set(x["factor"])):
            g = x[x["factor"] == fa]
            w = g["window_ly"].astype(float)
            worst = max(worst, float(w[g["inside"] != "yes"].sum()) / float(w.sum()))
        _ct("prediction", _put(_pred, outside_domain_share=repr(worst) if share is None else share))(d)
    return change


def _unknown_level(in_table):
    """One more row in the table by level: an age band M2's table does not hold, one life-year of the window."""
    def fn(x):
        r = x[x["factor"] == "age_band"].iloc[[0]].copy()
        r["level"], r["window_ly"], r["in_table"], r["z"], r["inside"] = "99-99", "1.0", in_table, "", "no"
        return pd.concat([x, r], ignore_index=True)
    return _ct("prediction_domain", fn)


RELF = MPOOL / "models" / CPRIOR / "M2" / "m2_relativities.csv"
INVF, BMAN = MPOOL / "models" / models.INVENTORY, MPOOL / "base" / MSID / "base_manifest.json"
CASES7 = {
    "G6.1": [
        ("the client's run passed G1 and its base tables G2 -> PASS", None, "PASS", None),
        ("gate G2 of the client's base tables is a Flag not yet signed -> STOP", None, "STOP", _pjson(BMAN, lambda j: j["g2"].update({CLI: "FLAG"}))),
        ("gate G1 of the client's run left a Flag -> STOP", None, "STOP", _snap_flag),
        ("the base tables changed since the prediction was made -> STOP", _cman(lambda m: m["client_base_files"].update({"claims.parquet": "0" * 64})), "STOP", None),
        ("the client's snapshot was changed after it was written -> STOP", None, "STOP",
         _pjson(MPOOL / "snapshots" / f"{MSID}.json", lambda j: j["current"].pop("P001"))),
    ],
    "G6.2": [
        ("M1, M2 and M3 released and inside their review date -> PASS", None, "PASS", None),
        ("one model is fitted, not released -> STOP", None, "STOP",
         _pcsv(INVF, _put(lambda x: (x["model"] == "M2") & (x["snapshot_id"] == CPRIOR), status="fitted"))),
        ("a model past its review date on the day of the run -> STOP", _cman(lambda m: m["form"].update(as_of="2027-05-01")), "STOP", None),
        ("a released model's table changed after the release -> STOP", None, "STOP",
         _pfile(RELF, lambda p_: p_.write_bytes(p_.read_bytes() + b"\n"))),
        ("a released model's table changed before the prediction read it (the prediction names the changed file) -> STOP",
         _cman(lambda m: m["models"]["M2"]["files"].update({"m2_relativities.csv": hashlib.sha256(RELF.read_bytes() + b"\n").hexdigest()})),
         "STOP", _pfile(RELF, lambda p_: p_.write_bytes(p_.read_bytes() + b"\n"))),
        ("a released model with no review date -> STOP", None, "STOP",
         _pcsv(INVF, _put(lambda x: (x["model"] == "M1") & (x["snapshot_id"] == CPRIOR), next_review=""))),
        ("a review date that is not a date -> STOP", None, "STOP",
         _pcsv(INVF, _put(lambda x: (x["model"] == "M1") & (x["snapshot_id"] == CPRIOR), next_review="next spring"))),
        ("the client's experience capped at another level than the models were fitted at -> STOP",
         _cman(lambda m: m.update(large_claim_cap_aed=1.0)), "STOP", None),
        ("the prediction does not say which M3 it used -> STOP", _cman(lambda m: m["models"].pop("M3")), "STOP", None),
        ("the prediction used another version than the released one -> STOP",
         _cman(lambda m: m["models"]["M1"].update(model_version="M1-S000000000000-0.1")), "STOP", None),
    ],
    "G6.3": [
        ("the prior snapshot lists no submission of the client -> PASS", None, "PASS", None),
        ("the prior is the whole pool, which holds the client -> STOP", _cman(lambda m: m.update(prior_snapshot=MSID)), "STOP", None),
        ("a model of the prior says it was fitted on the client's data -> STOP", None, "STOP",
         _pjson(MPOOL / "models" / CPRIOR / "M1" / models.MANIFEST, lambda j: j["data_use"].update({CLI: "full"}))),
        ("a prior snapshot that does not exist -> STOP", _cman(lambda m: m.update(prior_snapshot="S000000000000")), "STOP", None),
    ],
    "G6.4": [
        ("1.5% of the client's cost not in the result -> PASS (the owner's limits, Q84)", _cost_out("0.015"), "PASS", None),
        ("exactly 2% of the client's cost not in the result -> PASS (a Flag above 2%)", _cost_out("0.02"), "PASS", None),
        ("3% of the client's cost not in the result -> FLAG for the client actuary", _cost_out("0.03"), "FLAG", None),
        ("exactly 10% of the client's cost not in the result -> FLAG (a Stop above 10%)", _cost_out("0.1"), "FLAG", None),
        ("15% of the client's cost not in the result -> STOP", _cost_out("0.15"), "STOP", None),
        ("the recorded share of cost not in the result does not agree with the amount beside it -> STOP",
         _ct("prediction", lambda x: x.assign(cost_not_in_result_share="0.5")), "STOP", None),
        ("a cost not in the result of less than nil -> STOP", _cost_out("-0.01"), "STOP", None),
        ("share and amounts agree with each other, but do not add up to the client's cost in its base tables -> STOP",
         _ct("prediction", lambda x: x.assign(cost_not_in_result=[str(float(v) * 0.015 / (1 - 0.015)) for v in x["actual"]],
                                              cost_not_in_result_share="0.015", benefits_not_in_result="Other")), "STOP", None),
        ("every level of the client's mix is in M2's table with Z of 0.3 or more -> PASS", _dom(), "PASS", _levels(False)),
        ("most of the window on an age band with Z 0.1 -> FLAG", _dom(low=True), "FLAG", _levels(True)),
        ("a level M2's table does not hold, one life-year of the window -> PASS", _all(_unknown_level("no"), _dom()), "PASS", _levels(False)),
        ("the recorded share does not agree with the table by level -> STOP", _dom(low=True, share="0.01"), "STOP", _levels(True)),
        ("a level marked inside although its Z is 0.1 -> STOP", _dom(low=True, lie=True), "STOP", _levels(True)),
        ("a level said to be in M2's table that the released table does not hold -> STOP", _unknown_level("yes"), "STOP", None),
        ("a Z by level that is not the released M2's -> STOP",
         _ct("prediction_domain", _put(lambda x: x.index == 0, z="0.123456")), "STOP", None),
    ],
    "G6.5": [
        ("pool expectation x client adjustment + load = result, exactly -> PASS", None, "PASS", None),
        ("a result one dirham off -> STOP", _ct("prediction", _put(_pred, result=lambda r: float(r["result"]) + 1.0)), "STOP", None),
        ("a client adjustment that is not Z x own + 1 - Z -> STOP",
         _ct("prediction", _put(_pred, client_adjustment="1.0", result=lambda r: float(r["pool_expectation"]))), "STOP", None),
        ("a large-loss load not carried into the result -> STOP", _ct("prediction", _put(_pred, large_loss_load="1000.0")), "STOP", None),
        ("a loss ratio that is not the result over the premium -> STOP",
         _ct("prediction", _put(_pred, projected_lr=lambda r: float(r["projected_lr"]) + 0.01)), "STOP", None),
        ("a result outside its own range -> STOP", _ct("prediction", _put(_pred, result_hi=lambda r: float(r["result"]) * 0.99)), "STOP", None),
        ("nothing predicted -> STOP", _ct("prediction", _put(_pred, status="not predicted: 6 developed month(s)")), "STOP", None),
    ],
    "G6.6": [
        ("as run: Z above 0.9, to be read against the client's size -> FLAG", None, "FLAG", None),
        ("a client of exactly K life-years has Z 0.5 -> PASS", _ct("prediction", _put(_pred, ly=repr(K3), z="0.5")), "PASS", None),
        ("Z 0.5 written for a client many times K -> STOP", _ct("prediction", _put(_pred, z="0.5")), "STOP", None),
        ("Z above 1 -> STOP", _ct("prediction", _put(_pred, z="1.2")), "STOP", None),
        ("a K that is not the released M3's -> STOP", _ct("prediction", _put(_pred, k=repr(K3 * 2), ly=repr(K3 * 2), z="0.5")), "STOP", None),
    ],
    "G6.7": [
        ("no other cedant named, the prior meets the disclosure class -> PASS", None, "PASS", None),
        ("the printed result names another cedant -> STOP", _cmd(lambda s: s + "\nFor comparison: P001.\n"), "STOP", None),
        ("the list of policyholders holds one of another cedant -> STOP",
         _ct("prediction_policyholders", _put(lambda x: x.index == 0, pool_id="P009")), "STOP", None),
        ("one cedant is most of the prior -> STOP", None, "STOP",
         _pfile(MPOOL / "models" / CPRIOR / "M3" / models.CELLS["M3"],
                lambda p_: edit_parquet(p_, "SELECT * REPLACE (CASE WHEN pool_id = 'P001' THEN ly * 100 ELSE ly END AS ly) FROM t"))),
        ("the prior rests on two cedants -> STOP", None, "STOP",
         _pfile(MPOOL / "models" / CPRIOR / "M3" / models.CELLS["M3"],
                lambda p_: edit_parquet(p_, "SELECT * FROM t WHERE pool_id IN ('P001', 'P002')"))),
    ],
    "G6.8": [
        ("range, snapshots, model versions, what was typed and what is not included are printed -> PASS", None, "PASS", None),
        ("the section on what is not in the result is missing -> STOP", _cmd(lambda s: s.replace("## What is not in it", "## Notes")), "STOP", None),
        ("the statement on the large-loss load is missing -> STOP",
         _cmd(lambda s: s.replace(MD["client"]["large_loss"]["rule"], "")), "STOP", None),
        ("the version of M2 is not printed -> STOP", _cmd(lambda s: s.replace(f"M2-{CPRIOR}", "M2-")), "STOP", None),
        ("the prior snapshot is not printed -> STOP", _cmd(lambda s: s.replace(CPRIOR, "the prior")), "STOP", None),
        ("a trend was typed into the run and is not printed -> STOP", _cman(lambda m: m["form"].update(trend=0.05)), "STOP", None),
        ("the printed result changed after the run wrote it -> STOP", _cmd(lambda s: s + "\nA line added.\n", rehash=False), "STOP", None),
        ("the upper end of the range is not printed -> STOP", _cmd(lambda s: s.replace(client._money(PRED0["result_hi"]), "a figure")), "STOP", None),
        ("what of the client's cost is not in the result is not printed -> STOP",
         _cmd(lambda s: s.replace(client.left_out_line(PRED0), "")), "STOP", None),
        ("the spec of the client run is not signed and the output does not say so -> STOP",
         _cmd(lambda s: s.replace(MD["client"]["texts"]["unsigned"].format(spec=MD["client"]["spec_version"]), "")), "STOP", None),
        ("the typed as-of date is not printed with the overrides -> STOP",
         _cmd(lambda s: s.replace(MD["client"]["texts"]["as_of"].format(date="2027-01-15"), "")), "STOP", None),
        ("the person who prepared it is not printed -> STOP", _cmd(lambda s: s.replace("Actuary One", "")), "STOP", None),
    ],
}
for cid, cases in CASES7.items():
    for label, change, expect, pre in cases:
        d = CDIR
        if change:
            d = tmpdir("meritai_pred_") / "base"
            shutil.copytree(CDIR, d)
            change(d)
        undo = pre() if pre else None
        try:
            res = gates.REGISTRY[cid]({"pool_dir": MPOOL, "pool_id": CLI, "prediction_dir": d})
        finally:
            if undo:
                undo()
        ok(res.status == expect, f"{cid}: {label}  (got {res.status}: {res.message[:140]})")
for cid in CASES7:
    res = gates.REGISTRY[cid]({"pool_dir": MPOOL})
    ok(res.status == "STOP" and "not given" in res.message, f"{cid}: run without a prediction -> STOP, said plainly")
    res = gates.REGISTRY[cid]({"pool_dir": MPOOL, "pool_id": CLI, "prediction_dir": tmpdir("meritai_nopred_")})
    ok(res.status == "STOP" and "missing" in res.message, f"{cid}: a folder that holds no prediction -> STOP")
    res = gates.REGISTRY[cid]({"pool_dir": MPOOL, "pool_id": "P001", "prediction_dir": CDIR})
    ok(res.status == "STOP" and "another client" in res.message, f"{cid}: another client's prediction -> STOP")
again = client.predict(MPOOL, CLI, CPRIOR, MSID, prepared_by="Actuary One", as_of="2027-01-15", signoffs=_so6, when="2027-01-15T00:00:00Z")[2]
ok(again.outcome == "PASS", "after every case the pool is as it was: the same run passes gate G6 again")

# =====================================================================================================================
# P5: gate G7 on a client pack that carries a prediction (control/pack.json prediction.rule). The demonstration pool
# gets its benchmark and a published version; the prediction of P003 is the one above, made again under a signed spec.
# A case = (check, label, change a copy of the client folder or None, expect, words the finding holds, change the pool or None).
# =====================================================================================================================
_, _, _g3m = bench.build_gated(MPOOL, MSID)
_, _, _g3m = bench.build_gated(MPOOL, MSID, signoffs=sign_flags([_g3m], MPOOL / "g3_signoffs.json", "Lead actuary"))
ok(_g3m.outcome == "PASS", f"the demonstration pool takes the benchmark step: gate G3 passes once its Flags are signed (got {_g3m.outcome})")
bench.publish(MPOOL, MSID, label="demo", published="2027-01-10T00:00:00Z")


def _refused(words, **kw):
    try:
        pack.build(MPOOL, CLI, MSID, prepared_by="Preparer One", **kw)
    except bench.BenchError as e:
        return words in str(e)
    return False


ok(_refused("not signed", scenario="base", signoffs=_so6), "a pack takes in no prediction while the spec of the client run is a draft")
PK0, PD0, _ = pack.build(MPOOL, CLI, MSID, prepared_by="Preparer One")
ok(PK0["prediction"] is None and "Prediction" not in load_workbook(PD0 / PK0["workbook"], read_only=True).sheetnames
   and "pack.prediction" not in PK0["proposed_rules_in_use"], "a pack built without a scenario carries no prediction and no sheet for one")
MD["client"]["signed_by"], MD["client"]["signed_on"] = "Owner One", "2026-12-27"
ok(_refused("not signed", scenario="base", signoffs=_so6),
   "... nor one that was made under the draft, after the spec is signed: it is made again first")
_kw6 = dict(prepared_by="Actuary One", as_of="2027-01-15", when="2027-01-15T00:00:00Z")
_mf, _df, _rf = client.predict(MPOOL, CLI, CPRIOR, MSID, **_kw6)
ok(_rf.outcome == "FLAG" and _refused("G6 of the prediction is FLAG", scenario="base"),
   "a prediction whose gate G6 holds an unsigned Flag is not taken into a pack")
ok(_refused("no prediction named other", scenario="other"), "a scenario that was never run is refused by name")
_so6p = sign_flags([_rf], MPOOL / "g6_signoffs.json", G6_ROLE, "Client Actuary One")
_mp, PDIR, _rp = client.predict(MPOOL, CLI, CPRIOR, MSID, signoffs=_so6p, **_kw6)
ok(_rp.outcome == "PASS" and _mp["spec_signed"], "the prediction made again under the signed spec, its Flag signed: gate G6 passes")
PMF = PDIR / client.MANIFEST
for _words, _edit in (("is not P003's prediction of that name", _pjson(PMF, lambda j: j.update(client="P001"))),
                      ("is not P003's prediction of that name", _pjson(PMF, lambda j: j["form"].update(scenario="high"))),
                      ("another spec or other control files", _pjson(PMF, lambda j: j.update(spec_version="CA 0.0"))),
                      ("another spec or other control files", _pjson(PMF, lambda j: j["control"].update(thresholds="TH-0"))),
                      ("has no entry for it", _pjson(PMF, lambda j: j["not_included"].update(something_new="A new rule."))),
                      ("predicts no segment", _pcsv(PDIR / "prediction.csv", lambda x: x.assign(status="not predicted: a test")))):
    _undo = _edit()
    try:
        ok(_refused(_words, scenario="base", signoffs=_so6p), f"a pack is not built on a prediction that {_words.split(':')[0]} (refused in those words)")
    finally:
        _undo()
DAY = "2027-01-16"
PKM, PKD, G7P = pack.build(MPOOL, CLI, MSID, prepared_by="Preparer One", scenario="base", signoffs=_so6p, as_of=DAY)
p7 = {x.check_id: x.status for x in G7P.results}
PWB = PKM["workbook"]
PFIG = pd.read_csv(PKD / "figures.csv", dtype=str, keep_default_na=False)
PPRED = pd.read_csv(PDIR / "prediction.csv", dtype=str, keep_default_na=False)
PF = PFIG[PFIG["table"] == "prediction.csv"]
PKC = control.load("pack")
ok(all(p7[k] == "PASS" for k in ("G7.1", "G7.2", "G7.3", "G7.4")) and p7["G7.5"] == "STOP",
   f"the pack that carries the prediction passes every check of gate G7 but the review still to come (got {p7})")
ok(load_workbook(PKD / PWB, read_only=True).sheetnames == pack.sheets(True) and pack.sheets(True).index("Prediction") == pack.sheets(True).index("Benchmarks") + 1
   and pack.sheets(False) == PKC["sheets"], "its workbook has the Prediction sheet after the benchmarks; without a prediction the sheets are the old ones")
_shown = {r[0] for r in PKC["prediction"]["rows"] if PPRED.loc[0, r[0]] != ""}
ok(len(PF) == len(_shown) >= 14 and set(PF["column"]) == _shown and {"z", "trend_factor", "rate_change", "outside_domain_share"} <= _shown
   and all("90%" in x for x in PF[PF["column"].isin(["result_lo", "result_hi", "lr_lo", "lr_hi"])]["label"])
   and all(abs(float(v) - float(PPRED.loc[0, c])) <= 1e-9 * max(abs(float(v)), 1) for v, c in zip(PF["value"], PF["column"]))
   and set(PF["badge"]) == {PPRED.loc[0, "badge"]}, "every figure of the sheet is a figure of prediction.csv with the client's badge")
ok(PKM["prediction"]["scenario"] == "base" and PKM["prediction"]["prior_snapshot"] == CPRIOR
   and PKM["prediction"]["manifest_sha256"] == export.sha256_file(PDIR / client.MANIFEST) and PKM["prediction"]["files"] == _mp["files"]
   and "pack.prediction" in PKM["proposed_rules_in_use"] and sorted(PKM["prediction"]["models"]) == list(models.MODELS)
   and PKM["prediction"]["prepared_by"] == "Actuary One" and PKM["prediction"]["spec_version"] == _mp["spec_version"],
   "the pack's manifest names the prediction: scenario, prior, models, the hash of its manifest and files; the rule is listed as proposed")
_nar = (PKD / "narrative.md").read_text(encoding="utf-8")
ok(PF.iloc[0]["shown"] in _nar and "loss ratio of" in _nar, "the narrative gives the predicted claims and the loss ratio as the workbook shows them")
_notes = [str(v) for v in checks_g7._cells(PKD / PWB).values() if isinstance(v, str)]
_want = pack.prediction_notes(_mp, PPRED.to_dict("records"))
_sheet = [str(v) for (sh, _a), v in checks_g7._cells(PKD / PWB).items() if sh == "Prediction" and isinstance(v, str)]
ok(all(t in _sheet for t in _want) and any("90% range" in t for t in _want) and PKC["prediction"]["notes"]["rate_none"] in _want
   and PKC["prediction"]["notes"]["trend_model"] in _want and PKC["prediction"]["not_included"]["large_loss"] in _want
   and any(t.startswith("Synthetic - Sample: the result holds these benefit groups") for t in _want),
   "the sheet says what the prediction rests on and what is not in it: the 90% level, the trend and rate used, the large-loss load, the benefit groups")
ok(not any(w in t for t in _sheet for w in ("D-6", "PNLR", "G5", "M5", "AED 1", "AED 2")) and set(_mp["not_included"]) <= set(PKC["prediction"]["not_included"]),
   "its notes are the pack's own wording: no rule number, no internal tool, no amount written in a sentence")
_typed = pack.prediction_notes({**_mp, "form": {**_mp["form"], "trend": 0.08, "rate_change": 0.05, "target_start": "2027-03", "as_of_typed": True}},
                               [{**PPRED.iloc[0].to_dict(), "projected_lr": ""}, {**PPRED.iloc[0].to_dict(), "segment": "Other", "status": "not predicted: a test"}])
_N = PKC["prediction"]["notes"]
ok(all(t in _typed for t in (_N["trend_typed"], _N["rate_typed"], _N["target_typed"], _N["as_of_typed"].format(date=_mp["form"]["as_of"]),
                             _N["no_premium"].format(segment="Synthetic - Sample"), _N["not_predicted"].format(segment="Synthetic - Other"))),
   "a typed trend, rate change, start month and as-of date, a segment without premium and one not predicted are each said on the sheet")
PCLIENT = PKD.parent


def _pwb(fn):
    def change(c):
        wb = load_workbook(c / "pack" / PWB)
        fn(wb)
        wb.save(c / "pack" / PWB)
    return change


def _pman(fn):
    def change(c):
        f = c / "pack" / "pack_manifest.json"
        j = json.loads(f.read_text(encoding="utf-8"))
        fn(j, c)
        f.write_text(json.dumps(j, indent=1, sort_keys=True) + "\n", encoding="utf-8", newline="\n")
    return change


def _ppred(fn):
    """Change a file of the prediction inside the copied client folder."""
    return lambda c: fn(c / "prediction" / "base")


def _both(*fs):
    def change(c):
        for f in fs:
            f(c)
    return change


def _resign(c):
    """The pack's manifest as if the pack had been built on the prediction as it now stands."""
    d = c / "prediction" / "base"
    _cman(lambda m: m["files"].update({f: export.sha256_file(d / f) for f in client.FILES}))(d)
    _pman(lambda j, c_: j["prediction"].update(manifest_sha256=export.sha256_file(d / client.MANIFEST),
                                               files=json.loads((d / client.MANIFEST).read_text(encoding="utf-8"))["files"]))(c)


def _pfigs(fn):
    def change(c):
        x = pd.read_csv(c / "pack" / "figures.csv", dtype=str, keep_default_na=False)
        fn(x).to_csv(c / "pack" / "figures.csv", index=False, lineterminator="\n")
    return change


def _badge_low(x):
    x.loc[x["table"] == "prediction.csv", "badge"] = "Low"
    return x


def _rebuilt(c):
    """The pack's manifest as if the build had written the workbook as it now stands (so only the checks of the content speak)."""
    _pman(lambda j, c_: j["built"].update({PWB: export.sha256_file(c_ / "pack" / PWB)}))(c)


def _review_by(who):
    def change(c):
        d = c / "pack"
        (d / "peer_review.json").write_text(json.dumps({"reviewer": who, "role": control.load("gates")["gates"]["G7"]["signer"], "date": DAY,
                                                        "files": {f: export.sha256_file(d / f) for f in (PWB, "figures.csv", "narrative.md")}}),
                                            encoding="utf-8", newline="\n")
    return change


F0 = PF.iloc[0]
OTHER = sorted(set(json.loads((MPOOL / "bench" / MSID / "bench_manifest.json").read_text(encoding="utf-8"))["cedants"]) - {CLI})[0]
CASES5P = [
    ("G7.1", "as built, the sign-offs of gate G6 given -> PASS", None, "PASS", "gate G6 passes on it again", None, True),
    ("G7.1", "the sign-offs of gate G6 not given: its Flag is unsigned again -> STOP", None, "STOP", "G6.6", None, False),
    ("G7.1", "a figure of prediction.csv changed after the pack was built -> STOP",
     _ppred(_ct("prediction", lambda x: x.assign(result="1"))), "STOP", "changed since it was made", None, True),
    ("G7.1", "the prediction was made again after the pack was built (its manifest is another) -> STOP",
     _ppred(_cman(lambda m: m["form"].update(prepared_by="Someone Else"))), "STOP", "build the pack again", None, True),
    ("G7.1", "a prediction made under a draft spec, the pack's manifest naming it as it stands -> STOP",
     _both(_ppred(_cman(lambda m: m.update(spec_signed=False))), _resign), "STOP", "draft spec", None, True),
    ("G7.1", "a prediction on another prior than the one the pack names -> STOP",
     _pman(lambda j, c: j["prediction"].update(prior_snapshot=MSID)), "STOP", "not the one its manifest names", None, True),
    ("G7.1", "a figure changed in prediction.csv and the pack's manifest brought in line: gate G6 run again stops it -> STOP",
     _both(_ppred(_ct("prediction", lambda x: x.assign(result="1"))), _resign), "STOP", "G6.5", None, True),
    ("G7.1", "a model behind the prediction is no longer released -> STOP", None, "STOP", "G6.2",
     _pcsv(INVF, _put(lambda x: (x["model"] == "M2") & (x["snapshot_id"] == CPRIOR), status="fitted")), True),
    ("G7.1", "a released model's table changed after the pack was built -> STOP", None, "STOP", "G6.2",
     _pfile(RELF, lambda p_: p_.write_bytes(p_.read_bytes() + b"\n")), True),
    ("G7.1", "the Prediction sheet taken out of the workbook -> STOP", _pwb(lambda wb: wb.remove(wb["Prediction"])), "STOP",
     "figure(s) of the pack do not tie", None, True),
    ("G7.1", "... and the manifest saying the build wrote that workbook: the sheets are not the template's -> STOP",
     _both(_pwb(lambda wb: wb.remove(wb["Prediction"])), _rebuilt), "STOP", "the sheets of the workbook are not the template's", None, True),
    ("G7.1", "a figure of the Prediction sheet typed over -> STOP", _pwb(lambda wb: wb["Prediction"].__setitem__(F0["cell"], 1.0)), "STOP",
     "figure(s) of the pack do not tie", None, True),
    ("G7.1", "... and the manifest saying the build wrote that workbook: the figure differs from prediction.csv -> STOP",
     _both(_pwb(lambda wb: wb["Prediction"].__setitem__(F0["cell"], 1.0)), _rebuilt), "STOP", "differs from the output table", None, True),
    ("G7.1", "the trend factor changed in prediction.csv, both manifests brought in line: only the tie to the table is left -> STOP",
     _both(_ppred(_ct("prediction", lambda x: x.assign(trend_factor="1.5"))), _resign), "STOP", "differs from the output table", None, True),
    ("G7.1", "a model behind the prediction is past its review date on the day of the gate -> STOP", None, "STOP",
     "past the review date on 2027-05-01", None, {"as_of": "2027-05-01"}),
    ("G7.1", "a model behind the prediction has no review date any more -> STOP", None, "STOP", "G6.2",
     _pcsv(INVF, _put(lambda x: (x["model"] == "M3") & (x["snapshot_id"] == CPRIOR), next_review="")), True),
    ("G7.1", "the prediction in the folder is another client's, the pack's manifest in line with it -> STOP",
     _both(_ppred(_cman(lambda m: m.update(client="P001"))), _resign), "STOP", "not the one its manifest names", None, True),
    ("G7.1", "the prediction was prepared by another person than the pack's manifest names -> STOP",
     _pman(lambda j, c: j["prediction"].update(prepared_by="Reviewer Two")), "STOP", "not the one its manifest names", None, True),
    ("G7.1", "made under another spec than the one in force, the pack's manifest in line with it -> STOP",
     _both(_ppred(_cman(lambda m: m.update(spec_version="CA 0.0"))), _resign), "STOP", "another spec or other control files", None, True),
    ("G7.1", "the pack's manifest lists other files of the prediction than the prediction does -> STOP",
     _pman(lambda j, c: j["prediction"]["files"].pop("prediction.md")), "STOP", "changed since it was made", None, True),
    ("G7.5", "reviewed by the person who prepared the prediction -> STOP", _review_by("actuary one"), "STOP", "prepared the prediction", None, True),
    ("G7.5", "reviewed by a third person -> PASS", _review_by("Reviewer Two"), "PASS", "reviewed by a second actuary", None, True),
    ("G7.1", "the pack's manifest says it carries no prediction, the sheet still there -> STOP",
     _pman(lambda j, c: j.update(prediction=None)), "STOP", "figure(s) of the pack do not tie", None, True),
    ("G7.2", "as built: the prediction's figures carry the client's badge and a basis -> PASS", None, "PASS", "", None, True),
    ("G7.2", "the badge of the prediction's figures written lower than the prediction gives -> STOP",
     _both(_pfigs(_badge_low), _pwb(lambda wb: [wb["Prediction"].__setitem__(c_, "Low") for c_ in PF["badge_cell"]])), "STOP",
     "without a badge or a basis", None, True),
    ("G7.2", "the badge in prediction.csv is not the one its Z gives -> STOP",
     _ppred(_ct("prediction", lambda x: x.assign(z="0.01"))), "STOP", "without a badge or a basis", None, True),
    ("G7.2", "the basis beside a figure of the prediction wiped -> STOP",
     _pwb(lambda wb: wb["Prediction"].__setitem__(F0["basis_cell"], None)), "STOP", "without a badge or a basis", None, True),
    ("G7.3", "as built: the numbers of the prediction's sentences are figures of the pack -> PASS", None, "PASS", "", None, True),
    ("G7.3", "the predicted claims changed in the narrative -> STOP",
     lambda c: (c / "pack" / "narrative.md").write_text((c / "pack" / "narrative.md").read_text(encoding="utf-8").replace(F0["shown"], "123,456,789"),
                                                         encoding="utf-8", newline="\n"), "STOP", "not figures of the pack", None, True),
    ("G7.4", "as built: the prior behind the prediction meets its disclosure class -> PASS", None, "PASS", "figures of the prediction rest on a prior", None, True),
    ("G7.4", "another cedant named in a file of the prediction -> STOP",
     _ppred(lambda d: (d / "prediction.md").write_text((d / "prediction.md").read_text(encoding="utf-8") + f"\nAs for {OTHER}.\n", encoding="utf-8",
                                                       newline="\n")),
     "STOP", "finding(s) when the disclosure rule was applied again", None, True),
    ("G7.4", "another cedant named on the Prediction sheet -> STOP",
     _pwb(lambda wb: wb["Prediction"].__setitem__("A40", f"Compared with {OTHER}")), "STOP", "finding(s) when the disclosure rule", None, True),
    ("G7.4", "figures of a prediction in a pack whose manifest says it carries none -> STOP",
     _pman(lambda j, c: j.update(prediction=None)), "STOP", "finding(s) when the disclosure rule", None, True),
]
for cid, label, change, expect, words, pre, signed in CASES5P:
    c = PCLIENT
    if change:
        c = tmpdir("meritai_pclient_") / "c"
        shutil.copytree(PCLIENT, c)
        change(c)
    undo = pre() if pre else None
    try:
        res = gates.REGISTRY[cid]({"pool_dir": MPOOL, "pool_id": CLI, "client_dir": c, "pack_dir": c / "pack", "as_of": DAY,
                                   "bench_dir": MPOOL / "bench" / MSID, "signoffs": _so6p if signed else [],
                                   **(signed if isinstance(signed, dict) else {})})
    finally:
        if undo:
            undo()
    ok(res.status == expect and (words in res.message or words in json.dumps(res.details)),
       f"{cid} with a prediction: {label}  (got {res.status}: {res.message[:140]})")
_g71 = gates.REGISTRY["G7.1"]({"pool_dir": MPOOL, "pool_id": CLI, "client_dir": PCLIENT, "pack_dir": PKD, "as_of": DAY,
                               "bench_dir": MPOOL / "bench" / MSID, "signoffs": _so6p})
ok({x["check"]: x["run_again"] for x in _g71.details}.get("G6.6") == "FLAG" and len(_g71.details) == 8
   and {x["check"]: x["signed_by"] for x in _g71.details}["G6.6"] == "Client Actuary One",
   "G7.1 records what gate G6 said when it was run again, and who had signed its Flag")
try:
    pack.review(MPOOL, CLI, "Actuary One", MSID, signoffs=_so6p)
    ok(False, "the person who prepared the prediction cannot review the pack that carries it")
except bench.BenchError as e:
    ok("prepared the prediction" in str(e), "the person who prepared the prediction cannot review the pack that carries it")
try:
    pack.review(MPOOL, CLI, "preparer one", MSID, signoffs=_so6p)
    ok(False, "the preparer cannot review the pack that carries the prediction")
except bench.BenchError:
    ok(True, "the preparer cannot review the pack that carries the prediction")
_, _, G7R0 = pack.review(MPOOL, CLI, "Reviewer Two", MSID, date=DAY)
ok(G7R0.outcome == "STOP" and [x.check_id for x in G7R0.results if x.status == "STOP"] == ["G7.1"],
   "a review recorded without the sign-offs of gate G6 does not release the pack")
PKR, _, G7R = pack.review(MPOOL, CLI, "Reviewer Two", MSID, date=DAY, signoffs=_so6p)
ok(G7R.outcome == "PASS" and PKR["prediction"] == PKM["prediction"] and PKR["g7"] == "PASS",
   "reviewed by a second actuary with the sign-offs given, the pack that carries the prediction is released")
_, _, G7L = pack.review(MPOOL, CLI, "Reviewer Two", MSID, date="2027-05-01", signoffs=_so6p)
ok(G7L.outcome == "STOP" and "past the review date" in [x for x in G7L.results if x.check_id == "G7.1"][0].message,
   "a review on a day when a model behind the prediction is past its review date does not release the pack")
import run as RUN  # noqa: E402
ok(RUN.main(["pack", "--pool", str(MPOOL), "--pool-id", CLI, "--prepared-by", "Preparer One", "--snapshot", MSID, "--scenario", "base",
             "--signoffs", str(MPOOL / "g6_signoffs.json")]) == 1
   and json.loads((PKD / "pack_manifest.json").read_text(encoding="utf-8"))["prediction"]["scenario"] == "base",
   "run.py pack --scenario builds the same pack from the command line (exit 1: its review is still to come)")
ok({f: export.sha256_file(PKD / f) for f in (PWB, "figures.csv", "narrative.md")} == PKM["built"],
   "built twice from the same prediction, the workbook, the figure list and the narrative are byte-identical")
MD["client"]["signed_by"], MD["client"]["signed_on"] = "", ""

built = set(gates.built())
ok(built == set(CASES) | set(CASES2) | set(CASES3) | set(CASES4) | set(CASES5) | set(CASES6) | set(CASES7),
   f"every built check has fail-on-purpose cases (built: {sorted(built)})")
done("test_gate_cases")

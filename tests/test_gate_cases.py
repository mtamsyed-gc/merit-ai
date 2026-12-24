"""Fail-on-purpose cases: every BUILT gate check has planted failures it must catch and clean cases it must pass.
The registry test at the end fails if a built check has no cases here (CLAUDE.md rule).
"""
import hashlib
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

built = set(gates.built())
ok(built == set(CASES) | set(CASES2) | set(CASES3),
   f"every built check has fail-on-purpose cases (built: {sorted(built)})")
done("test_gate_cases")

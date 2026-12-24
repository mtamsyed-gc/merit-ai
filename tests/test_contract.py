"""Pinned Merit contract: hash guard, and the schema check finds every kind of problem."""
import shutil
import tempfile
from pathlib import Path

from helpers import as_csv, copy_run, done, edit_table, ok, pack, tmpdir

from meritai import contract as K

pin, c = K.load_pin()
ok(pin["version"] == "IP5-0" and c["version"] == "IP5-0", "pinned contract IP5-0 (Merit v13.0.0 onwards) loads, hash verified")
ok(pin["source_commit"].startswith("4e1109f"), "pinned from ete-dashboard 4e1109f (Merit v13.11.0; contract unchanged since v13.0.0)")
ok(all(c["tables"][f]["files"] == f"{K.FAMILIES[f]}.parquet" for f in K.FAMILIES), "IP5-0: the recon, exceptions and manifest tables are Parquet files")
ok(["VisitPayerShare", "double"] in c["tables"]["fact_claims"]["columns"], "IP4-14: fact_claims carries VisitPayerShare (double)")
SIX = ["Claim_Report_Status", "Treatment Country", "Activity Type", "COpt_1", "COpt_2", "COpt_3"]
for t in ("fact_claims", "fact_claims_excluded"):
    ok(c["tables"][t]["columns"][-6:] == [[n, "text"] for n in SIX], f"IP4-15: {t} ends with the six claims fields kept as reported (text)")
ok(set(K.MAIN_TABLES) <= set(c["tables"]), "contract holds the five main tables")

# tampered contract is refused
tmp = tmpdir('t_')
shutil.copytree(K.CONTRACT_DIR, tmp / "contract")
f = tmp / "contract" / pin["file"]
f.write_text(f.read_text(encoding="utf-8").replace('"LifeID"', '"LifeIdent"', 1), encoding="utf-8")
orig = K.CONTRACT_DIR
K.CONTRACT_DIR = tmp / "contract"
try:
    K.load_pin()
    ok(False, "tampered contract refused")
except K.ContractError:
    ok(True, "tampered contract refused")
K.CONTRACT_DIR = orig

d, truth = pack()
for code in sorted(truth["cedants"]):
    iss = K.check_schema(d / code / "04_Outputs")
    ok(iss == [], f"synthetic {code} conforms to the contract")

run = copy_run(d)
edit_table(run, "dim_life", lambda x: x.drop(columns=["Gender"]).assign(UWY=x["UWY"].where(x.index > 2, "20X5")))
(run / "parquet" / "ultimates.parquet").unlink()
(run / "parquet" / "fact_claims.parquet").rename(run / "parquet" / "fact_claims.parquet.bak")
kinds = {(i["kind"], i["table"], i["column"]) for i in K.check_schema(run)}
ok(("missing_column", "dim_life", "Gender") in kinds, "missing column found")
ok(any(k == ("type_error", "dim_life", "UWY") for k in kinds), "type error found (UWY not an integer)")
ok(("missing_table", "ultimates", "") in kinds, "missing table found")
ok(("missing_table", "fact_claims", "") in kinds, "missing claims table found")
ex = [i for i in K.check_schema(run) if i["kind"] == "type_error"]
ok(all("20X5" not in i["example"] for i in ex), "values are never copied into issues")

# exceptions family: each file carries its own amount columns (Merit IP4-12, TPA_RULES 93.6)
names = lambda stem: [c for c, _ in K.columns(c, "exceptions", stem)]  # noqa: E731
ok("Gross Premium" in names("exceptions") and "Payer Share" not in names("exceptions"),
   "exceptions: premium amounts, no payer share")
ok("Payer Share" in names("exceptions_claims") and "Net Premium" not in names("exceptions_claims"),
   "exceptions_claims: payer share, no premium amounts")
run3 = copy_run(d)
edit_table(run3, "exceptions_claims", lambda x: x.assign(**{"Gross Premium": ""}))
k3 = {(i["kind"], i["table"]) for i in K.check_schema(run3)}
ok(k3 == {("extra_column", "exceptions_claims")}, "a premium amount in exceptions_claims is outside the contract")

# every table is found by name: its Parquet file first, else its CSV file (Merit before v13), each once
run2 = as_csv(copy_run(d))
ok(K.check_schema(run2) == [] and K.find_table(run2, "dim_life").suffix == ".csv"
   and {p.name for p in K.find_family(run2, "exceptions")} == {"exceptions.csv", "exceptions_claims.csv"},
   "a run stored as CSV (Merit before v13) passes the schema check")
ok(K.manifest_values(run2).keys() == K.manifest_values(d / "C01" / "04_Outputs").keys()
   and K.manifest(run2) == K.manifest(d / "C01" / "04_Outputs"), "the manifests read the same from CSV and Parquet")
both = copy_run(d)
(both / "csv").mkdir()
shutil.copy(run2 / "csv" / "recon_claims.csv", both / "csv" / "recon_claims.csv")
shutil.copy(run2 / "csv" / "cf_selected.csv", both / "csv" / "cf_selected.csv")
ok(K.find_table(both, "cf_selected").suffix == ".parquet"
   and [p.name for p in K.find_family(both, "recon")] == ["recon_claims.parquet", "recon_premium.parquet"],
   "a CSV file left beside a table's Parquet file is not read")
flat = copy_run(d) / "parquet"
ok(K.check_schema(flat) == [], "the folder that holds the tables directly can be given too")
gap = copy_run(d)
edit_table(gap, "run_manifest_premium", lambda x: x.assign(Value=x["Value"].where(x["Key"] != "currency", "")))
ok(K.manifest(gap)["currency"] == "", "a null in a manifest reads as blank")
import pyarrow.parquet as pq
types = {f.name: str(f.type) for f in pq.read_schema(d / "C01" / "04_Outputs" / "parquet" / "dim_life.parquet")}
ok((types["LifeID"], types["UWY"], types["CovStart"], types["EarnedLY_Gross"], types["MemKey"])
   == ("int64", "int32", "date32[day]", "double", "string"), "synthetic runs store the column types Merit stores")
# one thread on every connection (byte-identical totals on a many-core laptop; contract.connect)
import duckdb
import meritai
ok(K.one_row(K.connect().execute("SELECT current_setting('threads')"))[0] == 1, "a Merit AI connection runs on one thread")
own = duckdb.connect()
ok(K.one_row(K.one_thread(own).execute("SELECT current_setting('threads')"))[0] == 1, "a connection opened elsewhere is put on one thread")
src = {f.name: f.read_text(encoding="utf-8") for f in Path(meritai.__file__).parent.rglob("*.py")}
ok(sum(t.count("duckdb.connect(") for t in src.values()) == 1 and "duckdb.connect(" in src["contract.py"],
   "no module opens a DuckDB connection of its own: all go through contract.connect")
done("test_contract")

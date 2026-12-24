"""Pinned Merit output contract (structure only) and the schema check of a Merit run folder.

A Merit run folder is the run's 04_Outputs (parquet/ and, before Merit v13, csv/ subfolders) or any folder holding
the contract tables directly. Since IP5-0 (Merit v13.0.0) every table is one typed Parquet file; an earlier run holds
CSV files, and recon_*, exceptions*, run_manifest* only as CSV. Every table is therefore found by name, its Parquet
file first, else its CSV file (the rule of Merit's own reader, ete-dashboard TPA_RULES 189.2). A missing value is
null or '' and both mean blank.

Reading is strict: a file whose columns or rows do not parse exactly raises ReadError with a fixed message that
never contains file content (DuckDB's own errors quote raw lines, which may hold identifiers).
"""
import csv
import hashlib
import json
from pathlib import Path

import duckdb
import pyarrow.parquet as pq

from . import ROOT

CONTRACT_DIR = ROOT / "contract"
MAIN_TABLES = ["dim_life", "fact_member_month", "fact_claims", "cf_selected", "ultimates"]
FAMILIES = {"recon": "recon_*", "exceptions": "exceptions*", "run_manifest": "run_manifest*"}      # table names
# Contract columns that one file of a family carries and the others do not (Merit IP4-12, TPA_RULES 93.6: the
# contract lists the three amounts under "exceptions"; Merit writes Gross Premium and Net Premium in exceptions
# and Payer Share in exceptions_claims). column -> the file stems that carry it.
FILE_COLUMNS = {"exceptions": {"Gross Premium": ("exceptions",), "Net Premium": ("exceptions",),
                               "Payer Share": ("exceptions_claims",)}}
# strict text forms of the contract types (the contract: dates yyyy-mm-dd, '.' decimal, no thousands separator)
TYPE_RX = {"int": r"^-?[0-9]+$",
           "double": r"^-?([0-9]+(\.[0-9]*)?|\.[0-9]+)([eE][-+]?[0-9]+)?$",
           "date": r"^[0-9]{4}-[0-9]{2}-[0-9]{2}$"}


class ContractError(Exception):
    """The pinned contract itself is not the file it claims to be."""


class ReadError(Exception):
    """A table could not be read exactly. The message never carries file content."""


def load_pin():
    pin = json.loads((CONTRACT_DIR / "PIN.json").read_text(encoding="utf-8"))
    raw = (CONTRACT_DIR / pin["file"]).read_bytes()
    digest = hashlib.sha256(raw).hexdigest()
    if digest != pin["sha256"]:
        raise ContractError(f"pinned contract hash {digest[:12]}... does not match PIN.json {pin['sha256'][:12]}...")
    contract = json.loads(raw.decode("utf-8"))
    if contract.get("version") != pin["version"]:
        raise ContractError(f"contract file version {contract.get('version')} differs from PIN.json {pin['version']}")
    return pin, contract


THREADS = 1


def connect():
    """A DuckDB connection for Merit AI, on one thread. DuckDB's parallel SUM of doubles adds in the order its threads
    finish, so on a many-core laptop the last digit of a total, and with it the bytes of a base table, moves from run
    to run (found on the owner's laptop, 12 logical CPUs, 20 Dec 2026: test_base 'building again gives byte-identical
    base files' failed once in two runs; Merit's headline workbook has the same rule, HS-1.2). CLAUDE.md: same inputs
    and versions give byte-identical outputs. Every connection in meritai/ is opened here."""
    return one_thread(duckdb.connect())


def one_thread(con):
    """Put a connection that was opened elsewhere (a test's, a caller's) on the same footing."""
    con.execute(f"SET threads = {THREADS}")
    return con


def one_row(result):
    """The first row of a result, read to the end. DuckDB 2.0 keeps a result open after fetchone() and refuses the
    next statement on that connection, so nothing here calls fetchone() (as Merit's engine, merit_native.one_row)."""
    rows = result.fetchall()
    return rows[0] if rows else None


def columns(contract, table, label=None):
    """Contract columns of a table; label = the file's stem, for a family whose files differ (FILE_COLUMNS)."""
    only = FILE_COLUMNS.get(table, {}) if label is not None else {}
    return [(c, t) for c, t in contract["tables"][table].get("columns", []) if label in only.get(c, (label,))]


def find_table(run_dir, name):
    """Path of a table in a run folder: Parquet first, then CSV, in the subfolders or flat."""
    run_dir = Path(run_dir)
    for cand in (run_dir / "parquet" / f"{name}.parquet", run_dir / "csv" / f"{name}.csv",
                 run_dir / f"{name}.parquet", run_dir / f"{name}.csv"):
        if cand.exists():
            return cand
    return None


def find_family(run_dir, family):
    """The files of a family (recon, exceptions, run_manifest), sorted by table name, each table once."""
    run_dir = Path(run_dir)
    pat = FAMILIES[family]
    for places in (("parquet/", "csv/"), ("",)):
        names = {p.stem for d in places for ext in ("parquet", "csv") for p in run_dir.glob(f"{d}{pat}.{ext}")}
        if names:
            return [find_table(run_dir, n) for n in sorted(names)]
    return []


def _csv_header(path):
    with open(path, newline="", encoding="utf-8-sig") as f:
        try:
            return next(csv.reader(f))
        except StopIteration:
            raise ReadError(f"{path.name}: empty file (no header)") from None
        except (csv.Error, UnicodeDecodeError):
            raise ReadError(f"{path.name}: header could not be read") from None


def materialise(con, path, name="t"):
    """Load a table once into an in-memory DuckDB table (Parquet: its stored types; CSV: read strictly, every column
    as text). A reader that needs text casts the column itself.

    Returns its column names. Raises ReadError (content-free message) if the file does not parse exactly.
    """
    path = Path(path)
    p = str(path).replace("'", "''")
    try:
        parquet = path.suffix == ".parquet"
        head = pq.read_schema(path).names if parquet else _csv_header(path)
        if len(set(head)) != len(head) or any(h == "" for h in head):
            raise ReadError(f"{path.name}: header has blank or repeated column names")
        if parquet:
            con.execute(f'CREATE OR REPLACE TEMP TABLE "{name}" AS SELECT * FROM read_parquet(\'{p}\', '
                        f"hive_partitioning=false)")
            return head
        cols = "{" + ", ".join("'%s': 'VARCHAR'" % h.replace("'", "''") for h in head) + "}"
        con.execute(f'CREATE OR REPLACE TEMP TABLE "{name}" AS SELECT * FROM read_csv(\'{p}\', header=true, '
                    f"delim=',', quote='\"', escape='\"', skip=0, columns={cols}, strict_mode=true, "
                    f"null_padding=false, auto_detect=false)")
    except ReadError:
        raise
    except Exception:
        if path.suffix == ".parquet":
            raise ReadError(f"{path.name}: not a whole Parquet file; content not shown") from None
        raise ReadError(f"{path.name}: rows do not parse as the header describes (ragged row, stray quote or "
                        f"bad encoding); content not shown") from None
    got = [r[0] for r in con.execute(f'DESCRIBE "{name}"').fetchall()]
    if got != head:
        raise ReadError(f"{path.name}: columns read differ from the header")
    return got


def manifest_values(run_dir):
    """Every Key -> list of (file, Value) across the run manifests (conflicts stay visible); a missing value is ''."""
    out = {}
    con = connect()
    try:
        for p in find_family(run_dir, "run_manifest"):
            materialise(con, p)
            for k, v in con.execute('SELECT CAST("Key" AS VARCHAR), coalesce(CAST("Value" AS VARCHAR), \'\') '
                                    'FROM "t"').fetchall():
                out.setdefault(k, []).append((p.name, v))
    finally:
        con.close()
    return out


def manifest(run_dir):
    """The run manifests merged into one dict (Key -> Value); use manifest_values() to see conflicts."""
    return {k: v[-1][1] for k, v in manifest_values(run_dir).items()}


def codes(run_dir):
    """The finding codes in the run's exceptions tables."""
    out = set()
    con = connect()
    try:
        for p in find_family(run_dir, "exceptions"):
            materialise(con, p)
            out |= {r[0] for r in con.execute('SELECT DISTINCT CAST("Code" AS VARCHAR) FROM "t"').fetchall()}
    finally:
        con.close()
    return out


def _type_issues(con, table, typed):
    issues = []
    if not typed:
        return issues
    exprs = []
    for col, typ in typed:
        q = col.replace('"', '""')
        v = f'CAST("{q}" AS VARCHAR)'
        bad = f"NOT regexp_full_match({v}, '{TYPE_RX[typ]}')"
        if typ == "date":
            bad += f" OR TRY_CAST({v} AS DATE) IS NULL"
        if typ == "double":
            bad += f" OR NOT isfinite(TRY_CAST({v} AS DOUBLE))"
        exprs.append(f"count_if({v} IS NOT NULL AND {v} <> '' AND ({bad}))")
    counts = one_row(con.execute(f'SELECT {", ".join(exprs)} FROM "t"'))
    for (col, typ), n in zip(typed, counts):
        if n:
            issues.append({"kind": "type_error", "table": table, "column": col, "count": int(n),
                           "example": f"expected {typ}"})
    return issues


def check_schema(run_dir, required=None):
    """Issues of a run folder against the pinned contract.

    kind = unreadable / missing_table / missing_column / type_error / extra_column / missing_family.
    required = main tables that must exist (default: all five; the pool needs claims as well as premium).
    Values and column names outside the contract are never copied into the issues (they may be identifiers):
    an extra column is reported by position only.
    """
    _, contract = load_pin()
    required = MAIN_TABLES if required is None else required
    issues = []
    con = connect()
    try:
        for t in MAIN_TABLES:
            path = find_table(run_dir, t)
            if path is None:
                if t in required:
                    issues.append({"kind": "missing_table", "table": t, "column": "", "count": 1, "example": ""})
                continue
            try:
                have = materialise(con, path)
            except ReadError as e:
                issues.append({"kind": "unreadable", "table": t, "column": "", "count": 1, "example": str(e)})
                continue
            issues += _table_issues(con, contract, t, t, have)
        for fam in FAMILIES:
            files = find_family(run_dir, fam)
            if not files:
                issues.append({"kind": "missing_family", "table": FAMILIES[fam], "column": "", "count": 1,
                               "example": ""})
            for p in files:
                try:
                    have = materialise(con, p)
                except ReadError as e:
                    issues.append({"kind": "unreadable", "table": p.stem, "column": "", "count": 1,
                                   "example": str(e)})
                    continue
                if contract["tables"][fam].get("columns"):
                    issues += _table_issues(con, contract, fam, p.stem, have)
    finally:
        con.close()
    return issues


def _table_issues(con, contract, ctab, label, have):
    issues = []
    typed = []
    for col, typ in columns(contract, ctab, label):
        if col not in have:
            issues.append({"kind": "missing_column", "table": label, "column": col, "count": 1, "example": ""})
        elif typ in TYPE_RX:
            typed.append((col, typ))
    issues += _type_issues(con, label, typed)
    known = {c for c, _ in columns(contract, ctab, label)}
    for i, col in enumerate(have, 1):
        if col not in known:
            issues.append({"kind": "extra_column", "table": label, "column": f"(column {i})", "count": 1,
                           "example": ""})
    return issues

"""Submission export (SPEC Stream 1 steps 2-4): one finished Merit run -> an anonymised, tagged submission folder.

What leaves the run is exactly what control/pool.json lists; everything else stays behind. In fixed order:
  1. the cedant's name becomes its pool ID (the ID <-> name key file is held outside the repository and the pool);
  2. member, policy, policyholder, life, claim and plan keys become keyed one-way hashes (HMAC-SHA256) with the
     cedant's own secret;
  3. the date of birth becomes the age at each exposure month;
  4. dates are cut to the month;
  5. free text is dropped;
  6. the provider name becomes a pool-wide provider ID (keyed hash of the normalised name).
Then every row is tagged (pool ID, market, regulator, valuation and extract dates, Merit workflow and contract
versions, submission ID).

The same run, pool ID and key file always give byte-identical files: rows keep the run's order and no clock time is
written (the ingest time lives in the pool's ingest register).

Nothing here prints or returns a data value of the run: messages carry table names, column names of the contract and
counts only.
"""
import csv
import hashlib
import hmac
import json
import re
import secrets
from pathlib import Path

import pyarrow as pa

from . import VERSION
from . import contract as K
from . import control

MAIN = ["dim_life", "fact_member_month", "fact_claims", "cf_selected", "ultimates"]
SQLTYPE = {"int": "BIGINT", "double": "DOUBLE", "date": "DATE", "text": "VARCHAR"}
MANIFEST = "run_manifest_submission.csv"
EXC_SUMMARY = "exceptions_summary.csv"
RECON_COLS = ["TPA", "Measure", "Value"]
RECON_FILES = ("recon_premium", "recon_claims")                   # the recon files a submission carries, by fixed name
EXC_STEP = {"exceptions": "premium", "exceptions_claims": "claims"}
EXC_COLS = ["Source", "Code", "Severity", "TPA", "Rows"]


class ExportError(Exception):
    """The run cannot be exported. The message never carries a value of the run."""


# ------------------------------------------------------------------------------------------------------ key file
def init_keys(path, provider_secret=None):
    """Create the pool's key file (held by the key custodian, outside the repository and the pool)."""
    path = Path(path)
    if path.exists():
        raise ExportError(f"{path.name} already exists; a key file is never overwritten")
    keys = {"_note": "Merit AI pool key file: pool ID <-> cedant name and the hashing secrets. Restricted access. "
                     "Never store it in the repository or the pool folder. Losing it breaks the link between a "
                     "cedant's runs; leaking it lets member tokens be recomputed from member keys.",
            "version": 1, "provider_secret": provider_secret or secrets.token_hex(32), "cedants": {}}
    _write_keys(path, keys)
    return keys


def _write_keys(path, keys):
    """Write the key file through a temporary file, so a failed write never leaves it half written."""
    path = Path(path)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(keys, indent=1) + "\n", encoding="utf-8", newline="\n")
    tmp.replace(path)


def load_keys(path):
    keys = json.loads(Path(path).read_text(encoding="utf-8"))
    if not re.fullmatch(r"[0-9a-f]{32,}", str(keys.get("provider_secret", ""))) or "cedants" not in keys:
        raise ExportError("the key file is not a Merit AI pool key file")
    return keys


def add_cedant(path, name, pool_id=None, secret=None, aliases=()):
    """Register a cedant: the next free pool ID (P001, P002, ...) and its own secret. The name stays in the key file."""
    keys = load_keys(path)
    want = _norm_name(name)
    if not want:
        raise ExportError("a cedant needs a name")
    for pid, c in keys["cedants"].items():
        if want in {_norm_name(n) for n in [c["name"], *c.get("aliases", [])]}:
            raise ExportError(f"this cedant is already registered as {pid}")
    if pool_id is None:
        n = 1 + max([int(p[1:]) for p in keys["cedants"] if re.fullmatch(r"P[0-9]{3,}", p)] or [0])
        pool_id = f"P{n:03d}"
    if not re.fullmatch(r"P[0-9]{3,}", pool_id) or pool_id in keys["cedants"]:
        raise ExportError("a pool ID is P followed by three or more digits, and is used once")
    keys["cedants"][pool_id] = {"name": name, "aliases": list(aliases), "secret": secret or secrets.token_hex(32)}
    _write_keys(path, keys)
    return pool_id


def _norm_name(s):
    return re.sub(r"\s+", " ", str(s or "")).strip().upper()


# ------------------------------------------------------------------------------------------------------ helpers
def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def folder_hash(folder):
    """(hash, {file: sha256}) of every file in a folder: the submission hash of G1.6 and the snapshot's file list."""
    files = {p.name: sha256_file(p) for p in sorted(Path(folder).iterdir()) if p.is_file()}
    h = hashlib.sha256("\n".join(f"{n}:{d}" for n, d in sorted(files.items())).encode("utf-8")).hexdigest()
    return h, files


def source_files(run_dir):
    """The files of a Merit run the export reads, in a fixed order."""
    out = [K.find_table(run_dir, t) for t in MAIN]
    for fam in K.FAMILIES:
        out += K.find_family(run_dir, fam)
    return [p for p in out if p is not None]


def _q(name):
    return '"' + name.replace('"', '""') + '"'


def _lit(s):
    return "'" + str(s).replace("'", "''") + "'"


def _text(col, alias="s"):
    return f"NULLIF(trim(CAST({alias}.{_q(col)} AS VARCHAR)), '')"


def _hasher(secret_hex):
    """An Arrow UDF value, kind -> HMAC-SHA256(secret, kind|value). Repeated keys are hashed once."""
    secret = bytes.fromhex(secret_hex)
    cache = {}

    def fn(values, kinds):
        out = []
        for v, k in zip(values.to_pylist(), kinds.to_pylist()):
            if v is None:
                out.append(None)
                continue
            key = (k, v)
            t = cache.get(key)
            if t is None:
                t = hmac.new(secret, f"{k}|{v}".encode("utf-8"), hashlib.sha256).hexdigest()
                if k != "claim_line" and len(cache) < 500_000:     # claim-line keys never repeat
                    cache[key] = t
            out.append(t)
        return pa.array(out, type=pa.string())
    return fn


def _manifests(run_dir):
    """{key: value} of the run's manifests, and the keys whose values differ between its files."""
    vals = K.manifest_values(run_dir)
    conflicts = sorted(k for k, v in vals.items() if len({x for _, x in v}) > 1)
    return {k: v[-1][1] for k, v in vals.items()}, conflicts


def _regulator_sql(alias="s"):
    cw = control.load("crosswalk")["regulator"]
    na = control.load("pool")["factors"]["not_available"]
    v = f"upper(coalesce({_text(cw['source_column'], alias)}, ''))"
    whens = " ".join(f"WHEN {v} = {_lit(k.upper())} THEN {_lit(t)}" for k, t in sorted(cw["from_region_group"].items()))
    nas = ", ".join(_lit(x) for x in na)
    return f"CASE {whens} WHEN {v} IN ({nas}) THEN 'Not Available' ELSE 'Unmapped' END"


def vocab_values(name):
    """The closed list of a text column (control/pool.json vocabulary; some lists are read from the crosswalk)."""
    spec = control.load("pool")["vocabulary"]["lists"][name]
    if isinstance(spec, dict):
        node = control.load(spec["from"].split(".")[0])
        for k in spec["from"].split(".")[1:]:
            node = node[k]
        return sorted(node)
    return list(spec)


def _unlisted_sql(v, kind):
    pre = control.load("pool")["vocabulary"]["unlisted_prefix"]
    return f"{_lit(pre)} || substr(mai_token({v}, {_lit('unlisted:' + kind)}), 1, 8)"


def _na_when(v):
    na = control.load("pool")["vocabulary"]["not_available"]
    return f"WHEN {v} IS NULL THEN NULL WHEN upper({v}) = {_lit(na.upper())} THEN {_lit(na)}"


def _listed_sql(v, name):
    whens = " ".join(f"WHEN upper({v}) = {_lit(x.upper())} THEN {_lit(x)}" for x in vocab_values(name))
    return f"CASE {_na_when(v)} {whens} ELSE {_unlisted_sql(v, name)} END"


def _pattern_sql(v, name):
    rx = control.load("pool")["vocabulary"]["patterns"][name]
    return f"CASE {_na_when(v)} WHEN regexp_full_match({v}, {_lit(rx)}) THEN {v} ELSE {_unlisted_sql(v, name)} END"


def _network_sql(v, tpa):
    by = control.load("crosswalk")["network"]["by_tpa"]
    whens = " ".join(f"WHEN upper({tpa}) = {_lit(t)} AND upper({v}) = {_lit(n)} THEN {_lit(n)}"
                     for t in sorted(by) for n in sorted(by[t]))
    return f"CASE {_na_when(v)} {whens} ELSE {_unlisted_sql(v, 'network')} END"


def _icd_range_sql(v):
    rx = control.load("pool")["vocabulary"]["patterns"]["icd_range"]
    return (f"CASE {_na_when(v)} WHEN regexp_matches({v}, {_lit(rx)}) THEN regexp_extract({v}, {_lit('(' + rx.lstrip('^') + ')')}, 1) "
            f"ELSE {_unlisted_sql(v, 'icd_range')} END")


CHECKED = ("listed", "pattern", "network", "icd_range")      # text treatments that can write an unlisted value


def _py_listed(value, name, hasher):
    """The 'listed' treatment for a value written by Python (recon, exceptions, manifest keys)."""
    V = control.load("pool")["vocabulary"]
    v = str(value or "").strip()
    if not v:
        return ""
    if v.upper() == V["not_available"].upper():
        return V["not_available"]
    for x in vocab_values(name):
        if v.upper() == x.upper():
            return x
    return V["unlisted_prefix"] + hasher(pa.array([v]), pa.array([f"unlisted:{name}"])).to_pylist()[0][:8]


def _method_class_sql(m):
    mc = control.load("pool")["method_classes"]
    whens = [f"WHEN {m} IS NULL THEN {_lit(mc['blank'])}"]
    whens += [f"WHEN contains({m}, {_lit(a)}) THEN {_lit(b)}" for a, b in mc["contains_first"]]
    whens += [f"WHEN starts_with({m}, {_lit(a)}) THEN {_lit(b)}" for a, b in mc["starts_with"]]
    whens += [f"WHEN contains({m}, {_lit(a)}) THEN {_lit(b)}" for a, b in mc["contains"]]
    return f"CASE {' '.join(whens)} ELSE {_lit(mc['else'])} END"


def output_columns(table):
    """Names of the columns a submission table carries (tags first): the allow-list of G1.4."""
    P = control.load("pool")
    spec = P["tables"][table]
    return P["tags"]["all_tables"] + P["tags"][spec["tags"]] + [c[0] for c in spec["columns"]]


def allowed_columns(sub_dir=None):
    """{table or file stem: [columns]} of a submission folder, for G1.4."""
    out = {t: output_columns(t) for t in MAIN}
    out[Path(EXC_SUMMARY).stem] = list(EXC_COLS)
    out[Path(MANIFEST).stem] = ["Key", "Value"]
    for s in RECON_FILES:
        out[s] = list(RECON_COLS)
    return out


# ------------------------------------------------------------------------------------------------------ export
def export(run_dir, out_dir, pool_id, keys_path, basis=None):
    """Write the submission of one Merit run to out_dir (which must be empty or absent). Returns its summary."""
    run_dir, out_dir = Path(run_dir), Path(out_dir)
    P = control.load("pool")
    pin, contract = K.load_pin()
    keys = load_keys(keys_path)
    ced = keys["cedants"].get(pool_id)
    if ced is None:
        raise ExportError(f"pool ID {pool_id} is not in the key file")
    if out_dir.exists() and any(out_dir.iterdir()):
        raise ExportError(f"{out_dir.name} is not empty")

    accepted = control.threshold("G1.1").get("accepted_earlier", {})
    man, conflicts = _manifests(run_dir)
    if "valuation_date" in conflicts:
        raise ExportError("the run's manifests carry two valuation dates")
    if not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", man.get("valuation_date", "")):
        raise ExportError("the run's manifests carry no valuation date (yyyy-mm-dd)")
    stamp = man.get("contract_version", "")
    absent_ok = {(t, c) for t, cols in accepted.get(stamp, {}).get("columns_absent", {}).items() for c in cols}
    hard = [i for i in K.check_schema(run_dir) if i["kind"] != "extra_column"
            and not (i["kind"] == "missing_column" and (i["table"], i["column"]) in absent_ok)]
    if hard:
        raise ExportError(f"the run does not match contract {pin['version']} ({len(hard)} problem(s)); see G1.1")

    src = source_files(run_dir)
    src_hash = hashlib.sha256("\n".join(f"{p.name}:{sha256_file(p)}" for p in src).encode("utf-8")).hexdigest()
    sub_id = f"{pool_id}-{man['valuation_date'].replace('-', '')}-{src_hash[:12]}"

    def date_or_none(k):
        v = man.get(k, "")
        return v if re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", v) else None

    tags = {"pool_id": (pool_id, "VARCHAR"), "submission_id": (sub_id, "VARCHAR"),
            "market": (P["market"]["value"], "VARCHAR"), "valuation_date": (man["valuation_date"], "DATE"),
            "contract_version": (stamp or "not stamped", "VARCHAR"),
            "premium_extract_date": (date_or_none("premium_extract_date"), "DATE"),
            "premium_workflow_version": (man.get("workflow_version") or None, "VARCHAR"),
            "claims_extract_date": (date_or_none("claims_extract_date"), "DATE"),
            "claims_workflow_version": (man.get("claims_workflow_version") or None, "VARCHAR")}

    out_dir.mkdir(parents=True, exist_ok=True)
    con = K.connect()
    rows, skipped, unlisted, dropped_measures, ignored_files = {}, 0, {}, 0, 0
    tok = _hasher(ced["secret"])
    measure_rx = re.compile(P["vocabulary"]["patterns"]["recon_measure"])
    fan = P["g1_2"]["fan_diff_prefix"]
    try:
        con.create_function("mai_token", tok, ["VARCHAR", "VARCHAR"], "VARCHAR", type="arrow")
        con.create_function("mai_provider", _hasher(keys["provider_secret"]), ["VARCHAR", "VARCHAR"], "VARCHAR",
                            type="arrow")
        have = {}
        for t in MAIN:
            have[t] = K.materialise(con, K.find_table(run_dir, t), name=f"src_{t}")

        names = {_norm_name(n) for n in [ced["name"], *ced.get("aliases", [])]}
        got = {_norm_name(r[0]) for t in ("dim_life", "fact_claims") if "MasterCedantName" in have[t]
               for r in con.execute(f'SELECT DISTINCT CAST("MasterCedantName" AS VARCHAR) FROM src_{t}').fetchall()} - {""}
        if not got or not got <= names:
            raise ExportError(f"the run's master cedant is not the cedant registered as {pool_id} in the key file; "
                              f"nothing was exported")
        dup = K.one_row(con.execute('SELECT count(*) - count(DISTINCT "LifeID") FROM src_dim_life'))[0]
        if dup:
            raise ExportError("dim_life repeats a LifeID, so member months cannot be linked to one life")

        ctype = {t: dict(K.columns(contract, t)) for t in MAIN}
        for t in MAIN:
            spec = P["tables"][t]
            sel = [f"CAST({_lit(tags[g][0]) if tags[g][0] is not None else 'NULL'} AS {tags[g][1]}) AS {_q(g)}"
                   for g in P["tags"]["all_tables"] + P["tags"][spec["tags"]]]
            join = ""
            life_join = (f'LEFT JOIN (SELECT {_text("LifeID", "x")} AS k, CAST({_text("Member DOB", "x")} AS DATE) AS dob, '
                         f'x.{_q(control.load("crosswalk")["regulator"]["source_column"])} FROM src_dim_life x) d '
                         f'ON d.k = {_text("LifeID")}')
            for out_name, how, source, *rest in spec["columns"]:
                if source not in have[t]:
                    if (t, source) in absent_ok or source in P["absent_in_earlier_versions"].get(t, []):
                        sel.append(f"CAST(NULL AS {SQLTYPE[ctype[t][source]]}) AS {_q(out_name)}")
                        continue
                    raise ExportError(f"{t} lacks the contract column {source}")
                v = _text(source)
                if how == "keep":
                    if ctype[t][source] == "text":
                        raise ExportError(f"pool.json: {t}.{out_name} is text and cannot be kept unchecked")
                    e = f"CAST({v} AS {SQLTYPE[ctype[t][source]]})"
                elif how == "listed":
                    e = _listed_sql(v, rest[0])
                elif how == "pattern":
                    e = _pattern_sql(v, rest[0])
                elif how == "network":
                    e = _network_sql(v, _text("TPA"))
                elif how == "icd_range":
                    e = _icd_range_sql(v)
                elif how == "token":
                    e = f"CASE WHEN {v} IS NULL THEN NULL ELSE mai_token({v}, {_lit(rest[0])}) END"
                elif how == "provider":
                    n = f"upper(regexp_replace({v}, '\\s+', ' ', 'g'))"
                    e = f"CASE WHEN {v} IS NULL THEN NULL ELSE mai_provider({n}, 'provider') END"
                elif how == "month":
                    e = f"CAST(date_trunc('month', CAST({v} AS DATE)) AS DATE)"
                elif how == "regulator":
                    e = _regulator_sql()
                elif how == "method_class":
                    e = _method_class_sql(v)
                elif how == "age_at_month":
                    join = life_join
                    e = f"CAST(date_sub('year', d.dob, CAST({v} AS DATE)) AS BIGINT)"
                elif how == "regulator_of_life":
                    join = life_join
                    e = _regulator_sql("d")
                else:
                    raise ExportError(f"pool.json: unknown treatment {how}")
                sel.append(f"{e} AS {_q(out_name)}")
            target = str(out_dir / f"{t}.parquet").replace("'", "''")
            con.execute(f"COPY (SELECT {', '.join(sel)} FROM src_{t} s {join} ORDER BY s.rowid) "
                        f"TO '{target}' (FORMAT PARQUET, COMPRESSION ZSTD)")
            n_in = K.one_row(con.execute(f"SELECT count(*) FROM src_{t}"))[0]
            n_out = K.one_row(con.execute(f"SELECT count(*) FROM read_parquet('{target}')"))[0]
            if n_in != n_out:
                raise ExportError(f"{t}: {n_in} rows read, {n_out} written")
            rows[t] = int(n_out)
            chk = [c[0] for c in spec["columns"] if c[1] in CHECKED]
            if chk:
                pre = P["vocabulary"]["unlisted_prefix"].replace("'", "''")
                got_n = K.one_row(con.execute("SELECT " + ", ".join(
                    f"count(*) FILTER (WHERE starts_with({_q(c)}, '{pre}'))" for c in chk) + f" FROM read_parquet('{target}')"))
                unlisted.update({f"{t}|{c}": int(n) for c, n in zip(chk, got_n) if n})

        # recon tables: TPA, Measure, Value (numbers only)
        for p in K.find_family(run_dir, "recon"):
            if p.stem not in RECON_FILES:
                ignored_files += 1
                continue
            head = K.materialise(con, p, name="src_fam")
            if "TPA" not in head:
                raise ExportError(f"{p.name} has no TPA column")
            if head == RECON_COLS:
                long = ('SELECT rowid AS r, 0 AS c, CAST("TPA" AS VARCHAR) AS tpa, CAST("Measure" AS VARCHAR) AS m, '
                        'CAST("Value" AS VARCHAR) AS v FROM src_fam')
            else:
                long = " UNION ALL ".join(
                    f'SELECT rowid AS r, {i} AS c, CAST("TPA" AS VARCHAR) AS tpa, {_lit(c)} AS m, '
                    f'CAST({_q(c)} AS VARCHAR) AS v FROM src_fam'
                    for i, c in enumerate(head) if c != "TPA")
            got = con.execute(f"SELECT tpa, m, TRY_CAST(NULLIF(trim(v), '') AS DOUBLE) AS x, v FROM ({long}) "
                              f"ORDER BY r, c").fetchall()
            with open(out_dir / f"{p.stem}.csv", "w", newline="", encoding="utf-8") as f:
                w = csv.writer(f, lineterminator="\n")
                w.writerow(RECON_COLS)
                for tpa, m, x, raw in got:
                    if not measure_rx.fullmatch(m or ""):
                        dropped_measures += 1
                        continue
                    if x is None or x != x or x in (float("inf"), float("-inf")):
                        skipped += 1 if (raw or "").strip() or m.startswith(fan) else 0   # a blank FanDiff counts
                        continue
                    w.writerow([_py_listed(tpa, "tpa", tok), m, repr(float(x))])

        # exceptions: counts only
        code_rx = P["exception_code_pattern"].replace("'", "''")
        exc = []
        for p in K.find_family(run_dir, "exceptions"):
            K.materialise(con, p, name="src_fam")
            exc += [(EXC_STEP.get(p.stem, "other"), r[0], r[1], _py_listed(r[2], "tpa", tok), r[3]) for r in con.execute(
                f"SELECT CASE WHEN regexp_full_match(coalesce(CAST(\"Code\" AS VARCHAR), ''), '{code_rx}') THEN \"Code\" ELSE 'OTHER' END, "
                f"CASE WHEN \"Severity\" IN ('Stop', 'Flag', 'Info') THEN \"Severity\" ELSE 'Other' END, "
                f'coalesce(CAST("TPA" AS VARCHAR), \'\'), count(*) FROM src_fam GROUP BY 1, 2, 3 ORDER BY 1, 2, 3').fetchall()]
        with open(out_dir / EXC_SUMMARY, "w", newline="", encoding="utf-8") as f:
            w = csv.writer(f, lineterminator="\n")
            w.writerow(EXC_COLS)
            w.writerows(sorted(exc))
    finally:
        con.close()

    # submission manifest: tags, the run's manifest keys, the declared basis, versions
    B = P["basis"]["fields"]
    basis = basis or {}
    mk = P["manifest_keys"]
    lines = [(k, "" if v[0] is None else v[0]) for k, v in tags.items()]
    val_rx = re.compile(P["vocabulary"]["patterns"]["manifest_value"])
    for k in sorted(man):
        v = man[k] if val_rx.fullmatch(man[k] or "") else "invalid"
        if k in mk["exact"] and k not in dict(lines):
            lines.append((k, v))
        for x in mk["prefix"]:
            if k.startswith(x):
                lines.append((x + _py_listed(k[len(x):], "tpa", tok), v))
    for f_, spec in B.items():
        v = basis.get(f_)
        lines.append((f"basis_{f_}", "" if v in (None, "") else (v if v in spec["values"] else "invalid")))
    lines += [("source_hash", src_hash), ("source_files", str(len(src))),
              ("manifest_conflicts", str(len(conflicts))), ("recon_values_not_numeric", str(skipped)),
              ("recon_measures_left_out", str(dropped_measures)), ("recon_files_left_out", str(ignored_files)),
              ("unlisted_values", str(sum(unlisted.values())))]
    lines += [(f"unlisted|{k}", str(n)) for k, n in sorted(unlisted.items())]
    lines += [("meritai_version", VERSION), ("pool_control_version", P["version"]),
              ("crosswalk_version", control.load("crosswalk")["version"]), ("pinned_contract", pin["version"])]
    with open(out_dir / MANIFEST, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f, lineterminator="\n")
        w.writerow(["Key", "Value"])
        w.writerows(lines)
    sub_hash, files = folder_hash(out_dir)
    return {"submission_id": sub_id, "submission_hash": sub_hash, "pool_id": pool_id, "market": P["market"]["value"],
            "valuation_date": man["valuation_date"], "contract_version": stamp or "not stamped", "rows": rows,
            "unlisted": unlisted,
            "files": files, "dir": str(out_dir)}


def read_manifest(sub_dir):
    with open(Path(sub_dir) / MANIFEST, newline="", encoding="utf-8") as f:
        r = csv.reader(f)
        next(r)
        return {row[0]: row[1] for row in r if len(row) == 2}

"""Gate G7 (Deliverable release), built in P3 for the client pack v1 (meritai/pack.py).

ctx keys:
  pool_dir    the pool folder
  pool_id     the client the pack is for
  client_dir  <pool>/client/<snapshot id>/<pool id>   (the positioning output tables)
  pack_dir    <client_dir>/pack                       (workbook, figures.csv, narrative.md, manifest, review)
  bench_dir   <pool>/bench/<snapshot id>              (the published benchmark tables)
  signoffs    optional: the sign-off rows, for the signed Flags of gate G6 when the pack carries a prediction
  as_of       optional: the day the review dates of the prediction's models are held against (today when not given)

A pack that carries a prediction (pack_manifest.json "prediction", control/pack.json prediction.rule) is held to the
prediction as well: its files as they were when the pack was built, and gate G6 run again on them as they stand.

Each check opens the finished workbook itself, not the tables it was written from.
"""
import csv
import datetime as dt
import json
import math
import re
from pathlib import Path

from .. import bench, control, export
from ..gates import Result, check, fail_level, run_gate

SHOW = 20
BADGES = ("High", "Medium", "Low")


def _missing(cid, ctx):
    lack = [k for k in ("pool_dir", "pool_id", "client_dir", "pack_dir", "bench_dir") if ctx.get(k) is None]
    if lack:
        return Result(cid, "STOP", f"this check runs on a client pack; not given: {', '.join(lack)}")
    d = Path(ctx["pack_dir"])
    if not (d / "pack_manifest.json").exists():
        return Result(cid, "STOP", "the pack has no manifest")
    man = json.loads((d / "pack_manifest.json").read_text(encoding="utf-8"))
    gone = [f for f in (man.get("workbook", ""), "figures.csv", "narrative.md") if not f or not (d / f).exists()]
    if gone:
        return Result(cid, "STOP", f"pack file(s) missing: {', '.join(gone)}")
    return None


def _pack(ctx):
    d = Path(ctx["pack_dir"])
    man = json.loads((d / "pack_manifest.json").read_text(encoding="utf-8"))
    with open(d / "figures.csv", newline="", encoding="utf-8") as f:
        figs = list(csv.DictReader(f))
    return d, man, figs


def _cells(path):
    """{(sheet, address): value} of every cell of the workbook that holds something."""
    from openpyxl import load_workbook
    wb = load_workbook(path, data_only=True, read_only=True)
    out = {}
    try:
        for ws in wb.worksheets:
            for row in ws.iter_rows():
                for c in row:
                    if c.value is not None:
                        out[(ws.title, c.coordinate)] = c.value
    finally:
        wb.close()
    return out


def _is_number(v):
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def _same(a, b):
    tol = control.threshold("G7.1")["rel_tolerance"]
    return abs(float(a) - float(b)) <= tol * max(abs(float(a)), abs(float(b)), 1e-12)


def _altered(d, man):
    """Files of the pack that are not the ones the build wrote (the pack comes from a fixed template: SPEC Stream 7)."""
    built = man.get("built") or {}
    return sorted(f for f in (man.get("workbook", ""), "figures.csv", "narrative.md")
                  if built.get(f) is None or export.sha256_file(d / f) != built[f])


KEYS = {"position.csv": ("market", "segment"), "position_by_dimension.csv": ("market", "segment", "dimension", "value"),
        "client_benchmarks.csv": ("cell_id", "measure")}


PREDICTION = "prediction.csv"


def _prediction_dir(client_dir, man):
    """The folder of the prediction the pack carries, or None when it carries none."""
    pr = man.get("prediction")
    return Path(client_dir) / "prediction" / str(pr.get("scenario", "")) if pr else None


def _tables(client_dir, man=None):
    out = {}
    for name, key in KEYS.items():
        with open(Path(client_dir) / name, newline="", encoding="utf-8") as f:
            out[name] = {"|".join(r[k] for k in key): r for r in csv.DictReader(f)}
    pd = _prediction_dir(client_dir, man or {})
    if pd is not None and (pd / PREDICTION).exists():
        with open(pd / PREDICTION, newline="", encoding="utf-8") as f:
            out[PREDICTION] = {f"{r['market']}|{r['segment']}": r for r in csv.DictReader(f) if r.get("status") == "predicted"}
    return out


def _sheets(man):
    P = control.load("pack")
    out = list(P["sheets"])
    if man.get("prediction"):
        out.insert(out.index(P["prediction"]["after"]) + 1, P["prediction"]["sheet"])
    return out


def _prediction_stands(ctx, man):
    """(why the prediction the pack carries no longer stands, or None; what gate G6 said of it this time): its files
    are the ones the pack was built on, it was made under the signed spec and the control files in force, gate G6
    passes on it again as it stands (models still released, prior without the client, every Flag signed), and no
    model behind it is past its review date on the day this gate runs (pack.json prediction.review_date)."""
    from .. import client, models, pack
    pr, pd = man["prediction"], _prediction_dir(ctx["client_dir"], man)
    mf = pd / client.MANIFEST
    if not mf.exists() or export.sha256_file(mf) != pr.get("manifest_sha256"):
        return "the prediction the pack carries was made again or changed since the pack was built: build the pack again", []
    pman = json.loads(mf.read_text(encoding="utf-8"))
    files = pman.get("files") or {}
    moved = sorted(f for f, h in files.items() if not (pd / f).exists() or export.sha256_file(pd / f) != h)
    if moved or files != pr.get("files") or PREDICTION not in files:
        return f"file(s) of the prediction changed since it was made: {', '.join(moved) or 'the list of files'}", []
    if not pman.get("spec_signed") or not client.signed() or not pack.in_force(pman):
        return ("the prediction the pack carries was made under a draft spec, or under another spec or other control files "
                "than those in force: it is made again"), []
    if pman.get("client") != ctx["pool_id"] or pman.get("client_snapshot") != man.get("snapshot_id") \
            or pman.get("prior_snapshot") != pr.get("prior_snapshot") or pman.get("form", {}).get("scenario") != pr.get("scenario") \
            or pman.get("form", {}).get("prepared_by") != pr.get("prepared_by"):
        return "the prediction the pack carries is not the one its manifest names for this client on this snapshot", []
    g6 = run_gate("G6", {"pool_dir": ctx["pool_dir"], "pool_id": ctx["pool_id"], "prediction_dir": pd},
                  f"{ctx['pool_id']}-{pman['client_snapshot']}-{pman['prior_snapshot']}-{pr['scenario']}",
                  signoffs=ctx.get("signoffs") or [])
    if g6.outcome != "PASS":
        open_ = sorted(r.check_id for r in g6.results if r.status == "STOP" or (r.status == "FLAG" and not r.signed)
                       or r.status == "NOT_BUILT")
        return f"gate G6 run again on the prediction the pack carries is {g6.outcome} ({', '.join(open_)}): it is not released", []
    day = str(ctx.get("as_of") or dt.date.today().isoformat())
    late = []
    for M in sorted(pman.get("models") or {}):
        ent = models.entry(ctx["pool_dir"], M, pman["prior_snapshot"]) or {}
        try:
            if dt.date.fromisoformat(str(ent.get("next_review", ""))) < dt.date.fromisoformat(day):
                late.append(M)
        except ValueError:
            late.append(M)
    if late:
        return f"past the review date on {day}, the day of this gate: {', '.join(late)}. The model is reviewed, then the prediction made again", []
    return None, [{"check": r.check_id, "run_again": r.status, "signed_by": (r.signed or {}).get("signer", "")} for r in g6.results]


@check("G7.1")
def g7_1(ctx):
    bad = _missing("G7.1", ctx)
    if bad:
        return bad
    d, man, figs = _pack(ctx)
    cdir = Path(ctx["client_dir"])
    pm = json.loads((cdir / "position_manifest.json").read_text(encoding="utf-8"))
    changed = sorted(f for f, h in pm["files"].items() if not (cdir / f).exists() or export.sha256_file(cdir / f) != h)
    if changed:
        return Result("G7.1", "STOP", f"output table(s) changed since they were built: {', '.join(changed)}", value=len(changed))
    try:                                       # the pack stands on the benchmark version that is published now
        row, _, where = bench.published(ctx["pool_dir"], pm["snapshot_id"])
    except bench.BenchError as e:
        return Result("G7.1", "STOP", f"the pack's figures no longer tie to a published benchmark version: {e}", value=1)
    if row["manifest_sha256"] != pm.get("bench_manifest_sha256") or row["published"] != pm.get("benchmark_published") \
            or pm["snapshot_id"] != man.get("snapshot_id"):
        return Result("G7.1", "STOP", "the pack was built on a benchmark version that has since been withdrawn or "
                                      "published again: build the pack again", value=1)
    again = []
    if man.get("prediction"):
        why, again = _prediction_stands(ctx, man)
        if why:
            return Result("G7.1", "STOP", why, value=1)
    cells, tabs = _cells(d / man["workbook"]), _tables(cdir, man)
    listed = {(f["sheet"], f["cell"]): f for f in figs}
    out = [{"file": f, "finding": "not the file the build wrote: a pack is built from the fixed template, never edited"}
           for f in _altered(d, man)]
    P = control.load("pack")
    from openpyxl import load_workbook
    wb = load_workbook(d / man["workbook"], read_only=True)
    try:
        if wb.sheetnames != _sheets(man):
            out.append({"finding": "the sheets of the workbook are not the template's"})
    finally:
        wb.close()
    if len(listed) != len(figs) or len({f["figure_id"] for f in figs}) != len(figs):
        out.append({"finding": "the figure list names a cell or a figure twice"})
    for (sheet, addr), v in sorted(cells.items()):
        if _is_number(v) and (sheet, addr) not in listed:
            out.append({"sheet": sheet, "cell": addr, "finding": "a number in the workbook that is not a listed figure"})
    for f in figs:
        v = cells.get((f["sheet"], f["cell"]))
        row = tabs.get(f["table"], {}).get(f["key"])
        src = None if row is None else row.get(f["column"])
        if not _is_number(v):
            out.append({"figure": f["figure_id"], "finding": "no number at the cell the list names"})
        elif src in (None, ""):
            out.append({"figure": f["figure_id"], "finding": "no such row or column in the output table"})
        elif not _same(v, src) or not _same(f["value"], src):
            out.append({"figure": f["figure_id"], "finding": "differs from the output table"})
    if out:
        return Result("G7.1", fail_level("G7.1"), f"{len(out)} figure(s) of the pack do not tie to an output table",
                      value=len(out), threshold=0, details=out[:SHOW])
    more = "; the prediction it carries is unchanged and gate G6 passes on it again" if man.get("prediction") else ""
    return Result("G7.1", "PASS", f"all {len(figs)} numbers in the workbook are listed figures and equal the output table, "
                                  f"row and column they name{more}", value=0, threshold=0, details=again)


@check("G7.2")
def g7_2(ctx):
    bad = _missing("G7.2", ctx)
    if bad:
        return bad
    d, man, figs = _pack(ctx)
    cells, tabs = _cells(d / man["workbook"]), _tables(Path(ctx["client_dir"]), man)
    whose = {r[0]: r[3] for r in control.load("pack")["position_rows"]}
    out = []
    for f in figs:
        row = tabs.get(f["table"], {}).get(f["key"]) or {}
        col = "pool_badge" if f["table"] == "position.csv" and whose.get(f["column"]) == "market" else "badge"
        if f["badge"] not in BADGES or cells.get((f["sheet"], f["badge_cell"])) != f["badge"]:
            out.append({"figure": f["figure_id"], "finding": "no confidence badge beside the figure"})
        elif row.get(col) != f["badge"] or (col == "badge" and row.get("z") not in (None, "")
                                            and bench.badge(float(row["z"])) != f["badge"]):
            out.append({"figure": f["figure_id"], "finding": "the badge is not the one of the output table"})
        elif not f["basis"].strip() or cells.get((f["sheet"], f["basis_cell"])) != f["basis"]:
            out.append({"figure": f["figure_id"], "finding": "no basis beside the figure"})
    if out or not figs:
        return Result("G7.2", fail_level("G7.2"), f"{len(out)} of {len(figs)} figure(s) without a badge or a basis"
                      if figs else "the pack lists no figure", value=len(out), threshold=0, details=out[:SHOW])
    return Result("G7.2", "PASS", f"all {len(figs)} figures carry a confidence badge and their basis in the workbook",
                  value=0, threshold=0)


NUMBER = re.compile(r"(?<![\w.])-?\d[\d,]*(?:\.\d+)?%?")


@check("G7.3")
def g7_3(ctx):
    bad = _missing("G7.3", ctx)
    if bad:
        return bad
    d, man, figs = _pack(ctx)
    text = (d / "narrative.md").read_text(encoding="utf-8")
    known = {f["shown"] for f in figs}
    found = NUMBER.findall(text)
    out = sorted({n for n in found if n not in known and n.rstrip(".,") not in known})
    if out:
        return Result("G7.3", fail_level("G7.3"), f"{len(out)} number(s) in the narrative are not figures of the pack; "
                                                  f"it is not released", value=len(out), threshold=0,
                      details=[{"finding": "a number of the narrative that no figure shows", "count": len(out)}])
    return Result("G7.3", "PASS", f"all {len(found)} numbers in the narrative are figures of the pack, as the workbook "
                                  f"shows them", value=0, threshold=0)


class _Seen:
    """This check's own reading of the published tables as one client may see them (D-4), written apart from the
    code that built the pack: the per-cedant table decides, not a column the build wrote."""

    def __init__(self, bd, client):
        from .. import contract as K
        self.client = client
        R, D = bench.cfg()["disclosure_basis"], control.load("disclosure")
        self.R, self.classes, self.cls = R, D["classes"], D["measures"]
        self.maj = D["client_majority"]["share_above"]
        self.zmin = control.threshold("G3.3")["z_rollup_below"]
        self.names = list(bench.SUMS) + list(bench.CRED)
        pq = lambda f: "read_parquet('" + str(Path(bd) / f).replace("'", "''") + "')"  # noqa: E731
        con = K.connect()
        try:
            self.cube = {r[0]: r[1:] for r in con.execute(
                f"SELECT cell_id, parent_id, z::DOUBLE, view, level FROM {pq('cube.parquet')} ORDER BY 1").fetchall()}
            self.own, self.pub = {}, {}
            for r in con.execute(f"""SELECT cell_id, measure, own_value::DOUBLE, value_client::DOUBLE, used_cell_id_client,
                                            client_visible FROM {pq('benchmarks.parquet')} ORDER BY 1, 2""").fetchall():
                self.own[(r[0], r[1])] = r[2]
                self.pub[(r[0], r[1])] = r[3:]
            self.by = {}
            for r in con.execute(f"SELECT cell_id, pool_id, {', '.join(self.names)} FROM {pq('cell_cedants.parquet')} "
                                 f"ORDER BY 1, 2").fetchall():
                self.by.setdefault(r[0], {})[r[1]] = dict(zip(self.names, (float(x or 0) for x in r[2:])))
        finally:
            con.close()
        self._memo = {}

    def _meets(self, rows, cls, cut):
        """Does this set of cedants meet the class, and the largest share any one of them holds."""
        need = self.R["counted_when"]["claims_cut" if cut else "member_cut"]
        n = len([p for p, v in rows.items() if min(v[b] for b in need) > 0])
        ly = math.fsum(v["ly"] for v in rows.values())
        shares = []
        for b in self.R["share_on"][cls]:
            tot = math.fsum(v[b] for v in rows.values())
            if tot > 0:
                shares.append(max(v[b] for v in rows.values()) / tot)
            elif any(v[b] != 0 for v in rows.values()):
                return False                       # amounts that cancel out: one cedant's could be all of it
        c = self.classes[cls]
        return bool(shares) and n >= c["min_cedants"] and max(shares) <= c["max_single_share"] and ly >= c["min_life_years"]

    def _level(self, cid, m):
        """(own value, credibility, without the client?) of one level for this client, or None."""
        cls, rows = self.cls[m], self.by.get(cid, {})
        _, z, view, level = self.cube[cid]
        cut = bench.cut_kind(view, level)[0]
        if self._meets(rows, cls, cut):
            return self.own.get((cid, m)), z, False
        mine = rows.get(self.client)
        if mine is None:
            return None
        share = 0.0
        for b in self.R["share_on"][cls]:
            tot = math.fsum(v[b] for v in rows.values())
            share = max(share, mine[b] / tot) if tot > 0 else share
        rest = {p: v for p, v in rows.items() if p != self.client}
        if share > self.maj and self._meets(rest, cls, cut):
            s = {k: math.fsum(v[k] for v in rest.values()) for k in self.names}
            spec = bench.cfg()["measures"][m]
            own = s[spec["num"]] / s[spec["den"]] * spec["times"] if s[spec["den"]] > 0 else None
            z2, _ = bench.credibility(s["visits"], int(s["severity_n"]), s["severity_sum"], s["severity_sumsq"])
            return own, z2, True
        return None

    def see(self, cid, m):
        """(value or None, level used, without the client anywhere in it?, credibility of the cell as seen)."""
        if (cid, m) in self._memo:
            return self._memo[(cid, m)]
        par, z0, view, level = self.cube[cid]
        lv = self._level(cid, m)
        zs = lv[1] if lv else z0
        ok = lv is not None and lv[0] is not None
        if not par:
            res = (lv[0], cid, lv[2], zs) if ok else (None, "", False, zs)
        else:
            up = self.see(par, m)
            ok = ok and lv[1] >= self.zmin
            if up[0] is None:
                res = (None, "", False, zs)
            elif bench.cut_kind(view, level)[1]:
                res = (lv[0], cid, lv[2], zs) if ok else (None, "", False, zs)
            elif ok:
                res = (lv[1] * lv[0] + (1 - lv[1]) * up[0], cid, lv[2] or up[2], zs)
            else:
                res = (up[0], up[1], up[2], zs)
        self._memo[(cid, m)] = res
        return res


@check("G7.4")
def g7_4(ctx):
    bad = _missing("G7.4", ctx)
    if bad:
        return bad
    from .. import contract as K
    d, man, figs = _pack(ctx)
    client, cdir, bd = ctx["pool_id"], Path(ctx["client_dir"]), Path(ctx["bench_dir"])
    B = bench.cfg()
    N = B["positioning"]["notes"]
    bm = json.loads((bd / "bench_manifest.json").read_text(encoding="utf-8"))
    sv = _Seen(bd, client)
    tabs = _tables(cdir, man)
    out = []
    carried = sum(1 for f in figs if f["table"] == PREDICTION)
    if man.get("prediction"):                  # the prior behind the pool expectation, under the rule of the client run
        from . import g6
        r7 = g6.g6_7({"pool_dir": ctx["pool_dir"], "pool_id": client, "prediction_dir": _prediction_dir(cdir, man)})
        if r7.status != "PASS":
            out.append({"finding": "the prediction the pack carries does not pass the disclosure check of the client run (G6.7)"})
    elif carried:
        out.append({"finding": "figures of a prediction in a pack that carries none"})
    rate = B["positioning"]["rate"]

    def agrees(what, cid, m, value, used=None, why=None, z=None, bdg=None):
        if (cid, m) not in sv.own or cid not in sv.cube:
            out.append({"figure": what, "finding": "not a cell and measure of the published benchmarks"})
            return
        v, u, without, zs = sv.see(cid, m)
        if v is None:
            out.append({"figure": what, "finding": "this client may not be shown the figure: a level does not meet its "
                                                   "disclosure class, with or without the client's own data"})
        elif not _same(v, value):
            out.append({"figure": what, "finding": "not the value this client may see"})
        elif (used is not None and used != u) or (why is not None and (why == N["own_out"]) != without):
            out.append({"figure": what, "finding": "the level the figure is said to be from is not the one it is from"})
        elif (z is not None and not _same(z, sv.see(u, m)[3])) or (bdg is not None and bdg != bench.badge(sv.see(u, m)[3])):
            out.append({"figure": what, "finding": "the confidence badge is not that of the level shown, as this client sees it"})
        elif not without:                          # no data left out: gate G3 cleared this very figure for any client
            pv, pu, pvis = sv.pub[(cid, m)]
            if not pvis or pv is None or not _same(pv, v) or pu != u:
                out.append({"figure": what, "finding": "not the client-visible figure that gate G3 cleared"})

    n = 0
    for f in figs:
        row = tabs.get(f["table"], {}).get(f["key"])
        if f["table"] == "client_benchmarks.csv":
            n += 1
            if row is None:
                out.append({"figure": f["figure_id"], "finding": "no such row in the output table"})
            else:
                agrees(f["figure_id"], row["cell_id"], row["measure"], f["value"], row["used_cell_id"], row["note"],
                       float(row["z"]), f["badge"])
        elif f["table"] == "position.csv" and f["column"] == "pool_burning_cost":
            n += 1
            mkt, seg = f["key"].split("|")
            agrees(f["figure_id"], bench.cell_id("total", 0, mkt, seg, ()), rate, f["value"], bdg=f["badge"])
        elif f["table"] == "position.csv" and f["column"] == "pool_a_e":
            n += 1
            mkt, seg = f["key"].split("|")
            bal = bm.get("rating_balance", {}).get(f["key"], {}).get("a_e_client_rates")
            if bal is None or not _same(bal, f["value"]) or sv.see(bench.cell_id("total", 0, mkt, seg, ()), rate)[0] is None:
                out.append({"figure": f["figure_id"], "finding": "not the pool's own ratio recorded with the benchmarks"})
    con = K.connect()
    try:
        cells = con.execute("""SELECT DISTINCT cell_id, pool_rate, used_cell_id, note FROM read_parquet(?)
                               WHERE pool_rate IS NOT NULL ORDER BY ALL""", [str(cdir / "position_cells.parquet")]).fetchall()
    finally:
        con.close()
    for cid, pr, used, why in cells:
        agrees(f"rate of {cid}", cid, rate, pr, used, why)
    others = [p for p in bm["cedants"] if p != client]
    text = (d / "narrative.md").read_text(encoding="utf-8") + " " + " ".join(
        str(v) for v in _cells(d / man["workbook"]).values() if isinstance(v, str))
    named = sorted(p for p in others if re.search(rf"\b{re.escape(p)}\b", text))
    if named:
        out.append({"finding": f"{len(named)} other cedant(s) of the pool are named in the pack"})
    if out:
        return Result("G7.4", fail_level("G7.4"), f"{len(out)} finding(s) when the disclosure rule was applied again to "
                                                  f"the finished pack", value=len(out), threshold=0, details=out[:SHOW])
    more = (f"; the {carried} figures of the prediction rest on a prior that meets its disclosure class and holds no other "
            f"cedant's name") if man.get("prediction") else ""
    return Result("G7.4", "PASS", f"{n} market figures and {len(cells)} rating rates behind the expected claims were worked "
                                  f"out again from the per-cedant table: each level meets its disclosure class, with the "
                                  f"client's own data left out where it is the majority; no other cedant is named{more}",
                  value=0, threshold=0)


@check("G7.5")
def g7_5(ctx):
    bad = _missing("G7.5", ctx)
    if bad:
        return bad
    d, man, _ = _pack(ctx)
    p = d / "peer_review.json"
    role = control.load("gates")["gates"]["G7"]["signer"]
    if not p.exists():
        return Result("G7.5", fail_level("G7.5"), f"not yet reviewed: a {role.lower()} signs the pack before it is released",
                      value=0, threshold=1)
    try:
        rv = json.loads(p.read_text(encoding="utf-8"))
    except ValueError:
        rv = {}
    who = str(rv.get("reviewer", "")).strip()
    if not who or not str(rv.get("date", "")).strip() or rv.get("role") != role:
        return Result("G7.5", fail_level("G7.5"), "the review record names no reviewer, date or role", value=0, threshold=1)
    if who.lower() == str(man.get("prepared_by", "")).strip().lower():
        return Result("G7.5", fail_level("G7.5"), "the reviewer is the person who prepared the pack: a second actuary signs",
                      value=0, threshold=1)
    if man.get("prediction") and who.lower() == str(man["prediction"].get("prepared_by", "")).strip().lower():
        return Result("G7.5", fail_level("G7.5"), "the reviewer is the person who prepared the prediction the pack carries: "
                                                  "a second actuary signs", value=0, threshold=1)
    seen = rv.get("files") or {}
    moved = sorted(f for f in (man["workbook"], "figures.csv", "narrative.md") if seen.get(f) != export.sha256_file(d / f))
    if moved:
        return Result("G7.5", fail_level("G7.5"), f"changed after the review: {', '.join(moved)}. The pack is reviewed again",
                      value=0, threshold=1)
    return Result("G7.5", "PASS", f"reviewed by a {role.lower()} on {rv['date']}; the workbook, its figure list and the "
                                  f"narrative are the ones reviewed", value=1, threshold=1)

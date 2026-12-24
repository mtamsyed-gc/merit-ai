"""Client positioning (SPEC Stream 3 step 8): where one cedant sits against the market on its own mix.

build() reads a PUBLISHED benchmark version and writes to <pool>/client/<snapshot id>/<pool id>/:
  position.csv               per market and segment: actual, expected on the client's own mix, A/E with its interval,
                             and the raw comparison beside it
  position_cells.parquet     the client's life-years per rating cell, the pool rate used for it and the level it came from
  position_by_dimension.csv  A/E by each member dimension (a full-use client only)
  client_benchmarks.csv      the market benchmarks this client may see, by one dimension at a time
  position_manifest.json     snapshot, client, the benchmark files' hashes, the rules in use

Every pool figure is the one a client may see (bench.py), and where the client is itself the majority of the level
used, the level without the client if that still meets its disclosure class, else the level above (D-4).
"""
import csv
import json
import math
from pathlib import Path
from statistics import NormalDist

from . import VERSION
from . import bench, control, export, pool
from . import contract as K

FILES = ["position.csv", "position_cells.parquet", "position_by_dimension.csv", "client_benchmarks.csv"]


def note(key):
    """The words of a positioning note (bench.json positioning.notes)."""
    return bench.cfg()["positioning"]["notes"][key]


class Market:
    """The published benchmark tables in memory, seen as one client may see them (D-4).

    A level is shown to the client when it meets the disclosure class of the measure. Where it does not and the client
    itself is the majority of it, the level WITHOUT the client's own data is shown if that still meets the class, its
    credibility worked out again. Otherwise the level above is taken. A figure is shown only when every level above it
    may be shown too."""

    NAMES = list(bench.SUMS) + list(bench.CRED)

    def __init__(self, bench_dir, client):
        self.dir, self.client = Path(bench_dir), client
        self.man = json.loads((self.dir / "bench_manifest.json").read_text(encoding="utf-8"))
        con = K.connect()
        try:
            pq = lambda f: "read_parquet('" + str(self.dir / f).replace("'", "''") + "')"  # noqa: E731
            self.cube = {}
            for r in con.execute(f"""SELECT cell_id, parent_id, z::DOUBLE, level, level_name, view, badge FROM {pq('cube.parquet')}
                                     ORDER BY 1""").fetchall():
                cut, part = bench.cut_kind(r[5], r[3])
                self.cube[r[0]] = {"parent": r[1], "z": r[2], "level": r[3], "level_name": r[4], "view": r[5], "badge": r[6],
                                   "claims_cut": cut, "apart": part}
            self.rows = {(r[0], r[1]): {"own": r[2], "value_client": r[3], "used": r[4], "visible": r[5]}
                         for r in con.execute(f"""SELECT cell_id, measure, own_value::DOUBLE, value_client::DOUBLE, used_cell_id_client, client_visible
                                                  FROM {pq('benchmarks.parquet')} ORDER BY 1, 2""").fetchall()}
            self.cc = {}
            for r in con.execute(f"""SELECT cell_id, pool_id, {', '.join(self.NAMES)} FROM {pq('cell_cedants.parquet')}
                                     ORDER BY 1, 2""").fetchall():
                self.cc.setdefault(r[0], {})[r[1]] = [float(x or 0) for x in r[2:]]
        finally:
            con.close()
        D = control.load("disclosure")
        self.maj, self.cls = D["client_majority"]["share_above"], D["measures"]
        self.zmin = control.threshold("G3.3")["z_rollup_below"]
        self._memo, self._z = {}, {}

    def share(self, cid, cls):
        """The client's largest share of a level, on the same bases the class is measured on."""
        by, top = self.cc.get(cid, {}), 0.0
        for b in bench.cfg()["disclosure_basis"]["share_on"][cls]:
            i = self.NAMES.index(b)
            tot = math.fsum(v[i] for _, v in sorted(by.items()))
            if tot > 0 and self.client in by:
                top = max(top, by[self.client][i] / tot)
        return top

    def _own(self, cid, m):
        """(own value, credibility, note) of one level as this client may see it, or None when it may not."""
        cls, by, cut = self.cls[m], self.cc.get(cid, {}), self.cube[cid]["claims_cut"]
        if bench.discloses(cls, *bench.standing(by, cls, cut)):
            return self.rows[(cid, m)]["own"], self.cube[cid]["z"], ""
        if self.share(cid, cls) > self.maj:
            rest = {p: v for p, v in by.items() if p != self.client}
            if bench.discloses(cls, *bench.standing(rest, cls, cut)):
                sums = {k: math.fsum(v[i] for _, v in sorted(rest.items())) for i, k in enumerate(self.NAMES)}
                z, _ = bench.credibility(sums["visits"], int(sums["severity_n"]), sums["severity_sum"], sums["severity_sumsq"])
                return bench.measure_value(m, sums), z, note("own_out")
        return None

    def at(self, cid, m):
        """(value, note, level used) of a cell's measure for this client; value None = may not be shown."""
        if (cid, m) in self._memo:
            return self._memo[(cid, m)]
        c, o = self.cube[cid], self._own(cid, m)
        hidden = (None, note("not_disclosable"), "")
        self._z[(cid, m)] = o[1] if o else c["z"]
        if not c["parent"]:                                # the segment total: nothing above it
            res = (o[0], o[2], cid) if o and o[0] is not None else hidden
        else:
            pv = self.at(c["parent"], m)
            mine = bool(o) and o[0] is not None and o[1] >= self.zmin
            if pv[0] is None:
                res = hidden
            elif c["apart"]:                               # a part of the level above: its own value or nothing
                res = (o[0], o[2], cid) if mine else hidden
            elif mine:
                res = (o[1] * o[0] + (1 - o[1]) * pv[0], o[2] or pv[1], cid)
            else:
                res = pv
        self._memo[(cid, m)] = res
        return res

    def value(self, cid, m):
        """(value, note, level used) of a cell's measure for this client; value None = may not be shown."""
        if (cid, m) not in self.rows:
            return None, note("not_disclosable"), ""
        return self.at(cid, m)

    def z(self, cid, m):
        """The credibility of the cell as this client sees it (without its own data where that level is shown so)."""
        self.value(cid, m)
        return self._z.get((cid, m), self.cube[cid]["z"])


def _csv(path, head, rows):
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f, lineterminator="\n")
        w.writerow(head)
        for r in rows:
            w.writerow(["" if x is None else repr(x) if isinstance(x, float) else x for x in r])


def build(pool_dir, pool_id, snapshot_id=None):
    """Position one cedant of the pool against a published benchmark version. Returns (manifest, folder)."""
    pool_dir = Path(pool_dir)
    reg, bm, bdir = bench.published(pool_dir, snapshot_id)
    sid = bm["snapshot_id"]
    if pool_id not in bm["cedants"]:
        raise bench.BenchError(f"{pool_id} has no current submission in snapshot {sid}")
    B = bench.cfg()
    A, nl = B["all"], B["scope"]["not_linked"]
    rate = B["positioning"]["rate"]
    view = B["views"]["rating"]
    vd = B["views"]["list"][view]
    chain = bench.levels(vd)
    hmap = {tuple(k.split(">")): v for k, v in bm["hierarchy_maps"].items()}
    mk = Market(bdir, pool_id)
    base = pool_dir / "base" / sid
    man = json.loads((base / "base_manifest.json").read_text(encoding="utf-8"))
    out = pool_dir / "client" / sid / pool_id
    out.mkdir(parents=True, exist_ok=True)
    for f in FILES + ["position_manifest.json"]:
        (out / f).unlink(missing_ok=True)
    zq = NormalDist().inv_cdf(1 - (1 - B["interval"]["level"]) / 2)
    full = bm["data_use"].get(pool_id) == B["restricted"]["full"]
    con = K.connect()
    try:
        bench._prepare(con, base, man)
        cols0 = [c for _, c in bench.level_cols(vd, chain[0])]
        mine = con.execute(f"""SELECT market, segment, {', '.join(cols0)}, sum(ly) FROM ex WHERE mature AND pool_id = ?
                               GROUP BY ALL HAVING sum(ly) > 0 ORDER BY ALL""", [pool_id]).fetchall()
        act = {(r[0], r[1]): r[2:] for r in con.execute(f"""
            SELECT market, segment, sum(amount), sum(sev), sum(sev * sev), sum(obs), count(sev), sum(sev * capf),
                   sum(sev * capf * sev * capf) FROM cl WHERE mature AND in_exp AND segment <> '{nl}' AND pool_id = ?
            GROUP BY ALL ORDER BY ALL""", [pool_id]).fetchall()}
        cell_rows, exp, lyt, covered = [], {}, {}, {}
        byd = {}
        for r in mine:
            sc, key0, ly = (r[0], r[1]), list(r[2:-1]), float(r[-1])
            key, start = list(key0), None
            for li, state in enumerate(chain):
                cid = bench.cell_id(view, li, sc[0], sc[1], tuple(key))
                if cid in mk.cube:
                    start = cid
                    break
                if li + 1 < len(chain):
                    now, nxt = bench.level_cols(vd, state), bench.level_cols(vd, chain[li + 1])
                    key = [v if a == b else A if b is None else hmap[(a, b)].get(v, v)
                           for (_, a), (_, b), v in zip(now, nxt, key)]
            val, why, used = mk.value(start, rate) if start else (None, note("not_disclosable"), "")
            lyt[sc] = lyt.get(sc, 0.0) + ly
            e = None if val is None else ly * val
            if e is not None:
                exp[sc] = exp.get(sc, 0.0) + e
                covered[sc] = covered.get(sc, 0.0) + ly
            lvl = mk.cube[used]["level_name"] if used else ""
            cell_rows.append((sc[0], sc[1], *key0, ly, start or "", used, lvl, val, why, e))
            for d, v in zip(vd, key0):
                x = byd.setdefault((sc, d, v), [0.0, 0.0, True])
                x[0] += ly
                x[1] += e or 0.0
                x[2] &= e is not None
        bench._write(con, out, "position_cells", ["market", "segment", *vd, "ly", "cell_id", "used_cell_id", "level_used",
                                                  "pool_rate", "note", "expected"], cell_rows, snapshot=sid)
        summary = []
        for sc in sorted(lyt):
            a = act.get(sc)
            actual = float(a[0] or 0) if a else 0.0
            whole = abs(covered.get(sc, 0.0) - lyt[sc]) <= B["positioning"]["coverage_tolerance"] * lyt[sc]
            e = exp.get(sc) if whole else None
            ae = actual / e if e else None
            sd = math.sqrt(float(a[2] or 0)) * actual / float(a[1]) if a and a[1] else None
            z, _ = bench.credibility(float(a[3] or 0), int(a[4] or 0), float(a[5] or 0), float(a[6] or 0)) if a else (0.0, None)
            tot_id = bench.cell_id("total", 0, sc[0], sc[1], ())
            pool_bc, pnote, _ = mk.value(tot_id, rate) if tot_id in mk.cube else (None, note("not_disclosable"), "")
            bal = bm.get("rating_balance", {}).get(f"{sc[0]}|{sc[1]}", {}).get("a_e_client_rates")
            own_bc = actual / lyt[sc]
            summary.append([sc[0], sc[1], lyt[sc], actual, e, ae,
                            None if ae is None or sd is None else (actual - zq * sd) / e,
                            None if ae is None or sd is None else (actual + zq * sd) / e,
                            own_bc, pool_bc, None if not pool_bc else own_bc / pool_bc, z, bench.badge(z),
                            covered.get(sc, 0.0) / lyt[sc], "" if whole else note("partial"), pnote,
                            bench.badge(mk.z(tot_id, rate)) if tot_id in mk.cube and pool_bc is not None else "",
                            bal if ae is not None and pool_bc is not None else None, sid])
        _csv(out / "position.csv", ["market", "segment", "ly", "actual", "expected", "a_e", "a_e_lo", "a_e_hi",
                                    "client_burning_cost", "pool_burning_cost", "raw_ratio", "z", "badge", "coverage",
                                    "note", "pool_note", "pool_badge", "pool_a_e", "snapshot_id"], summary)
        dim_rows = []
        if full:
            for d, c in zip(vd, cols0):
                got = {(r[0], r[1], r[2]): r[3:] for r in con.execute(f"""
                    SELECT market, segment, {c}, sum(amount), sum(obs), count(sev), sum(sev * capf), sum(sev * capf * sev * capf)
                    FROM cl WHERE mature AND in_exp AND segment <> '{nl}' AND pool_id = ? GROUP BY ALL ORDER BY ALL""",
                    [pool_id]).fetchall()}
                keys = {(sc[0], sc[1], v) for (sc, dd, v) in byd if dd == d} | set(got)
                for (m_, s_, v) in sorted(keys):
                    ly, e, okk = byd.get(((m_, s_), d, v), [0.0, 0.0, True])
                    g = got.get((m_, s_, v), (0.0, 0.0, 0, 0.0, 0.0))
                    a = float(g[0] or 0)
                    z, _ = bench.credibility(float(g[1] or 0), int(g[2] or 0), float(g[3] or 0), float(g[4] or 0))
                    dim_rows.append([m_, s_, d, v, ly, a, e if okk and e > 0 else None, a / e if okk and e > 0 else None,
                                     z, bench.badge(z), sid])
        _csv(out / "position_by_dimension.csv", ["market", "segment", "dimension", "value", "ly", "actual", "expected", "a_e",
                                                 "z", "badge", "snapshot_id"], dim_rows)
    finally:
        con.close()
    # the market benchmarks this client may see, one dimension at a time
    brows = []
    dims = bench.all_dims()
    one_way = {v: d for v, d in B["views"]["list"].items() if len(d) <= 1}
    for cid in sorted(mk.cube):
        c = mk.cube[cid]
        if c["view"] not in one_way or (c["level"] != 0):
            continue
        parts = cid.split("|")
        vname = one_way[c["view"]][0] if one_way[c["view"]] else "total"
        val_ = parts[4] if len(parts) > 4 else A
        for m, spec in B["measures"].items():
            if (cid, m) not in mk.rows:
                continue
            v, why, used = mk.value(cid, m)
            if v is None:
                continue
            if val_ == nl:                                 # claim lines with no member: not a market cell
                continue
            z = mk.z(used, m)                              # of the level the figure is from, never of a hidden cell
            brows.append([parts[2], parts[3], vname, val_, m, spec["label"], v, mk.cube[used]["level_name"],
                          note("own_level") if used == cid and not why else why or note("wider_level"), z, bench.badge(z),
                          spec["basis"], cid, used, sid])
    _csv(out / "client_benchmarks.csv", ["market", "segment", "dimension", "value", "measure", "label", "pool_value",
                                         "level_used", "note", "z", "badge", "basis", "cell_id", "used_cell_id",
                                         "snapshot_id"], brows)
    pm = {"snapshot_id": sid, "pool_id": pool_id, "data_use": bm["data_use"].get(pool_id, ""), "benchmark_label": reg["label"],
          "benchmark_published": reg["published"], "meritai_version": VERSION, "bench_files": bm["files"],
          "bench_manifest_sha256": reg["manifest_sha256"],
          "control": bm["control"], "proposed_rules_in_use": bm["proposed_rules_in_use"], "open_rules": bm["open_rules"],
          "files": {f: export.sha256_file(out / f) for f in FILES},
          "rating_balance": bm.get("rating_balance", {}), "large_claim_cap": bm.get("large_claim_cap", {}),
          "by_dimension": note("by_dimension_given" if full else "by_dimension_restricted")}
    (out / "position_manifest.json").write_text(json.dumps(pm, indent=1, sort_keys=True) + "\n", encoding="utf-8", newline="\n")
    return pm, out

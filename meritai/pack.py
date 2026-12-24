"""Client pack v1 (SPEC Stream 7 step 6): one workbook per client from a fixed template, with the list of its
figures, a narrative from a fixed template, and gate G7 in the way.

build() reads the client's positioning tables (meritai/position.py) and writes to <client folder>/pack/:
  <name>.xlsx          Cover, Basis, Position, Benchmarks, Limitations, Disclaimer
  figures.csv          every number in the workbook: where it sits, the output table, row and column it comes from,
                       its confidence badge and its basis (G7.1, G7.2)
  narrative.md         the written summary; every number in it is one of the figures (G7.3)
  pack_manifest.json   client, snapshot, benchmark version, file hashes, gate G7 outcome, wording status
  G7.xlsx / G7.md      the gate report
review() records the second actuary's sign-off for exactly this workbook (G7.5).

The workbook's creation date is fixed, so the same tables give a byte-identical file.
"""
import csv
import datetime as dt
import json
from pathlib import Path

from . import VERSION
from . import bench, control, export, position

WORKBOOK = "Merit_AI_benchmark_pack_{pool_id}.xlsx"
FIG_COLS = ["figure_id", "sheet", "cell", "label", "value", "shown", "table", "key", "column", "badge", "badge_cell",
            "basis", "basis_cell"]
REVIEW = "peer_review.json"


def cfg():
    return control.load("pack")


def shown(value, kind):
    """A figure as the workbook displays it (the text the narrative may quote)."""
    f = cfg()["formats"][kind]
    if f.get("percent"):
        return f"{value * 100:,.{f['decimals']}f}%"
    return f"{value:,.{f['decimals']}f}"


def nice(text):
    """Column names of the tables in the words of the pack ('age_band x gender' -> 'Age band x Gender')."""
    names = cfg()["names"]
    return " x ".join(names.get(x, x) for x in str(text).split(" x "))


def _read(path):
    with open(path, newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


def _addr(row, col):
    from xlsxwriter.utility import xl_rowcol_to_cell
    return xl_rowcol_to_cell(row, col)


def build(pool_dir, pool_id, snapshot_id=None, prepared_by="", client_name=""):
    """Build the pack of one client and run gate G7 on it. Returns (manifest, folder, GateRun)."""
    import xlsxwriter
    from . import gates
    P = cfg()
    if not str(prepared_by).strip():
        raise bench.BenchError("a pack names who prepared it")
    pm, cdir = position.build(pool_dir, pool_id, snapshot_id)
    out = cdir / "pack"
    out.mkdir(parents=True, exist_ok=True)
    for f in out.iterdir():
        if f.is_file():
            f.unlink()
    name = WORKBOOK.format(pool_id=pool_id)
    pos, dims, ben = _read(cdir / "position.csv"), _read(cdir / "position_by_dimension.csv"), _read(cdir / "client_benchmarks.csv")
    wb = xlsxwriter.Workbook(str(out / name))
    wb.set_properties({"created": dt.datetime(2026, 1, 1), "author": "Merit AI", "title": P["title"]})
    bold = wb.add_format({"bold": True})
    big = wb.add_format({"bold": True, "font_size": 16})
    wrap = wb.add_format({"text_wrap": True, "valign": "top"})
    grey = wb.add_format({"font_color": "#808080"})
    warn = wb.add_format({"bold": True, "font_color": "#C00000"})
    nf = {k: wb.add_format({"num_format": v["excel"]}) for k, v in P["formats"].items()}
    nfg = {k: wb.add_format({"num_format": v["excel"], "font_color": "#808080"}) for k, v in P["formats"].items()}
    figs = []

    def figure(ws, r, c, value, kind, label, table, key, column, bdg, bcol, basis, basis_col):
        low = bdg == "Low"
        ws.write_number(r, c, value, (nfg if low else nf)[kind])
        ws.write_string(r, bcol, bdg, grey if low else None)
        ws.write_string(r, basis_col, basis, wrap)
        figs.append({"figure_id": f"F{len(figs) + 1:04d}", "sheet": ws.get_name(), "cell": _addr(r, c), "label": label,
                     "value": repr(float(value)), "shown": shown(value, kind), "table": table, "key": key, "column": column,
                     "badge": bdg, "badge_cell": _addr(r, bcol), "basis": basis, "basis_cell": _addr(r, basis_col)})

    ws = wb.add_worksheet("Cover")
    ws.set_column(0, 0, 28)
    ws.set_column(1, 1, 70)
    ws.write_string(0, 0, P["title"], big)
    L = P["labels"]
    fill = {"label": pm["benchmark_label"] or L["no_label"], "snapshot": pm["snapshot_id"], "published": pm["benchmark_published"],
            "version": VERSION, "prepared_by": prepared_by, "client": f"{client_name} ({pool_id})" if client_name else pool_id,
            "cap": f"{pm['large_claim_cap']['aed']:,.0f}"}
    rows = L["cover"]
    for i, (k, v) in enumerate(rows, 2):
        ws.write_string(i, 0, k, bold)
        ws.write_string(i, 1, v.format(**fill))
    if P["status"] != "decided":
        ws.write_string(len(rows) + 3, 0, P["draft_mark"], warn)
    ws = wb.add_worksheet("Basis")
    ws.set_column(0, 0, 120)
    ws.write_string(0, 0, L["basis_head"], bold)
    for i, line in enumerate(P["basis"], 2):
        ws.write_string(i, 0, line.format(**fill), wrap)
    if pm["by_dimension"] != position.note("by_dimension_given"):
        ws.write_string(len(P["basis"]) + 3, 0, L["by_dimension_note"].format(text=pm["by_dimension"]), wrap)

    ws = wb.add_worksheet("Position")
    ws.set_column(0, 0, 52)
    ws.set_column(1, 1, 16)
    ws.set_column(2, 2, 12)
    ws.set_column(3, 3, 90)
    r = 0
    for p in pos:
        key = f"{p['market']}|{p['segment']}"
        ws.write_string(r, 0, f"{p['market']} - {p['segment']}", bold)
        ws.write_row(r + 1, 0, L["position_head"], bold)
        r += 2
        for col, label, kind, whose, basis in P["position_rows"]:
            if p.get(col, "") == "":
                continue
            ws.write_string(r, 0, label)
            figure(ws, r, 1, float(p[col]), kind, label, "position.csv", key, col,
                   p["badge"] if whose == "client" else p["pool_badge"], 2, basis, 3)
            r += 1
        for note in (p["note"], p["pool_note"] and L["market_note"].format(text=p["pool_note"])):
            if note:
                ws.write_string(r, 0, note, wrap)
                r += 1
        r += 1
    if dims:
        ws.write_string(r, 0, L["by_dimension_title"], bold)
        ws.write_row(r + 1, 0, L["by_dimension_head"], bold)
        r += 2
        for d in dims:
            if d["a_e"] == "":
                continue
            label = L["by_dimension_row"].format(segment=d["segment"], dimension=nice(d["dimension"]), value=d["value"])
            ws.write_string(r, 0, label)
            figure(ws, r, 1, float(d["a_e"]), "ratio", label, "position_by_dimension.csv",
                   f"{d['market']}|{d['segment']}|{d['dimension']}|{d['value']}", "a_e", d["badge"], 2,
                   L["by_dimension_basis"], 3)
            r += 1

    ws = wb.add_worksheet("Benchmarks")
    ws.set_column(0, 1, 22)
    ws.set_column(2, 2, 36)
    ws.set_column(3, 3, 14)
    ws.set_column(4, 4, 12)
    ws.set_column(5, 5, 30)
    ws.set_column(6, 6, 60)
    ws.write_row(0, 0, L["benchmarks_head"], bold)
    for i, b in enumerate(ben, 1):
        ws.write_string(i, 0, nice(b["dimension"]))
        ws.write_string(i, 1, b["value"])
        ws.write_string(i, 2, b["label"])
        lvl = nice(b["level_used"]) if b["note"] == position.note("own_level") else \
            L["level_with_note"].format(level=nice(b["level_used"]), note=b["note"])
        ws.write_string(i, 5, lvl)
        figure(ws, i, 3, float(b["pool_value"]), P["measure_format"][b["measure"]],
               L["benchmark_figure"].format(dimension=nice(b["dimension"]), value=b["value"], label=b["label"]),
               "client_benchmarks.csv", f"{b['cell_id']}|{b['measure']}", "pool_value", b["badge"], 4, b["basis"], 6)
    for sheet, head, lines in (("Limitations", L["limitations_head"], P["limitations"]),
                               ("Disclaimer", L["disclaimer_head"], P["disclaimer"])):
        ws = wb.add_worksheet(sheet)
        ws.set_column(0, 0, 120)
        ws.write_string(0, 0, head, bold)
        for i, line in enumerate(lines, 2):
            ws.write_string(i, 0, line, wrap)
    wb.close()

    with open(out / "figures.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=FIG_COLS, lineterminator="\n")
        w.writeheader()
        w.writerows(figs)
    N = P["narrative"]
    by = {(x["key"], x["column"]): x["shown"] for x in figs if x["table"] == "position.csv"}
    lines = [f"# {P['title']}", ""]
    for p in pos:
        key = f"{p['market']}|{p['segment']}"
        if (key, "a_e") in by and (key, "a_e_lo") in by:
            lines.append(N["position"].format(segment=p["segment"], a_e=by[(key, "a_e")], a_e_lo=by[(key, "a_e_lo")],
                                              a_e_hi=by[(key, "a_e_hi")], badge=p["badge"]))
        elif (key, "a_e") in by:
            lines.append(N["position_no_interval"].format(segment=p["segment"], a_e=by[(key, "a_e")], badge=p["badge"]))
        else:
            lines.append(N["no_position"].format(segment=p["segment"]))
        if (key, "raw_ratio") in by:
            lines.append(N["raw"].format(raw_ratio=by[(key, "raw_ratio")]))
        if (key, "a_e") in by and (key, "pool_a_e") in by:
            lines.append(N["balance"].format(pool_a_e=by[(key, "pool_a_e")]))
    lines += [N["close"], ""]
    (out / "narrative.md").write_text("\n".join(lines), encoding="utf-8", newline="\n")
    return _gate(pool_dir, pool_id, pm, cdir, out, prepared_by, built=True)


def _gate(pool_dir, pool_id, pm, cdir, out, prepared_by=None, built=False):
    from . import gates
    name = WORKBOOK.format(pool_id=pool_id)
    mf = out / "pack_manifest.json"
    old = json.loads(mf.read_text(encoding="utf-8")) if mf.exists() else {}
    now = {f: export.sha256_file(out / f) for f in (name, "figures.csv", "narrative.md")}
    man = {"pool_id": pool_id, "snapshot_id": pm["snapshot_id"], "benchmark_label": pm["benchmark_label"],
           "built": now if built else old.get("built") or {},     # set by the build only, never by a review
           "prepared_by": prepared_by if prepared_by is not None else old.get("prepared_by", ""),
           "meritai_version": VERSION, "workbook": name, "wording": cfg()["status"],
           "control": {**pm["control"], "pack": cfg()["version"]},
           "proposed_rules_in_use": pm["proposed_rules_in_use"] + (["pack.wording"] if cfg()["status"] == "proposed" else []),
           "large_claim_cap": pm.get("large_claim_cap", {}), "files": now}
    mf.write_text(json.dumps(man, indent=1, sort_keys=True) + "\n", encoding="utf-8", newline="\n")
    ctx = {"pool_dir": Path(pool_dir), "pool_id": pool_id, "client_dir": cdir, "pack_dir": out,
           "bench_dir": Path(pool_dir) / "bench" / pm["snapshot_id"]}
    run = gates.run_gate("G7", ctx, f"{pool_id}@{pm['snapshot_id']}")
    man["g7"] = run.outcome
    mf.write_text(json.dumps(man, indent=1, sort_keys=True) + "\n", encoding="utf-8", newline="\n")
    gates.write_report([run], out, "G7")
    return man, out, run


def review(pool_dir, pool_id, reviewer, snapshot_id=None, date=None):
    """Record the second actuary's review of the pack as it stands, then run gate G7 again."""
    reg, bm, _ = bench.published(pool_dir, snapshot_id)
    cdir = Path(pool_dir) / "client" / bm["snapshot_id"] / pool_id
    out = cdir / "pack"
    mf = out / "pack_manifest.json"
    if not mf.exists():
        raise bench.BenchError(f"{pool_id} has no pack for snapshot {bm['snapshot_id']}: build it first")
    man = json.loads(mf.read_text(encoding="utf-8"))
    if not str(reviewer).strip():
        raise bench.BenchError("a review names the reviewer")
    if not man.get("built"):
        raise bench.BenchError("the pack's manifest does not say which files the build wrote: build the pack again")
    if str(reviewer).strip().lower() == str(man.get("prepared_by", "")).strip().lower():
        raise bench.BenchError("the reviewer is a second actuary: not the person who prepared the pack")
    (out / REVIEW).write_text(json.dumps({"reviewer": reviewer.strip(), "role": control.load("gates")["gates"]["G7"]["signer"],
                                          "date": date or dt.date.today().isoformat(),
                                          "files": {f: export.sha256_file(out / f)
                                                    for f in (man["workbook"], "figures.csv", "narrative.md")}},
                                         indent=1, sort_keys=True) + "\n",
                              encoding="utf-8", newline="\n")
    pm = json.loads((cdir / "position_manifest.json").read_text(encoding="utf-8"))
    return _gate(pool_dir, pool_id, pm, cdir, out)

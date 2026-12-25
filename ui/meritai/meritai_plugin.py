"""What the Merit AI page shows of a pool folder. Everything here reads; the only writers are the run.py commands the
page starts. No threshold and no business rule is held here: outcomes come from the registers, the manifests and the gate
reports the commands wrote, and the texts from control/*.json.

Hooks the kit's server calls:
  state(tool, runner)      GET /api/state     the pool as it is now
  api_control(tool, q)     GET /api/plugin/control   gate register, build phases, open and proposed rules, versions
  api_gate(tool, q)        GET /api/plugin/gate?gate=G1..G7  the checks of each subject's latest gate report
  api_later(tool, q)       GET /api/plugin/later     what the steps after the base tables wrote: benchmarks, models,
                           client outputs, monitoring (registers and manifests only)
"""
import csv
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from meritai import VERSION, base, contract, control, gates, pool  # noqa: E402

# exit codes of a run.py command that finished its work (base: 3 = flags to review)
FINISHED = {"base": (0, 3)}
STATUS = {"PASS": "ok", "STOP": "stop", "FLAG": "flag", "INCOMPLETE": "none"}
_reports = {}                                      # (path, time) -> rows of a gate report


def _json(p):
    try:
        return json.loads(Path(p).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def _csv(p):
    try:
        with open(p, newline="", encoding="utf-8") as f:
            return list(csv.DictReader(f))
    except OSError:
        return []


def _outcome(text):
    """The page's status word of a gate outcome such as 'PASS (incomplete)'."""
    return STATUS.get(str(text).split(" ")[0], "none")


def latest_attempts(register):
    """The last ingest attempt of each pool ID, with its attempt number (the number in the gate report's name)."""
    last = {}
    for n, r in enumerate(register, 1):
        last[r["pool_id"]] = {**r, "attempt": n}
    return [last[k] for k in sorted(last)]


def _last_runs(runner):
    """The last run of each action, finished or in progress."""
    out = {}
    for r in runner.runs(200):
        out[r["action"]] = r
    now = runner.status()
    if now:
        out[now["action"]] = now
    return out


def state(tool, runner):
    pl = tool.client
    register = pool.read_register(pl)
    live = pool.live(pl)
    attempts = latest_attempts(register)
    held = [a for a in attempts if a["decision"] != "accepted"]
    snaps = _csv(pl / "register" / "snapshots.csv")
    snap = None
    if snaps:
        # the same live submissions give the same snapshot, which is written once: the current one need not be the last
        want = {r["folder"] for r in live}
        found = [(s, _json(pl / "snapshots" / f"{s['snapshot_id']}.json")) for s in reversed(snaps)]
        found = [(s, b) for s, b in found if not (b or {}).get("without")] or found      # never a pool without a client
        s, body = next(((s, b) for s, b in found if b and {x["folder"] for x in b["submissions"]} == want), found[0])
        snap = {"id": s["snapshot_id"], "created": s["created"], "submissions": int(s["submissions"]),
                "cedants": int(s["cedants"]), "current": bool(body) and {x["folder"] for x in body["submissions"]} == want}
    man = None
    if snap:
        d = pl / "base" / snap["id"]
        man = _json(d / "base_manifest.json")
        if man:
            man = {k: man.get(k) for k in ("rows", "g2", "left_out", "incomplete_gate", "meritai_version")}
            man["folder"] = tool.rel(d)
    g2 = list(((man or {}).get("g2") or {}).values())

    last = _last_runs(runner)
    stopped = {a: True for a, r in last.items()
               if r.get("rc") is not None and r["rc"] not in FINISHED.get(a, (0,))}
    stages = {a: "stop" if a in stopped else "ok" if r.get("rc") is not None else "running" if r.get("running") else "none"
              for a, r in last.items()}
    stages["snapshot"] = ("running" if stages.get("snapshot") == "running" else "stop" if "snapshot" in stopped else
                          "none" if not snap else "ok" if snap["current"] else "stale")
    stages["base"] = ("running" if stages.get("base") == "running" else "none" if not man and "base" not in stopped else
                      "stop" if "base" in stopped or (man or {}).get("left_out") else
                      "stale" if not snap["current"] else "flag" if any(_outcome(x) == "flag" for x in g2) else "ok")
    stages["ingest"] = "none" if not attempts else "flag" if held else "ok"

    missing = pl.name if not pl.exists() else ""
    steps = [("card-selftest", tool.demo and not register), ("card-ingest", not live),
             ("card-snapshot", not snap or not snap["current"]), ("card-base", not man),
             ("card-g2", stages["base"] == "flag")]
    nxt = next((c for c, due in steps if due), None)
    return {
        "pool": {"folder": str(pl), "exists": not missing, "demo": tool.demo},
        "version": VERSION, "register": [{**r, "attempt": n} for n, r in enumerate(register, 1)][-200:],
        "attempts": len(register), "live": len(live), "held": [a["pool_id"] for a in held], "snapshot": snap, "base": man,
        "stages": stages, "last_stop": stopped, "last": {a: {"when": r.get("finished"), "rc": r.get("rc")} for a, r in last.items()},
        "junior": {"steps": [{"card": nxt, "state": "next"}] if nxt else []},       # "Next step" of the functions window
        "checklist": _checklist(tool, register, live, held, snap, man, g2),
        "later": _later_marks(pl),
    }


# ------------------------------------------------------------------- after the base tables: benchmarks to monitoring
def _order(pl):
    """Position of each snapshot in the register, so that 'latest' is the register's."""
    return {s["snapshot_id"]: n for n, s in enumerate(_csv(pl / "register" / "snapshots.csv"))}


def _worst(outcomes):
    """The page's status word of several gate outcomes: the gravest. An outcome that is not there counts as not run."""
    words = [_outcome(o) for o in outcomes]
    return next((w for w in ("stop", "flag", "none", "ok") if w in words), "none")


def _later_marks(pl):
    """What changes when a later step has run: the newest file time of each step's register or manifests. The page
    asks for the detail (api_later) only when one of these moves."""
    def newest(*globs):
        t = [p.stat().st_mtime_ns for g in globs for p in pl.glob(g)]
        return max(t) if t else 0
    return {"bench": newest("bench/register.csv", "bench/S*/bench_manifest.json", "bench/S*/G3.xlsx",
                            "register/publication_windows.csv"),
            "models": newest("models/inventory.csv", "models/S*/M*/model_manifest.json", "models/S*/M*/G[45].xlsx"),
            "client": newest("client/S*/P*/position_manifest.json", "client/S*/P*/pack/pack_manifest.json",
                             "client/S*/P*/pack/G7.xlsx", "client/S*/P*/prediction/*/prediction_manifest.json",
                             "client/S*/P*/prediction/*/G6.xlsx"),
            "monitoring": newest("monitoring/tickets.csv", "monitoring/S*/monitor_manifest.json",
                                 "monitoring/champion_challenger_log.csv")}


def later(tool):
    """Benchmarks, models, client outputs and monitoring as their own registers and manifests have them."""
    pl = tool.client
    order = _order(pl)
    at = lambda sid: order.get(sid, -1)
    rel = lambda p: tool.rel(p) if p.exists() else ""

    bench = []
    for d in sorted(pl.glob("bench/S*"), key=lambda d: at(d.name)):
        m = _json(d / "bench_manifest.json")
        if m:
            bench.append({"snapshot": d.name, "g3": m.get("g3") or "", "status": _outcome(m.get("g3")),
                          "folder": tool.rel(d), "report": rel(d / "G3.xlsx"), "meritai_version": m.get("meritai_version", "")})
    published = _csv(pl / "bench" / "register.csv")
    windows = _csv(pl / "register" / "publication_windows.csv")

    models = []
    for r in _csv(pl / "models" / "inventory.csv"):
        d = pl / "models" / r["snapshot_id"] / r["model"]
        models.append({**r, "g": _worst([r.get("g4"), r.get("g5")]), "folder": rel(d), "card": rel(d / "model_card.md")})

    clients = []
    for d in sorted(pl.glob("client/S*/P*"), key=lambda d: (at(d.parent.name), d.name)):
        pos, pk = _json(d / "position_manifest.json"), _json(d / "pack" / "pack_manifest.json")
        preds = []
        for f in sorted(d.glob("prediction/*/prediction_manifest.json")):
            pm = _json(f) or {}
            preds.append({"scenario": f.parent.name, "g6": pm.get("g6", ""), "status": _outcome(pm.get("g6")),
                          "spec": pm.get("spec", ""), "prior_snapshot": pm.get("prior_snapshot", ""),
                          "folder": tool.rel(f.parent), "report": rel(f.parent / "G6.xlsx")})
        clients.append({"snapshot": d.parent.name, "pool_id": d.name, "folder": tool.rel(d),
                        "benchmark_label": (pos or {}).get("benchmark_label", ""),
                        "pack": None if not pk else {"g7": pk.get("g7", ""), "status": _outcome(pk.get("g7")),
                                                     "wording": pk.get("wording", ""), "workbook": rel(d / "pack" / str(pk.get("workbook", ""))),
                                                     "with_prediction": bool(pk.get("prediction")), "report": rel(d / "pack" / "G7.xlsx")},
                        "predictions": preds})

    runs = []
    for d in sorted(pl.glob("monitoring/S*"), key=lambda d: at(d.name)):
        m = _json(d / "monitor_manifest.json")
        if m:
            runs.append({"snapshot": d.name, "champion_snapshot": m.get("champion_snapshot", ""), "as_of": m.get("as_of", ""),
                         "spec": m.get("spec", ""), "fired": (m.get("triggers") or {}).get("fired"),
                         "not_tested": m.get("not_tested"), "left_out": m.get("left_out"),
                         "challenger_note": m.get("challenger_note", ""), "folder": tool.rel(d), "report": rel(d / "monitoring.md")})
    tickets = _csv(pl / "monitoring" / "tickets.csv")
    cycles = _csv(pl / "monitoring" / "champion_challenger_log.csv")

    live = [r for r in published if not r.get("withdrawn")]
    is_open = [t for t in tickets if t.get("status") == "open"]
    stages = {
        "bench": "none" if not bench else bench[-1]["status"],
        "models": "none" if not models else _worst([x for r in models if not r.get("withdrawn") for x in (r.get("g4"), r.get("g5"))]),
        "client": "none" if not clients else _worst([x for c in clients for x in ([c["pack"]["g7"]] if c["pack"] else []) + [p["g6"] for p in c["predictions"]]]),
        # an open ticket is a Flag; a run with readings it could not judge is not "all clear" (monitoring.coverage)
        "monitoring": "none" if not runs else "flag" if is_open else "info" if runs[-1]["not_tested"] else "ok",
    }
    return {"bench": bench, "published": published, "published_now": live[-1] if live else None, "windows": windows[-12:],
            "models": models, "clients": clients, "monitoring": {"runs": runs[-12:], "tickets": tickets[-200:],
                                                                 "open": len(is_open), "cycles": cycles[-50:]},
            "stages": stages}


def api_later(tool, q):
    return later(tool)


def _checklist(tool, register, live, held, snap, man, g2):
    def item(state, text):
        return {"state": state, "text": text}
    if not register:
        if tool.demo:
            return [item("todo", "Run the self-test: it fills the demonstration pool with made-up insurers")]
        return [item("ok" if tool.client.exists() else "bad", "Pool folder " + ("found" if tool.client.exists() else "not found")),
                item("todo", "Register a cedant (02), then load its Merit run (04)")]
    limited = sum(r.get("use") == "restricted" for r in live)
    out = [item("ok" if live else "todo", f"{len(live)} submission(s) in the pool"
                + (f", {limited} of them restricted (level benchmarks only)" if limited else ""))]
    if held:
        out.append(item("bad", f"{len(held)} cedant(s) whose last run did not pass gate G1: "
                               + ", ".join(a["pool_id"] for a in held)))
    out.append(item("ok" if snap and snap["current"] else "todo", "Snapshot covers the submissions now in the pool"))
    out.append(item("ok" if man and snap["current"] else "todo", "Base tables built on that snapshot"))
    if man:
        flagged = sum(_outcome(x) == "flag" for x in g2)
        out.append(item("bad" if man["left_out"] else "todo" if flagged else "ok",
                        f"{len(man['left_out'])} cedant(s) stopped at gate G2 and left out" if man["left_out"] else
                        f"{flagged} cedant(s) flagged at gate G2: to review and sign" if flagged else "Gate G2 passed"))
    pending = [c["id"] for c in control.checks().values() if c["gate"] in ("G1", "G2") and c["id"] not in gates.built()]
    if pending:
        out.append(item("todo", "Not built yet, so the gate stays incomplete: " + ", ".join(pending)))
    return out


def _rule_text(name):
    """The words a control file gives for a rule named as base.rules_by_status names it (file.key.key)."""
    file, *path = name.split(".")
    node = control.load(file)
    for k in path:
        node = node[k]
    text = next((node[k] for k in ("question", "rule", "_basis", "_note", "basis") if isinstance(node.get(k), str)), "")
    return {"name": name, "text": text, "in_use": node["in_use"] if isinstance(node.get("in_use"), str) else ""}


def api_control(tool, q):
    g = control.load("gates")
    built = set(gates.built())
    pin, _ = contract.load_pin()
    return {"gates": g["gates"], "checks": [{**c, "built": c["id"] in built} for c in g["checks"]],
            "rules": {k: [_rule_text(n) for n in v] for k, v in base.rules_by_status().items()},
            "versions": {n: control.load(n)["version"] for n in control.FILES},
            "contract": {"version": pin["version"], "commit": pin["source_commit"][:7], "pinned_on": pin["pinned_on"]}}


def _report(p):
    """The Checks sheet of a gate report as dicts, read once per version of the file."""
    import openpyxl
    key = (str(p), p.stat().st_mtime_ns)
    if key not in _reports:
        wb = openpyxl.load_workbook(p, read_only=True, data_only=True)
        rows = list(wb["Checks"].iter_rows(values_only=True))
        wb.close()
        _reports[key] = [dict(zip(rows[0], ["" if v is None else v for v in r])) for r in rows[1:]]
    return _reports[key]


def api_gate(tool, q):
    gate = q.get("gate")
    pl = tool.client
    out = []
    if gate == "G1":
        for a in latest_attempts(pool.read_register(pl)):
            p = pl / "gate_reports" / a["folder"] / f"G1_attempt_{a['attempt']:04d}.xlsx" if a["folder"] else None
            there = bool(p and p.exists())
            out.append({"id": a["pool_id"], "outcome": a["gate_outcome"], "status": _outcome(a["gate_outcome"]),
                        "decision": a["decision"], "reason": a["reason"], "report": tool.rel(p) if there else "",
                        "checks": _report(p) if there else []})
    elif gate == "G2":
        st = state(tool, _NoRuns)
        man = st["base"]
        if man:
            p = pl / man["folder"] / "G2.xlsx"
            rows = _report(p) if p.exists() else []
            for pid, outcome in sorted((man["g2"] or {}).items()):
                out.append({"id": pid, "outcome": outcome, "status": _outcome(outcome), "decision": "", "reason": "",
                            "report": tool.rel(p) if rows else "", "checks": [r for r in rows if r["Subject"] == pid]})
    elif gate in ("G3", "G4", "G5", "G6", "G7"):
        L = later(tool)
        if gate == "G3":            # the latest snapshot with benchmarks
            found = [(b["snapshot"], b["g3"], pl / b["folder"] / "G3.xlsx") for b in L["bench"][-1:]]
        elif gate in ("G4", "G5"):  # every model in the inventory that is not withdrawn, latest snapshot first
            found = [(r["version"], r.get(gate.lower(), ""), pl / "models" / r["snapshot_id"] / r["model"] / f"{gate}.xlsx")
                     for r in reversed(L["models"]) if not r.get("withdrawn")][:12]
        elif gate == "G6":
            found = [(f"{c['pool_id']} · {p['scenario']}", p["g6"], pl / p["folder"] / "G6.xlsx")
                     for c in reversed(L["clients"]) for p in c["predictions"]][:12]
        else:
            found = [(c["pool_id"], c["pack"]["g7"], pl / c["folder"] / "pack" / "G7.xlsx")
                     for c in reversed(L["clients"]) if c["pack"]][:12]
        for name, outcome, p in found:
            rows = _report(p) if p.exists() else []
            out.append({"id": name, "outcome": outcome, "status": _outcome(outcome), "decision": "",
                        "reason": "" if rows else "The gate report is not in the pool folder.",
                        "report": tool.rel(p) if rows else "", "checks": rows})
    else:
        raise ValueError("gate must be G1 to G7")
    return {"gate": gate, "subjects": out}


class _NoRuns:
    """Stands for the runner where only the pool's files matter."""
    @staticmethod
    def runs(n=0):
        return []

    @staticmethod
    def status():
        return None

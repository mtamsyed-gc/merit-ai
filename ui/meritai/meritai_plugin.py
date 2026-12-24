"""What the Merit AI page shows of a pool folder. Everything here reads; the only writers are the run.py commands the
page starts. No threshold and no business rule is held here: outcomes come from the registers, the manifests and the gate
reports the commands wrote, and the texts from control/*.json.

Hooks the kit's server calls:
  state(tool, runner)      GET /api/state     the pool as it is now
  api_control(tool, q)     GET /api/plugin/control   gate register, build phases, open and proposed rules, versions
  api_gate(tool, q)        GET /api/plugin/gate?gate=G1|G2   the checks of each cedant's latest gate report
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
    }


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
    else:
        raise ValueError("gate must be G1 or G2")
    return {"gate": gate, "subjects": out}


class _NoRuns:
    """Stands for the runner where only the pool's files matter."""
    @staticmethod
    def runs(n=0):
        return []

    @staticmethod
    def status():
        return None

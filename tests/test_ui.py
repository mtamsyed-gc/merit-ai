"""The Merit AI page: Merit's kit unchanged, readable colours, every card and action explained, and a server that shows the
pool, keeps its own files out of it and answers this computer only."""
import hashlib
import json
import re
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request

from helpers import BASIS, ROOT, done, ok, pack, test_keys, tmpdir

from meritai import base, control, pool

UI = ROOT / "ui"
PAGE = UI / "meritai"
sys.path.insert(0, str(PAGE))
import serve  # noqa: E402

# ---------------------------------------------------------------- copied files
src = json.loads((UI / "SOURCE.json").read_text(encoding="utf-8"))
bad = [f for f, h in src["files"].items() if hashlib.sha256((UI / f).read_bytes()).hexdigest() != h]
ok(not bad, f"the {len(src['files'])} files copied from Merit are unchanged {bad}")
ok({f"kit/{p.name}" for p in (UI / "kit").iterdir() if p.is_file()} <= set(src["files"]), "ui/kit holds nothing else")


# ---------------------------------------------------------------- colours
def tokens(css, sel):
    return dict(re.findall(r"--([\w-]+):\s*(#[0-9a-fA-F]{6})", re.search(re.escape(sel) + r"\s*\{(.*?)\n\}", css, re.S).group(1)))


def lum(h):
    c = [int(h[i:i + 2], 16) / 255 for i in (1, 3, 5)]
    c = [x / 12.92 if x <= 0.03928 else ((x + 0.055) / 1.055) ** 2.4 for x in c]
    return 0.2126 * c[0] + 0.7152 * c[1] + 0.0722 * c[2]


def ratio(a, b):
    a, b = sorted((lum(a), lum(b)), reverse=True)
    return (a + 0.05) / (b + 0.05)


kit_css, own_css = (UI / "kit" / "gc_tokens.css").read_text(), (PAGE / "theme.css").read_text()
pairs = json.loads((UI / "kit" / "gc_tokens.json").read_text(encoding="utf-8"))["contrast_pairs"]
extra = [["teal-2", "teal-soft", 4.5], ["ink", "sel", 4.5], ["on-navy", "navy-2", 4.5], ["ink-2", "teal-soft", 4.5]]
merit = {t: tokens(kit_css, s) for t, s in (("light", ":root"), ("dark", '[data-theme="dark"]'))}
own = {t: tokens(own_css, s) for t, s in (("light", ":root"), ("dark", '[data-theme="dark"]'))}
for t in ("light", "dark"):
    v = {**merit["light"], **own["light"], **merit[t], **own[t]}
    low = [(a, b, round(ratio(v[a], v[b]), 2)) for a, b, m in pairs + extra if ratio(v[a], v[b]) < m]
    ok(not low, f"{t}: every text and background pair is readable {low}")
    ok(set(own[t]) <= set(merit["light"]), f"{t}: only the kit's own tokens are set")
    ok(all(own[t][k] != merit[t][k] for k in ("navy", "teal", "primary")), f"{t}: the main colours differ from Merit's")
    ok(not {"ok", "flag", "stop", "info", "run"} & set(own[t]), f"{t}: status colours stay Merit's")

# ---------------------------------------------------------------- content
man = json.loads((PAGE / "manifest.json").read_text(encoding="utf-8"))
fm = json.loads((PAGE / "function_map.json").read_text(encoding="utf-8"))
html = (PAGE / "index.html").read_text(encoding="utf-8")
fns = fm["functions"]
ok(len({f["id"] for f in fns}) == len(fns) and {f["group"] for f in fns} == {g["id"] for g in fm["groups"]}, "functions: unique, every group used")
ok({a for f in fns for a in f.get("actions", [])} == set(man["actions"]), "every action of the page has its function")
ok(all((ROOT / a["launcher"].replace("\\", "/")).exists() and f"card-{k}" == a["card"] for k, a in man["actions"].items()), "every action names a launcher that exists")
named = " ".join(f["how"] for f in fns) + html + " ".join(a["launcher"] for a in man["actions"].values()) + man["launcher"]
ok(all(p.name in named for p in (ROOT / "launchers").glob("*.cmd")), "every launcher is on the page")
ok(all((ROOT / d["doc"]).exists() for d in man["help_docs"]) and (ROOT / man["help_doc"]).exists(), "every guide exists")
specs = {m: v["spec_version"] for m, v in control.load("models").items() if isinstance(v, dict) and re.fullmatch(r"M\d", m) and v.get("spec_version")}
notes = {m: (ROOT / "docs" / "explain" / f"{m}.md") for m in specs}
ok(sorted(specs) == ["M1", "M2", "M3", "M4", "M5"] and all(p.exists() and f"spec {specs[m]} " in p.read_text(encoding="utf-8") for m, p in notes.items())
   and all(f"docs/explain/{m}.md" in {d["doc"] for d in man["help_docs"]} for m in specs)
   and all(f"| {specs[m]} |" in (ROOT / "docs" / "explain" / "README.md").read_text(encoding="utf-8") for m in specs),
   "each built model has its one-page note for a client talk, among the guides, written for the model's spec version in force")
phases = {f["after"] for f in fns if f["group"] == "predict"}
ok(phases == {"P3", "P4", "P5", "P6", "P7"} and {c["phase"] for c in control.checks().values()} <= phases | {"P1", "P2"}, "each later phase has its card")
raw = (ROOT / "launchers" / "06_Merit_AI_page.cmd").read_bytes()
ok(raw.count(b"\n") == raw.count(b"\r\n"), "launcher 06 has Windows line ends")
ok(not re.search(r"https?://(?!127\.0\.0\.1)", html + own_css), "the page loads nothing from outside")

# ---------------------------------------------------------------- server on a small pool
d, truth = pack()
keys = test_keys(truth)
pl = tmpdir("meritai_uipool_") / "pool"
codes = sorted(truth["cedants"])
want = {}
for i in (1, 2, 4):
    r = pool.ingest(d / codes[i - 1] / "04_Outputs", pl, f"P{i:03d}", keys, basis=BASIS, approved_by="test",
                    ingest_time="2026-01-01T00:00:00Z")
    want[f"P{i:03d}"] = (r["decision"], r["gate"].outcome)
serve.STATE = tmpdir("meritai_uistate_")
box = {}
threading.Thread(target=lambda: serve.serve(pl, 0, False, ready=lambda h: box.update(h=h)), daemon=True).start()
for _ in range(100):
    if "h" in box:
        break
    time.sleep(0.1)
URL = f"http://127.0.0.1:{box['h'].server_address[1]}"


def call(path, body=None, headers=None):
    req = urllib.request.Request(URL + path, json.dumps(body).encode() if body is not None else None,
                                 {"Content-Type": "application/json", **(headers or {})})
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            raw_ = r.read()
            return r.status, json.loads(raw_) if "json" in r.headers["Content-Type"] else raw_.decode()
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read())


def run(action, args=None):
    code, r = call("/api/run", {"action": action, "args": args or {}})
    assert code == 200, r
    for _ in range(240):
        st_ = call("/api/state")[1]
        if not st_["run"]["running"] and st_["run"]["rc"] is not None:
            return st_
        time.sleep(0.25)
    raise AssertionError(f"{action} did not finish")


ok(box["h"].server_address[0] == "127.0.0.1", "listens on this computer only")
ok(call("/api/state", headers={"Host": "example.org"})[0] == 403, "a request under another name is refused")
P = call("/api/state")[1]["plugin"]
ok(P.get("error") is None and not P["pool"]["demo"], "state of a pool that is not the demonstration pool")
ok(P["live"] == 2 and P["held"] == ["P004"] and P["attempts"] == 3, "submissions as the register has them")
ok(P["stages"]["snapshot"] == "none" and P["base"] is None and P["junior"]["steps"][0]["card"] == "card-snapshot", "next step: the snapshot")
g1 = {s["id"]: s for s in call("/api/plugin/gate?gate=G1")[1]["subjects"]}
ok({k: (s["decision"], s["outcome"]) for k, s in g1.items()} == want, "gate G1 as ingest decided it")
ok(all(len(s["checks"]) == 8 for s in g1.values()) and g1["P004"]["checks"][2]["Status"] == "STOP"
   and g1["P004"]["checks"][1]["Status"] == "PASS", "every G1 check shown, the Stop at G1.3 (match rate), Merit's own match-rate Stop left to it")
ok([r["use"] for r in P["register"]] == ["full", "full", ""] and "restricted" not in json.dumps(P["checklist"]),
   "the register shows the use of each accepted run")

st = run("snapshot")
P = st["plugin"]
sid = pool.load_snapshot(pl)["snapshot_id"]
ok(st["run"]["rc"] == 0 and P["snapshot"]["id"] == sid and P["stages"]["snapshot"] == "ok", "the snapshot button takes the snapshot")
ok(call("/api/run", {"action": "base", "args": {"snapshot": "S1 & calc"}})[0] == 400, "a value that is not a snapshot ID is refused")
st = run("base", {"snapshot": sid})
P = st["plugin"]
m = json.loads((pl / "base" / sid / "base_manifest.json").read_text(encoding="utf-8"))
ok(st["run"]["rc"] in (0, 3) and P["base"]["g2"] == m["g2"] and P["base"]["rows"] == m["rows"], "the base button builds the tables; figures are the manifest's")
ok("base" not in P["last_stop"], "flags to review are not a stopped run")
g2 = call("/api/plugin/gate?gate=G2")[1]["subjects"]
ok({s["id"]: s["outcome"] for s in g2} == m["g2"] and all(len(s["checks"]) == 7 for s in g2), "gate G2 as its report has it")
ok(call(f"/api/table?path=base/{sid}/comparability.csv")[1]["n_rows"] > 0, "the comparability table is served")
ok(call("/api/table?path=../x.csv")[0] == 404, "nothing outside the pool is served")

r = pool.ingest(d / codes[2] / "04_Outputs", pl, "P003", keys, basis=BASIS, approved_by="test")
P = call("/api/state")[1]["plugin"]
ok(r["decision"] == "accepted" and P["stages"]["snapshot"] == "stale" and P["stages"]["base"] == "stale", "a new submission makes both stale")

c = call("/api/plugin/control")[1]
rules = base.rules_by_status()
ok([x["name"] for x in c["rules"]["open"]] == rules["open"] and [x["name"] for x in c["rules"]["proposed"]] == rules["proposed"], "open and proposed rules are the control files'")
ok(sum(x["built"] for x in c["checks"]) == len(__import__("meritai.gates", fromlist=["x"]).built()) and len(c["checks"]) == 48, "built checks are the registry's")

# the steps after the base tables: this pool has none yet, and the page says so (pools that have them: test_selftest,
# test_load and test_monitor read their own as the page does)
L = call("/api/plugin/later")[1]
ok(set(L["stages"].values()) == {"none"} and L["bench"] == [] and L["models"] == [] and L["clients"] == [] and L["published_now"] is None
   and L["monitoring"] == {"runs": [], "tickets": [], "open": 0, "cycles": []} and set(P["later"].values()) == {0},
   "nothing built after the base tables: every later state reads 'not run', and nothing is made up")
ok(all(call(f"/api/plugin/gate?gate={g}")[1]["subjects"] == [] for g in ("G3", "G4", "G5", "G6", "G7"))
   and call("/api/plugin/gate?gate=G8")[0] >= 400, "gates G3 to G7 have no subject yet; a gate that does not exist is refused")
ok({f"card-g{n}" for n in range(1, 8)} | {"card-later"} <= {f["card"] for f in fns}
   and all(f'"card-" + g.toLowerCase()' in html or f["card"] in html for f in fns if f["card"].startswith("card-g") or f["card"] == "card-later")
   and all(g in html for g in ("G3:", "G4:", "G5:", "G6:", "G7:")),
   "each gate and the card 'Where they stand' has its entry in the function map and its card on the page")
import meritai_plugin  # noqa: E402
ok(meritai_plugin._worst(["PASS", "FLAG"]) == "flag" and meritai_plugin._worst(["PASS", "STOP", "FLAG"]) == "stop"
   and meritai_plugin._worst(["PASS", None]) == "none" and meritai_plugin._worst(["PASS", "PASS"]) == "ok" and meritai_plugin._worst([]) == "none",
   "a state shown for several gate outcomes is the gravest of them, and an outcome that is not there counts as not run")

names = [x["name"].lower() for x in truth["cedants"].values()]
seen = json.dumps([call(p)[1] for p in ("/api/state", "/api/plugin/gate?gate=G1", "/api/plugin/gate?gate=G2", "/api/plugin/later", "/api/log")]).lower()
ok(not any(n in seen for n in names), "no cedant name in anything the page is given")
ok({p.name for p in pl.iterdir()} <= {"submissions", "register", "gate_reports", "snapshots", "base", "staging"}, "the page leaves no file of its own in the pool")
ok(any(serve.STATE.rglob("*.log")), "its logs are in its own folder")

r = subprocess.run([sys.executable, str(ROOT / "run.py"), "page", "--pool", str(pl / "none"), "--no-browser"], capture_output=True, text=True)
ok(r.returncode == 2 and "There is no folder" in r.stdout, "a pool folder that is not there is refused")
box["h"].shutdown()
done("test_ui")

"""Find the Merit runs under a folder (run.py runs): read-only, lists each run with its valuation date and contract."""
import shutil
import subprocess
import sys

from helpers import ROOT, as_csv, copy_run, done, edit_table, ok, pack, tmpdir

from meritai import contract as K
from meritai import discover

d, truth = pack(scale=0.02)
pin, _ = K.load_pin()
root = tmpdir("meritai_find_") / "share"


def restamp(run, **kv):
    for f in ("run_manifest_premium", "run_manifest_claims"):
        def fn(x):
            for k, v in kv.items():
                x = x.assign(Value=x["Value"].where(x["Key"] != k, v))
            return x
        edit_table(run, f, fn)


# a share as it might look: two cedants' runs at different depths, an earlier CSV run, a half-written run, a stray
# copy of one table above a real run, runs with odd stamps, clutter, a hidden folder, a run deeper than the limit
shutil.copytree(d / "C01" / "04_Outputs", root / "Cedant A" / "2026 Q2" / "04_Outputs")
shutil.copy(d / "C01" / "04_Outputs" / "parquet" / "dim_life.parquet", root / "Cedant A" / "dim_life.parquet")
shutil.copytree(d / "C02" / "04_Outputs", root / "Cedant B" / "04_Outputs")
old = root / "Archive" / "Cedant A 2025" / "04_Outputs"
shutil.copytree(copy_run(d, "C03"), old)
as_csv(old)
restamp(old, contract_version="IP4-15", valuation_date="2025-12-31")
half = root / "Cedant C" / "04_Outputs"
(half / "parquet").mkdir(parents=True)
shutil.copy(d / "C04" / "04_Outputs" / "parquet" / "dim_life.parquet", half / "parquet" / "dim_life.parquet")
(half / "parquet" / "run_manifest_premium.parquet").write_bytes(b"not parquet")
split = root / "Odd" / "disagree" / "04_Outputs"
shutil.copytree(d / "C05" / "04_Outputs", split)
edit_table(split, "run_manifest_claims", lambda x: x.assign(Value=x["Value"].where(x["Key"] != "contract_version", "IP9-9")))
other = root / "Odd" / "other" / "04_Outputs"
shutil.copytree(d / "C05" / "04_Outputs", other)
restamp(other, contract_version="IP9-9")
(root / "Cedant B" / "01_Inputs").mkdir()
(root / "Cedant B" / "01_Inputs" / "notes.txt").write_text("x", encoding="utf-8")
(root / ".hidden" / "04_Outputs" / "parquet").mkdir(parents=True)
shutil.copy(d / "C01" / "04_Outputs" / "parquet" / "dim_life.parquet", root / ".hidden" / "04_Outputs" / "parquet" / "dim_life.parquet")
shutil.copytree(d / "C05" / "04_Outputs", root / "1" / "2" / "3" / "4" / "5" / "04_Outputs")            # 6 levels down
shutil.copytree(d / "C05" / "04_Outputs", root / "a" / "b" / "c" / "d" / "e" / "f" / "04_Outputs")      # 7 levels down
try:
    (root / "link").symlink_to(root / "Cedant B", target_is_directory=True)
    linked = True
except OSError:                                    # Windows without the right to make links
    linked = False


def tree():
    return sorted((p.relative_to(root).as_posix(), p.lstat().st_size, p.lstat().st_mtime_ns) for p in root.rglob("*"))


before = tree()
runs, st = discover.find_runs(root)
by = {r["path"][len(str(root)) + 1:].replace("\\", "/"): r for r in runs}
ok(sorted(by) == ["1/2/3/4/5/04_Outputs", "Archive/Cedant A 2025/04_Outputs", "Cedant A", "Cedant A/2026 Q2/04_Outputs",
                  "Cedant B/04_Outputs", "Cedant C/04_Outputs", "Odd/disagree/04_Outputs", "Odd/other/04_Outputs"],
   f"the runs under the folder are found, sorted: not the hidden folder, the link or the run below the depth limit ({sorted(by)})")
a = by["Cedant A/2026 Q2/04_Outputs"]
ok(a["valuation_date"] == "2026-06-30", "a run's valuation date is read from its manifest")
ok(a["contract_version"] == pin["version"] and "accepts" in a["note"] and a["tables"] == 5, "a current run: the pinned contract, all five tables")
ok(by["Cedant A"]["tables"] == 1 and "only 1 of 5" in by["Cedant A"]["note"],
   "a stray copy of one table is listed as incomplete, and the real run below it is still found")
o = by["Archive/Cedant A 2025/04_Outputs"]
ok(o["valuation_date"] == "2025-12-31" and o["contract_version"] == "IP4-15" and "earlier version" in o["note"] and o["tables"] == 5,
   "a run of an earlier Merit (CSV files) is found and named as an accepted earlier version")
h = by["Cedant C/04_Outputs"]
ok(h["tables"] == 1 and "could not be read" in h["note"] and h["valuation_date"] == "",
   "a half-written run with an unreadable manifest is listed as such and does not end the search")
ok("disagree" in by["Odd/disagree/04_Outputs"]["note"], "manifests that disagree on the contract version are said to")
ok("not accepted" in by["Odd/other/04_Outputs"]["note"], "a contract version this release does not take is said to be")
ok(st["folders"] > 8 and st["unreadable"] == 0 and not st["cut_short"], "the search says how many folders it looked at")
ok(len(discover.find_runs(root, max_depth=7)[0]) == 9 and len(discover.find_runs(root, max_depth=5)[0]) == 7,
   "the depth limit counts folders below the one searched: a run six levels down is found at 6, not at 5")
ok(len(discover.find_runs(root / "Cedant B" / "04_Outputs")[0]) == 1, "a run folder given itself is found")
gone = root / "Cedant B" / "nowhere"
real = discover._listing
discover._listing = lambda p: None if p.name == "Odd" else real(p)
r2, st2 = discover.find_runs(root)
discover._listing = real
ok(st2["unreadable"] == 1 and len(r2) == 6, "a folder that cannot be opened is counted and passed over")
cap = discover.MAX_FOLDERS
discover.MAX_FOLDERS = 5
r3, st3 = discover.find_runs(root)
discover.MAX_FOLDERS = cap
ok(st3["cut_short"] and len(r3) < 8, "a search past the folder limit stops and says so")


def cli(*args):
    return subprocess.run([sys.executable, str(ROOT / "run.py"), "runs", *args], capture_output=True, text=True, cwd="/")


r = cli(str(root))
ok(r.returncode == 0 and "8 Merit run(s) found" in r.stdout and "03_Check_run.cmd" in r.stdout
   and str(root / "Cedant A" / "2026 Q2" / "04_Outputs") in r.stdout, f"run.py runs lists them with their full paths ({r.stdout[-160:]!r})")
r = cli('"' + str(root / "Cedant B") + '"')
ok(r.returncode == 0 and "1 Merit run(s) found" in r.stdout, "a path pasted with its quotes is read without them")
r = cli(str(root / "Cedant B") + '"')
ok(r.returncode == 0 and "1 Merit run(s) found" in r.stdout, "a path whose closing backslash swallowed the quote is still read")
ok(tree() == before, "nothing under the searched folder is changed, added or removed")
r = cli(str(gone))
ok(r.returncode == 2 and "There is no folder" in r.stdout, "a folder that is not there is said plainly")
r = cli("")
ok(r.returncode == 2 and "nothing was typed" in r.stdout, "an empty answer is not read as the Merit AI folder")
empty = tmpdir("meritai_find_")
r = cli(str(empty))
ok(r.returncode == 0 and "0 Merit run(s) found" in r.stdout and "03_Check" not in r.stdout, "a folder with no run: none found, no next step offered")
t = (ROOT / "launchers" / "07_Find_Merit_runs.cmd").read_bytes()
ok(b'py run.py runs "%ROOT%"' in t and t.count(b"\n") == t.count(b"\r\n") and b".ps1" not in t and b"if not defined ROOT" in t,
   "launcher 07 calls it, with Windows line ends, and does not search on an empty answer")
src = (ROOT / "meritai" / "discover.py").read_text(encoding="utf-8")
ok(not any(w in src for w in ("open(", ".write", "mkdir", "unlink", "shutil")), "the finder opens no file of its own and writes none")
ok(linked or sys.platform == "win32", "the link case ran (or links cannot be made here)")
done("test_discover")

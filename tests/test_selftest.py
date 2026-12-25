"""The launcher chain runs end to end on synthetic data (P1 exit gate)."""
import subprocess
import sys

from helpers import ROOT, done, ok

r = subprocess.run([sys.executable, str(ROOT / "run.py"), "selftest", "--scale", "0.02"], capture_output=True,
                   text=True, cwd="/")
ok(r.returncode == 0, "run.py selftest exits 0 from any working directory")
ok("SELF-TEST PASSED" in r.stdout, "self-test reports PASSED")
ok((ROOT / "out" / "selftest_reports" / "G1_selftest.xlsx").exists(), "gate report written")
for name in ("00_Self_test.cmd", "01_Run_tests.cmd"):
    t = (ROOT / "launchers" / name).read_text(encoding="utf-8")
    ok("pushd \"%~dp0..\"" in t and "py " in t, f"{name} runs from its own folder with the py launcher")
    ok(".ps1" not in t, f"{name} uses no PowerShell script")
# what the page is given of the pool the self-test wrote (benchmarks published, one client pack)
from helpers import page  # noqa: E402
from meritai import control  # noqa: E402
L, gate = page(ROOT / "out" / "selftest_pool")
n_of = lambda g: sum(c["gate"] == g for c in control.checks().values())
g3, g7 = gate("G3"), gate("G7")
ok(L["stages"] == {"bench": "ok", "models": "none", "client": "ok", "monitoring": "none"} and L["published_now"]["label"] == "self-test"
   and len(L["bench"]) == 1 and L["bench"][0]["g3"] == "PASS" and L["models"] == [] and L["monitoring"]["runs"] == [],
   "the page reads the benchmarks as built and published, and says of models and monitoring that there is nothing yet")
ok(len(g3) == 1 and g3[0]["outcome"] == "PASS" and len(g3[0]["checks"]) == n_of("G3") and g3[0]["report"].endswith("G3.xlsx"),
   "gate G3 on the page: every check of the report the build wrote")
ok(len(L["clients"]) == 1 and L["clients"][0]["pack"]["g7"] == "PASS" and L["clients"][0]["pack"]["workbook"].endswith(".xlsx")
   and len(g7) == 1 and len(g7[0]["checks"]) == n_of("G7") and gate("G4") == [] and gate("G6") == [],
   "the client pack with gate G7 as its report has it; gates with no report yet are empty")
done("test_selftest")

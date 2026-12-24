"""A run made by the current Merit goes through the reader, the export and gate G1.

The other suites read what meritai/synth.py writes, so a change in how Merit stores a run passes them unseen (IP5-0,
Merit v13.0.0, did). This suite runs Merit itself, from an ete-dashboard clone next to this repository, on Merit's own
fictitious demo client, in a temporary folder; the clone is only read. Skipped where there is no clone."""
import json
import os
import subprocess
import sys

from helpers import BASIS, ROOT, done, ok, read_table, tmpdir

from meritai import contract as K
from meritai import export, gates, pool

MERIT = ROOT.parent / "ete-dashboard" / "side_tools" / "merit"
MAKE = """
import sys
sys.path[:0] = [sys.argv[1] + "/engine", sys.argv[1] + "/tests/lib"]
import shutil, subprocess
from pathlib import Path
import paths, layout as LY, demo_portfolio as DP, second_client as SC, native_chain as NC
c, lib = Path(sys.argv[2]) / "client", Path(sys.argv[2]) / "lib"
DP.main(c)
(c / LY.INPUTS).mkdir(parents=True, exist_ok=True)
(c / LY.CHECKS).mkdir()
shutil.copy2(paths.ROOT / "config" / "Merit_INPUTS_client.xlsx", c / LY.INPUTS / LY.INPUTS_XLSX)
shutil.copytree(paths.ROOT / "specs", lib)
for verb in ("profile", "values", "apply"):
    if verb == "values":
        DP.fill_mapping(c / LY.INPUTS / LY.MAPPING_XLSX)
    subprocess.run([sys.executable, str(paths.ROOT / "engine" / "intake" / "intake.py"), verb, str(c), "--library", str(lib),
                    "--payer", SC.CEDANT, "--when", "2026-10-17"], check=True)
NC.chain(c)
"""

if not MERIT.exists():
    print("  SKIP a run of current Merit (no ete-dashboard clone next to this repository)")
    done("test_merit_run")
    sys.exit(0)

work = tmpdir("meritai_merit_")
r = subprocess.run([sys.executable, "-c", MAKE, str(MERIT), str(work)], capture_output=True, text=True,
                   env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1", "PYTHONIOENCODING": "utf-8"})
ok(r.returncode == 0, "Merit runs its demo client" + ("" if r.returncode == 0 else ": " + (r.stdout + r.stderr)[-1500:]))
if r.returncode == 0:
    run = work / "client" / "04_Outputs"
    pin, _ = K.load_pin()
    now = json.loads((MERIT / "config" / "model_contract.json").read_text(encoding="utf-8"))["version"]
    ok(now == pin["version"], f"the pinned contract {pin['version']} is current Merit's ({now})")
    ok(not list(run.rglob("*.csv")), "the run holds no CSV file")
    hard = [i for i in K.check_schema(run) if i["kind"] != "extra_column"]
    ok(hard == [], f"the run matches the pinned contract ({hard[:3]})")

    keys, pl = work / "keys.json", work / "pool"
    export.init_keys(keys, provider_secret="cd" * 32)
    life = read_table(run, "dim_life")
    pid = export.add_cedant(keys, life["MasterCedantName"].iloc[0], secret="ef" * 32)
    summary, g, why = pool.check(run, pl, pid, keys, BASIS, allow_incomplete=True)
    ok(summary is not None, f"the run exports ({why})")
    if summary:
        for x in g.results:
            if x.status != "NOT_BUILT":
                print(f"  note {x.check_id} {x.status}: {x.message[:150]}")
        st = {x.check_id: x.status for x in g.results}
        ok(all(st[c] == "PASS" for c in ("G1.1", "G1.2", "G1.4", "G1.5", "G1.6", "G1.7")),
           f"gate G1: every built check passes ({st})")
        ok(all(summary["rows"][t] == len(read_table(run, t)) for t in export.MAIN), "every row of the run is in the submission")
        sub = pl / "staging" / pid
        for t in ("recon_premium", "recon_claims"):
            src = read_table(run, t)
            n = len((sub / f"{t}.csv").read_text(encoding="utf-8").splitlines()) - 1
            ok(n == len(src) * (src.shape[1] - 1), f"{t}: every measure of every TPA is in the submission ({n})")
        man = export.read_manifest(sub)
        ok(man["contract_version"] == pin["version"] and man["recon_values_not_numeric"] == "0", "stamp and recon values read")
done("test_merit_run")

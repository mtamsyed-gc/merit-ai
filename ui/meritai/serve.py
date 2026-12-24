"""The Merit AI page's server: Merit's own page server (ui/kit/gc_server.py, copied unchanged) on one pool folder.

Started by `py run.py page [--pool DIR]` (launchers/06_Merit_AI_page.cmd). Without --pool the page shows the
demonstration pool the self-test writes (out/selftest_pool, made-up data).

The server listens on 127.0.0.1 only and makes no outside connection. What the page keeps for itself (run logs, the last
run, its action log) goes to out/ui_state in this folder, never into the pool. The steps that name a cedant or the key
file (register, check, ingest) are not run from the page, so no cedant name reaches those logs.
"""
import hashlib
import os
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent.parent
sys.path.insert(0, str(HERE.parent / "kit"))
import gc_server  # noqa: E402

PORT = 8768                     # Merit 8766, Treaty Structure Metrics 8767: the three pages can be open together
DEMO_POOL = ROOT / "out" / "selftest_pool"
STATE = ROOT / "out" / "ui_state"


class PageTool(gc_server.Tool):
    """The kit's tool bound to a pool folder, with its state kept outside the pool."""

    def __init__(self, manifest, client):
        super().__init__(manifest, client)
        self.demo = self.client == DEMO_POOL.resolve()
        key = "demonstration" if self.demo else "pool_" + hashlib.sha256(str(self.client).encode("utf-8")).hexdigest()[:8]
        self.state_dir = STATE / key
        self.m["version"] = (ROOT / "VERSION").read_text(encoding="utf-8").strip()
        self.m["demo"] = self.demo
        for a in self.m["actions"].values():
            a["cwd"] = str(ROOT)          # the pool folder may not be there yet (a first self-test)


def serve(pool=None, port=PORT, open_browser=True, ready=None):
    pool = Path(pool) if pool else DEMO_POOL
    os.environ.setdefault("PYTHONUNBUFFERED", "1")      # a step's lines reach the page's log as it prints them
    gc_server.Tool = PageTool
    return gc_server.serve(HERE / "manifest.json", pool, port, open_browser, ready=ready)

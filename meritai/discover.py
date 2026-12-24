"""Find the Merit runs under a folder (owner 2026-12-24: runs sit in several network folders; list them, do not make the
user type each path from memory).

Read-only: a folder is listed when it holds at least one of the contract's main tables where Merit writes them
(parquet/, csv/ or flat: contract.find_table). Only the run manifests are opened, for the valuation date and the contract
version; no data table is read. Nothing is written anywhere: folder names can carry a cedant's name, so the list is
printed for the user and kept nowhere. The gate (03 Check a run) decides whether a run can be loaded; this only finds it.
"""
import os
from pathlib import Path

from . import contract as K
from . import control

SKIP = {"$recycle.bin", "system volume information", ".git", "__pycache__", "node_modules", ".venv", "venv"}
LAYOUT = {"parquet", "csv"}              # the sub-folders of a run's outputs folder that hold its tables
MAX_FOLDERS = 200000


def _stamp(values, pin, earlier):
    """How G1.1 will read the run's contract stamp (thresholds.json G1.1), in words."""
    if not values:
        return "not stamped", "no contract version in the run (Merit before v7.3.2)"
    if len(values) > 1:
        return ", ".join(values), "its manifests disagree on the contract version"
    v = values[0]
    if v == pin:
        return v, "the version this release accepts"
    if v in earlier:
        return v, f"an earlier version, accepted beside {pin}"
    return v, f"not accepted: this release takes {pin}"


def describe(run_dir):
    """One found run: its tables, valuation date and contract stamp. Never raises on a run it cannot read."""
    run_dir = Path(run_dir)
    have = [t for t in K.MAIN_TABLES if K.find_table(run_dir, t) is not None]
    pin, _ = K.load_pin()
    earlier = control.threshold("G1.1").get("accepted_earlier", {})
    row = {"path": str(run_dir), "tables": len(have), "tables_expected": len(K.MAIN_TABLES), "valuation_date": "",
           "contract_version": "", "note": ""}
    try:
        man = K.manifest_values(run_dir)
    except Exception:                                   # an unreadable manifest must not end the search
        row["note"] = "its run manifest could not be read"
        return row
    vals = sorted({v for _, v in man.get("valuation_date", []) if v})
    row["valuation_date"] = vals[0] if len(vals) == 1 else ", ".join(vals)
    row["contract_version"], row["note"] = _stamp(sorted({v for _, v in man.get("contract_version", []) if v}),
                                                  pin["version"], earlier)
    if not man:
        row["note"] = "no run manifest"
    if len(have) < len(K.MAIN_TABLES):
        row["note"] = f"only {len(have)} of {len(K.MAIN_TABLES)} main tables" + ("; " + row["note"] if row["note"] else "")
    return row


def _listing(d):
    """(sub-folder names, file names) of a folder, links and junctions left out; None when it cannot be opened."""
    try:
        with os.scandir(d) as it:
            subs, files = [], set()
            for e in it:
                if e.is_symlink() or (hasattr(e, "is_junction") and e.is_junction()):
                    continue
                if e.is_dir(follow_symlinks=False):
                    subs.append(e.name)
                else:
                    files.add(e.name.lower())
    except OSError:
        return None
    return sorted(subs), files


def _holds_table(d, subs, files):
    """Does the folder hold a contract main table where Merit writes them? One listing answers for the flat layout;
    parquet/ and csv/ are looked into only when they are there."""
    names = {f"{t}.{ext}" for t in K.MAIN_TABLES for ext in ("parquet", "csv")}
    if files & names:
        return True
    return any(s.lower() in LAYOUT and any(K.find_table(d, t) is not None for t in K.MAIN_TABLES) for s in subs)


def find_runs(root, max_depth=6, progress=None):
    """Merit run output folders under root, at most max_depth levels down, sorted by path.
    Returns (runs, stats): stats = folders looked at, folders that could not be opened, and whether the search was cut
    short at MAX_FOLDERS. A complete run (all main tables) is not looked into further; under a folder that holds only
    some of the tables (a stray copy of one file, a half-written run) the search goes on. Links and junctions are not
    followed."""
    root = Path(root)
    if not root.is_dir():
        raise NotADirectoryError(str(root))
    found, stats = [], {"folders": 0, "unreadable": 0, "cut_short": False}
    todo = [(root, 0)]
    while todo:
        d, depth = todo.pop()
        stats["folders"] += 1
        if stats["folders"] > MAX_FOLDERS:
            stats["cut_short"] = True
            break
        if progress and stats["folders"] % 2000 == 0:
            progress(f"{stats['folders']:,} folders looked at, {len(found)} run(s) so far ...")
        ls = _listing(d)
        if ls is None:
            stats["unreadable"] += 1
            continue
        subs, files = ls
        part = False
        if _holds_table(d, subs, files):
            found.append(d)
            if all(K.find_table(d, t) is not None for t in K.MAIN_TABLES):
                continue
            part = True
        if depth >= max_depth:
            continue
        todo += [(d / n, depth + 1) for n in reversed(subs) if n.lower() not in SKIP and not n.startswith(".")
                 and not (part and n.lower() in LAYOUT)]
    return [describe(d) for d in sorted(found)], stats

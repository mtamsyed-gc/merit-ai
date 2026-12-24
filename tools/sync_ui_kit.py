"""Copy Merit's page kit into ui/, so the Merit AI page keeps Merit's look, layout and behaviour.

  py tools/sync_ui_kit.py <path to an ete-dashboard clone> <source commit>

ui/kit/          Merit's side_tools/merit/ui/kit, byte for byte. Never edited here: a change is made in Merit's kit.
ui/meritai/function_map.js, function_map.css
                 Merit's "All functions" window. The script's few words that name Merit are replaced (WORDS below);
                 nothing else changes. Merit AI's own entries are in function_map.json.
ui/SOURCE.json   where both came from, with a hash of every file. tests/test_ui.py checks the hashes.

Merit AI's colours are in ui/meritai/theme.css, loaded after the kit's own colours: a new kit never loses them.
"""
import hashlib
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
UI = ROOT / "ui"
KIT = "side_tools/merit/ui/kit"
PAGE = "side_tools/merit/ui/merit"
WORDS = [("Everything Merit can do", "Everything Merit AI can do"),
         ("such as loss ratio or treaty", "such as snapshot or gate"),
         ("Next for this client: ", "Next step: ")]


def _put(path, raw):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(raw)
    return hashlib.sha256(raw).hexdigest()


def main(clone, commit):
    src = Path(clone)
    files = {}
    listed = json.loads((src / KIT / "HASHES.json").read_text(encoding="utf-8"))
    names = sorted(listed["files"]) + ["HASHES.json", "VERSION"]
    for n in names:
        raw = (src / KIT / n).read_bytes()
        if n in listed["files"] and hashlib.sha256(raw).hexdigest() != listed["files"][n]:
            sys.exit(f"{n} differs from the kit's own HASHES.json: nothing more is copied")
        files[f"kit/{n}"] = _put(UI / "kit" / n, raw)
    js = (src / PAGE / "function_map.js").read_bytes().decode("utf-8")
    for old, new in WORDS:
        if js.count(old) != 1:
            sys.exit(f"function_map.js: {old!r} found {js.count(old)} times, expected once; update WORDS")
        js = js.replace(old, new)
    files["meritai/function_map.js"] = _put(UI / "meritai" / "function_map.js", js.encode("utf-8"))
    files["meritai/function_map.css"] = _put(UI / "meritai" / "function_map.css",
                                             (src / PAGE / "function_map.css").read_bytes())
    out = {"_note": "Copied from Merit by tools/sync_ui_kit.py. Do not edit these files here.",
           "source_repo": "mtamsyed-gc/ete-dashboard", "source_commit": commit, "kit": listed["kit"], "files": files}
    _put(UI / "SOURCE.json", (json.dumps(out, indent=1) + "\n").encode("utf-8"))
    print(f"kit {listed['kit']} from {commit}: {len(files)} files")


if __name__ == "__main__":
    if len(sys.argv) != 3:
        sys.exit(__doc__)
    main(*sys.argv[1:])

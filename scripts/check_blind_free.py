"""Shows that a built Deban.app holds none of the blind-test entry points.

    python3 -I scripts/check_blind_free.py <Deban.app>     exit 0: none; 1: found

Looks at Deban's own files only (not the bundled Python or its libraries): the
service under Resources/backend/approot and the app's executable.
"""
import pathlib
import plistlib
import sys

# Each blind-test entry reads this file, and nothing else in Deban names it.
MARKS = (b"blind-test.json", b"BlindTest", b"deban-blind", b"Deban-Orca-Blind")


def problems(app):
    app = pathlib.Path(app)
    approot = app / "Contents" / "Resources" / "backend" / "approot"
    executable = app / "Contents" / "MacOS" / "Deban"
    plist = app / "Contents" / "Info.plist"
    missing = [str(p) for p in (approot, executable, plist) if not p.exists()]
    if missing:
        return ["cannot check, not there: " + ", ".join(missing)]  # never a pass by looking at nothing
    found = []
    for path in sorted(approot.rglob("*")):
        if path.stem in ("blind", "app_main"):
            found.append(f"blind-test file: {path.relative_to(app)}")
    for path in [executable, plist, *sorted(p for p in approot.rglob("*") if p.is_file())]:
        content = path.read_bytes()
        found += [f"{mark.decode()} in {path.relative_to(app)}" for mark in MARKS if mark in content]
    if plistlib.loads(plist.read_bytes()).get("CFBundleIdentifier", "").endswith(".blind"):
        found.append("the bundle identifier is the blind-test one")
    return found


if __name__ == "__main__":
    if len(sys.argv) != 2:
        raise SystemExit(__doc__)
    found = problems(sys.argv[1])
    print("\n".join(found) if found else "no blind-test entry points")
    raise SystemExit(1 if found else 0)

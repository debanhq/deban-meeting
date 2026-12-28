"""Stand-ins for a built app, told apart from Deban at a glance: a test's identifier and name,
never registered with the system, gone when the test ends."""
import pathlib
import plistlib

IDENTIFIER = "test.fake.app"
NAME = "TestFake"


def rename(plist):
    """An Info.plist as a build wrote it, made a test's own."""
    path = pathlib.Path(plist)
    info = plistlib.loads(path.read_bytes())
    info["CFBundleIdentifier"] = info["CFBundleIdentifier"].replace("app.deban.desktop", IDENTIFIER)
    info["CFBundleName"] = info["CFBundleDisplayName"] = NAME
    path.write_bytes(plistlib.dumps(info, sort_keys=False))


def rename_sources(repo):
    """A copy of the repository, before its build scripts run in it: what they build and name
    is a test's own, and nothing of it is registered."""
    def edit(path, *changes):
        text = (repo / path).read_text(encoding="utf-8")
        for old, new in changes:
            assert old in text, (path, old)
            text = text.replace(old, new)
        (repo / path).write_text(text, encoding="utf-8")

    (repo / "app").mkdir(parents=True, exist_ok=True)
    (repo / "app/appname.txt").write_text(NAME + "\n", encoding="utf-8")
    edit("native/mac/Info.plist", ("app.deban.desktop", IDENTIFIER))
    edit("scripts/flavor.py", ('"app.deban.desktop"', f'"{IDENTIFIER}"'), ("Deban Meeting", NAME),
         ('"Deban 测试', f'"{NAME} 测试'), ('"Deban-Blind.app"', f'"{NAME}-Blind.app"'), ('"Deban.app"', f'"{NAME}.app"'))
    edit("scripts/build-macos.sh", ('APP="$STAGE/Deban.app"', f'APP="$STAGE/{NAME}.app"'),
         ("LSREGISTER=/System/", "LSREGISTER=/nowhere/"))

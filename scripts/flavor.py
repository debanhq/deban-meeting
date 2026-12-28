"""Makes a build into a copy that can run beside an installed Deban.

    flavor.py name  <flavor>              the .app's file name
    flavor.py stage <flavor> <approot>    after app/ and main.py are copied there
    flavor.py plist <flavor> <Info.plist> after Info.plist is copied
    flavor.py localize <flavor> <Resources> after the InfoPlist.strings are written

The released build ("release") only has the shown name (app/appname.txt) put
where Info.plist says {app}; its file, identifier and folders stay. "trial" is the
one handed to someone who already has Deban. Its identifier and folders are changed
when somebody is to meet it for the first time again: the system remembers an answer
about sound by identifier, and the copy given out before stays where it is, with its
data. "blind" is for blind tests: it also
takes made-up sound and pretend permissions (blindtest/), which no other build
contains; check_blind_free.py shows that.
"""
import os
import pathlib
import plistlib
import shutil
import sys

ROOT = pathlib.Path(__file__).resolve().parents[1]
RELEASE_ID = "app.deban.desktop"
# The trial's file name says it is one: Finder shows the file name, whatever the display name.
# flavor: (file name, bundle id, launcher lock folder, data folder, connector port, pairing folder)
COPIES = {
    # The second trial. The first ("Deban 测试.app", .trial, deban-trial, 47652, Deban-Orca-Trial) is
    # still installed where it was tried: nothing of its may be used again.
    "trial": ("Deban 测试2.app", RELEASE_ID + ".trial2", "Deban-Desktop-Trial2", "deban-trial2", 47654,
              "Deban-Orca-Trial2"),
    "blind": ("Deban-Blind.app", RELEASE_ID + ".blind", "Deban-Desktop-Blind", "deban-blind", 47653, "Deban-Orca-Blind"),
}
FLAVORS = ("release", *COPIES)
NAMED = ("CFBundleName", "CFBundleDisplayName", "NSMicrophoneUsageDescription", "NSAudioCaptureUsageDescription")
# The name people see, in the system's language, so that a copy is not taken for the installed Deban.
SHOWN = {
    "trial": {"en": "Deban Meeting Trial", "zh-Hans": "Deban Meeting 测试", "zh-Hant": "Deban Meeting 測試",
              "ja": "Deban Meeting テスト"},
    "blind": {"en": "Deban Meeting Blind", "zh-Hans": "Deban Meeting 盲测", "zh-Hant": "Deban Meeting 盲測",
              "ja": "Deban Meeting ブラインド"},
}
IDENTITY = '''"""Which copy of Deban this is. Written by scripts/flavor.py for this build."""

FLAVOR = {flavor!r}
DATA_FOLDER = {data!r}
CONNECTOR_PORT = {port}
PAIR_FOLDER = {pair!r}
'''


def file_name(flavor):
    return "Deban.app" if flavor == "release" else COPIES[flavor][0]


def stage(flavor, approot):
    approot = pathlib.Path(approot)
    if flavor == "release":
        return
    _, _, _, data, port, pair = COPIES[flavor]
    identity = approot / "app" / "identity.py"
    if not identity.is_file() or not (approot / "main.py").is_file():
        raise SystemExit("not a staged approot: " + str(approot))
    identity.write_text(IDENTITY.format(flavor=flavor, data=data, port=port, pair=pair), encoding="utf-8")
    if flavor == "blind":
        (approot / "main.py").rename(approot / "app_main.py")
        for name in ("main.py", "blind.py"):
            shutil.copy(ROOT / "blindtest" / name, approot / name)


def release_name():
    return (ROOT / "app" / "appname.txt").read_text(encoding="utf-8").strip()


def shown(flavor):
    """The name by language. DEBAN_SHOWN_NAME gives a trial copy another one, to
    see an update from the old name to the new keep its data and permissions."""
    other = os.environ.get("DEBAN_SHOWN_NAME") if flavor == "trial" else None
    if other:
        return {language: other for language in SHOWN[flavor]}
    return SHOWN[flavor] if flavor != "release" else {"en": release_name()}


def plist(flavor, path):
    path = pathlib.Path(path)
    name = shown(flavor)["en"]
    info = plistlib.loads(path.read_bytes())
    for key in NAMED:
        info[key] = info[key].replace("{app}", name)
    if flavor != "release":
        _, bundle, support, _, _, _ = COPIES[flavor]
        info.update({"CFBundleIdentifier": bundle, "DebanSupportFolder": support, "LSHasLocalizedDisplayName": True})
        version = os.environ.get("DEBAN_BUILD_VERSION") if flavor == "trial" else None
        if version:
            info["CFBundleShortVersionString"] = version
    path.write_bytes(plistlib.dumps(info, sort_keys=False))


def localize(flavor, resources):
    if flavor == "release":
        return
    names = shown(flavor)
    for language, name in names.items():
        path = pathlib.Path(resources) / f"{language}.lproj" / "InfoPlist.strings"
        text = path.read_text(encoding="utf-8").replace(names["en"], name).rstrip("\n")
        path.write_text(f'{text}\nCFBundleDisplayName = "{name}";\nCFBundleName = "{name}";\n', encoding="utf-8")


def main(argv):
    command, flavor = argv[0], argv[1]
    if flavor not in FLAVORS:
        raise SystemExit("flavor must be one of " + ", ".join(FLAVORS))
    if command == "name":
        sys.stdout.buffer.write((file_name(flavor) + "\n").encode("utf-8"))
    elif command == "stage":
        stage(flavor, argv[2])
    elif command == "plist":
        plist(flavor, argv[2])
    elif command == "localize":
        localize(flavor, argv[2])
    else:
        raise SystemExit("unknown command: " + command)


if __name__ == "__main__":
    main(sys.argv[1:])

"""Shows that a built Deban.app holds nothing of the internal builds' switches.

    python3 -I scripts/check_bench_free.py <Deban.app>     exit 0: none; 1: found

Looks through every file inside the app, the program and each binary among them, for the
switches' names and symbols and for the mark an INTERNAL_BENCH compile always carries.
The internal builds' own script does not run this: they are meant to hold them.
"""
import os
import pathlib
import sys

MARKS = (b"INTERNAL_BENCH", b"DebanBench", b"benchVoice", b"bench_say")
CHUNK = 1 << 20
CARRY = max(map(len, MARKS)) - 1


def marks_in(path):
    found, tail = set(), b""
    with open(path, "rb") as handle:
        while block := handle.read(CHUNK):
            block = tail + block
            for mark in MARKS:
                at = block.find(mark)
                if at >= 0:  # with what stands around it, to say which it was
                    found.add(block[at:at + 40].split(b"\0")[0].decode("ascii", "replace"))
            tail = block[-CARRY:]
    return sorted(found)


def problems(app):
    app = pathlib.Path(app)
    executable = app / "Contents" / "MacOS" / "Deban"
    if not executable.is_file():
        return [f"cannot check, not there: {executable}"]  # never a pass by looking at nothing
    found = []
    for folder, _, names in os.walk(app):
        for name in sorted(names):
            path = pathlib.Path(folder) / name
            if not path.is_symlink():  # what it points to inside the app is looked at by itself
                found += [f"{mark} in {path.relative_to(app)}" for mark in marks_in(path)]
    return found


if __name__ == "__main__":
    if len(sys.argv) != 2:
        raise SystemExit(__doc__)
    found = problems(sys.argv[1])
    print("\n".join(found) if found else "no internal switches")
    raise SystemExit(1 if found else 0)

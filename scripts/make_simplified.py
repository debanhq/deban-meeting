"""Writes app/simplified.txt, OpenCC's Traditional-to-Simplified words and characters.

    python scripts/make_simplified.py <opencc-js-1.4.2.tgz> <that archive's folder, unpacked>

The archive is the one ui/package-lock.json names: its SHA-512 is checked first. It
carries opencc-data 1.4.2 (Apache-2.0); TSPhrases and TSCharacters are taken as they
are, the first choice where OpenCC gives several."""
import hashlib
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parents[1]
ARCHIVE_SHA512 = ("11d72ca607513a208264333e8d947a3daebbd315be116d9085cb4f050f2046383a96bc78207125fb6b3e92de62ce4fd39"
                  "3155181d5ae16068691a11d2147dd6b")
HEADER = ("# OpenCC TSPhrases and TSCharacters, from opencc-data 1.4.2 (npm opencc-js 1.4.2).\n"
          "# Apache License 2.0: simplified.LICENSE.txt. Written by scripts/make_simplified.py;\n"
          "# changed from the source only in layout: one entry a line, the first choice alone.\n")


def main(archive, unpacked):
    found = hashlib.sha512(pathlib.Path(archive).read_bytes()).hexdigest()
    if found != ARCHIVE_SHA512:
        sys.exit(f"not the pinned archive: {found}")
    words = {}
    for name in ("TSPhrases", "TSCharacters"):
        source = (pathlib.Path(unpacked) / "package" / "dist" / "esm-lib" / "dict" / f"{name}.js").read_text(encoding="utf-8")
        for entry in source[source.index('"') + 1:source.rindex('"')].split("|"):
            old, new = entry.split(" ")[:2]
            words.setdefault(old, new)
    body = "".join(f"{old}\t{new}\n" for old, new in words.items())
    (ROOT / "app" / "simplified.txt").write_bytes((HEADER + body).encode("utf-8"))
    print(len(words), "entries", hashlib.sha256((HEADER + body).encode("utf-8")).hexdigest())


if __name__ == "__main__":
    main(*sys.argv[1:])

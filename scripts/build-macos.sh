#!/bin/bash
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"
# The internal builds' switches are for our own runs alone: never compiled into this one.
case " $* ${SWIFTFLAGS:-} ${OTHER_SWIFT_FLAGS:-} ${DEBAN_SWIFT_FLAGS:-} " in
  *INTERNAL_BENCH*) echo 'INTERNAL_BENCH makes an internal build: it is never built or packaged this way.' >&2; exit 1 ;;
esac
command -v uv >/dev/null
command -v npm >/dev/null
command -v swiftc >/dev/null
[ "$(uname -s)" = Darwin ] && [ "$(uname -m)" = arm64 ] || { printf '%s\n' 'This build requires Apple Silicon macOS.' >&2; exit 1; }
TAG=20260901
VERSION=3.12.14
ARCHIVE="cpython-${VERSION}+${TAG}-aarch64-apple-darwin-install_only_stripped.tar.gz"
CHECKSUM=81a359f1cfadd4da11766534c5913791cea55f26e1bb902cacd2a531bb1e4b2b
CACHE="$ROOT/.build-cache"
mkdir -p "$CACHE" "$ROOT/dist"
# release (the default), trial or blind: see scripts/flavor.py.
FLAVOR="${DEBAN_FLAVOR:-release}"
STAGE="$(mktemp -d "$ROOT/dist/.deban-build.XXXXXXXX")"
trap 'rm -rf "$STAGE"' EXIT
APP="$STAGE/Deban.app"
if [ ! -f "$CACHE/$ARCHIVE" ]; then
  curl -fL --retry 3 "https://github.com/astral-sh/python-build-standalone/releases/download/$TAG/$ARCHIVE" -o "$CACHE/$ARCHIVE.part"
  mv "$CACHE/$ARCHIVE.part" "$CACHE/$ARCHIVE"
fi
printf '%s  %s\n' "$CHECKSUM" "$CACHE/$ARCHIVE" | shasum -a 256 -c -
npm --prefix ui ci --no-audit --no-fund
npm --prefix ui run build
mkdir -p "$APP/Contents/MacOS" "$APP/Contents/Resources/backend/approot/ui"
tar -xzf "$CACHE/$ARCHIVE" -C "$APP/Contents/Resources/backend"
PY="$APP/Contents/Resources/backend/python/bin/python3"
uv export --frozen --no-dev --no-emit-project --no-hashes --format requirements-txt --quiet -o "$CACHE/requirements.txt"
uv pip install --python "$PY" -r "$CACHE/requirements.txt"
cp -R app "$APP/Contents/Resources/backend/approot/"
find "$APP/Contents/Resources/backend/approot/app" -type d -name __pycache__ -prune -exec rm -rf {} +
cp main.py "$APP/Contents/Resources/backend/approot/"
cp -R ui/dist "$APP/Contents/Resources/backend/approot/ui/"
"$PY" -I scripts/flavor.py stage "$FLAVOR" "$APP/Contents/Resources/backend/approot"
# Match the production packaging: ship Deban's bytecode without its Python
# sources. Third-party sources stay intact because some libraries inspect them.
APPROOT="$APP/Contents/Resources/backend/approot"
"$PY" -m compileall -q -b -s "$APPROOT" -p . "$APPROOT/app" "$APPROOT"/*.py
find "$APPROOT/app" -type f -name '*.py' -delete
rm "$APPROOT"/*.py
find "$APPROOT/app" -type d -name __pycache__ -prune -exec rm -rf {} +
# The program an agent starts to look up meetings: Settings points agents at this file.
[ -f "$APPROOT/app/agent_mcp.pyc" ]
# OpenCC's tables for Chinese captions, with their licence.
[ -s "$APPROOT/app/simplified.txt" ] && [ -s "$APPROOT/app/simplified.LICENSE.txt" ]
[ -f "$APPROOT/main.pyc" ] && ! find "$APPROOT/app" -name '*.py' -print -quit | grep -q .
cp src-tauri/icons/icon.icns "$APP/Contents/Resources/AppIcon.icns"
cp native/mac/Info.plist "$APP/Contents/Info.plist"
"$PY" -I scripts/flavor.py plist "$FLAVOR" "$APP/Contents/Info.plist"
# The system's permission questions, in its language, naming the app as the system lists it.
APP_NAME="$(/usr/libexec/PlistBuddy -c 'Print :CFBundleDisplayName' "$APP/Contents/Info.plist")"
for language in en zh-Hans zh-Hant ja; do
  mkdir -p "$APP/Contents/Resources/$language.lproj"
  sed "s/{app}/$APP_NAME/g" "native/mac/lproj/$language.lproj/InfoPlist.strings" > "$APP/Contents/Resources/$language.lproj/InfoPlist.strings"
done
"$PY" -I scripts/flavor.py localize "$FLAVOR" "$APP/Contents/Resources"
BLIND_ONLY=()
[ "$FLAVOR" = blind ] && BLIND_ONLY=(-D BLIND_TEST blindtest/Blind.swift)
swiftc -O -target arm64-apple-macos15.0 ${BLIND_ONLY[@]+"${BLIND_ONLY[@]}"} native/mac/main.swift native/mac/NativeAudio.swift native/mac/SystemAudio.swift native/mac/SystemAudioHAL.swift native/mac/Files.swift native/mac/Quit.swift native/mac/Orca.swift native/mac/ServiceEnvironment.swift -o "$APP/Contents/MacOS/Deban"
# Signed ad-hoc unless a certificate is named in DEBAN_MAC_SIGN_ID: none is ever
# picked from the keychain. TCC identifies ad-hoc builds by their code hash, which
# changes on each build; naming the same Developer ID each time keeps the permissions.
SIGN_ID="${DEBAN_MAC_SIGN_ID:-}"
case "$SIGN_ID" in none|-) SIGN_ID="" ;; esac
if [ -n "$SIGN_ID" ] && security find-identity -v -p codesigning | grep -Fq "\"$SIGN_ID\""; then
  codesign --force --deep --sign "$SIGN_ID" "$APP"
else
  if [ -n "$SIGN_ID" ]; then printf '%s\n' "The certificate named in DEBAN_MAC_SIGN_ID was not found: $SIGN_ID" >&2; fi
  printf '%s\n' 'Using ad-hoc signing. macOS permissions may need to be granted again after a rebuild.' >&2
  codesign --force --deep --sign - "$APP"
fi
codesign --verify --deep --strict "$APP"
[ "$FLAVOR" = blind ] || "$PY" -I scripts/check_blind_free.py "$APP"
"$PY" -I scripts/check_bench_free.py "$APP"
OUT="$ROOT/dist/$("$PY" -I scripts/flavor.py name "$FLAVOR")"
rm -rf "$OUT"
mv "$APP" "$OUT"
APP="$OUT"
# Register only the complete bundle so Finder does not cache its placeholder.
LSREGISTER=/System/Library/Frameworks/CoreServices.framework/Frameworks/LaunchServices.framework/Support/lsregister
if [ "$FLAVOR" = release ] && [ -x "$LSREGISTER" ]; then "$LSREGISTER" -f "$APP" || true; fi
touch "$APP"
printf 'Built: %s\n' "$APP"

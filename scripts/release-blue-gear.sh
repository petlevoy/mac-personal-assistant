#!/bin/bash
# Icon-only release: retain the verified 0.4.3 executable and runtime byte-for-byte.
set -euo pipefail
cd "$(dirname "$0")/.."
base=/Users/viktor/Inij-ui-043/Inij.app
app="$PWD/build/Inij.app"
dmg=/Users/viktor/Desktop/Inij-0.4.4-arm64.dmg
[[ ! -e "$app" && ! -e "$dmg" ]]
codesign --verify --deep --strict "$base"
[[ "$(/usr/libexec/PlistBuddy -c 'Print CFBundleShortVersionString' "$base/Contents/Info.plist")" == 0.4.3 ]]
mkdir -p build verification
ditto "$base" "$app"
cp macos/Info.plist "$app/Contents/Info.plist"
xcrun swift macos/MakeIcon.swift "$PWD/build/AppIcon.iconset"
iconutil -c icns "$PWD/build/AppIcon.iconset" -o "$app/Contents/Resources/AppIcon.icns"
cmp "$base/Contents/MacOS/PersonalAssistant" "$app/Contents/MacOS/PersonalAssistant"
for path in backend/*.py; do cmp "$path" "$app/Contents/Resources/$path"; done
codesign --force --sign - "$app"
codesign --verify --deep --strict --verbose=2 "$app"
python_bin="$app/Contents/Resources/python/bin/python3"
"$python_bin" -I -B scripts/verify_bundle.py "$app"
"$python_bin" -I -B scripts/verify_native.py "$app" "$PWD/verification/native-smoke.json" --skip-keychain
mkdir build/dmg-stage
ditto "$app" build/dmg-stage/Inij.app
ln -s /Applications build/dmg-stage/Applications
hdiutil create -volname Inij -srcfolder build/dmg-stage -format UDZO "$dmg"
hdiutil verify "$dmg"
"$python_bin" -I -B scripts/verify_installer.py "$dmg" "$PWD/verification/installed-smoke.json"
hdiutil verify "$dmg"
stat -f '%N %z bytes' "$dmg"
shasum -a 256 "$dmg"
echo 'PASS: blue gear icon packaged; unchanged executable/backend; bundle/native/installer gates passed.'

#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")/.."
base=/Users/viktor/Inij-harness-046/source/build/Inij.app
app="$PWD/build/Inij.app"
dmg=/Users/viktor/Desktop/Inij-0.4.7-arm64.dmg
[[ ! -e "$dmg" ]]
codesign --verify --deep --strict "$base"
mkdir -p build verification
if [[ ! -e "$app" ]]; then ditto "$base" "$app"; fi
cp backend/*.py "$app/Contents/Resources/backend/"
cp macos/Info.plist "$app/Contents/Info.plist"
python_bin="$app/Contents/Resources/python/bin/python3"
"$python_bin" -I -B -m unittest discover -s tests -v > verification/backend-tests.log 2>&1
tail -5 verification/backend-tests.log
codesign --force --sign - "$app"
codesign --verify --deep --strict --verbose=2 "$app"
"$python_bin" -I -B scripts/verify_bundle.py "$app"
model=/Users/viktor/PersonalAssistant-diagnostics/real-chat/models/c9e7af6ca679e3289457/Qwen3-0.6B-Q8_0.gguf
"$python_bin" -I -B scripts/verify_existing_model.py "$app" "$model" | tee verification/real-model.json
"$python_bin" -I -B scripts/verify_adaptive_model.py "$app" "$model" "$PWD/verification/adaptive-real" | tee verification/adaptive-real.json
"$python_bin" -I -B scripts/verify_native.py "$app" "$PWD/verification/native-smoke.json" --skip-keychain
codesign --verify --deep --strict "$app"
mkdir -p build/dmg-stage
ditto "$app" build/dmg-stage/Inij.app
[[ -e build/dmg-stage/Applications ]] || ln -s /Applications build/dmg-stage/Applications
hdiutil create -volname Inij -srcfolder build/dmg-stage -format UDZO "$dmg"
hdiutil verify "$dmg"
"$python_bin" -I -B scripts/verify_installer.py "$dmg" "$PWD/verification/installed-smoke.json"
hdiutil verify "$dmg"
stat -f '%N %z bytes' "$dmg"
shasum -a 256 "$dmg"

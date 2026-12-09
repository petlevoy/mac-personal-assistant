#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")/.."
base=/Users/viktor/Inij-selection-048/source/build/Inij.app
app="$PWD/build/Inij.app"
dmg="$PWD/build/Inij-0.4.9-arm64.dmg"
mkdir -p build verification
if [[ ! -d "$app" ]]; then codesign --verify --deep --strict "$base"; ditto "$base" "$app"; fi
cp backend/*.py "$app/Contents/Resources/backend/"
cp macos/Info.plist "$app/Contents/Info.plist"
if [[ "${INIJ_SKIP_COMPILE:-0}" != 1 ]]; then
xcrun --sdk macosx swiftc -swift-version 5 -parse-as-library -O \
  -sdk "$(xcrun --sdk macosx --show-sdk-path)" -target arm64-apple-macosx13.0 \
  macos/Assistant.swift macos/SmokeTest.swift -o "$app/Contents/MacOS/PersonalAssistant" \
  -framework SwiftUI -framework AppKit -framework WebKit -framework Security -framework PDFKit -framework Vision
fi
python_bin="$app/Contents/Resources/python/bin/python3"
"$python_bin" -I -B -m unittest discover -s tests -v > verification/backend-tests.log 2>&1
tail -5 verification/backend-tests.log
codesign --force --sign - "$app"
codesign --verify --deep --strict "$app"
"$python_bin" -I -B scripts/verify_bundle.py "$app"
if [[ "${INIJ_SKIP_NATIVE:-0}" != 1 ]]; then
"$python_bin" -I -B scripts/verify_native.py "$app" "$PWD/verification/native-smoke.json" --skip-keychain
fi
model=/Users/viktor/PersonalAssistant-diagnostics/real-chat/models/c9e7af6ca679e3289457/Qwen3-0.6B-Q8_0.gguf
image=/Users/viktor/Inij-local-images-038/test-models/hyper-sd-v1_5-1step-q8_0.gguf
if [[ "${INIJ_SKIP_REAL_IMAGE:-0}" != 1 ]]; then
"$python_bin" -I -B scripts/verify_sequential_images.py "$app" "$model" "$image" "$PWD/verification/sequential" | tee verification/sequential.log
fi
codesign --verify --deep --strict "$app"
mkdir -p build/dmg-stage
ditto "$app" build/dmg-stage/Inij.app
[[ -L build/dmg-stage/Applications ]] || ln -s /Applications build/dmg-stage/Applications
hdiutil create -ov -volname Inij -srcfolder build/dmg-stage -format UDZO "$dmg"
hdiutil verify "$dmg"
"$python_bin" -I -B scripts/verify_installer.py "$dmg" "$PWD/verification/installed-smoke.json"
hdiutil verify "$dmg"
cp "$dmg" /Users/viktor/Desktop/Inij-0.4.9-arm64.dmg
cmp "$dmg" /Users/viktor/Desktop/Inij-0.4.9-arm64.dmg
stat -f '%N %z bytes' "$dmg"
shasum -a 256 "$dmg"

#!/bin/bash
# Engine-only update from verified 0.4.4. Does not install over user app or alter user data.
set -euo pipefail
cd "$(dirname "$0")/.."
base=/Users/viktor/Inij-icon-044/source/build/Inij.app
app="$PWD/build/Inij.app"
dmg=/Users/viktor/Desktop/Inij-0.4.5-arm64.dmg
assets="$PWD/../assets"
[[ ! -e "$app" && ! -e "$dmg" ]]
codesign --verify --deep --strict "$base"
[[ "$(/usr/libexec/PlistBuddy -c 'Print CFBundleShortVersionString' "$base/Contents/Info.plist")" == 0.4.4 ]]
archive="$assets/llama-b13007-bin-macos-arm64.tar.gz"
[[ "$(shasum -a 256 "$archive" | cut -d ' ' -f 1)" == 0b1f700ab0f40d4f147078c601a772503c4b70c02e93bff38b697917c6bbb60d ]]
mkdir -p build verification
ditto "$base" "$app"
# Keep old engine only outside the release bundle, in this isolated build tree.
mv "$app/Contents/Resources/llama" "$PWD/build/llama-b12475-baseline"
mkdir "$app/Contents/Resources/llama"
tar -xzf "$archive" --strip-components=1 -C "$app/Contents/Resources/llama"
cp backend/*.py "$app/Contents/Resources/backend/"
cp macos/Info.plist "$app/Contents/Info.plist"
cmp "$base/Contents/MacOS/PersonalAssistant" "$app/Contents/MacOS/PersonalAssistant"
cmp "$base/Contents/Resources/AppIcon.icns" "$app/Contents/Resources/AppIcon.icns"
python_bin="$app/Contents/Resources/python/bin/python3"
"$app/Contents/Resources/llama/llama-server" --version
"$python_bin" -I -B scripts/verify_qwen4_vocab.py "$app/Contents/Resources/llama/llama-tokenize" "$assets/qwen4-exact-vocab.gguf" "$assets/tokenizer-reference-cases.json" | tee verification/qwen4-vocab.json
"$python_bin" -I -B -m unittest discover -s tests -v
# Drop sample executables, preserving every dylib and symlink dependency.
"$python_bin" -I -B - "$app/Contents/Resources/llama" <<'PY'
import pathlib,sys
for f in pathlib.Path(sys.argv[1]).iterdir():
 if f.is_file() and not f.is_symlink() and f.name not in ('llama-server','LICENSE') and not f.name.endswith('.dylib'):f.unlink()
PY
while IFS= read -r -d '' item; do
 if file -b "$item" | grep -q 'Mach-O'; then codesign --force --sign - "$item"; fi
done < <(find "$app/Contents/Resources/llama" -type f -print0)
codesign --force --sign - "$app"
codesign --verify --deep --strict --verbose=2 "$app"
"$python_bin" -I -B scripts/verify_bundle.py "$app"
model=/Users/viktor/PersonalAssistant-diagnostics/real-chat/models/c9e7af6ca679e3289457/Qwen3-0.6B-Q8_0.gguf
"$python_bin" -I -B scripts/verify_existing_model.py "$app" "$model" | tee verification/real-model.json
"$python_bin" -I -B scripts/verify_native.py "$app" "$PWD/verification/native-smoke.json" --skip-keychain
codesign --verify --deep --strict --verbose=2 "$app"
mkdir build/dmg-stage
ditto "$app" build/dmg-stage/Inij.app
ln -s /Applications build/dmg-stage/Applications
hdiutil create -volname Inij -srcfolder build/dmg-stage -format UDZO "$dmg"
hdiutil verify "$dmg"
"$python_bin" -I -B scripts/verify_installer.py "$dmg" "$PWD/verification/installed-smoke.json"
hdiutil verify "$dmg"
stat -f '%N %z bytes' "$dmg"
shasum -a 256 "$dmg"
echo 'PASS: new engine, exact Qwen4 vocabulary/reference parity, actual Qwen3 inference, bundle/native/installer gates. Qwen4 full-weight inference NOT tested.'

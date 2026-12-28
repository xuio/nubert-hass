#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")"
app=".build/Nubert Desk.app"
mkdir -p "$app/Contents/MacOS"
cp Info.plist "$app/Contents/"
xcrun swiftc -O -swift-version 5 -target "$(uname -m)-apple-macos15.0" Sources/*.swift -o "$app/Contents/MacOS/NubertDesk"
codesign --force --timestamp=none --options runtime --sign "${SIGN_IDENTITY:--}" "$app"
codesign --verify --strict "$app"

#!/bin/sh
# Build the local conversation and sharing controls without a package manager.
set -eu
umask 077
dir=$(CDPATH='' cd -- "$(dirname "$0")" && pwd)
apps="$HOME/Applications"
name="Peer Room.app"
target="$apps/$name"
identifier=local.agent-peer.room
version=$(/usr/bin/sed -nE 's/^__version__ = "([0-9]+\.[0-9]+\.[0-9]+)"$/\1/p' "$dir/../__init__.py")
if [ -z "$version" ]; then echo "Missing Peer release version." >&2; exit 1; fi
mkdir -p "$apps"
if [ -L "$target" ] || { [ -e "$target" ] && [ "$(/usr/bin/plutil -extract CFBundleIdentifier raw "$target/Contents/Info.plist")" != "$identifier" ]; }; then
    echo "Refusing to replace an unrelated app." >&2
    exit 1
fi
stage=$(mktemp -d "$apps/.peer-room.XXXXXXXX")
trap 'rm -rf "$stage"' EXIT
bundle="$stage/$name/Contents"
mkdir -p "$bundle/MacOS" "$bundle/Resources"
cp "$dir/PeerRoom.icns" "$bundle/Resources/PeerRoom.icns"
python3 -I "$dir/../install_peer.py" --room-engine "$bundle/Resources/questions.pyz"
cat > "$bundle/Info.plist" <<EOF
<?xml version="1.0" encoding="UTF-8"?>
<plist version="1.0"><dict>
<key>CFBundleIdentifier</key><string>$identifier</string>
<key>CFBundleIconFile</key><string>PeerRoom.icns</string>
<key>CFBundleName</key><string>Peer Room</string>
<key>CFBundleExecutable</key><string>PeerRoom</string>
<key>CFBundlePackageType</key><string>APPL</string>
<key>CFBundleVersion</key><string>9</string>
<key>CFBundleShortVersionString</key><string>$version</string>
<key>LSMinimumSystemVersion</key><string>14.0</string>
<key>NSHighResolutionCapable</key><true/>
</dict></plist>
EOF
build_arch() {
    /usr/bin/swiftc -parse-as-library -O -target "$1-apple-macosx14.0" \
        -file-prefix-map "$dir"=. -debug-prefix-map "$dir"=. \
        "$dir/PeerRoom.swift" "$dir/Alerts.swift" "$dir/Conversations.swift" \
        "$dir/Sharing.swift" "$dir/Updates.swift" "$dir/Questions.swift" "$dir/QuestionHistory.swift" -o "$2"
}
if [ "${1:-}" = --universal ]; then
    build_arch arm64 "$stage/arm64"
    build_arch x86_64 "$stage/x86_64"
    /usr/bin/lipo -create "$stage/arm64" "$stage/x86_64" -output "$bundle/MacOS/PeerRoom"
else
    build_arch "$(uname -m)" "$bundle/MacOS/PeerRoom"
fi
/usr/bin/codesign --force --sign - "$stage/$name"
/usr/bin/codesign --verify --strict "$stage/$name"
if [ -d "$target" ]; then mv "$target" "$stage/previous"; fi
if ! mv "$stage/$name" "$target"; then
    if [ -d "$stage/previous" ]; then mv "$stage/previous" "$target"; fi
    exit 1
fi
printf '%s\n' "$target"

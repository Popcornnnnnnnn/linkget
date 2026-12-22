#!/bin/bash
# Build, sign and notarize LinkGet.app on the maintainer's Mac, add it to the draft release that
# release.yml made for this version, and publish that release. Usage: scripts/publish_app.sh NOTES.md
set -euo pipefail

[[ $# -eq 1 && -s "$1" ]] || { echo "Usage: scripts/publish_app.sh NOTES.md" >&2; exit 2; }
notes="$(cd "$(dirname "$1")" && pwd)/$(basename "$1")"
cd "$(dirname "$0")/.."
version="$(sed -n 's/^VERSION = "\(.*\)"$/\1/p' src/linkget/version.py)"
tag="v$version"
profile="${LINKGET_NOTARY_PROFILE:-port-tools-notary}"
repo="Popcornnnnnnnn/linkget"

[[ -z "$(git status --porcelain)" ]] || { echo "Commit all changes before publishing." >&2; exit 1; }
[[ "$(git rev-parse HEAD)" == "$(git rev-parse "$tag^{commit}")" ]] || { echo "Check out $tag first." >&2; exit 1; }
[[ "$(gh release view "$tag" --repo "$repo" --json isDraft --jq .isDraft)" == true ]] || { echo "$tag has no draft release." >&2; exit 1; }
identity="$(security find-identity -v -p codesigning | sed -n 's/.*"\(Developer ID Application:.*\)"/\1/p' | head -1)"
[[ -n "$identity" ]] || { echo "No Developer ID Application certificate in the login keychain." >&2; exit 1; }
xcrun notarytool history --keychain-profile "$profile" >/dev/null

out="$PWD/dist/release-$version"
[[ ! -e "$out" ]] || { echo "$out already exists; move it away first." >&2; exit 1; }
mkdir -p "$out/assets"
(cd macos/MenuBar && swift test)
python3 macos/MenuBar/build.py "$out" --arch arm64 --with-pan --dmg --zip --identity "$identity" --notary-profile "$profile"

gh release download "$tag" --repo "$repo" --dir "$out/assets"
(cd "$out/assets" && shasum -a 256 -c SHA256SUMS.txt && rm SHA256SUMS.txt)
mv "$out"/LinkGet-macOS-arm64.{dmg,app.zip} "$out/assets/"
(cd "$out/assets" && shasum -a 256 -- * > "$out/SHA256SUMS.txt")
gh release upload "$tag" --repo "$repo" --clobber "$out"/assets/LinkGet-macOS-arm64.* "$out/SHA256SUMS.txt"
gh release edit "$tag" --repo "$repo" --title "LinkGet $tag" --notes-file "$notes" --draft=false --latest
echo "Published $tag. Files: $out"

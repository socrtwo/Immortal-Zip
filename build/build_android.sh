#!/usr/bin/env bash
# Build an Android APK that wraps the Immortal-Zip PWA via Bubblewrap (TWA).
# Runs on an Ubuntu CI runner with JDK 17 + Android SDK installed.
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"

PAGES_HOST="${PAGES_HOST:-socrtwo.github.io/Immortal-Zip}"
KEYSTORE_PASS="${KEYSTORE_PASS:-immortal-zip}"

# The release tag is the version of record here as it is for every other
# platform (see build/stamp_version.py). Falling back to the manifest's own
# appVersionName keeps a bare local run working.
VERSION="${IMMORTAL_ZIP_VERSION:-}"
VERSION="${VERSION#v}"
if [ -z "$VERSION" ]; then
  VERSION="$(python3 -c "import json;print(json.load(open('build/twa-manifest.json')).get('appVersionName','1.0.0'))")"
fi

WORK="$ROOT/dist/android"
rm -rf "$WORK"
mkdir -p "$WORK"
cd "$WORK"

# Patch the manifest with the actual host.
sed "s|REPLACE_WITH_YOUR_PAGES_HOST|${PAGES_HOST}|g" "$ROOT/build/twa-manifest.json" > twa-manifest.json

# Generate a release keystore (self-signed) if one isn't provided.
if [ ! -f "$ROOT/android.keystore" ]; then
  keytool -genkeypair -v \
    -keystore android.keystore \
    -alias android \
    -keyalg RSA -keysize 2048 -validity 36500 \
    -storepass "$KEYSTORE_PASS" -keypass "$KEYSTORE_PASS" \
    -dname "CN=Immortal-Zip, OU=Releases, O=Immortal-Zip, L=, S=, C=US"
else
  cp "$ROOT/android.keystore" android.keystore
fi

# Bubblewrap workflow.
# Pre-seed the Bubblewrap config so the CLI never asks the interactive
# "Do you want Bubblewrap to install the JDK?" question that hangs CI.
mkdir -p "$HOME/.bubblewrap"
cat > "$HOME/.bubblewrap/config.json" <<EOF
{
  "jdkPath": "${JAVA_HOME}",
  "androidSdkPath": "${ANDROID_HOME:-${ANDROID_SDK_ROOT}}"
}
EOF

# Pinned, because each Bubblewrap release hard-codes the one Android
# build-tools version it runs zipalign and apksigner from (36.1.0 for this
# release). Unpinned, a new Bubblewrap could ask for a version the CI job has
# not installed. When changing this, change the build-tools version in the
# android job of .github/workflows/release.yml to match.
BUBBLEWRAP_VERSION="1.28.1"
npm install --no-fund --no-audit "@bubblewrap/cli@${BUBBLEWRAP_VERSION}"

# Sanity-check that the published manifest is reachable before bubblewrap
# tries to parse it — otherwise we get a confusing "<!DOCTYPE" JSON error.
MANIFEST_URL="https://${PAGES_HOST}/manifest.webmanifest"
echo ">>> Verifying ${MANIFEST_URL} is reachable"
if ! curl --fail --location --silent --show-error \
       --retry 5 --retry-delay 5 \
       "${MANIFEST_URL}" >/dev/null; then
  cat <<EOF >&2

ERROR: Could not fetch the PWA manifest at
  ${MANIFEST_URL}

Bubblewrap needs this to build the Android TWA. The most common cause is
that GitHub Pages has not been enabled for this repository yet. To fix:

  1. Open Settings → Pages on the repo.
  2. Under "Build and deployment", set Source to "GitHub Actions".
  3. Re-run the "Deploy Pages" workflow (Actions tab → Deploy Pages →
     Run workflow), and confirm \${MANIFEST_URL} returns JSON in a
     browser.
  4. Re-run this release workflow.

EOF
  exit 1
fi

# Provide the keystore passwords through the environment so `bubblewrap
# build` never stops to prompt for them.
export BUBBLEWRAP_KEYSTORE_PASSWORD="$KEYSTORE_PASS"
export BUBBLEWRAP_KEY_PASSWORD="$KEYSTORE_PASS"

# IMPORTANT: do NOT run the interactive `bubblewrap init`. Its first prompt
# is the free-text Application ID, and piping `yes` into it answered "y" —
# an invalid packageId with no "." — so Bubblewrap looped forever on
#   ">> packageId must have at least 2 sections separated by '.'"
# (flooding the log with "y"s) until the job timed out. Instead we drop in
# our own complete, pre-validated twa-manifest.json (valid packageId +
# signingKey) and generate the project from it non-interactively.
cp "$ROOT/build/twa-manifest.json" ./twa-manifest.json
sed -i "s|REPLACE_WITH_YOUR_PAGES_HOST|${PAGES_HOST}|g" twa-manifest.json

# Stamp the release version into the staged manifest so the APK's own
# versionName, its versionCode and the output filename all come from one
# value instead of the manifest's stale literals.
#
# versionCode is derived from the version: 1.0.16 -> 10016. Android installs
# an update only when its versionCode is not lower than the installed one, so
# it has to rise with every release. It used to be 2 in every APK: the
# manifest says 1 and `bubblewrap update` added one on each build.
#
# Edited as JSON rather than with sed: a malformed manifest makes Bubblewrap
# fail with an opaque parse error.
python3 - "$VERSION" <<'PY'
import json
import re
import sys

version = sys.argv[1]
match = re.match(r"(\d+)\.(\d+)\.(\d+)", version)
if not match:
    raise SystemExit(f"build_android: cannot derive a versionCode from version {version!r}")
major, minor, patch = (int(part) for part in match.groups())
if minor > 99 or patch > 99:
    raise SystemExit(
        f"build_android: version {version!r} does not fit the versionCode scheme "
        "(major*10000 + minor*100 + patch needs minor and patch below 100)"
    )
version_code = major * 10000 + minor * 100 + patch

path = "twa-manifest.json"
with open(path, encoding="utf-8") as handle:
    manifest = json.load(handle)
manifest["appVersionName"] = version
# Bubblewrap reads the versionName from "appVersion"; "appVersionName" is
# only this repository's own record of it. With --skipVersionUpgrade nothing
# else supplies the name, so a manifest without "appVersion" builds an APK
# whose versionName is empty.
manifest["appVersion"] = version
manifest["appVersionCode"] = version_code
with open(path, "w", encoding="utf-8") as handle:
    json.dump(manifest, handle, indent=2)
    handle.write("\n")
print(f"twa-manifest.json appVersionName set to {version}, appVersionCode to {version_code}")
PY

# Scaffold/refresh the Android project from the manifest, then build + sign.
#
# --skipVersionUpgrade makes `bubblewrap update` keep the appVersionName and
# appVersionCode stamped above. Without it Bubblewrap asks for a versionName
# on stdin and adds one to appVersionCode.
#
# Bubblewrap can still stop on some other prompt. A finite run of blank lines
# accepts the default of any such prompt and then ends, where an open stdin
# would hang the job and `yes` would answer "y" to free-text questions. A
# finite feeder also exits 0, so the pipeline stays pipefail-safe.
answers() { printf '\n%.0s' {1..20}; }
answers | npx bubblewrap update --skipVersionUpgrade
answers | npx bubblewrap build --skipPwaValidation

APK_OUT="$ROOT/dist/Immortal-Zip-${VERSION}.apk"
mkdir -p "$(dirname "$APK_OUT")"
cp app-release-signed.apk "$APK_OUT" 2>/dev/null \
  || cp app/build/outputs/apk/release/app-release.apk "$APK_OUT" 2>/dev/null \
  || {
       echo "ERROR: Bubblewrap did not produce an APK. Searched:" >&2
       echo "  app-release-signed.apk" >&2
       echo "  app/build/outputs/apk/release/app-release.apk" >&2
       find . -name '*.apk' -print >&2 || true
       exit 1
     }

echo ">>> Done."
ls -lh "$APK_OUT"

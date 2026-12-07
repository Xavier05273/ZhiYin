#!/usr/bin/env bash
# Build macOS .pkg installer using built-in pkgbuild & productbuild
# Run on macOS: bash packaging/macos/build_pkg.sh
set -euo pipefail

if [ "$(uname -s)" != "Darwin" ]; then
    echo "Error: build_pkg.sh must be run on macOS (requires pkgbuild and productbuild)." >&2
    exit 1
fi

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PKG_ROOT="$(cd "$SCRIPT_DIR/../.." && pwd)"
VERSION="${ZHIYIN_VERSION:-1.0.0-beta}"
ARCH="${ZHIYIN_ARCH:-$(uname -m)}"
case "$ARCH" in
    aarch64|arm64) ARCH="arm64" ;;
    x86_64|amd64|x64) ARCH="x86_64" ;;
esac

STAGE_DIR="$(mktemp -d /tmp/zhiyin_pkg_stage_XXXXXX)"
SCRIPTS_DIR="$(mktemp -d /tmp/zhiyin_pkg_scripts_XXXXXX)"
DIST_DIR="$PKG_ROOT/dist"
mkdir -p "$DIST_DIR"

cleanup() {
    rm -rf "$STAGE_DIR" "$SCRIPTS_DIR"
}
trap cleanup EXIT

APP_SUPPORT="$STAGE_DIR/Library/Application Support/ZhiYin"
mkdir -p "$APP_SUPPORT"

cp "$PKG_ROOT/README.md" "$PKG_ROOT/LICENSE" "$PKG_ROOT/requirements.txt" "$APP_SUPPORT/"
cp -R "$PKG_ROOT/ime_engine" "$APP_SUPPORT/"
cp -R "$PKG_ROOT/scripts" "$APP_SUPPORT/"
cp -R "$PKG_ROOT/fcitx5_plugin" "$APP_SUPPORT/"
mkdir -p "$APP_SUPPORT/packaging/macos"
cp "$PKG_ROOT/packaging/macos/build_fcitx5_plugin.sh" "$APP_SUPPORT/packaging/macos/"
mkdir -p "$APP_SUPPORT/models"
cp -R "$PKG_ROOT/models/"* "$APP_SUPPORT/models/" 2>/dev/null || true
rm -rf "$APP_SUPPORT/ime_engine/__pycache__" "$APP_SUPPORT/scripts/__pycache__"
rm -f "$APP_SUPPORT/models/user_memory.db"*

# No standalone InputMethodKit .app is shipped: the macOS frontend host is
# fcitx5-macos (installed separately by the user) and ZhiYin ships as its
# Fcitx5 plugin, built on the user's machine by the postinstall script
# (packaging/macos/build_fcitx5_plugin.sh) when Fcitx5.app is present.

cp "$SCRIPT_DIR/postinstall" "$SCRIPTS_DIR/postinstall"
chmod +x "$SCRIPTS_DIR/postinstall"

COMPONENT_PKG="$DIST_DIR/ZhiYin-component.pkg"
FINAL_PKG="$DIST_DIR/ZhiYin-macos-${ARCH}-${VERSION}.pkg"

pkgbuild \
    --root "$STAGE_DIR" \
    --scripts "$SCRIPTS_DIR" \
    --identifier "com.zhiyin.ime" \
    --version "$VERSION" \
    --install-location "/" \
    "$COMPONENT_PKG"

productbuild \
    --package "$COMPONENT_PKG" \
    "$FINAL_PKG"

rm -f "$COMPONENT_PKG"
echo "Built macOS installer package: $FINAL_PKG"

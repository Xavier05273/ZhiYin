#!/usr/bin/env bash
# ZhiYin - macOS Fcitx5 plugin builder
#
# Strategy: instead of shipping our own InputMethodKit frontend, depend on
# fcitx5-macos (小企鹅输入法, https://github.com/fcitx/fcitx5-macos) as the
# macOS frontend host -- the same role PIME plays on Windows. Its
# InputMethodKit frontend loads Fcitx5 addons, so the existing
# fcitx5_plugin/ addon (shared with Linux) is built against the headers /
# CMake package inside Fcitx5.app and installed into ~/Library/fcitx5,
# which Fcitx5.app scans (FCITX_ADDON_DIRS / XDG_DATA_DIRS).
#
# Prerequisites on the Mac:
#   - fcitx5-macos installed (>= 13.3): /Library/Input Methods/Fcitx5.app
#     (or ~/Library/Input Methods/Fcitx5.app)
#   - Xcode Command Line Tools (C++ compiler)
#   - cmake
#
# Usage:
#   bash packaging/macos/build_fcitx5_plugin.sh [--install] [--arch ARCH]
#
#     --install   copy the built plugin into ~/Library/fcitx5
#     --arch ARCH arm64 (default: uname -m) or x86_64
#
# Outputs:
#   dist/fcitx5-macos-stage/<arch>/        staged lib/ + share/ tree
#   dist/zhiyin-fcitx5-macos-<arch>.tar.bz2  same tree, for manual install
#                                            (extract into ~/Library/fcitx5)
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]:-$0}")" && pwd)"
PKG_ROOT="$(cd "$SCRIPT_DIR/../.." && pwd)"
ARCH="$(uname -m)"
INSTALL=0

for arg in "$@"; do
    case "$arg" in
        --install) INSTALL=1 ;;
        --arch) shift; ARCH="${1:-$ARCH}" ;;
        x86_64|arm64) ARCH="$arg" ;;
        -h|--help)
            echo "Usage: bash packaging/macos/build_fcitx5_plugin.sh [--install] [--arch ARCH]"
            exit 0
            ;;
        *) ;;
    esac
done
case "$ARCH" in
    aarch64|arm64) ARCH="arm64" ;;
    x86_64|amd64) ARCH="x86_64" ;;
esac

# 1. Locate the fcitx5-macos frontend host (its dev files drive the build,
#    same approach as fcitx-contrib/fcitx5-macos-plugins common.sh).
APP_CONTENTS=""
for cand in "${FCITX5_MACOS_ROOT:-}" \
            "/Library/Input Methods/Fcitx5.app/Contents" \
            "$HOME/Library/Input Methods/Fcitx5.app/Contents"; do
    if [ -n "$cand" ] && [ -d "$cand" ]; then
        APP_CONTENTS="$cand"
        break
    fi
done
if [ -z "$APP_CONTENTS" ]; then
    echo "Error: Fcitx5.app not found in /Library/Input Methods or ~/Library/Input Methods." >&2
    echo "macOS frontend host is fcitx5-macos; install it first:" >&2
    echo "  https://github.com/fcitx/fcitx5-macos (installer, macOS >= 13.3)" >&2
    echo "then add Fcitx5 under System Settings > Keyboard > Input Sources and re-run." >&2
    exit 2
fi
echo "[fcitx5-macos] frontend host: $APP_CONTENTS"

if ! command -v cmake >/dev/null 2>&1; then
    echo "Error: cmake not found. Install with: brew install cmake" >&2
    exit 2
fi

BUILD_DIR="$PKG_ROOT/dist/fcitx5-macos-build/$ARCH"
STAGE_DIR="$PKG_ROOT/dist/fcitx5-macos-stage/$ARCH"
rm -rf "$STAGE_DIR"
mkdir -p "$STAGE_DIR" "$PKG_ROOT/dist"

# 2. Configure against the Fcitx5.app dev files.
export PKG_CONFIG_PATH="$APP_CONTENTS/lib/pkgconfig${PKG_CONFIG_PATH:+:$PKG_CONFIG_PATH}"
cmake -S "$PKG_ROOT/fcitx5_plugin" -B "$BUILD_DIR" \
    -DCMAKE_BUILD_TYPE=Release \
    -DCMAKE_INSTALL_PREFIX="$STAGE_DIR" \
    -DCMAKE_INSTALL_LIBDIR=lib \
    -DCMAKE_FIND_ROOT_PATH="$APP_CONTENTS" \
    -DCMAKE_OSX_ARCHITECTURES="$ARCH" \
    -DCMAKE_OSX_DEPLOYMENT_TARGET=13.3

# 3. Build + stage lib/fcitx5/zhiyin.so and share/fcitx5/{addon,inputmethod}/*.conf
cmake --build "$BUILD_DIR"
cmake --install "$BUILD_DIR"

PLUGIN_SO="$(find "$STAGE_DIR" -name 'zhiyin.so' -o -name 'libzhiyin.so' | head -n 1)"
if [ -z "$PLUGIN_SO" ]; then
    echo "Error: built plugin library not found under $STAGE_DIR" >&2
    exit 1
fi
echo "[fcitx5-macos] built: $PLUGIN_SO"

# 4. Tarball for manual install / Plugin Manager.
TARBALL="$PKG_ROOT/dist/zhiyin-fcitx5-macos-$ARCH.tar.bz2"
tar -C "$STAGE_DIR" -cjf "$TARBALL" lib share
echo "[fcitx5-macos] tarball: $TARBALL"

# 5. Optional: install straight into the user plugin directory Fcitx5 scans.
if [ "$INSTALL" -eq 1 ]; then
    DEST="$HOME/Library/fcitx5"
    mkdir -p "$DEST/lib/fcitx5" "$DEST/share/fcitx5/addon" "$DEST/share/fcitx5/inputmethod"
    cp -f "$STAGE_DIR"/lib/fcitx5/*.so "$DEST/lib/fcitx5/" 2>/dev/null || true
    cp -f "$STAGE_DIR"/share/fcitx5/addon/*.conf "$DEST/share/fcitx5/addon/" 2>/dev/null || true
    cp -f "$STAGE_DIR"/share/fcitx5/inputmethod/*.conf "$DEST/share/fcitx5/inputmethod/" 2>/dev/null || true
    echo "[fcitx5-macos] installed to: $DEST"
    echo "[fcitx5-macos] next: restart Fcitx5 (menu > Restart, or: killall Fcitx5; open '/Library/Input Methods/Fcitx5.app')"
    echo "[fcitx5-macos] then enable 'ZhiYin' in the Fcitx5 input method config."
fi

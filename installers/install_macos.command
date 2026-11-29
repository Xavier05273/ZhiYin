#!/usr/bin/env bash
# ZhiYin (AI 智慧注音輸入法) - macOS 一鍵安裝腳本 (.command 可直接於 Finder 雙擊執行)
set -euo pipefail

REPO_URL="${ZHIYIN_REPO_URL:-https://github.com/Xavier05273/ZhiYin.git}"
REPO_TAR_URL="${ZHIYIN_TAR_URL:-https://github.com/Xavier05273/ZhiYin/archive/refs/heads/main.tar.gz}"
DEFAULT_INSTALL_DIR="${ZHIYIN_HOME:-$HOME/Library/Application Support/ZhiYin}"

SKIP_MODELS=0
START_DAEMON=1
INSTALL_LAUNCHAGENT=0

for arg in "$@"; do
    case "$arg" in
        --skip-models) SKIP_MODELS=1 ;;
        --no-start) START_DAEMON=0 ;;
        --launchagent) INSTALL_LAUNCHAGENT=1 ;;
        -h|--help)
            cat <<'EOF'
ZhiYin (AI 智慧注音輸入法) macOS 一鍵安裝腳本

用法: bash install_macos.command [選項] (或於 Finder 直接雙擊執行)
  --skip-models   略過模型權重下載
  --no-start      安裝完成後不自動啟動背景推論伺服器
  --launchagent   建立 LaunchAgent 實現登入時自動啟動
  -h, --help      顯示此說明
EOF
            exit 0
            ;;
    esac
done

echo "=================================================="
echo "  AI 智慧注音輸入法 (ZhiYin / Neural Bopomofo)"
echo "  macOS 一鍵安裝程式"
echo "=================================================="
echo ""

# 1. 檢查 Xcode Command Line Tools 與 Python 3
if ! xcode-select -p >/dev/null 2>&1; then
    echo "[提示] 尚未安裝 Xcode Command Line Tools (編譯 kenlm 需要)。"
    echo "       正在觸發系統安裝視窗，請完成安裝後重新執行本腳本..."
    xcode-select --install || true
    exit 1
fi

if ! command -v python3 >/dev/null 2>&1; then
    if command -v brew >/dev/null 2>&1; then
        echo "[1/4] 透過 Homebrew 安裝 Python 3..."
        brew install python
    else
        echo "Error: 未偵測到 python3，請先安裝 Homebrew (https://brew.sh) 後執行 brew install python。" >&2
        exit 1
    fi
fi

# 2. 偵測本地專案目錄或自動下載
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]:-$0}")" && pwd)"
PKG_ROOT=""

if [ -f "$SCRIPT_DIR/scripts/setup_macos.sh" ]; then
    PKG_ROOT="$SCRIPT_DIR"
elif [ -f "$(dirname "$SCRIPT_DIR")/scripts/setup_macos.sh" ]; then
    PKG_ROOT="$(dirname "$SCRIPT_DIR")"
fi

if [ -z "$PKG_ROOT" ]; then
    PKG_ROOT="$DEFAULT_INSTALL_DIR"
    echo "[2/4] 未偵測到本地專案目錄，將安裝至: $PKG_ROOT"
    if [ -d "$PKG_ROOT/.git" ]; then
        echo "      更新現有專案..."
        git -C "$PKG_ROOT" pull --ff-only || true
    else
        mkdir -p "$(dirname "$PKG_ROOT")"
        if command -v git >/dev/null 2>&1; then
            git clone --depth 1 "$REPO_URL" "$PKG_ROOT"
        else
            TMP_TAR="$(mktemp /tmp/zhiyin_XXXXXX.tar.gz)"
            curl -fsSL "$REPO_TAR_URL" -o "$TMP_TAR"
            mkdir -p "$PKG_ROOT"
            tar -xzf "$TMP_TAR" -C "$PKG_ROOT" --strip-components=1
            rm -f "$TMP_TAR"
        fi
    fi
else
    echo "[2/4] 使用本地專案目錄: $PKG_ROOT"
fi

# 3. 執行 setup_macos.sh (建立 .venv、安裝 pip 套件、下載模型)
echo "[3/4] 建置 Python 環境並下載模型..."
SETUP_ARGS=()
if [ "$SKIP_MODELS" -eq 1 ]; then
    SETUP_ARGS+=(--skip-models)
fi
bash "$PKG_ROOT/scripts/setup_macos.sh" "${SETUP_ARGS[@]}"

# 3b. 若壓縮包內含已編譯的 InputMethodKit .app，則安裝至 ~/Library/Input Methods/ 並向系統註冊
for app_candidate in "$PKG_ROOT/ZhiYin.app" "$PKG_ROOT/macos_ime/ZhiYin.app"; do
    if [ -d "$app_candidate" ]; then
        IM_DIR="$HOME/Library/Input Methods"
        TARGET_APP="$IM_DIR/ZhiYin.app"
        echo "      安裝 macOS 輸入法前端至 $TARGET_APP..."
        mkdir -p "$IM_DIR"
        rm -rf "$TARGET_APP"
        cp -R "$app_candidate" "$TARGET_APP"
        xattr -cr "$TARGET_APP" 2>/dev/null || true
        if command -v swift >/dev/null 2>&1; then
            swift -e "import Carbon; let u = URL(fileURLWithPath: \"$TARGET_APP\"); TISRegisterInputSource(u as CFURL)" 2>/dev/null || true
        fi
        break
    fi
done

# 4. 啟動背景服務或建立 LaunchAgent
if [ "$INSTALL_LAUNCHAGENT" -eq 1 ]; then
    echo "[4/4] 建立 macOS LaunchAgent (開機自動啟動)..."
    PLIST_DIR="$HOME/Library/LaunchAgents"
    PLIST_PATH="$PLIST_DIR/com.zhiyin.ime.plist"
    mkdir -p "$PLIST_DIR"
    cat > "$PLIST_PATH" <<EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
    <key>Label</key>
    <string>com.zhiyin.ime</string>
    <key>ProgramArguments</key>
    <array>
        <string>$PKG_ROOT/.venv/bin/python</string>
        <string>$PKG_ROOT/ime_engine/server.py</string>
    </array>
    <key>WorkingDirectory</key>
    <string>$PKG_ROOT</string>
    <key>RunAtLoad</key>
    <true/>
    <key>KeepAlive</key>
    <true/>
    <key>StandardOutPath</key>
    <string>/tmp/neural_bopomofo_ime.log</string>
    <key>StandardErrorPath</key>
    <string>/tmp/neural_bopomofo_ime.log</string>
</dict>
</plist>
EOF
    launchctl unload "$PLIST_PATH" 2>/dev/null || true
    launchctl load "$PLIST_PATH"
    echo "      已載入 LaunchAgent: $PLIST_PATH"
elif [ "$START_DAEMON" -eq 1 ]; then
    echo "[4/4] 啟動背景推論伺服器 (127.0.0.1:18493)..."
    bash "$PKG_ROOT/scripts/start_daemon.sh"
fi

echo ""
echo "macOS 安裝完成！"
echo "  專案位置:     $PKG_ROOT"
echo "  互動測試 CLI: \"$PKG_ROOT/.venv/bin/python\" \"$PKG_ROOT/scripts/cli_test.py\" --interactive"
echo "  啟動服務:     bash \"$PKG_ROOT/scripts/start_daemon.sh\""
echo "  停止服務:     bash \"$PKG_ROOT/scripts/stop_daemon.sh\""
echo ""
echo "提醒：PIME 為 Windows 專用框架，macOS 上推論引擎會以背景 TCP 服務 (127.0.0.1:18493) 與 CLI 模式運作。"

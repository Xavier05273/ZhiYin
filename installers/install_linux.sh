#!/usr/bin/env bash
# ZhiYin - Linux 一鍵安裝腳本
# 支援本地專案目錄執行，或獨立下載後一鍵執行。
set -euo pipefail

REPO_URL="${ZHIYIN_REPO_URL:-https://github.com/Xavier05273/ZhiYin.git}"
REPO_TAR_URL="${ZHIYIN_TAR_URL:-https://github.com/Xavier05273/ZhiYin/archive/refs/heads/main.tar.gz}"
DEFAULT_INSTALL_DIR="${ZHIYIN_HOME:-$HOME/.local/share/ZhiYin}"

SKIP_DEPS=0
SKIP_MODELS=0
START_DAEMON=1
INSTALL_SYSTEMD=0

for arg in "$@"; do
    case "$arg" in
        --skip-deps) SKIP_DEPS=1 ;;
        --skip-models) SKIP_MODELS=1 ;;
        --no-start) START_DAEMON=0 ;;
        --systemd) INSTALL_SYSTEMD=1 ;;
        -h|--help)
            cat <<'EOF'
ZhiYin Linux 一鍵安裝腳本

用法: bash install_linux.sh [選項]
  --skip-deps     略過系統套件 (apt/dnf/pacman) 自動安裝
  --skip-models   略過模型權重下載
  --no-start      安裝完成後不自動啟動背景推論伺服器
  --systemd       建立並啟用 systemd 使用者服務 (開機自動啟動)
  -h, --help      顯示此說明
EOF
            exit 0
            ;;
    esac
done

echo "=================================================="
echo "  ZhiYin"
echo "  Linux 一鍵安裝程式"
echo "=================================================="
echo ""

# 1. 偵測本地專案目錄或自動下載
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]:-$0}")" && pwd)"
PKG_ROOT=""

if [ -f "$SCRIPT_DIR/scripts/setup_linux.sh" ]; then
    PKG_ROOT="$SCRIPT_DIR"
elif [ -f "$(dirname "$SCRIPT_DIR")/scripts/setup_linux.sh" ]; then
    PKG_ROOT="$(dirname "$SCRIPT_DIR")"
fi

if [ -z "$PKG_ROOT" ]; then
    PKG_ROOT="$DEFAULT_INSTALL_DIR"
    echo "[0/4] 未偵測到本地專案目錄，將安裝至: $PKG_ROOT"
    if [ -d "$PKG_ROOT/.git" ]; then
        echo "      更新現有專案..."
        git -C "$PKG_ROOT" pull --ff-only || true
    else
        mkdir -p "$(dirname "$PKG_ROOT")"
        if command -v git >/dev/null 2>&1; then
            git clone --depth 1 "$REPO_URL" "$PKG_ROOT"
        else
            echo "      未安裝 git，改用 tarball 下載..."
            TMP_TAR="$(mktemp /tmp/zhiyin_XXXXXX.tar.gz)"
            if command -v curl >/dev/null 2>&1; then
                curl -fsSL "$REPO_TAR_URL" -o "$TMP_TAR"
            elif command -v wget >/dev/null 2>&1; then
                wget -qO "$TMP_TAR" "$REPO_TAR_URL"
            else
                echo "Error: 需要 git、curl 或 wget 以下載專案。" >&2
                exit 1
            fi
            mkdir -p "$PKG_ROOT"
            tar -xzf "$TMP_TAR" -C "$PKG_ROOT" --strip-components=1
            rm -f "$TMP_TAR"
        fi
    fi
else
    echo "[0/4] 使用本地專案目錄: $PKG_ROOT"
fi

# 2. 自動安裝系統相依套件 (python3, venv；僅在沒有內附預編譯 wheel 時才需要編譯器工具鏈)
HAVE_WHEELHOUSE=0
if compgen -G "$PKG_ROOT/wheelhouse/*.whl" >/dev/null 2>&1; then
    HAVE_WHEELHOUSE=1
fi

if [ "$SKIP_DEPS" -eq 0 ]; then
    NEED_DEPS=0
    if ! command -v python3 >/dev/null 2>&1 || ! python3 -m venv --help >/dev/null 2>&1; then
        NEED_DEPS=1
    fi
    if [ "$HAVE_WHEELHOUSE" -eq 0 ] && ! command -v g++ >/dev/null 2>&1 && ! command -v gcc >/dev/null 2>&1; then
        NEED_DEPS=1
    fi

    if [ "$NEED_DEPS" -eq 1 ]; then
        echo "[1/4] 正在安裝系統相依套件 (可能需要輸入 sudo 密碼)..."
        SUDO=""
        if [ "$(id -u)" -ne 0 ] && command -v sudo >/dev/null 2>&1; then
            SUDO="sudo"
        fi

        if command -v apt-get >/dev/null 2>&1; then
            $SUDO apt-get update
            if [ "$HAVE_WHEELHOUSE" -eq 1 ]; then
                $SUDO apt-get install -y python3 python3-venv
            else
                $SUDO apt-get install -y build-essential python3 python3-venv python3-dev zlib1g-dev libbz2-dev liblzma-dev
            fi
        elif command -v dnf >/dev/null 2>&1; then
            if [ "$HAVE_WHEELHOUSE" -eq 1 ]; then
                $SUDO dnf install -y python3
            else
                $SUDO dnf install -y gcc-c++ python3 python3-devel zlib-devel bzip2-devel xz-devel
            fi
        elif command -v pacman >/dev/null 2>&1; then
            if [ "$HAVE_WHEELHOUSE" -eq 1 ]; then
                $SUDO pacman -S --needed --noconfirm python
            else
                $SUDO pacman -S --needed --noconfirm base-devel python zlib bzip2 xz
            fi
        else
            echo "Warning: 無法識別的套件管理器，請手動確認已安裝 python3 與 python3-venv。"
            if [ "$HAVE_WHEELHOUSE" -eq 0 ]; then
                echo "  (未偵測到內附 wheel：從原始碼編譯 kenlm 還需要 g++ 與 zlib/bz2/lzma 開發標頭檔。)"
            fi
        fi
    else
        echo "[1/4] 系統相依套件已就緒。"
    fi
fi

# 3. 執行 setup_linux.sh (建立 .venv、安裝 pip 套件、下載模型)
echo "[2/4] 建置 Python 環境並下載模型..."
SETUP_ARGS=()
if [ "$SKIP_MODELS" -eq 1 ]; then
    SETUP_ARGS+=(--skip-models)
fi
bash "$PKG_ROOT/scripts/setup_linux.sh" "${SETUP_ARGS[@]}"

# 3b. 安裝 Fcitx5 前端模組 (優先使用預編譯檔案，否則於有 Fcitx5 開發標頭檔時從原始碼編譯)
if [ "$(id -u)" -eq 0 ]; then
    FCITX_LIB="/usr/local/lib/fcitx5"
    FCITX_SHARE="/usr/local/share/fcitx5"
    FCITX_PREFIX="/usr/local"
else
    FCITX_LIB="$HOME/.local/lib/fcitx5"
    FCITX_SHARE="$HOME/.local/share/fcitx5"
    FCITX_PREFIX="$HOME/.local"
fi

if [ -d "$PKG_ROOT/fcitx5" ]; then
    echo "      偵測到預編譯 Fcitx5 前端模組，正在部署至 $FCITX_PREFIX..."
    mkdir -p "$FCITX_LIB" "$FCITX_SHARE/addon" "$FCITX_SHARE/inputmethod"
    find "$PKG_ROOT/fcitx5" -maxdepth 3 -name "*.so" -exec cp -f {} "$FCITX_LIB/" \;
    [ -d "$PKG_ROOT/fcitx5/addon" ] && cp -rf "$PKG_ROOT/fcitx5/addon/"* "$FCITX_SHARE/addon/" 2>/dev/null || true
    [ -d "$PKG_ROOT/fcitx5/inputmethod" ] && cp -rf "$PKG_ROOT/fcitx5/inputmethod/"* "$FCITX_SHARE/inputmethod/" 2>/dev/null || true
    if command -v fcitx5-remote >/dev/null 2>&1 && pgrep -x fcitx5 >/dev/null 2>&1; then
        fcitx5-remote -r || true
    fi
elif [ -f "$PKG_ROOT/fcitx5_plugin/CMakeLists.txt" ] && command -v cmake >/dev/null 2>&1; then
    if pkg-config --exists Fcitx5Core 2>/dev/null || [ -d "/usr/include/Fcitx5" ] || [ -d "/usr/local/include/Fcitx5" ]; then
        echo "      偵測到 Fcitx5 開發環境，正在編譯 Fcitx5 插件..."
        FCITX_BUILD="$(mktemp -d /tmp/zhiyin_fcitx5_XXXXXX)"
        if cmake -S "$PKG_ROOT/fcitx5_plugin" -B "$FCITX_BUILD" -DCMAKE_INSTALL_PREFIX="$FCITX_PREFIX" -DCMAKE_INSTALL_LIBDIR=lib && \
           cmake --build "$FCITX_BUILD" -j"$(nproc 2>/dev/null || echo 2)" && \
           cmake --install "$FCITX_BUILD"; then
            echo "      Fcitx5 插件已編譯並安裝至 $FCITX_PREFIX"
            if command -v fcitx5-remote >/dev/null 2>&1 && pgrep -x fcitx5 >/dev/null 2>&1; then
                fcitx5-remote -r || true
            fi
        else
            echo "      Warning: Fcitx5 插件編譯失敗，將僅使用背景 TCP 服務與 CLI 模式。"
        fi
        rm -rf "$FCITX_BUILD"
    fi
fi

# 4. 可選：建立 systemd 使用者服務
if [ "$INSTALL_SYSTEMD" -eq 1 ] && command -v systemctl >/dev/null 2>&1; then
    echo "[3/4] 建立 systemd 使用者服務 (zhiyin-ime.service)..."
    SYSTEMD_DIR="$HOME/.config/systemd/user"
    mkdir -p "$SYSTEMD_DIR"
    cat > "$SYSTEMD_DIR/zhiyin-ime.service" <<EOF
[Unit]
Description=ZhiYin (Neural Bopomofo IME) Inference Server
After=network.target

[Service]
Type=simple
WorkingDirectory=$PKG_ROOT
ExecStart=$PKG_ROOT/.venv/bin/python $PKG_ROOT/ime_engine/server.py
Restart=on-failure
RestartSec=3

[Install]
WantedBy=default.target
EOF
    systemctl --user daemon-reload
    systemctl --user enable --now zhiyin-ime.service
    echo "      已啟用 zhiyin-ime.service (127.0.0.1:18493)"
elif [ "$START_DAEMON" -eq 1 ]; then
    echo "[3/4] 啟動背景推論伺服器 (127.0.0.1:18493)..."
    bash "$PKG_ROOT/scripts/start_daemon.sh"
fi

echo ""
echo "[4/4] Linux 安裝完成！"
echo "  專案位置:     $PKG_ROOT"
echo "  互動測試 CLI: $PKG_ROOT/.venv/bin/python $PKG_ROOT/scripts/cli_test.py --interactive"
echo "  啟動服務:     bash $PKG_ROOT/scripts/start_daemon.sh"
echo "  停止服務:     bash $PKG_ROOT/scripts/stop_daemon.sh"

# AI 智慧注音輸入法 (Neural Bopomofo IME)

結合 **KenLM 4-gram 語言模型**、**ONNX INT8 Transformer 神經重排器** 與 **SQLite 個人化記憶** 的 Windows 繁體中文智慧注音輸入法（透過 PIME 框架整合至 Windows TSF，推論伺服器常駐於 WSL2）。

## 特色

- **30ms 低延遲設計**：KenLM Top-1 即時上字，Confidence Gating 自動跳過高信心句子的神經重排；複雜句子由背景執行緒進行 INT8 Transformer 重排並快取更新。
- **標準大千注音（微軟新注音行為）**：精確音節比對、無容錯腦補，不合法音節發出提示音並保留組字區，支援常用語助詞（嗎/呢/吧/啊/啦/麼）空白鍵一聲輸入。
- **個人化學習**：透過 `user_memory.db` 記錄使用者選字與常用詞彙偏好。
- **原生 Windows 整合**：支援 `Win + Space` 切換、候選字視窗、中英切換與全形標點快捷鍵。

## 目錄結構

- `ime_engine/`：推論核心（大千鍵位、台灣教育部字音白名單詞庫、C++ / Python KenLM 解碼器、NumPy + ONNX INT8 重排器、TCP 常駐伺服器）
- `models/`：詞庫與模型檔案（`lexicon.pkl`、`word_trie.pkl`、`tokenizer.json` 已附帶；大型權重 `lm4_133m_0013_quant.bin` 與 `reranker_full_kv_int8.onnx` 託管於 [Hugging Face](https://huggingface.co/datasets/Ada0220/ZhiYin)）
- `pime_plugin/`：Windows PIME 系統輸入法外掛
- `windows_installer/`：Windows 一鍵安裝執行檔 (`setup.exe`)、安裝 / 解除安裝腳本 (`install.ps1` / `uninstall.ps1`)
- `installers/`：Linux (`install_linux.sh`) 與 macOS (`install_macos.command`) 一鍵安裝腳本
- `scripts/`：各平台環境建置、模型下載 (`download_models.py`)、背景服務啟動 (`start_daemon.sh` / `start_daemon.ps1`)、CLI 測試 (`cli_test.py`)

## 一鍵安裝 (Quick Install)

- **Windows**：直接雙擊執行 [`windows_installer/setup.exe`](windows_installer/setup.exe)（支援在本地專案目錄執行，或單獨下載後自動從 GitHub 取得檔案；會自動請求管理員權限、建置環境、下載模型、安裝 PIME 並註冊輸入法；若要強制使用 WSL2 模式可執行 `setup.exe --wsl`）。
- **Linux**：執行 `bash installers/install_linux.sh`（支援自動安裝系統編譯相依套件、建置 `.venv`、下載模型與啟動推論伺服器；可加 `--systemd` 建立開機自啟使用者服務）。
- **macOS**：於 Finder 直接雙擊 [`installers/install_macos.command`](installers/install_macos.command) 或在終端機執行 `bash installers/install_macos.command`（可加 `--launchagent` 建立登入自動啟動）。

> 註：PIME 系統輸入法外掛僅支援 Windows（`Win + Space` 切換使用）；Linux 與 macOS 上會自動建置推論引擎並啟動本地 TCP 推論伺服器 (`127.0.0.1:18493`) 與 CLI 測試環境。

## 手動安裝步驟 (WSL2 + Windows)

### 1. 在 WSL2 中建置 Python 環境

```bash
git clone https://github.com/Xavier05273/ZhiYin.git
cd ZhiYin
bash scripts/setup_wsl.sh
```

### 2. 下載模型權重

由於 `lm4_133m_0013_quant.bin` 與 `reranker_full_kv_int8.onnx` 超過或接近 GitHub 單檔限制，已託管於 [Ada0220/ZhiYin](https://huggingface.co/datasets/Ada0220/ZhiYin)，可直接執行：

```bash
.venv/bin/python scripts/download_models.py
```

### 3. 在 Windows 註冊輸入法

1. 在 Windows 檔案總管開啟專案內的 `windows_installer\`（例如 `\\wsl.localhost\Ubuntu-24.04\home\<user>\neural_bopomofo_ime\windows_installer\`）。
2. 雙擊 **`install.bat`**（會自動請求系統管理員權限，若未安裝 PIME 1.3.0 會自動下載安裝，並寫入 WSL 路徑設定與啟動推論伺服器）。
3. 安裝完成後按 **`Win + Space`** 切換至 **「AI 智慧注音 (Neural Bopomofo)」** 即可使用。

## 操作說明

- **標準大千注音鍵位**：精確注音輸入、不合法音節提示音，行為比照微軟新注音。
- **切換中/英文**：單按 `Shift` 鍵或 `CapsLock`。
- **上字**：`Enter` 直接送出最佳候選詞。
- **選字**：`↓` 或 `Tab`（或輸入聲調後再按 `Space`）開啟候選視窗，用 `1`–`9` 或方向鍵/`PageUp`/`PageDown` 選字。
- **全形標點快捷鍵**：`Ctrl + ,`（，）、`Ctrl + .`（。）、`Ctrl + ;`（；）、`Ctrl + '`（、）、`Ctrl + /`（？）。
- **清除組字**：`Esc`。

## 測試推論引擎

```bash
.venv/bin/python scripts/cli_test.py
# 或進入互動模式
.venv/bin/python scripts/cli_test.py --interactive
```

## 授權條款 (License)

本專案採用 **GNU Lesser General Public License v3.0 (LGPL-3.0)** 授權，詳見 [LICENSE](LICENSE)。

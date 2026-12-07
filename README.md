# ZhiYin

結合 **KenLM 4-gram 語言模型**、**ONNX INT8 Transformer 神經重排器** 與 **SQLite 個人化記憶** 的 Windows 繁體中文智慧注音輸入法  
## 特色

- **30ms 低延遲設計**：KenLM Top-1 即時上字，Confidence Gating 自動跳過高信心句子的神經重排；複雜句子由背景執行緒進行 INT8 Transformer 重排並快取更新。
- **個人化學習**：透過 `user_memory.db` 記錄使用者選字與常用詞彙偏好。
- **微軟新注音詞庫匯入**：可直接匯入微軟新注音手動建立的「使用者造詞」，不用從零累積（見下方「從微軟新注音匯入個人詞庫」）。
- **原生 Windows 整合**：支援 `Win + Space` 切換、候選字視窗、中英切換與全形標點快捷鍵。

## 準確率基準測試 (Benchmark)

在 **150 句未參與訓練的繁體中文日常短文**（5～20 字，標準大千注音按鍵序列）上進行盲測；所有輸入法皆在**無歷史個人詞庫**的公平條件下測試，並對常見異體字（如 `臺/台`、`著/着`、`週/周`）做正規化比對：

| 輸入法 | 句準確率 (Sentence Acc) | 字準確率 (Char Acc) | vs ZhiYin 勝負（皆對 / Z贏 / 對手贏 / 皆錯） |
| :--- | :---: | :---: | :---: |
| **ZhiYin** | **91.33%** (137 / 150) | **98.98%** | —（150 句總耗時 **0.98s**，約 6.5 ms/句） |
| **微軟新注音（空白詞庫）** | **78.00%** (117 / 150) | **97.09%** | 115 / **22** / 2 / 11 |
| **某閉源商業輸入法（免費版）** | **66.67%** (100 / 150) | **94.40%** | 98 / **39** / 2 / 11 |
| **新酷音 (Chewing，停用學習)** | **48.67%** (73 / 150) | **90.83%** | 71 / **66** / 2 / 11 |

## 目錄結構

- `ime_engine/`：推論核心（大千鍵位、字音詞庫、C++ / Python KenLM 解碼器、NumPy + ONNX INT8 重排器、TCP 常駐伺服器）
- `models/`：詞庫與模型檔案（`lexicon.pkl`、`word_trie.pkl`、`tokenizer.json` 已附帶；大型權重 `lm4_133m_0013_quant.bin` 與 `reranker_full_kv_int8.onnx` 託管於 [Hugging Face](https://huggingface.co/datasets/Ada0220/ZhiYin)）
- `pime_plugin/`：Windows PIME 系統輸入法外掛
- `fcitx5_plugin/`：Fcitx5 輸入法外掛（C++17 / CMake），Linux 直接使用，macOS 則由 [fcitx5-macos](https://github.com/fcitx/fcitx5-macos)（小企鹅）當前端宿主載入，同一支 addon 兩平台共用
- `installers/`：三平台一鍵安裝程式（`windows_installer/setup.exe`、`install_linux.sh`、`install_macos.command`）
- `packaging/`：三平台發行打包腳本（`build_release.py`、Inno Setup、macOS `.pkg`、Linux `Makefile`）
- `scripts/`：各平台環境建置、模型下載 (`download_models.py`)、背景服務啟動 (`start_daemon.sh` / `start_daemon.ps1`)、CLI 測試 (`cli_test.py`)

## 從微軟新注音匯入個人詞庫

ZhiYin 的個人化原本需要時間累積；現在可直接接續微軟新注音的手動造詞成果：

- **自動匯入**：daemon 啟動時自動偵測 `%APPDATA%\Microsoft\Ime\15.0\IMETC\TCEUDP.UPT`，僅在檔案內容有變更時匯入。匯入的詞視為手動校訂詞彙（pinned），不會隨時間衰減；在微軟端刪除的詞，下次匯入時會同步刪除。
- **官方匯出檔**：微軟新注音「使用者造詞」工具「匯出至檔案」產生的 `.txt` / `.dat`（Big5 或 UTF-8/UTF-16，內容為「詞彙 + 空白 + 注音」、注音以全形空白補齊）也支援。離線匯入（daemon 停止時執行）：

  ```bash
  python scripts/import_ms_lexicon.py --dry-run            # 只解析預覽
  python scripts/import_ms_lexicon.py --path phrase.txt    # 指定檔案匯入
  ```

  daemon 執行中則可送 TCP 指令 `{"cmd": "import_ms_lexicon", "path": "...", "dry_run": true}`（省略 `path` 為自動偵測預設位置）。

- **刻意不匯入自動學習檔**：`TCHFTL.DAT`（常用新詞自動學習）與 `TCLRN.IMD`（個人化選字調整）會直接拒絕——它們會把「按太快選錯字直接送出」的錯字當成新詞學進來，反而拉低準確率。`TCEUDPX.UPT`（簡體版）亦不匯入。
- **限制**：僅匯入 2–6 字的中文字詞（單字自訂讀音、非中文詞、注音與字數對不上的詞條會跳過並回報數量；ZhiYin 的個人詞弧本身只作用於 2–6 音節）。

## 安裝

請依裝置架構選擇下載連結（Windows 看「設定 → 系統 → 關於 → 系統類型」、macOS 看晶片、Linux 用 `uname -m` 確認）。

### Windows

基於 [PIME](https://github.com/EasyIME/PIME) 開源專案，安裝程式會自動下載安裝 PIME、建立 Python 環境並下載模型權重（需要網路與系統管理員權限）。

1. **一鍵安裝程式（推薦）**：下載 [x64](https://github.com/Xavier05273/ZhiYin/releases/download/v1.0.0-beta/ZhiYin-v1.0.0-beta-win-x64-setup.exe)／[ARM64](https://github.com/Xavier05273/ZhiYin/releases/download/v1.0.0-beta/ZhiYin-v1.0.0-beta-win-arm64-setup.exe) 後雙擊安裝，會裝到 `%LocalAppData%\Programs\ZhiYin`。
2. **安裝包（portable）**：下載 [x64](https://github.com/Xavier05273/ZhiYin/releases/download/v1.0.0-beta/ZhiYin-v1.0.0-beta-win-x64-portable.zip)／[ARM64](https://github.com/Xavier05273/ZhiYin/releases/download/v1.0.0-beta/ZhiYin-v1.0.0-beta-win-arm64-portable.zip) 解壓後，進入解壓目錄執行 `.\installers\windows_installer\setup.exe`。注意這支是註冊引導程式，和上面的 Inno 安裝檔同名但不同。

安裝完成後按 **`Win + Space`** 切換至 ZhiYin。

### Linux

基於 Fcitx5，但 **Fcitx5 本體要自己先安裝**；下面的 `install.sh`（repo 原始檔是 `installers/install_linux.sh`，打包後改名放在 tarball 根目錄）負責建立 Python 環境、下載模型、部署 ZhiYin 的 Fcitx5 插件並啟動背景服務。

下載 [x86_64](https://github.com/Xavier05273/ZhiYin/releases/download/v1.0.0-beta/ZhiYin-v1.0.0-beta-linux-x86_64.tar.gz)／[ARM64](https://github.com/Xavier05273/ZhiYin/releases/download/v1.0.0-beta/ZhiYin-v1.0.0-beta-linux-arm64.tar.gz) 後解壓，執行 `./install.sh`，可添加參數 `--systemd`、`--skip-models`、`--no-start`。完成後在 Fcitx5 設定中選擇 ZhiYin。

### macOS

因為我沒有 Mac，虛擬機部署起來也是麻煩且效能極差，所以希望如果有 Mac 的朋友可以幫忙測試（目前尚未在實體 Mac 上完整驗證）。

macOS 前端策略：不另寫 InputMethodKit `.app`，依仗 [fcitx5-macos](https://github.com/fcitx/fcitx5-macos)（小企鹅輸入法）當前端宿主，角色對應 Windows 的 PIME；ZhiYin 以既有的 `fcitx5_plugin` addon 身份接入，和 Linux 共用同一支插件。**前置條件**：先安裝 fcitx5-macos（macOS ≥ 13.3），並在「系統設定 → 鍵盤 → 輸入來源」加入 Fcitx5。

1. 下載 [.pkg 安裝檔（Apple Silicon）](https://github.com/Xavier05273/ZhiYin/releases/download/v1.0.0-beta/ZhiYin-macos-arm64-1.0.0-beta.pkg)／[x86_64 .pkg](https://github.com/Xavier05273/ZhiYin/releases/download/v1.0.0-beta/ZhiYin-macos-x86_64-1.0.0-beta.pkg) 雙擊安裝，會裝到 `/Library/Application Support/ZhiYin` 並建置環境與下載模型；若已安裝 fcitx5-macos，postinstall 會以目前使用者把 ZhiYin 插件編譯安裝到 `~/Library/fcitx5`（未安裝 fcitx5-macos 時僅引擎模式，之後可執行該目錄的 `packaging/macos/build_fcitx5_plugin.sh --install` 補裝）。裝完後執行該目錄的 `scripts/start_daemon.sh` 啟動背景服務（或用 `scripts/cli_test.py` 測試），`.pkg` 不會自動設成開機啟動。
2. 下載 [tar.gz（Apple Silicon）](https://github.com/Xavier05273/ZhiYin/releases/download/v1.0.0-beta/ZhiYin-v1.0.0-beta-macos-arm64.tar.gz)／[x86_64 tar.gz](https://github.com/Xavier05273/ZhiYin/releases/download/v1.0.0-beta/ZhiYin-v1.0.0-beta-macos-x86_64.tar.gz) 解壓後執行 `bash install.sh` 或雙擊 `install_macos.command`（兩者是同一支腳本，原始檔是 `installers/install_macos.command`），可添加參數 `--launchagent` 設為登入自啟；偵測到 fcitx5-macos 時會在本機編譯並安裝插件。
3. 啟用打字：重啟 Fcitx5（選單列 Restart，或 `killall Fcitx5` 後重新打開 `/Library/Input Methods/Fcitx5.app`），在 Fcitx5 的輸入法設定中啟用 ZhiYin，再把系統輸入來源切到 Fcitx5 即可打字（引擎需先啟動）。

注意：未安裝 fcitx5-macos 時，macOS 沒有系統輸入法前端，ZhiYin 僅能以背景 TCP 服務（`127.0.0.1:18493`）與 CLI 模式運作，在系統輸入法選單不會看到 ZhiYin。

## 從原始碼安裝 / 打包（開發者）

```bash
git clone https://github.com/Xavier05273/ZhiYin.git
cd ZhiYin
```

依平台執行對應的環境建置腳本（建立 `.venv`、安裝相依套件、下載模型權重）：

- **Linux**：`bash scripts/setup_linux.sh`
- **macOS**：`bash scripts/setup_macos.sh`（需要 Xcode Command Line Tools 編譯 kenlm）
- **Windows（原生）**：`powershell -ExecutionPolicy Bypass -File scripts\setup_windows.ps1`（需要 Python 3.10+ 在 PATH，或由 winget 代為安裝；若 kenlm 編譯失敗，請安裝 Microsoft C++ Build Tools 的「使用 C++ 的桌面開發」元件後重跑）

- **Windows 註冊輸入法（原始碼安裝後）**：執行 `installers\windows_installer\setup.exe` 或 `install.bat`（兩者都會請求系統管理員權限）。
- **重新打包三平台發行檔**：
  - 產生 `dist/` 壓縮包：`python packaging/build_release.py`（大型權重預設不打包，安裝時才下載；要包含在包內加 `--include-models`）
  - 重新編譯 portable 版內含的 Windows 引導程式 `setup.exe`：`powershell -ExecutionPolicy Bypass -File installers\windows_installer\build_setup.ps1`
  - Windows 正式安裝檔（Inno Setup）由 GitHub Actions 以 `packaging/windows/ZhiYin.iss` 建置

## 測試推論引擎

```bash
# Linux / macOS
.venv/bin/python scripts/cli_test.py --interactive
```

Windows 原生環境則改用 `.\.venv\Scripts\python.exe scripts\cli_test.py --interactive`。

## License

- **程式碼授權**：**LGPL-3.0**（詳見 [LICENSE](LICENSE)）


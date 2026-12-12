# ZhiYin

結合 **KenLM 4-gram 語言模型**、**ONNX INT8 Transformer 神經重排器** 與 **SQLite 個人化記憶** 的 Windows 繁體中文智慧注音輸入法  
## 特色

- **30ms 低延遲設計**：KenLM Top-1 即時上字，Confidence Gating 自動跳過高信心句子的神經重排；複雜句子由背景執行緒進行 INT8 Transformer 重排並快取更新。
- **個人化學習**：透過 `user_memory.db` 記錄使用者選字與常用詞彙偏好。
- **微軟新注音詞庫匯入**：可匯入微軟新注音的手動「使用者造詞」與多年自動學習詞彙（TCHFTL.DAT），不用從零累積（見下方「從微軟新注音匯入個人詞庫」）。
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

ZhiYin 的個人化原本需要時間累積；現在可直接接續微軟新注音的手動造詞與多年自動學習成果：

- **自動匯入**：daemon 啟動時自動偵測 `%APPDATA%\Microsoft\Ime\15.0\IMETC\`，兩類 store 各自獨立匯入（僅在內容有變更時；各有獨立 fingerprint 與 source tag，互不影響）：
  - `TCEUDP.UPT` — 使用者手動建立的「使用者造詞」；
  - `TCHFTL.DAT` — 常用新詞自動學習。多數人不會手動造詞，這個檔才是真正承載個人詞彙的來源；實測機器 store（1020 筆）全部解碼成功、952 筆落在可匯入範圍，全量掃描修正 69 個 top-1、僅 1 個退化——自動學習的雜訊遠低於想像。
  匯入的詞視為手動校訂詞彙（pinned），不會隨時間衰減；在微軟端刪除的詞，下次匯入時會同步刪除。
- **官方匯出檔**：微軟新注音「使用者造詞」工具「匯出至檔案」產生的 `.txt` / `.dat`（Big5 或 UTF-8/UTF-16，內容為「詞彙 + 空白 + 注音」、注音以全形空白補齊）也支援。離線匯入（daemon 停止時執行）：

  ```bash
  python scripts/import_ms_lexicon.py --dry-run            # 只解析預覽
  python scripts/import_ms_lexicon.py --path phrase.txt    # 指定檔案匯入
  ```

  daemon 執行中則可送 TCP 指令 `{"cmd": "import_ms_lexicon", "path": "...", "dry_run": true}`（省略 `path` 為自動偵測預設位置）。

- **刻意不匯入**：`TCLRN.IMD`（個人化選字調整）會拒絕——它不是詞表，而是選字機率調整資料，匯入等於把微軟解碼器下養成的習慣移植過來而非詞彙；`TCHFTS.DAT`、`TCEUDPX.UPT`（簡體版）等其他 companion store 亦不匯入。
- **限制**：僅匯入 2–6 字的中文字詞（單字自訂讀音、非中文詞、注音與字數對不上的詞條會跳過並回報數量；ZhiYin 的個人詞弧本身只作用於 2–6 音節）。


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


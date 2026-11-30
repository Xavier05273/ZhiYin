# ZhiYin

結合 **KenLM 4-gram 語言模型**、**ONNX INT8 Transformer 神經重排器** 與 **SQLite 個人化記憶** 的 Windows 繁體中文智慧注音輸入法  
## 特色

- **30ms 低延遲設計**：KenLM Top-1 即時上字，Confidence Gating 自動跳過高信心句子的神經重排；複雜句子由背景執行緒進行 INT8 Transformer 重排並快取更新。
- **個人化學習**：透過 `user_memory.db` 記錄使用者選字與常用詞彙偏好。
- **原生 Windows 整合**：支援 `Win + Space` 切換、候選字視窗、中英切換與全形標點快捷鍵。

## 準確率基準測試 (Benchmark)

在 **150 句未參與訓練的繁體中文日常短文**（5～20 字，經 G2PW 轉為標準大千注音按鍵序列）上進行盲測；所有輸入法皆在**無歷史個人詞庫**的公平條件下測試，並對常見異體字（如 `臺/台`、`著/着`、`週/周`）做正規化比對：

| 輸入法 | 句準確率 (Sentence Acc) | 字準確率 (Char Acc) | vs ZhiYin 勝負（皆對 / Z贏 / 對手贏 / 皆錯） |
| :--- | :---: | :---: | :---: |
| **ZhiYin** | **91.33%** (137 / 150) | **98.98%** | —（150 句總耗時 **0.98s**，約 6.5 ms/句） |
| **微軟新注音（空白詞庫）** | **78.00%** (117 / 150) | **97.09%** | 115 / **22** / 2 / 11 |
| **某閉源商業輸入法（免費版）** | **66.67%** (100 / 150) | **94.40%** | 98 / **39** / 2 / 11 |
| **新酷音 (Chewing，停用學習)** | **48.67%** (73 / 150) | **90.83%** | 71 / **66** / 2 / 11 |

## 目錄結構

- `ime_engine/`：推論核心（大千鍵位、台灣教育部字音白名單詞庫、C++ / Python KenLM 解碼器、NumPy + ONNX INT8 重排器、TCP 常駐伺服器）
- `models/`：詞庫與模型檔案（`lexicon.pkl`、`word_trie.pkl`、`tokenizer.json` 已附帶；大型權重 `lm4_133m_0013_quant.bin` 與 `reranker_full_kv_int8.onnx` 託管於 [Hugging Face](https://huggingface.co/datasets/Ada0220/ZhiYin)）
- `pime_plugin/`：Windows PIME 系統輸入法外掛
- `fcitx5_plugin/`：Linux Fcitx5 輸入法外掛（C++17 / CMake）
- `installers/`：三平台一鍵安裝程式（`windows_installer/setup.exe`、`install_linux.sh`、`install_macos.command`）
- `packaging/`：三平台發行打包腳本（`build_release.py`、Inno Setup、macOS `.pkg`、Linux `Makefile`）
- `scripts/`：各平台環境建置、模型下載 (`download_models.py`)、背景服務啟動 (`start_daemon.sh` / `start_daemon.ps1`)、CLI 測試 (`cli_test.py`)

## 一鍵安裝

可直接前往 [GitHub Releases](https://github.com/Xavier05273/ZhiYin/releases) 下載對應平台檔案：

- **Windows (x64 / ARM64)**：下載 `ZhiYin-v*-win-x64-setup.exe` 或 `ZhiYin-v*-win-arm64-setup.exe` 雙擊安裝（或下載對應架構 `portable.zip` 解壓後執行 `installers\windows_installer\setup.exe`）。安裝完成後按 **`Win + Space`** 切換至 **ZhiYin** 即可使用（若要強制使用 WSL2 模式可執行 `setup.exe --wsl`）。
- **Linux (x86_64 / ARM64)**：下載 `ZhiYin-v*-linux-x86_64.tar.gz` 或 `ZhiYin-v*-linux-arm64.tar.gz` 解壓後執行 `bash install.sh`（會自動部署 Fcitx5 插件並可加 `--systemd` 建立開機自啟服務）。
- **macOS (Apple Silicon / Intel)**：下載 `ZhiYin-v*-macos-arm64.tar.gz` 或 `ZhiYin-v*-macos-x86_64.tar.gz`（或 `.pkg`）解壓後雙擊 `install_macos.command` 或執行 `bash install.sh`（可加 `--launchagent` 建立登入自啟）。

## 從原始碼安裝 / 打包（開發者）

```bash
git clone https://github.com/Xavier05273/ZhiYin.git
cd ZhiYin

# 依平台建置 .venv 與下載模型權重 (Hugging Face: Ada0220/ZhiYin)
bash scripts/setup_wsl.sh       # WSL2 (搭配 .venv/bin/python scripts/download_models.py)
# bash scripts/setup_linux.sh   # Linux
# bash scripts/setup_macos.sh   # macOS
# .\scripts\setup_windows.ps1   # Windows
```

- **Windows 註冊輸入法**：執行 `installers\windows_installer\setup.exe`（或 `install.bat`）。
- **重新打包三平台發行檔**：
  - 產生 `dist/` 壓縮包：`python packaging/build_release.py`
  - 重新編譯 Windows `setup.exe`：`powershell -ExecutionPolicy Bypass -File installers\windows_installer\build_setup.ps1`

## 測試推論引擎

```bash
.venv/bin/python scripts/cli_test.py
# 或進入互動模式
.venv/bin/python scripts/cli_test.py --interactive
```

## License & 資料來源

- **程式碼授權**：**LGPL-3.0**（詳見 [LICENSE](LICENSE)）
- **字音與詞彙資料來源**：採用國家教育研究院《臺灣華語文語料庫與能力基準整合應用系統》(COCT) 之《漢字表》、《TBCL華語文詞表》與《通用詞頻表》等資料，依 **CC BY（姓名標示）** 授權條款使用，來源：[https://coct.naer.edu.tw/page.jsp?ID=41](https://coct.naer.edu.tw/page.jsp?ID=41)


# ZhiYin

結合 **KenLM 4-gram 語言模型**、**ONNX INT8 Transformer 神經重排器** 與 **SQLite 個人化記憶** 的 Windows 繁體中文智慧注音輸入法  
## 特色

- **30ms 低延遲設計**：KenLM Top-1 即時上字，Confidence Gating 自動跳過高信心句子的神經重排；複雜句子由背景執行緒進行 INT8 Transformer 重排並快取更新。
- **個人化學習**：透過 `user_memory.db` 記錄使用者選字與常用詞彙偏好。
- **原生 Windows 整合**：支援 `Win + Space` 切換、候選字視窗、中英切換與全形標點快捷鍵。

## 目錄結構

- `ime_engine/`：推論核心（大千鍵位、台灣教育部字音白名單詞庫、C++ / Python KenLM 解碼器、NumPy + ONNX INT8 重排器、TCP 常駐伺服器）
- `models/`：詞庫與模型檔案（`lexicon.pkl`、`word_trie.pkl`、`tokenizer.json` 已附帶；大型權重 `lm4_133m_0013_quant.bin` 與 `reranker_full_kv_int8.onnx` 託管於 [Hugging Face](https://huggingface.co/datasets/Ada0220/ZhiYin)）
- `pime_plugin/`：Windows PIME 系統輸入法外掛
- `windows_installer/`：Windows 一鍵安裝執行檔 (`setup.exe`)、安裝 / 解除安裝腳本 (`install.ps1` / `uninstall.ps1`)
- `installers/`：Linux (`install_linux.sh`) 與 macOS (`install_macos.command`) 一鍵安裝腳本
- `scripts/`：各平台環境建置、模型下載 (`download_models.py`)、背景服務啟動 (`start_daemon.sh` / `start_daemon.ps1`)、CLI 測試 (`cli_test.py`)

## Build

### 1.建置 Python 環境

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

## 測試推論引擎

```bash
.venv/bin/python scripts/cli_test.py
# 或進入互動模式
.venv/bin/python scripts/cli_test.py --interactive
```

## License

**LGPL-3.0**

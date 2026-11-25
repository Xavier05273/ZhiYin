# AI 智慧注音輸入法 (Neural Bopomofo IME)

結合 **KenLM 5-gram 語言模型**、**ONNX INT8 Transformer 神經重排器** 與 **SQLite 個人化記憶** 的 Windows 繁體中文智慧注音輸入法（透過 PIME 框架整合至 Windows TSF，推論伺服器常駐於 WSL2）。

## 特色

- **30ms 低延遲設計**：KenLM Top-1 即時上字，Confidence Gating 自動跳過高信心句子的神經重排；複雜句子由背景執行緒進行 INT8 Transformer 重排並快取更新。
- **大千注音容錯模型**：支援無聲調省略、鄰鍵誤觸、聲介韻換位與漏介音容錯。
- **個人化學習**：透過 `user_memory.db` 記錄使用者選字與常用詞彙偏好。
- **原生 Windows 整合**：支援 `Win + Space` 切換、候選字視窗、中英切換與全形標點快捷鍵。

## 目錄結構

- `ime_engine/`：推論核心（大千鍵位與容錯模型、預編譯詞庫、KenLM 解碼器、NumPy + ONNX INT8 重排器、TCP 常駐伺服器）
- `models/`：詞庫與模型檔案（`lexicon.pkl`、`word_trie.pkl`、`tokenizer.json` 已附帶；大型權重 `lm5_133m_quant.bin` 與 `reranker_full_int8.onnx` 需另外下載）
- `pime_plugin/`：Windows PIME 系統輸入法外掛
- `windows_installer/`：Windows 一鍵安裝 / 解除安裝腳本
- `scripts/`：WSL2 環境建置 (`setup_wsl.sh`)、模型下載 (`download_models.py`)、背景服務啟動 (`start_daemon.sh`)、CLI 測試 (`cli_test.py`)

## 安裝步驟

### 1. 在 WSL2 中建置 Python 環境

```bash
git clone https://github.com/<your-username>/neural_bopomofo_ime.git
cd neural_bopomofo_ime
bash scripts/setup_wsl.sh
```

### 2. 放置或下載模型權重

由於 `lm5_133m_quant.bin` (1.7 GB) 與 `reranker_full_int8.onnx` (63 MB) 超過 GitHub 單檔 100 MB 限制，請將這兩個檔案放入 `models/` 目錄，或執行：

```bash
.venv/bin/python scripts/download_models.py --base-url <RELEASE_OR_HF_BASE_URL>
```

### 3. 在 Windows 註冊輸入法

1. 在 Windows 檔案總管開啟專案內的 `windows_installer\`（例如 `\\wsl.localhost\Ubuntu-24.04\home\<user>\neural_bopomofo_ime\windows_installer\`）。
2. 雙擊 **`install.bat`**（會自動請求系統管理員權限，若未安裝 PIME 1.3.0 會自動下載安裝，並寫入 WSL 路徑設定與啟動推論伺服器）。
3. 安裝完成後按 **`Win + Space`** 切換至 **「AI 智慧注音 (Neural Bopomofo)」** 即可使用。

## 操作說明

- **標準大千注音鍵位**：支援無聲調省略、鄰鍵誤觸容錯、換位與漏介音容錯。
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

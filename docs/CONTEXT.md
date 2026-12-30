# TOEFL-Doc2Anki 專案脈絡與歷史紀錄（轉移自 `Anki2Toefl` 對話）

> 本文件彙整了原對話 `Anki2Toefl`（Conversation ID: `9334ca6f-3783-47b6-b89f-3553bf834a7f`，2026-12-09 ～ 2026-12-11）以及後續 v2.1／v2.2 升級（2026-12-30）的演進歷程、設計決策、固定識別碼與既有詞庫狀態，方便後續直接在 `TOEFL-Doc2Anki` 專案中繼續使用與優化。

---

## 1. 專案演進時間軸

1. **既有牌組健檢與修復（2026-12-09）**
   - 檢查原始 `Word.apkg`（192 筆筆記），定位並修復：`despise` / `thumb` 釋義被 `[sound:...]` 覆蓋、`authenticity` 多出重複音頻、`stunning` 重複詞條、`Word` 欄位殘留 `<br>` / `&nbsp;`、以及 3 種混亂 HTML 排版格式。
   - 保持既有學習排程與每日上限不變。
2. **方案 C 多欄位重構＋淡藍清新配色（2026-12-09）**
   - 依「先匯總重點釋義、再逐義拆解用法／搭配／例句，剔除非托福考點」原則，將原 191 詞全面重構為 **方案 C 七欄位結構**（`Word` / `IPA` / `Level` / `Core` / `Senses` / `Extra` / `Audio`），搭配淡藍清新主題、多色粗體重點、深色模式（`.nightMode`）與手機適配（`.mobile`）。
   - 確立純 CEFR 等級（`A1`–`C2`）與 `A / B / C` 分級深度規則。
3. **新增批次 1 與封裝為 Antigravity Skill（2026-12-09）**
   - 整理並打包第 1 批新詞（29 詞，`data/batches/batch_01.json`），累計 **220 詞**。
   - 封裝為本機全域 Skill `~/.gemini/config/skills/toefl-doc2anki/`（識別碼 `toefl-doc2anki`），並建立 GitHub 專案 `https://github.com/RonaldLiu0714/TOEFL-Doc2Anki`。
4. **雙分支架構確立：`main` 與 `gemini-cloud`（2026-12-09）**
   - `main`：本機 Antigravity 版本（使用 `resources/template_base.anki2` 與純 Python MCP 編譯器）。
   - `gemini-cloud`：純 Python 3 內建標準庫（`sqlite3` + `zipfile`）版本（使用 `resources/template_base.apkg`），可直接匯入 Gemini App 雲端沙盒執行。
   - 曾因 PR #1 誤將 `gemini-cloud` 併入 `main`，已以 `git revert` 還原並維持雙分支獨立並行。
5. **獨立輸出型卡片牌組 `Word Output` 上線（2026-12-10）**
   - 新增 `Word Output` 牌組與 `背單字（輸出）` 筆記類型（純翻面回想，含 `反向輸出卡` 與 `語境挖空卡` 兩個模板）。
   - 升級 `build_batch_apkg.py` 支援 `--reverse`、`--cloze`、`--output-only`、`--output-deck` 及正面防洩題驗證。
6. **新增批次 2 & 批次 3（累計 261 詞）**
   - 批次 2（2026-12-11，`data/batches/batch_02.json`）：20 詞（`A`: 12、`B`: 8），累計 240 詞。
   - 批次 3（`data/batches/batch_03.json`）：21 詞（`A`: 12、`B`: 9），累計 **261 詞**。
7. **v2.1 文章選詞、OCR、預覽與輔助腳本**
   - 新增 `scripts/prepare_reading.py`、`scripts/reading_source.py`、`scripts/read_document.swift`、`scripts/vocabulary.py`、`scripts/tts_audio.py`、`scripts/sync_master.py`、`scripts/anki_sync.py`、`scripts/install_skill.sh` 以及 `references/`、`examples/reading/`、`tests/`。
   - 支援精讀／泛讀、標記優先／僅標記、熟詞新義提醒、`--existing-json`、`--preview` 與選配 `--with-tts`。
8. **v2.2 Anki MCP 驗證後直寫、即時對帳與安全護欄（2026-12-30）**
   - 抽出純 Python 共用編譯／驗證器 `scripts/card_compiler.py` 與逐字同步自 `resources/template_base.anki2` 的 `resources/card_preview_templates.json`。
   - 新增 `scripts/build_mcp_notes.py`（支援 `add_notes` 批次編譯、`--live-output-json` 輸出卡查重、白名單護欄、`--preview` 與單詞安全 `--update-note-id` 熟詞新義更新）。
   - 擴充 `vocabulary.py` 與 `prepare_reading.py` 支援可重複 `--existing-json` 及 Anki MCP `find_notes` / `notes_info` JSON 格式。
   - 擴充 `sync_master.py` 新增 `reconcile-mcp`，並以真實 Anki 快照對帳 `data/vocab_master.json`（回填 70 個 `nid` 與 70 筆既有 HyperTTS `audio`，並標記 24 個已存在的 `Word Output` 詞）。
   - 新增 `references/mcp.md`，並在 `SKILL.md` / `README.md` 補齊 MCP 直寫安全規範；`install_skill.sh` 納入 `card_preview_templates.json` 與 MCP 煙霧測試。

---

## 2. 核心規格與固定識別碼（嚴禁更動）

| 項目 | 名稱 | 模板固定 ID（`.apkg`） | 說明 |
|---|---|---|---|
| 閱讀牌組 | `Word` | `1778692557914` | 原有閱讀牌組，嚴禁更動既有結構 |
| 閱讀筆記類型 | `背單字` | `1793126107942` | 7 欄位：`Word`、`IPA`、`Level`、`Core`、`Senses`、`Extra`、`Audio`；模板：`卡片 1` |
| 輸出牌組 | `Word Output` | `1796878818523` | 獨立存放輸出型卡片 |
| 輸出筆記類型 | `背單字（輸出）` | `1796878818525` | 13 欄位；模板：`反向輸出卡`、`語境挖空卡` |

> **備註（本機真實 Anki 對帳）**：本機 Anki 內實際的牌組名稱同樣為 `"Word"` 與 `"Word Output"`（本機 deck_id 分別為 `1796807755804` 與 `1797004709774`，與模板 `.anki2` 不同），但筆記類型名稱（`背單字` / `背單字（輸出）`）、欄位名稱與 CSS/HTML 模板皆逐字一致。Anki MCP 直寫以牌組名稱與筆記類型名稱路由，完全相容。

- **本機 Python 環境（`.apkg` 打包）**：`/Users/william/Library/Application Support/AnkiProgramFiles/.venv/bin/python3`
- **純 Python（MCP 編譯／選詞／對帳）**：系統 `python3`（免 `anki.collection`）
- **本機全域 Skill 路徑**：`~/.gemini/config/skills/toefl-doc2anki/`（透過 `bash scripts/install_skill.sh` 同步與驗證）

---

## 3. 工作資料現況（`data/`，2026-12-30 對帳後）

| 檔案路徑 | 內容說明 | 統計 |
|---|---|---|
| `data/vocab_master.json` | 完整既有詞庫總表（已與真實 Anki 對帳） | **261 詞**（`A`: 166、`B`: 94、`C`: 1；`A2`: 1、`B1`: 15、`B2`: 132、`C1`: 98、`C2`: 15；Audio: **261/261**；Output: **24/261**，尚有 142 個 A 級詞未做輸出卡） |
| `data/batches/batch_01.json` | 第 1 批新增單字 | 29 詞（`A`: 21、`B`: 8） |
| `data/batches/batch_02.json` | 第 2 批新增單字 | 20 詞（`A`: 12、`B`: 8） |
| `data/batches/batch_03.json` | 第 3 批新增單字 | 21 詞（`A`: 12、`B`: 9） |
| `data/previews/reading_cards_preview.html` | 方案 C 閱讀卡瀏覽器視覺預覽 | 亮／深色對照 |
| `data/previews/output_cards_preview.html` | `Word Output` 反向＋挖空卡視覺預覽 | 亮／深色對照 |

---

## 4. 後續可選優化方向

- [ ] **Git 提交與雙分支同步**：整理目前 v2.1／v2.2 未提交變更，並視需求同步更新 `gemini-cloud` 分支。
- [ ] **跨牌組 HyperTTS 音頻同步**：目前 `Word` 261 筆皆已有 HyperTTS 音檔，而 `Word Output` 24 筆 `Audio` 皆為空；可視需求透過 MCP 複製既有 `Audio` 標籤補齊。（離線朗讀已新增 `ava-vocab` / `ava-slow` 預設與 `ffprobe` 校驗，並支援 `--tts-preset` 輸出 `media_uploads`。）
- [ ] **FSRS 弱詞自動補輸出卡（項目 4）**：善用 Anki MCP 的 `cards_stats` 與 `get_card_memory_state`，從 142 個缺輸出卡的 A 級詞或高遺忘 B 級詞優先篩選補卡。

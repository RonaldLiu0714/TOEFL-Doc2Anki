---
name: toefl-doc2anki
description: >-
  Make TOEFL vocabulary Anki decks from word lists, English reading passages,
  PDFs, web articles, screenshots, highlighted text or individual sentences.
  Supports intensive and extensive reading, marked-only selection, direct
  validated Anki MCP writing, and the existing Word and Word Output .apkg
  formats. Use for 托福製卡、精讀、泛讀、截圖或劃線提詞、Anki MCP 直寫、
  and packaging the user's existing vocabulary batches.
metadata:
  version: "2.2.0"
---

# TOEFL Doc2Anki v2.2

## 選擇流程

- **詞表**　沿用原有流程。直接撰寫或讀取詞卡 JSON，跳到「內容與寫入」。不要套用文章的數量上限。
- **文章**　英文文章、Reading Explorer、PDF、網頁、段落或句子，先讀 [文章選詞](references/reading.md)。以原文中的意思為第一義，支援精讀和泛讀。
- **截圖與劃線**　照片、圈選、底線、螢光筆或明確指定的詞，先讀 [標記與 OCR](references/context.md)，再按 [文章選詞](references/reading.md) 製卡。若使用者只要標記，絕不可默默擴成全文。

在使用者的工作目錄保存本批輸出。下列路徑以 Skill 根目錄為基準，安裝在其他位置時用實際根目錄。使用者的專案有 `data/vocab_master.json` 時，選詞與查重時傳入 `--existing-json`（**可重複傳入**，並支援 Anki MCP 的 `find_notes` / `notes_info` JSON 快照）。也可用 `--existing-apkg`，兩者可合用。沒提供基準就只做批內查重並說明。查重只讀，未要求時不追加詞庫、不改舊筆記或排程。若專為已有閱讀詞補輸出卡，查重基準應是**既有輸出詞**（`--live-output-json` 或 `--output-only`）。

## 內容與寫入

依 [詞卡 JSON 規格](references/cards.md) 生成 UTF-8 陣列，見 [可直接打包的範例](examples/reading/words.json)。卡片釋義、用法、辨析與翻譯一律用簡體中文。對文章批次，只為已核對計畫的 `selected` 製卡。把原文詞義、詞性、原句或已標明的改寫句放在 `core[0]` 和 `senses[0]`。整個英文目標詞形或連續片語用一對 `<b>` 包住，讓挖空卡能完整遮住答案。來源和選詞理由留在計畫檔中。

### 方式 A：Anki MCP 直寫（已連線時優先）

完整安全規範與熟詞新義更新流程見 [Anki MCP 直寫與安全規範](references/mcp.md)。**嚴禁繞過腳本手拼欄位呼叫 `add_notes`**；必須先用純 Python `scripts/build_mcp_notes.py` 完成 Quality Gate、方案 C HTML 編譯與防洩題檢查：

```bash
python3 scripts/build_mcp_notes.py \
  --input words.json --reading-plan plan.json \
  --existing-json data/vocab_master.json \
  --existing-json live_word.json \
  --live-output-json live_output.json \
  --reverse A --cloze A \
  --preview preview.html \
  --output mcp_payload.json
```

關鍵護欄：
- 預設白名單僅限 `Word`（`背單字`）與 `Word Output`（`背單字（輸出）`）；絕不未經要求寫入其他牌組。
- 寫入前先用 `model_names()` 確認筆記類型存在（若缺少則退回方式 B 匯入 `.apkg`，不亂呼叫 `create_model`）。
- 保持 `allow_duplicate: false`。實際呼叫 `add_notes` / `update_note_fields` 前，先向使用者展示詞頭、張數、目標牌組與略過項（含 `known_senses` 提醒），確認後才寫入。
- 寫入後詢問是否同步 `data/vocab_master.json` 與是否呼叫 `sync` 同步 AnkiWeb（絕不自動同步）。

### 方式 B：`.apkg` 打包（離線／尚未建模板時）

使用能匯入 `anki.collection` 的 Python。本機 Mac 可用以下指令，在專案根目錄執行。文章批次保留 `--reading-plan`，一般詞表省略。依實際基準加上查重參數（`--existing-json` 可重複）。用新的輸出目錄，無新詞時回報並停止打包。

```bash
ANKI_PY="$HOME/Library/Application Support/AnkiProgramFiles/.venv/bin/python3"
"$ANKI_PY" scripts/build_batch_apkg.py \
  --input words.json --reading-plan plan.json \
  --output Word.apkg --verify

# 需要分開的輸出包時，先確認這批有 A 級詞
"$ANKI_PY" scripts/build_batch_apkg.py \
  --input words.json --reading-plan plan.json \
  --output Word_Output.apkg --reverse A --cloze A --output-only --verify
```

- 預設產出閱讀卡。按使用者偏好另產輸出包，或在同一包加入 `--reverse A --cloze A`。可分別指定 `A,B` 或 `all`，保留 `--output-deck`。
- 可選增強參數（皆不改變卡面欄位與固定 ID）：
  - `--preview preview.html`：驗證通過後產出亮／深色與手機寬度可切換的獨立預覽頁。
  - `--with-tts [auto|edge|macos]` / `--tts-preset [ava-vocab|ava-slow]`（搭配 `--tts-voice`、`--tts-rate`、`--tts-cache`）：為空的 `audio` 欄位生成美音並封裝進 `.apkg`（或於 `build_mcp_notes.py` 產出 `media_uploads` 供 `store_media_file` 上傳），閱讀與輸出卡共用同一 `[sound:...]`。省略時維持 `Audio` 留空給 HyperTTS。`ava-vocab` 預設使用離線 macOS `Ava (Premium)`（單詞 150 WPM／片語 145 WPM、前導 60ms 防藍牙吃字、HQ MP3 `qscale=2`＋`ffprobe` 壞檔校驗）；`ava-slow` 為 135／130 WPM。macOS `say` 須在沙盒外執行才能存取 Premium 語音並避免空音檔。
- 只交付通過驗證的成品，回報選詞模式、排除的已收錄詞（含 `known_senses` 熟詞新義提醒）、閱讀／反向／挖空張數、檔案位置和未確定的 OCR 內容。若只要求候選清單，停在選詞步驟。
- 匯入使用者的 Anki 前需有明確要求。未匯入時，說明驗證使用的是暫存收藏或離線模板驗證。

## 工作流輔助腳本

- **MCP 編譯與防洩題驗證**：`scripts/build_mcp_notes.py`（搭配共用編譯器 `scripts/card_compiler.py` 與 `resources/card_preview_templates.json`；支援 `add_notes` 與單詞安全 `update_note_fields` 模式）。
- **總表同步與 MCP 對帳**：`scripts/sync_master.py`（`merge` / `status` / `mark-output` / `reconcile-mcp`）。`build_batch_apkg.py`、`build_mcp_notes.py` 與 `prepare_reading.py` 對 `data/vocab_master.json` 維持唯讀；僅在使用者明確要求同步時呼叫 `merge` 或 `reconcile-mcp`。追蹤欄位（`batch`、`source`、`has_output`、`reading_plan`、`nid`）只存在 JSON，不寫入 Anki 卡片。
- **舊版 AnkiConnect v6 後備腳本**：`scripts/anki_sync.py`（`ping` / `export-known` / `export-leeches` / `sync-audio`，僅在未連 Anki MCP 且裝有 AnkiConnect `2055492159` 時作為後備；`sync-audio` 預設 dry-run，加 `--apply` 才寫入）。
- **一鍵安裝／同步 Skill**：`bash scripts/install_skill.sh`（複製到 `~/.gemini/config/skills/toefl-doc2anki`、保留目標 `data/`、驗 SHA-256 並跑測試與煙霧測試）。

## 保持相容

使用原始 `resources/template_base.anki2`（與其逐字同步的 `resources/card_preview_templates.json`），保留淡藍色、深色模式、手機排版、掌握程度徽章及所有欄位和模板 ID。

| 牌組與 ID | 筆記類型與 ID | 結構 |
|---|---|---|
| Word · `1778692557914` | 背單字 · `1793126107942` | Word、IPA、Level、Core、Senses、Extra、Audio，模板「卡片 1」 |
| Word Output · `1796878818523` | 背單字（輸出） · `1796878818525` | 原 13 欄位，反向輸出卡與語境挖空卡，純翻面、首字母提示 |

不增加來源欄位、牌組、標籤或模板。首字母與字母數以詞典形為準，挖空作答按例句變形。保留 HyperTTS 事後補發音的流程。

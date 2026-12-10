---
name: toefl-doc2anki
description: >-
  Batch-generate TOEFL vocabulary Anki cards in the user's Option C light-blue
  multi-field format (plus optional Reverse & Context Cloze output cards in a
  separate "Word Output" deck) and package them into a .apkg that imports
  seamlessly without creating duplicate note types or templates. Use when the
  user provides an English word list to make Anki cards or asks to
  update/package TOEFL vocabulary decks.
---

# Anki 托福單字批量整理與無縫打包流程

## 1. 固定識別碼與環境（嚴禁更動）
為確保每次匯入都能直接進到用戶既有的牌組，**不產生 `背單字+` 或任何新預設模板**，必須嚴格沿用以下固定 ID 與名稱：
- **閱讀牌組名稱 / ID**：`Word` / `1778692557914`
- **閱讀筆記類型名稱 / ID**：`背單字` / `1793126107942`（7 欄位：`Word`、`IPA`、`Level`、`Core`、`Senses`、`Extra`、`Audio`；模板：`卡片 1`）
- **輸出牌組名稱 / ID**：`Word Output` / `1796878818523`（獨立存放輸出型卡片，不修改 `Word` 牌組）
- **輸出筆記類型名稱 / ID**：`背單字（輸出）` / `1796878818525`（13 欄位；模板：`反向輸出卡`、`語境挖空卡`）
- **基底模板**：`./resources/template_base.anki2`（已預置淡藍清新配色＋多色加粗重點 CSS、雙端 `.mastery-badge` 腳本與所有固定欄位 ID）
- **Python 執行環境**：本機 Anki 內建環境
  `/Users/william/Library/Application Support/AnkiProgramFiles/.venv/bin/python3`

---

## 2. 內容撰寫規範（簡體中文）

1. **查重**：若有指定既有牌組 `.apkg`（透過 `--existing-apkg`），腳本會自動比對 `Word` 是否已存在；若重複則跳過並回報重複詞清單。
2. **CEFR 等級（`level`）**：
   - 必須嚴格為單一純等級代號：`^(A1|A2|B1|B2|C1|C2)$`。
   - 禁止出現`（参考）`、`（推定）`、`（已核实）`或區間寫法（如 `B2–C1`）。
   - 若某次要義項等級落差明顯，可標註在該 `senses[i].title` 尾端括號內（如 `... (C1)`），不可寫進 `level`。
3. **托福導向精簡（先匯總、再拆解）**：
   - `core`：先匯總最多 **3** 個托福核心義項（`pos`、`gloss`、`cue`）。
   - `senses`：數量與 `core` 一致，逐義展開 `usage`（用法/介詞/句型陷阱）、`collocations`（高頻搭配）、1 句 `ex_en` 與 `ex_zh`。
   - 刪除非托福考點的冷僻俚語／瑣碎日常義項，以及無意義規則詞形變化（`-ed`、`-ing`、`-s`）。
4. **依 `tag`（`A` / `B` / `C`）控制深度**（用戶未指定時依托福詞頻自動判定）：
   - `A`（重點掌握）：1–3 個核心義項；每義項必填 `usage`（含 `<b>`）、1–3 個搭配、`ex_en`、`ex_zh`（含 `<b>`），以及精簡 `extra`（`syn` / `deriv` / `tip`）。
   - `B`（熟悉）：1–2 個核心義項（少數多義詞最多 3 個）；每義項含 1–2 個搭配與中英例句；`usage` 僅在有介詞／及物性陷阱時填寫；`extra` 僅留最有價值的 1–2 項。
   - `C`（了解即可）：1 個核心義項；僅保留 `ex_en` 與 `ex_zh`（含 `<b>`），`usage` 留空、`collocations` 為 `[]`、`extra` 全留空。
5. **HTML 限制與多色加粗**：
   - JSON 字串內**只允許成對的 `<b>...</b>`** 標記重點，嚴禁 `<br>`、`<div>`、`<span>`、`style=` 或 `[sound:`。
   - `audio` 欄位預設留空（`""`），方便用戶匯入 Anki 後直接用 HyperTTS 批量補音頻（若為既有已含音頻單字產生輸出卡，可帶入 `"audio": "[sound:...]"` 供輸出卡背面播放）。

---

## 3. 輸出型卡片模板（`Word Output` / `背單字（輸出）`）
- **純翻面回想（無打字輸入框）**：
  - **模板 0 `反向輸出卡`**：正面顯示 `OUTPUT · 看释义拼写 / 造句`、核心中文釋義（自動遮罩 cue 中目標詞）、高頻搭配挖空框架（`[ _____ ]`）、以及預設收合的「首字母提示」。
  - **模板 1 `語境挖空卡`**：正面顯示 `OUTPUT · 语境选词与变形`、挖空英文例句（`<span class="cloze-blank">[ _____ ]</span>`）、詞性與中文句意、以及預設收合的「首字母提示」。
  - 兩個模板的背面皆完整揭曉單字、發音（如有）、音標、核心釋義與各義項細節。

---

## 4. 打包與驗證指令

寫好 JSON 檔（例如 `words.json`）後，執行 [build_batch_apkg.py](./scripts/build_batch_apkg.py)：

```bash
# 1. 純閱讀卡（寫入 Word 牌組）
"/Users/william/Library/Application Support/AnkiProgramFiles/.venv/bin/python3" \
  ~/.gemini/config/skills/toefl-doc2anki/scripts/build_batch_apkg.py \
  --input words.json \
  --output "/Users/william/Downloads/Word_新增批次/Word.apkg" \
  --verify

# 2. 閱讀卡 (Word) + 為 A 級詞同時生成輸出卡 (Word Output)
"/Users/william/Library/Application Support/AnkiProgramFiles/.venv/bin/python3" \
  ~/.gemini/config/skills/toefl-doc2anki/scripts/build_batch_apkg.py \
  --input words.json \
  --output "/Users/william/Downloads/Word_新增批次/Word.apkg" \
  --reverse A --cloze A --verify

# 3. 僅生成獨立輸出牌組 (Word Output)，完全不碰現有 Word 牌組
"/Users/william/Library/Application Support/AnkiProgramFiles/.venv/bin/python3" \
  ~/.gemini/config/skills/toefl-doc2anki/scripts/build_batch_apkg.py \
  --input words.json \
  --output "/Users/william/Downloads/Word_輸出牌組/Word_Output.apkg" \
  --reverse A --cloze A --output-only --verify
```

- 支援 `--reverse A,B` / `--reverse all`、`--cloze A,B` / `--cloze all`、以及 `--output-deck "Word::Output"` 自訂輸出牌組名稱。
- `--verify` 會進行 Quality Gate 檢查、模擬預設匯入驗證（`conflicting == 0`、不產生 `背單字+`）、並對所有輸出卡正面執行**防洩題檢查**。

---
name: toefl-doc2anki
description: >-
  Batch-generate TOEFL vocabulary Anki cards in the user's Option C light-blue
  multi-field format using pure Python stdlib (sqlite3 + zipfile) so it works
  directly inside Gemini App cloud sandboxes and imports seamlessly into the
  existing "Word" deck without creating duplicate note types or templates.
---

# Anki 托福單字批量整理與雲端純標準庫打包流程（`gemini-cloud` 分支）

## 1. 固定識別碼與環境（嚴禁更動）
為確保每次匯入都能直接進到用戶既有的 `Word` 牌組，**不產生 `背單字+` 或任何新預設模板**，必須嚴格沿用以下固定 ID 與名稱：
- **牌組名稱 / ID**：`Word` / `1778692557914`
- **筆記類型名稱 / ID**：`背單字` / `1793126107942`
- **卡片模板名稱 / ord**：`卡片 1` / `0`
- **7 個欄位順序**：`Word`、`IPA`、`Level`、`Core`、`Senses`、`Extra`、`Audio`
- **輕量基底檔**：`./resources/template_base.apkg`（13 KB，0 筆記，已預置淡藍清新配色＋多色加粗重點 CSS、雙端 `.mastery-badge` 腳本與 7 個固定欄位 ID）
- **執行環境**：**僅需任何標準 `python3`（完全不依賴 `anki` 套件或 `zstd`）**，可直接於 Gemini App 雲端沙盒執行。

---

## 2. 內容撰寫規範（簡體中文）

1. **CEFR 等級（`level`）**：
   - 必須嚴格為單一純等級代號：`^(A1|A2|B1|B2|C1|C2)$`。
   - 禁止出現`（参考）`、`（推定）`、`（已核实）`或區間寫法（如 `B2–C1`）。
   - 若某次要義項等級落差明顯，可標註在該 `senses[i].title` 尾端括號內（如 `... (C1)`），不可寫進 `level`。
2. **托福導向精簡（先匯總、再拆解）**：
   - `core`：先匯總最多 **3** 個托福核心義項（`pos`、`gloss`、`cue`）。
   - `senses`：數量與 `core` 一致，逐義展開 `usage`（用法/介詞/句型陷阱）、`collocations`（高頻搭配）、1 句 `ex_en` 與 `ex_zh`。
   - 刪除非托福考點的冷僻俚語／瑣碎日常義項，以及無意義規則詞形變化（`-ed`、`-ing`、`-s`）。
3. **依 `tag`（`A` / `B` / `C`）控制深度**（用戶未指定時依托福詞頻自動判定）：
   - `A`（重點掌握）：1–3 個核心義項；每義項必填 `usage`（含 `<b>`）、1–3 個搭配、`ex_en`、`ex_zh`（含 `<b>`），以及精簡 `extra`（`syn` / `deriv` / `tip`）。
   - `B`（熟悉）：1–2 個核心義項（少數多義詞最多 3 個）；每義項含 1–2 個搭配與中英例句；`usage` 僅在有介詞／及物性陷阱時填寫；`extra` 僅留最有價值的 1–2 項。
   - `C`（了解即可）：1 個核心義項；僅保留 `ex_en` 與 `ex_zh`（含 `<b>`），`usage` 留空、`collocations` 為 `[]`、`extra` 全留空。
4. **HTML 限制與多色加粗**：
   - JSON 字串內**只允許成對的 `<b>...</b>`** 標記重點，嚴禁 `<br>`、`<div>`、`<span>`、`style=` 或 `[sound:`。
   - `Audio` 欄位預設留空（`""`），方便用戶匯入 Anki 後直接用 HyperTTS 批量生成發音。

---

## 3. JSON 結構範本

```json
[
  {
    "word": "assert",
    "tag": "A",
    "ipa": "/əˈsɜːrt/",
    "level": "C1",
    "core": [
      {"pos": "v.", "gloss": "断言；明确声称", "cue": "托福阅读观点句高频"}
    ],
    "senses": [
      {
        "pos": "v.",
        "title": "断言；明确声称",
        "usage": "及物动词，后常接 <b>that 从句</b>，语气比 claim 更坚定。",
        "collocations": [
          {"en": "assert that...", "zh": "断言……"}
        ],
        "ex_en": "The archaeologist <b>asserted that</b> the settlement predated recorded history.",
        "ex_zh": "这位考古学家<b>断言</b>该聚落早于有文字记载的历史。"
      }
    ],
    "extra": {
      "syn": "<b>maintain</b>（主张）、<b>contend</b>（声称）",
      "deriv": "<b>assertion</b> (n.) 断言；主张",
      "tip": ""
    }
  }
]
```

---

## 4. 打包與驗證指令（純 Python 標準庫）

寫好 JSON 檔（例如 `words.json`）後，執行 [build_batch_apkg.py](./scripts/build_batch_apkg.py)：

```bash
python3 scripts/build_batch_apkg.py \
  --input words.json \
  --output Word.apkg \
  --verify
```

產出的 `Word.apkg` 可直接雙擊以 Anki 預設設定匯入既有的 `Word` 牌組，不會產生 `背單字+` 或任何多餘模板。

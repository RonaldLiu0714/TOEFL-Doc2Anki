# TOEFL Doc2Anki (`toefl-doc2anki`)

Antigravity Skill for batch-generating TOEFL vocabulary Anki cards in an **light-blue multi-field format**, packaged into `.apkg` files that import seamlessly into an existing `Word` deck without creating duplicate note types (`背單字+`) or extra templates.

## 特色與規格

- **無縫匯入既有的 `Word` 牌組**：固定沿用原牌組 `Word`（`1778692557914`）、筆記類型 `背單字`（`1793126107942`）與模板 `卡片 1`，絕不產生重複模板。
- **獨立輸出型卡片牌組（`Word Output`）**：支援 `--reverse`（反向釋義拼寫/造句卡）與 `--cloze`（語境例句挖空卡），存放於獨立牌組 `Word Output`（`1796878818523` / `背單字（輸出）`），**完全不修改既有 `Word` 閱讀牌組**；可搭配 `--output-only` 僅匯出輸出卡。
- **七欄位結構**：`Word` / `IPA` / `Level` / `Core` / `Senses` / `Extra` / `Audio`（`Audio` 預設留空，方便匯入後使用 HyperTTS 批量補發音）。
- **清新淡藍配色與多色加粗重點**：支援亮色／深色模式（`.nightMode`）與手機端（`.mobile`），以顏色與粗體區分核心釋義、用法陷阱、高頻搭配與例句重點。
- **托福導向與分級深度**：
  - 純 CEFR 等級代號（`A1`–`C2`）
  - 依 `A`（重點掌握）/ `B`（熟悉）/ `C`（了解即可）自動調整釋義與例句深度
  - 支援 `--existing-apkg` 自動查重過濾既有單字
  - `--verify` 自動模擬 Anki 預設匯入與全卡片渲染驗證

## 目錄結構

```text
TOEFL-Doc2Anki/
├── SKILL.md                      # Skill 規範與操作手冊（識別碼：toefl-doc2anki）
├── scripts/
│   └── build_batch_apkg.py       # Quality Gate 審核、HTML 編譯、打包與驗證腳本
└── resources/
    └── template_base.anki2       # 輕量基底模板（含固定 ID 與淡藍多色 CSS）
```

## 安裝方式

將本專案複製或 clone 至 Antigravity 全域 Skills 目錄即可：

```bash
git clone https://github.com/RonaldLiu0714/TOEFL-Doc2Anki.git ~/.gemini/config/skills/toefl-doc2anki
```

## 使用範例

```bash
# 僅閱讀卡
"/Users/william/Library/Application Support/AnkiProgramFiles/.venv/bin/python3" \
  ~/.gemini/config/skills/toefl-doc2anki/scripts/build_batch_apkg.py \
  --input words.json \
  --output "/Users/william/Downloads/Word_新增批次/Word.apkg" \
  --verify

# 同時為 A 級核心詞在獨立牌組 Word Output 生成反向＋挖空輸出卡
"/Users/william/Library/Application Support/AnkiProgramFiles/.venv/bin/python3" \
  ~/.gemini/config/skills/toefl-doc2anki/scripts/build_batch_apkg.py \
  --input words.json \
  --output "/Users/william/Downloads/Word_新增批次/Word.apkg" \
  --reverse A --cloze A --verify
```

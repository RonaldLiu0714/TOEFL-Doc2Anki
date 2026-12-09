# TOEFL Doc2Anki (`toefl-doc2anki`) — `gemini-cloud` 分支

> **此分支專為 Gemini App 雲端沙盒設計**：僅使用 Python 3 內建標準庫（`sqlite3` + `zipfile`），**完全不需要安裝 `anki` 套件或 `zstd`**，可直接匯入 Gemini 網頁版後產出能無縫匯入既有 `Word` 牌組的 `.apkg` 檔。
>
> 若需使用本機 Anki 官方函式庫版本，請切回 `main` 主線分支。

## 目錄結構

```text
TOEFL-Doc2Anki/ (branch: gemini-cloud)
├── SKILL.md                      # Skill 規範與操作手冊（識別碼：toefl-doc2anki）
├── scripts/
│   └── build_batch_apkg.py       # 純 Python 標準庫 Quality Gate、HTML 編譯與 .apkg 打包腳本
└── resources/
    └── template_base.apkg        # 13 KB 輕量基底包（含固定 ID 與淡藍多色 CSS）
```

## 在 Gemini App 中使用

1. 在 Gemini 網頁版輸入框點 **`+` → 匯入程式碼（Import from GitHub）**，貼上此分支網址：
   `https://github.com/RonaldLiu0714/TOEFL-Doc2Anki/tree/gemini-cloud`
2. 貼上你想整理的托福單字清單，請 Gemini 依 `SKILL.md` 規範整理並執行：
   ```bash
   python3 scripts/build_batch_apkg.py --input words.json --output Word.apkg --verify
   ```
3. 下載產出的 `Word.apkg`，直接在 Anki 以預設設定匯入既有的 `Word` 牌組（不會產生 `背單字+` 或多餘模板），再用 HyperTTS 批量補上發音即可。

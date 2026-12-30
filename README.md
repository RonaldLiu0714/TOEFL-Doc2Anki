# TOEFL Doc2Anki v2.2

把英文文章、PDF、網頁、截圖或詞表製成 Anki 詞卡。這個 Skill 會先判斷文中用法，排除詞庫裡已有的詞，再把原文義項放在第一位。原來的淡藍色卡面、牌組和 HyperTTS 流程都保持不變，並支援透過 **Anki MCP 驗證後直寫**。

## 直接對 AI 說

> 這是今天的 Reading Explorer。按精讀模式選最多 20 個詞，跳過我已收錄的詞。保留原句，A 級另外做反向和挖空卡，確認後直接寫入 Anki。

> 這篇新聞用泛讀模式。挑能在其他文章再用的片語，最多 6 個，先給我看候選清單。

> 只做截圖裡我畫線的詞。保留原句，片語一起挖空。

| 素材 | 選擇 | 預設處理 |
|---|---|---|
| 英文文章、PDF、網頁 | 精讀 `intensive` | 重點義項、論證、搭配與理解所需的學科詞，全文每千詞最多 25 個 |
| 新聞、雜誌、小說 | 泛讀 `extensive` | 偏重跨文章用法、常見搭配與重複詞，全文每千詞最多 10 個 |
| 截圖、圈選、劃線、單句 | 僅標記 `marked-only`、標記優先 `marked-first` 或全文 `all` | 有標記預設只取標記。標記優先可另補最多 2 個詞 |
| 單字或片語清單 | 原本的詞表流程 | 直接生成詞卡 JSON，不套用文章配額 |

全文上限按英文詞數向上取整。指定 `--max-words` 可取代預設上限。所有模式都可以少選。詞庫查重在計算名額之前進行。

## 使用環境

在現有專案直接使用 [SKILL.md](SKILL.md)，或執行 `bash scripts/install_skill.sh` 同步到 Antigravity 的 `~/.gemini/config/skills/toefl-doc2anki/`（會自動保留自己的 `data/`）。不要只替換打包腳本，它會載入同資料夾中的共用模組與 `resources/`。

- **文字選詞與 MCP 編譯**只需 Python 3.9 以上的標準庫。可讀 UTF-8 文字、Markdown、已儲存的 HTML 或標準輸入。網頁連結由 AI 取得正文。
- **圖片與 PDF**在 Mac 使用 Swift、PDFKit 與 Vision。沒有 Swift、辨識受限或排版複雜時，讓 AI 對照原文，轉成帶 `==標記==` 的文字。圖片中的手寫圈線和色塊要由 AI 看圖確認。文字型 PDF 原生螢光與底線註解可直接提取。
- **`.apkg` 打包**使用能匯入 `anki.collection` 的 Python（本機驗證版本為 Anki 25.9.4）。查重新版壓縮 `.apkg` 時需能在 PATH 找到 `zstd`。
- **私人詞庫**可用 `--existing-json`（可重複傳入，支援 `data/vocab_master.json`、字串陣列或 Anki MCP 的 `find_notes` / `notes_info` JSON 快照）與 `--existing-apkg Word_old.apkg` 合用。兩種來源都只讀，不會自動改動已收錄的詞或排程。

## 兩種寫入方式

### 方式 A：Anki MCP 驗證後直寫（已連線時優先）

不需安裝 `anki.collection`，由純 Python `scripts/build_mcp_notes.py` 共用 `scripts/card_compiler.py` 執行 Quality Gate、方案 C HTML 編譯與正面防洩題驗證後，輸出標準 `add_notes` / `update_note_fields` payload（詳見 [Anki MCP 直寫與安全規範](references/mcp.md)）：

```bash
python3 scripts/prepare_reading.py examples/reading/article.txt \
  --mode intensive --scope marked-first --max-words 3 \
  --candidates examples/reading/candidates.json \
  --existing-json data/vocab_master.json \
  --existing-json live_word.json \
  --output data/demo/plan.json

python3 scripts/build_mcp_notes.py \
  --reading-plan data/demo/plan.json --input examples/reading/words.json \
  --existing-json data/vocab_master.json --existing-json live_word.json \
  --live-output-json live_output.json \
  --reverse A --cloze A --preview data/demo/preview.html \
  --output data/demo/mcp_payload.json
```

預設只允許寫入白名單牌組 `Word`（`背單字`）與 `Word Output`（`背單字（輸出）`），一律設 `allow_duplicate: false`，並在寫入前確認、寫入後詢問是否同步 AnkiWeb。支援 `--update-note-id`（搭可選 `--output-note-id`）做熟詞新義安全更新，自動略過 `Word` 欄位與空的 `Audio` 欄位，不覆蓋既有 HyperTTS 發音。

### 方式 B：用範例跑一次 `.apkg` 打包

下列指令從專案根目錄執行。已附上[短文](examples/reading/article.txt)、[核對過的候選詞](examples/reading/candidates.json)和[完成的詞卡](examples/reading/words.json)，無須個人資料就能試跑。

```bash
python3 scripts/prepare_reading.py examples/reading/article.txt \
  --mode intensive --scope marked-first --max-words 3 \
  --candidates examples/reading/candidates.json \
  --output data/demo/plan.json

ANKI_PY="$HOME/Library/Application Support/AnkiProgramFiles/.venv/bin/python3"
"$ANKI_PY" scripts/build_batch_apkg.py \
  --reading-plan data/demo/plan.json --input examples/reading/words.json \
  --output data/demo/Word.apkg --reverse A --cloze A --verify
```

短文中劃了 `challenged` 和 `accounted for`，另選 `prevailing`。結果有 **3 張閱讀卡、2 張反向卡和 2 張挖空卡**。同一個包裡仍分成兩個牌組。

| 詞頭 | 原文語境 | 卡片上的第一義 |
|---|---|---|
| challenge | New evidence **challenged** the prevailing view … | 质疑，对……提出异议 |
| account for | Seasonal changes **accounted for** half of the variation … | 占（一定比例） |
| prevailing | the **prevailing** view | 普遍接受的，主流的 |

換成自己的素材時，先省略 `--candidates` 取得草稿。AI 需讀原文、校對詞形和詞義、決定選詞順序並撰寫新詞卡。腳本負責抽取文字、提供初選、核對目標詞及第一句、限制範圍、查重和編譯驗證。它不呼叫外部語言模型。完整原文會留在本機選詞計畫，建議用個別批次目錄保管。

詳見 [文章選詞](references/reading.md)、[標記與 OCR](references/context.md)、[詞卡 JSON](references/cards.md)、[Anki MCP 直寫](references/mcp.md)。

## 沿用原本的詞表和卡面

```bash
# 舊版 words.json 可以直接打包。若有既有詞庫，可另加 --existing-json（可重複）或 --existing-apkg
"$ANKI_PY" scripts/build_batch_apkg.py --input words.json --output Word.apkg --verify
"$ANKI_PY" scripts/build_batch_apkg.py --input words.json --output Word_Output.apkg \
  --reverse A --cloze A --output-only --verify
```

- **Word**（模板 ID `1778692557914`）沿用「背單字」（`1793126107942`）的「卡片 1」。七欄為 Word、IPA、Level、Core、Senses、Extra、Audio。釋義和譯文用簡體中文，掌握優先級 A／B／C 與 CEFR 等級分開。音頻預設留空，匯入後可用 HyperTTS 補上。
- **Word Output**（模板 ID `1796878818523`）沿用「背單字（輸出）」（`1796878818525`）的 13 欄與兩個模板。純翻面回想，首字母和字母數提示依詞典形計算，例如 `carry out`。挖空時按原句填入 `carried out`。支援分別指定 `--reverse A,B`、`--cloze all` 或 `--output-deck`。
- **驗證**會檢查衝突、額外筆記類型、張數、模板渲染和輸出卡正面洩題。`.apkg` 驗證在暫存收藏執行；MCP 驗證使用與 `resources/template_base.anki2` 逐字同步的 `resources/card_preview_templates.json`。驗證失敗會保留原輸出檔。請勿同時匯入同一批的合併包和分包。

## 進階輔助腳本（皆為可選，不改動既有卡片結構）

- **亮／深色＋手機預覽頁**：打包或編譯 MCP payload 加上 `--preview data/demo/preview.html`，驗證通過後原子寫入。
- **選配發音預設與封裝**：`build_mcp_notes.py` 與 `build_batch_apkg.py` 皆支援 `--tts-preset ava-vocab`（macOS `Ava (Premium)` 離線單詞朗讀：單詞 150 WPM／片語 145 WPM、前導 60ms 防藍牙吃字、HQ MP3 `qscale=2`＋`ffprobe` 壞檔校驗）、`ava-slow`（135／130 WPM），以及 `--with-tts [auto|edge|macos]`、`--tts-voice`、`--tts-rate`、`--tts-cache`。MCP 模式會輸出 `media_uploads` 供 `store_media_file` 先行上傳；預設留空給 HyperTTS。（macOS `say` 須在沙盒外執行。）
- **總表同步與 MCP 對帳**：`python3 scripts/sync_master.py merge|status|mark-output|reconcile-mcp`（僅寫入 JSON 追蹤欄位，不寫入 Anki；`reconcile-mcp` 可用 Anki MCP 快照校準 `nid`、`audio` 與 `has_output`）。
- **舊版 AnkiConnect v6 後備腳本**：`python3 scripts/anki_sync.py ping|export-known|export-leeches|sync-audio`（僅供未連 Anki MCP 且裝有 AnkiConnect `2055492159` 時使用；`sync-audio` 預設 dry-run）。
- **一鍵同步到 Antigravity**：`bash scripts/install_skill.sh`（自動校驗 SHA-256、執行測試、MCP 與 `.apkg` 煙霧測試，保留目標 `data/`）。

## 測試

```bash
"$ANKI_PY" -m unittest discover -s tests -v
```

使用一般 Python 也能跑選詞、MCP 編譯與對帳測試。沒有 Anki 時會跳過打包測試。範例和自動測試都不需要本人的詞庫。

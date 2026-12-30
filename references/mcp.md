# Anki MCP 直寫與安全規範（v2.2）

當 AnkiMCP 已連線時，優先使用本流程直接寫入本機 Anki，但**必須**先通過 `scripts/build_mcp_notes.py` 的 Quality Gate、方案 C HTML 編譯與輸出卡正面防洩題檢查。嚴禁繞過腳本直接手拼欄位呼叫 `add_notes`。

## 安全護欄（強制）

1. **牌組與筆記類型白名單**：預設僅允許寫入 `Word`（筆記類型 `背單字`）與 `Word Output`（筆記類型 `背單字（輸出）`）。除非使用者明確指定並加上 `--allow-custom-deck`，否則**不得**動到其他牌組（例如 `JLPT N1-N5`、`日語單字聽力`、`expression`）。
2. **模板預檢（不亂建模板）**：寫入前先呼叫 `model_names()` 確認 `背單字`（以及需要輸出卡時的 `背單字（輸出）`）已存在。若缺少任一筆記類型，**不要**呼叫 `create_model`；改走 `build_batch_apkg.py` 匯入一次 `.apkg` 以安裝正宗淡藍卡面樣式與固定 ID。
3. **禁止重複寫入**：`add_notes` 一律保持 `allow_duplicate: false`。
4. **寫前使用者確認**：實際呼叫 `add_notes` 或 `update_note_fields` 前，先向使用者展示：將新增／更新的詞頭清單、閱讀／輸出張數、目標牌組、略過的既有詞（含 `known_senses` 熟詞新義提醒），以及可選的 `--preview preview.html` 連結，確認後再執行。
5. **寫後同步詢問**：不自動同步 AnkiWeb。寫入完成後，詢問使用者是否要：
   - 同步更新 `data/vocab_master.json`（`sync_master.py merge` / `reconcile-mcp`）。
   - 呼叫 `sync` 同步至 AnkiWeb（依 MCP 規範先啟動 `sync()` 取得 `job_id`，再輪詢 `sync(job_id=...)` 至完成；若遇 `conflict`，切勿自行決定覆蓋方向，先問使用者）。

## 標準流程：即時查重 → 編譯驗證 → 批次直寫

1. **抓取即時真庫快照（唯讀）**：
   - `find_notes(query='deck:"Word"', include_first_field=true, limit=500)` → 存為暫存檔 `live_word.json`
   - 若要產輸出卡，另呼叫 `find_notes(query='deck:"Word Output"', include_first_field=true, limit=500)` → 存為暫存檔 `live_output.json`
   - 若該牌組超過 500 筆，依 `offset` 分頁取完；`prepare_reading.py` 與 `build_mcp_notes.py` 皆支援重複傳入 `--existing-json` / `--live-output-json`。
2. **選詞與熟詞新義偵測**：
   同時傳入本機總表（提供 `known_senses`）與即時快照（確保查重零誤差）：
   ```bash
   python3 scripts/prepare_reading.py article.txt \
     --mode intensive --scope all --candidates candidates.json \
     --existing-json data/vocab_master.json \
     --existing-json live_word.json \
     --output plan.json
   ```
3. **編譯並驗證 MCP Payload（純 Python，免 `ANKI_PY`）**：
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
   - 專為既有 `Word` 詞補輸出卡時，加上 `--output-only`，並以 `--live-output-json live_output.json` 查重。
   - 若只需閱讀卡，省略 `--reverse` 與 `--cloze`。
   - 若要寫入預設白名單外牌組，僅在使用者明確要求時加上 `--allow-custom-deck`。
4. **使用者確認後直寫**：
   - 若有使用 `--tts-preset` / `--with-tts`（見下方），**先**依 `mcp_payload.json` 的 `media_uploads` 逐筆呼叫 `store_media_file(filename=..., path=...)`。
   - 再依 `batches` 陣列，逐批直接以 `arguments` 呼叫 Anki MCP 的 `add_notes`。完成後回報 `created` / `skipped` / `failed` 與 `note_id`。
   > **發音提醒**：預設不傳 TTS 參數時，`Audio` 會留空給 HyperTTS 補發音；若要直接帶發音寫入，可加 `--tts-preset ava-vocab`（或 `ava-slow`）。

## 選配：離線 `Ava (Premium)` 單詞朗讀預設（`ava-vocab` / `ava-slow`）

`scripts/tts_audio.py` 內建兩組專為背單詞調校的離線 macOS 預設（不影響預設留空給 HyperTTS 的行為）：

| 預設 | 語音（自動降級順序） | 單詞／片語語速 | 前導靜音 | 編碼與驗證 |
|---|---|---|---:|---|
| `ava-vocab` | `Ava (Premium)` → Enhanced → `Samantha` | 150 / 145 WPM | 60 ms（防藍牙吃首輔音） | HQ MP3 (`qscale=2`) + `ffprobe` 校驗 |
| `ava-slow` | 同上 | 135 / 130 WPM | 60 ms | 同上 |

- 搭配 MCP 直寫時加上 `--tts-preset ava-vocab`（可加 `--tts-rate` 微調、`--tts-cache` 快取、`--media-dir` 指定音檔輸出目錄）：
  ```bash
  python3 scripts/build_mcp_notes.py \
    --input words.json --reading-plan plan.json \
    --existing-json data/vocab_master.json --existing-json live_word.json \
    --live-output-json live_output.json \
    --reverse A --cloze A \
    --tts-preset ava-vocab \
    --output mcp_payload.json
  ```
- 驗證全部通過（含防洩題）後才會寫入音檔與 `media_uploads`，失敗時不會殘留孤立音檔。
- **重要**：在 macOS 沙盒內執行 `say` 看不到新下載的 `Ava (Premium)`，且可能靜默產出壞檔；生成 TTS 時**須在沙盒外執行**（`tts_audio.py` 已內建 `ffprobe` 壞檔攔截與刪除）。

## 熟詞新義安全更新（不影響原有學習排程）

當 `plan.json` 的 `skipped` 出現 `known_senses`，且使用者**明確確認**要在既有詞卡追加新義項時：

1. 透過 `notes_info(notes=[<NID>])` 取得舊卡完整欄位與 `Audio`，合併原有義項與新義項後寫成單詞陣列 `polysemy_word.json`。
2. 提醒使用者**先關閉 Anki 瀏覽器視窗中正在檢視的該筆筆記**（避免更新失敗）。
3. 使用更新模式編譯並驗證（腳本會自動**排除 `Word` 欄位**，且當 `audio` 為空時**排除 `Audio` 欄位**，絕不覆蓋既有 HyperTTS 音頻）：
   ```bash
   python3 scripts/build_mcp_notes.py \
     --input polysemy_word.json \
     --update-note-id <READING_NID> \
     --output-note-id <OUTPUT_NID> --reverse A --cloze A \
     --preview polysemy_preview.html \
     --output mcp_update.json
   ```
   （若該詞尚未在 `Word Output`，省略 `--output-note-id` 與 `--reverse/--cloze`。）
4. 向使用者展示變更與預覽，確認後依 `mcp_update.json` 的 `updates` 呼叫 `update_note_fields`。

## 總表對帳（`reconcile-mcp`）

當 `data/vocab_master.json` 與真實 Anki 的 `nid`、`audio` 或 `has_output` 狀態不同步時，先將 `notes_info(include_fields=["Word", "Audio"])`（`Word` 牌組，建議每批 80–100 筆）與 `find_notes(include_first_field=true)`（`Word Output` 牌組）存入暫存 JSON，先跑 `--dry-run` 再正式寫回：

```bash
python3 scripts/sync_master.py reconcile-mcp \
  --master data/vocab_master.json \
  --word-notes word_batch_1.json --word-notes word_batch_2.json \
  --output-notes output_notes.json \
  --dry-run
```

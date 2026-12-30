# 截圖、劃線與單句

| 使用者意圖 | 參數 | 行為 |
|---|---|---|
| 只做畫線、圈選或點名的字詞 | `--scope marked-only` | 僅收完整標記，沒有標記時停止。預設保留全部不同標記 |
| 標記優先 | `--scope marked-first` | 先處理標記，再補最多兩個值得學的詞 |
| 全文提取 | `--scope all` | 整篇按精讀或泛讀挑選 |

只要有標記且使用者未指定範圍，就預設僅做標記。使用者的數量上限優先。把標記詞都列入候選，讓腳本回報重複與超額項。多個並列單字請分開標記，固定搭配保持一整段。

1. 對照原圖核對文字、閱讀順序和真正的筆跡。macOS 上腳本透過 Swift、PDFKit 和 Vision 讀取文字型 PDF、掃描頁與圖片。文字型 PDF 的原生螢光與底線註解、HTML 的 `<mark>` 和 `<u>` 會轉為 `==標記==`。**圖片或扁平 PDF 的色塊、手繪底線和圈選需要目視判斷**，OCR 只提供文字。
2. 指定 `--mark "accounted for"` 可標記該字面詞組的所有出現位置，可重複使用。只標一處時，把校正過的文字另存為 `passage.txt`，在對應位置插入 `==accounted for==`。保留上下文。句中同詞多義時，記得核對圈選的那一次。
3. 讀不到圖或 OCR 不可用時，能辨識就直接轉寫為帶標記的文字。標記看不清時只處理已確認的部分，列出待確認處。無法辨識任何指定標記時說明缺少的內容，不要猜詞或改做全文。對 PDF 欄位錯序、跨行斷字、頁碼和拼寫也要核對。
4. 使用 [文章選詞流程](reading.md) 校對候選與原文。像 `accounted for` 這樣的片語應把整段標成 `<b>accounted for</b>`。不要只遮住動詞或改成不合文法的原形。

```bash
python3 scripts/prepare_reading.py page.png --scope marked-only \
  --mark "accounted for" --mark "underlying" --output draft.json
```

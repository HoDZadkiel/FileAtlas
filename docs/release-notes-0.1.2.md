# FileAtlas 0.1.2

這一版讓 AI agent 可以完成整個安裝，修正設定視窗的顯示問題，並提供四種語言的 README。

> [!WARNING]
> FileAtlas 還在試用階段，可能有尚未發現的問題。請先用檔案不多、內容不重要的小資料夾試用，不要指定整顆磁碟，重要的檔案另外備份。
>
> 本軟體依 Apache License 2.0 按「現狀」提供，不附任何保證。在法律允許的範圍內，作者不對使用本軟體造成的檔案遺失、損壞或其他損失負責。

## 新增

- **README 四種語言**：除了繁體中文，新增[英文](https://github.com/HoDZadkiel/FileAtlas/blob/v0.1.2/README.en.md)、[日文](https://github.com/HoDZadkiel/FileAtlas/blob/v0.1.2/README.ja.md)與[簡體中文](https://github.com/HoDZadkiel/FileAtlas/blob/v0.1.2/README.zh-Hans.md)版。
- **交給 AI agent 安裝更自動**：你同意免責說明並選好資料夾後，agent 會完成下載、安裝、掃描與連線，並加入 FileAtlas 的 skill，讓它之後優先用 FileAtlas 查詢檔案。
- **`fileatlas apikey connect`**：建立只能查詢與提建議的 API key，並直接寫進 Claude Code（只限 Windows）或 Codex 的設定，不會顯示 key。

## 修正

- **「服務沒有執行」的提示**：服務啟動後會自己消失，不用切換頁面。
- **關閉常駐**：不再短暫顯示「另一個 FileAtlas 服務正在執行」。
- **設定視窗**：關閉再打開後，不再顯示上一次的操作結果；關閉期間也不再定期查詢服務狀態。
- **直接升級**：升級後會自動刪除下載的安裝檔（約 68 MB）。

## 升級

設定、索引和 API key 都會保留。不能換回舊版。

- **Windows 安裝版**：開啟「FileAtlas 設定」的「設定」頁，按「檢查更新」後直接升級。也可以下載新的安裝檔執行，會裝到原本的位置。
- **Windows 免安裝版與 Linux**：下載新版後覆蓋程式檔，步驟見[使用手冊](https://github.com/HoDZadkiel/FileAtlas/blob/v0.1.2/docs/usage.md)。

## 下載哪一個檔案

| 檔案 | 適合 |
|------|------|
| `fileatlas-0.1.2-windows-x64-setup.exe` | Windows 一般使用。安裝給目前的使用者，不需要系統管理員 |
| `fileatlas-0.1.2-windows-x64.zip` | Windows，不想安裝。程式、設定與資料都放在同一個資料夾 |
| `fileatlas-0.1.2-linux-x64.tar.gz` | Linux（x64、glibc 2.28 以上），解壓後即可執行 |
| `SHA256SUMS.txt` | 選用。上面三個檔案的 SHA-256 檢查碼 |

想讓 AI agent 代為安裝，見 [README](https://github.com/HoDZadkiel/FileAtlas/blob/v0.1.2/README.md)。自己安裝的步驟、手動連接 agent 的方式與已知限制和 0.1.0 相同，見 [0.1.0 發行說明](https://github.com/HoDZadkiel/FileAtlas/blob/v0.1.2/docs/release-notes-0.1.0.md)（檔名中的版本換成 0.1.2）。Windows 的檔案沒有程式碼簽章，會跳出警告。

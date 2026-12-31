# FileAtlas 0.1.3

這一版修正網頁計畫頁的兩個顯示問題，並提供四種語言的專案頁與架構圖。

> [!WARNING]
> FileAtlas 還在試用階段，可能有尚未發現的問題。請先用檔案不多、內容不重要的小資料夾試用，不要指定整顆磁碟，重要的檔案另外備份。
>
> 本軟體依 Apache License 2.0 按「現狀」提供，不附任何保證。在法律允許的範圍內，作者不對使用本軟體造成的檔案遺失、損壞或其他損失負責。

## 新增

- **專案頁四種語言**：[英文](https://hodzadkiel.github.io/FileAtlas/)、[繁體中文](https://hodzadkiel.github.io/FileAtlas/zh-Hant/)、[簡體中文](https://hodzadkiel.github.io/FileAtlas/zh-Hans/)與[日文](https://hodzadkiel.github.io/FileAtlas/ja/)。
- **架構圖與流程圖四種語言**：放在各語言的 README。README 首頁改為英文，繁體中文版在 [README.zh-Hant.md](https://github.com/HoDZadkiel/FileAtlas/blob/v0.1.3/README.zh-Hant.md)。

## 修正

- **計畫頁「下一步」的說明**：跟著介面語言顯示，不再固定是繁體中文。含永久刪除的計畫會直接說明要用指令核准。
- **計畫頁的指令**：視窗較窄時換行顯示，看得到完整的指令。

## 升級

設定、索引和 API key 都會保留。不能換回舊版。

- **Windows 安裝版**：開啟「FileAtlas 設定」的「設定」頁，按「檢查更新」後直接升級。也可以下載新的安裝檔執行，會裝到原本的位置。
- **Windows 免安裝版與 Linux**：下載新版後覆蓋程式檔，步驟見[使用手冊](https://github.com/HoDZadkiel/FileAtlas/blob/v0.1.3/docs/usage.md)。

## 下載哪一個檔案

| 檔案 | 適合 |
|------|------|
| `fileatlas-0.1.3-windows-x64-setup.exe` | Windows 一般使用。安裝給目前的使用者，不需要系統管理員 |
| `fileatlas-0.1.3-windows-x64.zip` | Windows，不想安裝。程式、設定與資料都放在同一個資料夾 |
| `fileatlas-0.1.3-linux-x64.tar.gz` | Linux（x64、glibc 2.28 以上），解壓後即可執行 |
| `SHA256SUMS.txt` | 選用。上面三個檔案的 SHA-256 檢查碼 |

想讓 AI agent 代為安裝，見 [README](https://github.com/HoDZadkiel/FileAtlas/blob/v0.1.3/README.md)。自己安裝的步驟、手動連接 agent 的方式與已知限制和 0.1.0 相同，見 [0.1.0 發行說明](https://github.com/HoDZadkiel/FileAtlas/blob/v0.1.3/docs/release-notes-0.1.0.md)（檔名中的版本換成 0.1.3）。Windows 的檔案沒有程式碼簽章，會跳出警告。

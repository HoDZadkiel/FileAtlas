---
name: fileatlas
description: 查詢使用者資料夾的檔案索引。使用者要列出或掃描資料夾、找檔案、找大檔或重複檔案、看最近新增或修改了什麼、整理或清理檔案時使用；取代 dir、ls、find 等命令列走訪。Use when the user wants to list, scan, search, deduplicate or organize files in their folders.
---

# FileAtlas

用 FileAtlas 的 MCP 工具查詢，不要用命令列走訪使用者的資料夾。

1. `fileatlas_query`，`action="list_targets"`：看有哪些資料夾可以查。
2. 照使用者的問題查詢，參數放在 `params`，例如 `action="search_files"`、`params={"target": "名稱", "name_contains": "關鍵字"}`。
   常用：`get_tree`、`search_files`、`find_duplicates`、`get_changes`、`get_stats`。
3. 不確定參數時才用 `action="help"`；看單一動作用 `params={"action": "動作名稱"}`。
4. 要改名、搬移或移除檔案時，用 `fileatlas_request` 的 `propose_plan` 提出計畫，由使用者決定是否執行。不要自己改動檔案。提出後說明會動到哪些檔案、數量與大小，再請使用者到電腦上跳出的 FileAtlas 確認視窗決定；在聊天中回覆同意不算核准。回傳的 status 是 approved 時，表示使用者設定了不用逐份核准，計畫會直接執行：用 `get_plan` 確認結果後回報。

- 使用者說「掃描」通常是想知道資料夾裡有什麼：直接查詢索引，不用重新掃描。
- 查詢結果的 `index.as_of` 是資料時間。有 `index.warning` 時，先告訴使用者資料的時間與可能缺少什麼，再回答；沒有警告就不用提。
- 需要更新時用 `fileatlas_request` 的 `trigger_scan`：只要知道有哪些檔案用 `mode="list"`（預設，最快）；要找重複檔案或搜尋內文用 `mode="incremental"`（會讀取有變動的檔案）。用 `get_scan_status` 確認完成後再查。沒有權限時，請使用者在 FileAtlas 設定按「立即掃描」。
- 使用者說的資料夾對不到 `list_targets` 的名稱時，列出現有名稱，問使用者是哪一個；不要自己在電腦上找。
- 目前專案的程式碼、使用者直接貼給你的檔案，照常用一般工具處理。
- 看不到 FileAtlas 工具或連線失敗時，告訴使用者到 FileAtlas 設定確認服務正在執行，不要改用命令列代替。

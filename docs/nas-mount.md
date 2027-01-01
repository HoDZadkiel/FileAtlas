# 用 FileAtlas 管理 NAS 共享：掛載指南與實機驗收

FileAtlas 不直接連 NAS，也不保管 SMB 帳密（D32、D35）。由你在作業系統上把共享掛載好，再把掛載點設成 target 的 `root`。這份文件說明怎麼掛載才安全，以及掛好之後怎麼逐項確認。

> 適用：Windows、Linux（含 Docker）、macOS。各平台的指令請依你的 NAS 實際名稱、共享名稱調整；文中的 `nas`、`photos`、`192.168.1.10` 都是範例。

## 1. 建議做法總覽

| 項目 | 建議 | 為什麼 |
|------|------|--------|
| NAS 帳號 | 建兩個：`fileatlas-ro`（只能讀）、`fileatlas-rw`（可寫） | 「掃描只能讀」由 NAS 權限保證，不只靠程式自律 |
| 掛載 | 同一個共享掛兩次：唯讀帳號 → `root`，可寫帳號 → `exec_root` | Surveyor 只用 `root`，Executor 只用 `exec_root`（D33） |
| 只需 observe | 只掛唯讀那一份，不設 `exec_root` | observe 只會產生腳本，FileAtlas 不寫入 |
| 資料庫 | 放在本機磁碟 | SQLite 放在網路磁碟上會拒絕啟動 |
| NAS 快照 | 開啟定期快照 | FileAtlas 的 undo 與隔離區之外，再多一層保護 |
| 多人共用的共享 | `min_idle_minutes: 30` | 別人正在上傳或編輯的檔案不會被搬走 |

`exec_root` 的寫入權限只在你要用 organize／full 模式時才需要；平常可以只掛唯讀。

## 2. 在 NAS 上準備

1. 建立帳號 `fileatlas-ro`，對要管理的共享只給「唯讀」。
2. 要讓 FileAtlas 搬移、改名、移入隔離區時，再建 `fileatlas-rw`，給「讀寫」。
3. 開啟該共享的定期快照（Synology：Snapshot Replication；QNAP：快照；TrueNAS：Periodic Snapshot Tasks）。
4. 隔離區預設在共享根目錄的 `.fileatlasdelete`。如果被移除的檔案不該讓其他人看到，可以設定 `quarantine_dir` 指到共享裡的某個子資料夾，並在 NAS 上把那個資料夾設成只有 `fileatlas-rw` 能讀（見第 6 節）。

## 3. Windows

Windows 不允許同一個使用者以兩組不同帳號連到**同一個伺服器名稱**（會出現錯誤 1219）。所以兩個掛載要用不同的名稱指向同一台 NAS，例如一個用主機名稱、一個用 IP：

```powershell
# 唯讀：用主機名稱（第一次會詢問密碼，存入 Windows 認證管理員）
cmdkey /add:nas /user:fileatlas-ro /pass
# 可寫：用 IP
cmdkey /add:192.168.1.10 /user:fileatlas-rw /pass
```

```powershell
# 確認兩個路徑都打得開
Get-ChildItem \\nas\photos | Select-Object -First 3
Get-ChildItem \\192.168.1.10\photos | Select-Object -First 3
```

設定檔直接用 UNC 路徑（不必對應磁碟機代號；常駐服務在登入時啟動，也看得到認證管理員裡的帳密）：

```yaml
profile: nas
targets:
  - name: photos
    root: '\\nas\photos'
    exec_root: '\\192.168.1.10\photos'
```

YAML 裡的 Windows 路徑請用單引號，反斜線才不會被當成跳脫字元。

## 4. Linux（原生或 Docker）

安裝 `cifs-utils`，把帳密放在只有 root 讀得到的檔案：

```bash
sudo install -d -m 700 /etc/fileatlas
printf 'username=fileatlas-ro\npassword=...\n' | sudo tee /etc/fileatlas/nas-ro.cred >/dev/null
printf 'username=fileatlas-rw\npassword=...\n' | sudo tee /etc/fileatlas/nas-rw.cred >/dev/null
sudo chmod 600 /etc/fileatlas/*.cred
sudo mkdir -p /mnt/nas/photos-ro /mnt/nas/photos-rw
```

`/etc/fstab`（`uid`／`gid` 填執行 FileAtlas 的使用者）：

```
//nas/photos /mnt/nas/photos-ro cifs credentials=/etc/fileatlas/nas-ro.cred,ro,soft,uid=1000,gid=1000,_netdev,nofail 0 0
//nas/photos /mnt/nas/photos-rw cifs credentials=/etc/fileatlas/nas-rw.cred,rw,soft,uid=1000,gid=1000,_netdev,nofail 0 0
```

```bash
sudo mount -a && findmnt -t cifs
```

掛載參數：

- `soft`：NAS 斷線時，操作回傳錯誤而不是一直等。FileAtlas 靠這個錯誤中止掃描、暫停執行（D35）。**不要用 `hard`**，否則斷線時掃描會卡住，直到 `list_timeout_seconds` 逾時。
- `ro`：唯讀那一份在作業系統層再擋一次寫入。
- `serverino`：cifs 的預設值，兩個掛載會回報相同的 inode，Executor 執行前會比對。若你的 NAS 必須用 `noserverino`，請在 target 設 `inode_stable: false`。
- `actimeo`：屬性快取秒數（預設 1）。如果剛改過的檔案在兩個掛載上偶爾比對不一致，可改成 `actimeo=0`（CI 用的就是這個值），代價是多一些網路請求。

Docker：在主機上依上面的方式掛載，再把兩個掛載點 bind mount 進容器（`deploy/docker-compose.yml`），容器內的路徑設成 `root` 與 `exec_root`。

## 5. macOS

macOS 同樣不適合以兩個帳號連同一個伺服器名稱，請和 Windows 一樣用主機名稱與 IP 分開：

```bash
mkdir -p ~/mnt/photos-ro ~/mnt/photos-rw
mount_smbfs -o rdonly //fileatlas-ro@nas/photos ~/mnt/photos-ro
mount_smbfs //fileatlas-rw@192.168.1.10/photos ~/mnt/photos-rw
mount | grep smbfs
```

`mount_smbfs` 會詢問密碼；要在登入時自動掛上，可以在 Finder 以「前往 → 連接伺服器」連線並存進鑰匙圈，再把它加入「登入項目」。用 Finder 掛載時沒辦法指定唯讀，唯讀就只靠 `fileatlas-ro` 帳號的 NAS 權限保證。

FileAtlas 需要「完整磁碟取用權限」才能讀到部分資料夾（M14 會補完整指南）。

## 6. 設定檔範例

```yaml
profile: nas                       # SMB 一律不分大小寫、擷取執行緒 2
targets:
  - name: photos
    root: /mnt/nas/photos-ro
    exec_root: /mnt/nas/photos-rw  # 只用 observe 時省略
    max_mode: organize
    # 網路檔案系統（D35）
    network_error_limit: 20        # 連續網路錯誤達此次數就中止掃描，不記任何刪除
    list_timeout_seconds: 120      # 單一資料夾列舉逾時就中止
    clock_skew_seconds: 0          # NAS 時鐘比本機慢時設定
    # read_limit_mib_s: 20         # 不想占滿 NAS 頻寬時限制讀取速度
    # Executor（M12）
    min_idle_minutes: 30           # 最近 30 分鐘內改過的檔案（資料夾看整棵子樹）不動
    quarantine_dir: _fileatlas/quarantine   # 預設 .fileatlasdelete；必須在同一個共享內
```

### 隔離區看得到嗎？

看得到。被 `remove` 或被取代的檔案只是搬進共享裡的隔離區資料夾，**檔名與內容都還在**，任何能存取共享根目錄的人都能打開。

- Windows 上建立隔離區資料夾時會設成隱藏，但這只是檔案總管預設不顯示，不是權限。
- 名稱以 `.` 開頭的資料夾，macOS 與 Linux 預設也不顯示，同樣不是權限。
- Linux、macOS 本機磁碟上，隔離區只有執行 FileAtlas 的帳號能進入；換執行帳號時要一起改擁有者。
- 要真正擋住其他人：把 `quarantine_dir` 設到一個子資料夾（例如 `_fileatlas/quarantine`），在 NAS 上讓 `_fileatlas` 只有 `fileatlas-rw` 能讀寫。隔離區必須和被管理的檔案在同一個共享裡，因為搬移不跨磁碟。
- 移入隔離區的項目只有 `fileatlas quarantine purge` 會真正刪除；到期只會提醒。（另有預設關閉的永久移除，見 [usage.md](usage.md#永久移除)。）

## 7. 實機驗收檢查清單

每個平台各做一次。每一項都寫了預期結果；不符合時請記下指令輸出。

### A. 掛載與掃描

- [ ] `fileatlas targets sync` 後 `fileatlas targets list`：`root`、`exec_root` 與你的設定相同，大小寫顯示「不分」。
- [ ] `fileatlas scan photos` 成功；`fileatlas runs show <run id>` 顯示「檔案系統：…（網路）」。Linux 會是 `cifs`；Windows 透過 SMB 通常回報 `NTFS`，但仍應標示「網路」。
- [ ] 資料庫在本機：把 `database_url` 指到共享上的路徑時，`fileatlas db migrate` 應拒絕啟動。

### B. 斷線與掛載消失

- [ ] 掃描進行中拔掉網路線或關閉 NAS 的 SMB 服務：掃描以 failed 結束，`runs show` 的說明提到網路錯誤或逾時；恢復後再掃描一次，**沒有任何檔案被記成刪除**。
- [ ] 卸載共享（Linux `sudo umount /mnt/nas/photos-ro`；Windows 刪除認證或改錯路徑）後掃描：中止並說明「疑似掛載消失」或「掛載類型改變」，不記刪除。重新掛上後恢復正常。

### C. Executor（需要 `exec_root` 與 organize 以上）

- [ ] agent 提出一個 move，`fileatlas plan approve`、`fileatlas plan execute`：成功；在 NAS 的檔案總管確認檔案已搬到新位置。
- [ ] 把 `exec_root` 暫時改成另一個資料夾（內容不同）再執行一份 Plan：在動任何檔案之前就失敗，說明提到 root 與 exec_root 不一致。
- [ ] 設 `min_idle_minutes: 30`，在共享上剛存檔的檔案：agent 提出 Plan 時被拒絕，說明「最近 30 分鐘內有修改」。
- [ ] 核准一份含多個 move 的 Plan，執行到一半斷線（可在 Plan 很大時中途拔網路線）：`fileatlas plan list` 顯示仍為 executing；恢復連線後等 worker 下一輪，或執行 `fileatlas plan recover <id>`，狀態變成 partially_done 或 failed，`fileatlas oplog` 中每一步的結果與 NAS 上的實況相符。
- [ ] 對一份已執行的 Plan 執行 `fileatlas plan undo <id>`，還原到一半斷線：同樣停在 executing；恢復後復原，已搬回原位的步驟為 undone、還沒還原的維持 done，可再 undo 一次完成。
- [ ] `remove` 一個檔案：出現在 `quarantine_dir` 底下；Windows 上該資料夾為隱藏；以另一個 NAS 帳號確認是否看得到（依你在 NAS 上設定的權限）。`fileatlas quarantine restore <id>` 能搬回原位。

### D. 效能（選做）

- [ ] `uv run python src/scripts/bench_scan.py <掛載點>`：記下首次、增量、全量掃描的秒數。增量掃描應明顯快於首次。若 NAS 頻寬被占滿，可加 `--read-limit 20` 比較。

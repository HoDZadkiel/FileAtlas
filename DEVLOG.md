## 2026-10-21

### 修改內容（Changes）
- 實作 D10 變更歷史保留：`TargetConfig.history_days`（預設 365，0 = 永久）
- 新增 `src/fileatlas/store/history.py`：`prune_history`（分批刪除、逐批 commit）、`count_prunable`
- `worker.py`：啟動後第一次 tick 與之後每 24 小時依各 target 清除過期歷史；新增 metric `fileatlas_history_pruned_total{target}`
- CLI 新增 `fileatlas history prune [target] [--dry-run]`，寫入 audit_log（`history.prune`）
- 新增 `tests/integration/test_history_retention.py`（SQLite + PG）
- 同步 `docs/architecture.md`／`.html`、`README.md`、`config/fileatlas.example.yaml`
- `DEVLOG.md` 改為納入版控：從 `.gitignore` 移除，`CLAUDE.md` 的版控規則同步修改

### 問題與解法（Problems & Solutions）
- 不需 migration：保留天數以 YAML 為準（與移除門檻相同），worker 直接讀設定
- 本機 PG 測試需 `uv sync --extra pg`，否則缺 psycopg

### 待辦事項（TODO）
- 使用者檢查 D10 實作；之後可考慮 JSON 日誌、M6b／M6c 或 roadmap

---
name: fileatlas
description: 查询用户文件夹的文件索引。用户要列出或扫描文件夹、找文件、找大文件或重复文件、查看最近新增或修改了什么、整理或清理文件时使用；代替 dir、ls、find 等命令行遍历。Use when the user wants to list, scan, search, deduplicate or organize files in their folders.
---

# FileAtlas

用 FileAtlas 的 MCP 工具查询，不要用命令行遍历用户的文件夹。

1. `fileatlas_query`，`action="list_targets"`：查看有哪些文件夹可以查。
2. 按用户的问题查询，参数放在 `params`，例如 `action="search_files"`、`params={"target": "名称", "name_contains": "关键字"}`。
   常用：`get_tree`、`search_files`、`find_duplicates`、`get_changes`、`get_stats`。
3. 不确定参数时才用 `action="help"`；查看单个操作用 `params={"action": "操作名称"}`。
4. 要重命名、移动或移除文件时，用 `fileatlas_request` 的 `propose_plan` 提出计划，由用户决定是否执行。不要自己改动文件。提出后说明会涉及哪些文件、数量与大小，再请用户到电脑上弹出的 FileAtlas 确认窗口决定；在聊天中回复同意不算批准。返回的 status 是 approved 时，表示用户设置了不用逐份批准，计划会直接执行：用 `get_plan` 确认结果后汇报。

- 用户说“扫描”通常是想知道文件夹里有什么：直接查询索引，不用重新扫描。
- 查询结果的 `index.as_of` 是数据时间。有 `index.warning` 时，先告诉用户数据的时间与可能缺少什么，再回答；没有警告就不用提。
- 需要更新时用 `fileatlas_request` 的 `trigger_scan`：只要知道有哪些文件用 `mode="list"`（默认，最快）；要找重复文件或搜索内容用 `mode="incremental"`（会读取有变动的文件）。用 `get_scan_status` 确认完成后再查。没有权限时，请用户在 FileAtlas 设置点击“立即扫描”。
- 用户说的文件夹对不上 `list_targets` 的名称时，列出现有名称，问用户是哪一个；不要自己在电脑上找。
- 当前项目的代码、用户直接贴给你的文件，照常用一般工具处理。
- 看不到 FileAtlas 工具或连接失败时，告诉用户到 FileAtlas 设置确认服务正在运行，不要改用命令行代替。

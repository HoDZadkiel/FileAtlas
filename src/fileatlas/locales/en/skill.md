---
name: fileatlas
description: Query the file index of the user's folders. Use when the user wants to list, scan, search, deduplicate or organize files in their folders, find large files, or see what was recently added or modified. Use instead of walking folders with command-line tools such as dir, ls or find.
---

# FileAtlas

Query with FileAtlas's MCP tools. Don't walk the user's folders with the command line.

1. `fileatlas_query`, `action="list_targets"`: see which folders you can query.
2. Query according to the user's question, putting arguments in `params`, for example `action="search_files"`, `params={"target": "name", "name_contains": "keyword"}`.
   Common actions: `get_tree`, `search_files`, `find_duplicates`, `get_changes`, `get_stats`.
3. Use `action="help"` only when unsure about parameters; for a single action, use `params={"action": "action name"}`.
4. To rename, move or remove files, propose a plan with `propose_plan` of `fileatlas_request` and let the user decide whether to run it. Don't change files yourself. After proposing, explain which files are affected, how many and how large, then ask the user to decide in the FileAtlas approval window that opens on their computer. Agreeing in chat does not approve the plan. If the returned status is approved, the user has chosen not to approve each plan and it runs right away: check the result with `get_plan`, then report it.

- When the user says "scan", they usually want to know what is in a folder, so query the index directly without rescanning.
- `index.as_of` in a query result is the time of the data. If there is an `index.warning`, first tell the user how old the data is and what may be missing, then answer. Without a warning, don't mention it.
- To update the index, use `trigger_scan` of `fileatlas_request`. Use `mode="list"` (the default and fastest) when you only need to know which files exist, and `mode="incremental"` (reads changed files) before looking for duplicates or searching text. Check with `get_scan_status` that it has finished, then query again. Without permission, ask the user to click "Scan now" in FileAtlas Settings.
- If the folder the user mentions doesn't match any name from `list_targets`, list the existing names and ask which one. Don't search the computer yourself.
- Handle the current project's code and files the user pastes to you with your usual tools.
- If you don't see the FileAtlas tools or the connection fails, tell the user to check in FileAtlas Settings that the service is running. Don't fall back to the command line.

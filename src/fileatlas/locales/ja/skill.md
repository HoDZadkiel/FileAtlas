---
name: fileatlas
description: ユーザーのフォルダーのファイルインデックスを検索する。ユーザーがフォルダーの一覧表示やスキャン、ファイルの検索、大きいファイルや重複ファイルの検出、最近追加・変更されたものの確認、ファイルの整理や削除を求めたときに使用する。dir、ls、find などのコマンドによる走査の代わりになる。Use when the user wants to list, scan, search, deduplicate or organize files in their folders.
---

# FileAtlas

FileAtlas の MCP ツールで検索してください。コマンドラインでユーザーのフォルダーを走査しないでください。

1. `fileatlas_query` を `action="list_targets"` で呼び出し、検索できるフォルダーを確認します。
2. ユーザーの質問に合わせて検索します。パラメーターは `params` に指定します。例：`action="search_files"`、`params={"target": "名前", "name_contains": "キーワード"}`。
   よく使うもの：`get_tree`、`search_files`、`find_duplicates`、`get_changes`、`get_stats`。
3. パラメーターがわからないときだけ `action="help"` を使います。特定の操作を調べるには `params={"action": "操作名"}` を指定します。
4. ファイルの名前変更、移動、削除が必要な場合は、`fileatlas_request` の `propose_plan` で計画を提案し、実行するかどうかはユーザーに判断してもらいます。自分でファイルを変更しないでください。

- ユーザーが「スキャンして」と言う場合は、たいていフォルダーに何があるかを知りたいという意味です。再スキャンはせず、インデックスをそのまま検索してください。
- ユーザーが言うフォルダーが `list_targets` の名前と一致しないときは、既存の名前を一覧で示して、どれかをユーザーに確認してください。コンピューター内を自分で探さないでください。
- 現在のプロジェクトのコードや、ユーザーが直接貼り付けたファイルは、通常のツールで扱ってかまいません。
- FileAtlas のツールが見つからない、または接続に失敗する場合は、FileAtlas 設定でサービスが実行中か確認するようユーザーに伝えてください。コマンドラインで代替しないでください。

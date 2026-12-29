; 日本語：この製品固有の文章。一般のメッセージは compiler:Languages\Japanese.isl
[LangOptions]
DialogFontName=Yu Gothic UI
WelcomeFontName=Yu Gothic UI

[Messages]
WizardLicense=ご使用前の注意事項と免責事項
SelectDirBrowseLabel=このままでよい場合は「次へ」をクリックしてください。別のフォルダーを選ぶには「参照」をクリックしてください。設定とインデックスデータベースは、ここでの選択に関係なく常に %LOCALAPPDATA%\fileatlas に保存されます。
ConfirmUninstall=%1 をアンインストールしますか？%n%nこの後、インデックスデータベース、設定、ログも削除するかどうかを確認します。
FinishedLabel=FileAtlas のインストールが完了しました。%n%n次の手順：スタートメニューから「FileAtlas 設定」を開き、スキャンするフォルダーの追加、サービスの開始、API key の作成を行ってください%n詳細設定：%LOCALAPPDATA%\fileatlas\fileatlas.yaml%n%n【試用版】まずは重要でないファイルが入った小さなフォルダーでお試しください。ドライブ全体（D:\ など）やユーザーフォルダー全体は指定しないでください。重要なファイルは先にバックアップしてください。
FinishedLabelNoIcons=FileAtlas のインストールが完了しました。%n%n【試用版】まずは重要でないファイルが入った小さなフォルダーでお試しください。ドライブ全体（D:\ など）やユーザーフォルダー全体は指定しないでください。重要なファイルは先にバックアップしてください。
UninstalledAll=%1 をアンインストールしました。%n%n次の項目は自動では処理されません：%n・Claude Desktop などの MCP 設定にある fileatlas.exe を指す項目%n・以前に許可したファイアウォールの規則（削除には管理者権限が必要です）%n・スキャン対象フォルダー内の .fileatlasdelete

[CustomMessages]
LanguageCode=ja
SettingsShortcut=FileAtlas 設定
CommandShortcut=FileAtlas コマンドプロンプト
DesktopIcon=デスクトップに「FileAtlas 設定」のショートカットを作成する
AddPathTask=ターミナルで fileatlas コマンドを直接実行できるようにする（ユーザーの PATH に追加）
AddPathFailed=%1 を PATH に追加できませんでした。FileAtlas は通常どおり使えます。コマンドを実行するには、スタートメニューの「FileAtlas コマンドプロンプト」を開いてください。
StartupGroup=FileAtlas サービスの自動起動（後で「FileAtlas 設定」で切り替えられます）：
StartupNone=自動的に起動しない
ResidentTask=Windows へのサインイン時に起動する
OpenSettingsFirst=「FileAtlas 設定」を開いて、スキャンするフォルダーを追加する
LaunchSettings=FileAtlas 設定を開く
ProjectPage=GitHub ページ(&G)
OpenPageFailed=ブラウザーを開けませんでした。次のページを開いてください：%n%1
StartTaskFailed=バックグラウンドサービスを再起動できませんでした：%1%n次回のサインイン時に自動的に開始されます。「FileAtlas 設定」でも確認できます。
RestoreFailed=以前のバージョンの %1 を復元できませんでした。セットアップをもう一度実行してください。
DirOverlap=%1 は設定とインデックスデータベースのフォルダー（%2）と重なっているため、アンインストール時にデータが削除される可能性があります。別の場所を指定してください。
DirPortable=%1 はインストール不要版（ポータブルモード）のフォルダーです。別の場所を指定してください。
DirNotEmpty=%1 にはすでに他のファイルがあります。空のフォルダーか新しいフォルダーを指定してください。
DirNoPermission=%1 に書き込む権限がありません。セットアップは管理者権限を使用しないため、ご自身が書き込める場所を指定してください。
DirOtherOwner=%1 はこのパソコンの別のアカウントのもので、プログラムを差し替えられる恐れがあります。別のフォルダーを指定してください。
UpgradeInPlace=このコンピューターには FileAtlas %1 がインストールされています。現在の場所で %2 に置き換えます：
Downgrade=新しい FileAtlas %1 がすでにインストールされています。このインストーラーは %2 です。%n%n古いバージョンは新しいインデックスデータベースを読み取れないため、戻すことはできません。GitHub のプロジェクトページから最新版をダウンロードしてください。
OtherCopy=このコンピューターには別の FileAtlas があります：%n%n%1%nそれぞれに設定、インデックス、API key があり、サインイン時に自動的に開始できるのは 1 つだけです。1 つだけにするには、「いいえ」を選び、先に既存のものを整理してください。%n%nもう 1 つインストールしますか？
PortableCopy=ポータブル版
MemoOtherCopies=このコンピューターにある他の FileAtlas（変更しません）：
UpgradeCannotMove=アップグレード時は場所を変更できません。変更するには、先に FileAtlas をアンインストール（データを残すを選択）してから、再インストールしてください。
OtherResident=別の FileAtlas がサインイン時に自動的に開始するように設定されています：%n%n%1%n%n続行すると、それを停止し、今回インストールするバージョンを開始するように変更します。続行しますか？
MemoData=設定とインデックスデータベース：
MemoUpgrade=アップグレード：
MemoUpgradeStop=最初に、実行中の FileAtlas（設定ウィンドウ、サービス、MCP 接続）を終了します。
MemoUpgradeKeep=設定とインデックスデータベースは保持されます。
FinishedKept=FileAtlas %1 のインストールが完了しました。%n%nこれまでの設定、インデックス、API key はそのまま残っているので、続けて使用できます。%n%n【試用版】まずは重要でないファイルが入った小さなフォルダーでお試しください。ドライブ全体（D:\ など）やユーザーフォルダー全体は指定しないでください。重要なファイルは先にバックアップしてください。
StopFailed=実行中の FileAtlas を終了できませんでした。手動で終了してから、もう一度お試しください。
ReplaceFailed=%1 内のファイルを置き換えられませんでした。このフォルダーを使用しているプログラムを閉じてから、もう一度お試しください。
MigrateFailed=データベースの作成またはアップグレードに失敗しました：%1%n%n問題を解決した後、コマンドプロンプトで次のコマンドを実行できます：%n%2
ServiceFailed=サインイン時の自動開始の設定に失敗しました：%1%n%n問題を解決した後、コマンドプロンプトで次のコマンドを実行できます：%n%2
StatusMigrate=データベースを準備しています…
StatusAutostart=自動開始を設定しています…
RemoveTaskFailed=タスク「%1」を削除できませんでした。「タスク スケジューラ」で手動で削除してください。%n%2
AskDeleteData=インデックスデータベース、設定、ログも削除しますか？%n%n%1%n%n削除すると元に戻せません。変更履歴、agent の記録、API key、マスク用の鍵がすべて失われます。%n別の方法でインストールした FileAtlas もこのフォルダーを使用します。スキャン対象のファイルには影響しません。%n%n「いいえ」を選ぶと保持され、再インストール後に引き続き使用できます。
DeleteDataFailed=%1 を完全には削除できませんでした。手動で削除してください。
UninstallStopFailed=実行中の FileAtlas を終了できませんでした。一部のファイルが削除できない可能性があります。

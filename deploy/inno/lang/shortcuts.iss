; 捷徑名稱依語言不同：升級時換語言，刪掉其他語言名稱的舊捷徑（只列我們自己建立過的確切檔名）
[InstallDelete]
Type: files; Name: "{userprograms}\FileAtlas 設定.lnk"; Languages: zh_cn en
Type: files; Name: "{userdesktop}\FileAtlas 設定.lnk"; Languages: zh_cn en
Type: files; Name: "{userprograms}\FileAtlas 设置.lnk"; Languages: zh_tw en ja
Type: files; Name: "{userdesktop}\FileAtlas 设置.lnk"; Languages: zh_tw en ja
Type: files; Name: "{userprograms}\FileAtlas Settings.lnk"; Languages: zh_tw zh_cn ja
Type: files; Name: "{userdesktop}\FileAtlas Settings.lnk"; Languages: zh_tw zh_cn ja
Type: files; Name: "{userprograms}\FileAtlas 命令列.lnk"; Languages: zh_cn en ja
Type: files; Name: "{userprograms}\FileAtlas 命令行.lnk"; Languages: zh_tw en ja
Type: files; Name: "{userprograms}\FileAtlas Command Prompt.lnk"; Languages: zh_tw zh_cn ja
Type: files; Name: "{userprograms}\FileAtlas コマンドプロンプト.lnk"; Languages: zh_tw zh_cn en

[Code]
// 任何語言的桌面捷徑：換語言升級時舊名稱會被上面刪掉，要用新名稱補回來
function AnyDesktopShortcut: Boolean;
begin
  Result := FileExists(ExpandConstant('{userdesktop}\FileAtlas 設定.lnk')) or
    FileExists(ExpandConstant('{userdesktop}\FileAtlas 设置.lnk')) or
    FileExists(ExpandConstant('{userdesktop}\FileAtlas Settings.lnk'));
end;

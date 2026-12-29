; 简体中文：这个产品自己的文字；安装程序的一般消息在 ..\ChineseSimplified.isl
[Messages]
FinishedLabel=FileAtlas 已安装完成。%n%n下一步：从“开始”菜单打开“FileAtlas 设置”，添加要扫描的文件夹、启动服务、创建 API key%n高级设置：%LOCALAPPDATA%\fileatlas\fileatlas.yaml%n%n【试用版】请先用不重要的小文件夹试用，不要指定整个磁盘（例如 D:\）或整个用户文件夹；重要文件请先备份。
FinishedLabelNoIcons=FileAtlas 已安装完成。%n%n【试用版】请先用不重要的小文件夹试用，不要指定整个磁盘（例如 D:\）或整个用户文件夹；重要文件请先备份。
UninstalledAll=%1 已卸载。%n%n以下项目不会自动处理：%n・Claude Desktop 等程序的 MCP 设置中指向 fileatlas.exe 的条目%n・曾经允许的防火墙规则（删除需要管理员权限）%n・被扫描文件夹里的 .fileatlasdelete

[CustomMessages]
LanguageCode=zh-Hans
SettingsShortcut=FileAtlas 设置
CommandShortcut=FileAtlas 命令行
DesktopIcon=在桌面创建“FileAtlas 设置”快捷方式
AddPathTask=让终端可以直接运行 fileatlas 命令（加入用户的 PATH）
AddPathFailed=无法把 %1 加入 PATH。FileAtlas 仍可正常使用；要在终端运行，请从开始菜单打开“FileAtlas 命令行”。
StartupGroup=自动启动 FileAtlas 服务（之后可在“FileAtlas 设置”中切换）：
StartupNone=不自动启动
ResidentTask=登录 Windows 时启动
OpenSettingsFirst=打开“FileAtlas 设置”，添加要扫描的文件夹
LaunchSettings=打开 FileAtlas 设置
ProjectPage=GitHub 项目页面(&G)
OpenPageFailed=无法打开浏览器，请自行访问：%n%1
StartTaskFailed=无法重新启动后台服务：%1%n下次登录时会自动启动，也可以在“FileAtlas 设置”中查看。
RestoreFailed=无法还原旧版的 %1，请重新运行安装程序。
DirOverlap=%1 与设置、索引数据库的文件夹（%2）重叠，卸载程序时可能删到数据。请改用其他位置。
DirPortable=%1 是免安装版（便携模式）的文件夹，请改用其他位置。
DirNotEmpty=%1 里已经有其他文件，请改用空的或新的文件夹。
DirNoPermission=没有权限写入 %1。安装程序不使用管理员权限，请改用自己可以写入的位置。
DirOtherOwner=%1 属于这台电脑的其他账号，对方可以换掉里面的程序，请改用其他文件夹。
UpgradeInPlace=这台电脑已经安装 FileAtlas %1，将在原来的位置换成 %2：
Downgrade=已经安装较新的 FileAtlas %1，这个安装文件是 %2。%n%n旧版读不懂新版的索引数据库，所以不能换回旧版。请到 GitHub 项目页面下载最新版。
OtherCopy=这台电脑还有另一份 FileAtlas：%n%n%1%n每一份各有自己的设置、索引和 API key，只有一份能设为登录时自动启动。只想保留一份时，请先按“否”，处理原来那一份再安装。%n%n仍要再安装一份吗？
PortableCopy=免安装版
MemoOtherCopies=这台电脑上的其他 FileAtlas（不会更改）：
UpgradeCannotMove=升级时不能更改位置。要换位置，请先卸载 FileAtlas（选择保留数据），再重新安装。
OtherResident=已经有另一份 FileAtlas 设为登录时自动启动：%n%n%1%n%n继续的话会停止它，改为启动本次安装的版本。要继续吗？
MemoData=设置与索引数据库：
MemoUpgrade=升级：
MemoUpgradeStop=会先结束正在运行的 FileAtlas（设置窗口、服务、MCP 连接）。
MemoUpgradeKeep=设置与索引数据库会保留。
StopFailed=无法结束正在运行的 FileAtlas，请手动结束后再试一次。
ReplaceFailed=无法替换 %1 里的文件，请关闭正在使用这个文件夹的程序后再试一次。
MigrateFailed=创建或升级数据库失败：%1%n%n排除问题后可在命令行运行：%n%2
ServiceFailed=设置登录时自动启动失败：%1%n%n排除问题后可在命令行运行：%n%2
StatusMigrate=正在准备数据库…
StatusAutostart=正在设置自动启动…
RemoveTaskFailed=无法删除计划任务“%1”，请在“任务计划程序”中手动删除。%n%2
AskDeleteData=要一并删除索引数据库、设置与日志吗？%n%n%1%n%n删除后无法恢复：变更历史、agent 记录、API key 与遮蔽用的密钥都会消失。%n用其他方式安装的 FileAtlas 也使用这个文件夹。被扫描的文件不受影响。%n%n选“否”会保留，重新安装后可以继续使用。
DeleteDataFailed=无法完全删除 %1，请手动删除。
UninstallStopFailed=无法结束正在运行的 FileAtlas，部分文件可能删不掉。

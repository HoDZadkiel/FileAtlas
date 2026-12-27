; English: product-specific text, on top of compiler:Default.isl
[Messages]
WizardLicense=Before You Use: Notice and Disclaimer
SelectDirBrowseLabel=Click Next to use this location, or click Browse to choose another folder. Settings and the index database always stay in %LOCALAPPDATA%\fileatlas, whatever you choose here.
ConfirmUninstall=Are you sure you want to uninstall %1?%n%nYou will then be asked whether to delete the index database, settings and logs as well.
FinishedLabel=FileAtlas has been installed.%n%nNext: open "FileAtlas Settings" from the Start menu, add the folders to scan, start the service and create an API key.%nAdvanced settings: %LOCALAPPDATA%\fileatlas\fileatlas.yaml%n%n[Trial version] Try it first with a small folder of unimportant files. Do not select an entire drive (such as D:\) or your whole user folder. Back up important files first.
FinishedLabelNoIcons=FileAtlas has been installed.%n%n[Trial version] Try it first with a small folder of unimportant files. Do not select an entire drive (such as D:\) or your whole user folder. Back up important files first.
UninstalledAll=%1 has been uninstalled.%n%nThe following are not handled automatically:%n・Entries pointing to fileatlas.exe in the MCP settings of Claude Desktop and other apps%n・Firewall rules you previously allowed (removing them requires administrator rights)%n・.fileatlasdelete folders inside scanned folders

[CustomMessages]
LanguageCode=en
SettingsShortcut=FileAtlas Settings
CommandShortcut=FileAtlas Command Prompt
DesktopIcon=Create a "FileAtlas Settings" shortcut on the desktop
StartupGroup=Start the FileAtlas service automatically (you can change this later in "FileAtlas Settings"):
StartupNone=Do not start automatically
ResidentTask=When you sign in to Windows
OpenSettingsFirst=Open "FileAtlas Settings" and add the folders to scan
LaunchSettings=Open FileAtlas Settings
ProjectPage=&GitHub page
OpenPageFailed=The browser could not be opened. Go to:%n%1
StartTaskFailed=Could not restart the background service: %1%nIt will start automatically at your next sign-in. You can also check it in "FileAtlas Settings".
RestoreFailed=Could not restore the previous version of %1. Please run Setup again.
DirOverlap=%1 overlaps the folder for settings and the index database (%2), so uninstalling could delete your data. Please choose another location.
DirPortable=%1 is the folder of a portable copy (portable mode). Please choose another location.
DirNotEmpty=%1 already contains other files. Please choose an empty or new folder.
DirNoPermission=You do not have permission to write to %1. Setup does not use administrator rights, so please choose a location you can write to.
UpgradeInPlace=FileAtlas %1 is already installed on this computer and will be replaced with %2 in its current location:
Downgrade=A newer FileAtlas %1 is already installed. This installer is for %2.%n%nAn older version cannot read the newer index database, so going back is not possible. Download the latest version from the GitHub project page.
OtherCopy=There is another copy of FileAtlas on this computer:%n%n%1%nEach copy has its own settings, index and API keys, and only one can start automatically at sign-in. To keep a single copy, choose No and deal with the existing one first.%n%nInstall another copy anyway?
PortableCopy=portable
MemoOtherCopies=Other copies of FileAtlas on this computer (left unchanged):
UpgradeCannotMove=The location cannot be changed during an upgrade. To move it, uninstall FileAtlas (choose to keep your data), then install it again.
OtherResident=Another copy of FileAtlas is already set to start automatically at sign-in:%n%n%1%n%nIf you continue, it will be stopped and the version being installed will start instead. Continue?
MemoData=Settings and index database:
MemoUpgrade=Upgrade:
MemoUpgradeStop=Any running FileAtlas (settings window, service, MCP connections) will be closed first.
MemoUpgradeKeep=Settings and the index database will be kept.
StopFailed=Could not close the running FileAtlas. Please close it manually and try again.
ReplaceFailed=Could not replace the files in %1. Please close any programs using this folder and try again.
MigrateFailed=Creating or upgrading the database failed: %1%n%nAfter fixing the problem, you can run this from a command prompt:%n%2
ServiceFailed=Setting up automatic start at sign-in failed: %1%n%nAfter fixing the problem, you can run this from a command prompt:%n%2
StatusMigrate=Preparing the database...
StatusAutostart=Setting up automatic start...
RemoveTaskFailed=Could not delete the scheduled task "%1". Please delete it manually in Task Scheduler.%n%2
AskDeleteData=Also delete the index database, settings and logs?%n%n%1%n%nThis cannot be undone: change history, agent records, API keys and the masking key will be lost.%nCopies of FileAtlas installed in other ways use this folder too. Scanned files are not affected.%n%nChoose No to keep them so you can continue using them after reinstalling.
DeleteDataFailed=Could not completely delete %1. Please delete it manually.
UninstallStopFailed=Could not close the running FileAtlas. Some files may not be removed.

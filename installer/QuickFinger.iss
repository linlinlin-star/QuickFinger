; QuickFinger Windows 安装向导（Inno Setup 6/7 兼容）
; 构建前需先运行：python mediapipe_demo\build_release.py
; 用法：ISCC.exe /DAppVersion=1.0.2 installer\QuickFinger.iss

#define MyAppName "QuickFinger"
#define MyAppPublisher "QuickFinger"
#define MyAppExeName "QuickFinger.exe"
#ifndef AppVersion
  #define AppVersion "1.0.3"
#endif

[Setup]
AppId={{511C3E7E-BF06-41E7-9552-C0B0DE543202}
AppName={#MyAppName}
AppVersion={#AppVersion}
AppVerName={#MyAppName} {#AppVersion}
AppPublisher={#MyAppPublisher}
VersionInfoVersion={#AppVersion}
VersionInfoProductName={#MyAppName}
VersionInfoProductVersion={#AppVersion}
VersionInfoDescription={#MyAppName} 手势鼠标控制
; 默认安装到当前用户可写目录（无需管理员权限，自动更新可直接替换 exe）；
; 安装向导保留“选择目标位置”页面，可自定义到任意有写入权限的目录。
DefaultDirName={localappdata}\Programs\{#MyAppName}
DefaultGroupName={#MyAppName}
DisableProgramGroupPage=yes
DisableDirPage=no
UsePreviousAppDir=yes
PrivilegesRequired=lowest
OutputDir=release
OutputBaseFilename=QuickFinger-Setup-v{#AppVersion}
SourceDir=..
SetupIconFile=mediapipe_demo\assets\tray_icon.ico
UninstallDisplayName={#MyAppName}
UninstallDisplayIcon={app}\{#MyAppExeName}
WizardStyle=classic
WizardImageFile=installer\assets\wizard-large.bmp
WizardSmallImageFile=installer\assets\wizard-small.bmp
DisableWelcomePage=no
Compression=lzma2
SolidCompression=yes
CloseApplications=yes
RestartApplications=no
ShowLanguageDialog=no

[Languages]
; 随仓库附带语言文件：GitHub Actions 预装的 Inno Setup 6.7.1 默认不含简体中文翻译
Name: "chinesesimplified"; MessagesFile: "installer\ChineseSimplified.isl"

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"; Flags: checkedonce

[Files]
Source: "mediapipe_demo\dist\quickefiger.exe"; DestDir: "{app}"; DestName: "{#MyAppExeName}"; Flags: ignoreversion

[Icons]
Name: "{autoprograms}\{#MyAppName}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"; WorkingDir: "{app}"
Name: "{autoprograms}\{#MyAppName}\卸载 {#MyAppName}"; Filename: "{uninstallexe}"
Name: "{autodesktop}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"; WorkingDir: "{app}"; Tasks: desktopicon

[Registry]
; 开机自启动默认关闭，只由用户在托盘右键菜单自行开启；安装时不写任何自启值，仅卸载时清理
Root: HKCU; Subkey: "Software\Microsoft\Windows\CurrentVersion\Run"; ValueType: none; ValueName: "QuickFinger"; Flags: uninsdeletevalue dontcreatekey
Root: HKCU; Subkey: "Software\Microsoft\Windows\CurrentVersion\Explorer\StartupApproved\Run"; ValueType: none; ValueName: "QuickFinger"; Flags: uninsdeletevalue dontcreatekey

[Run]
Filename: "{app}\{#MyAppExeName}"; Description: "运行 {#MyAppName}"; Flags: nowait postinstall skipifsilent
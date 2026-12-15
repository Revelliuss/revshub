; =============================================================================
; Revs Hub v1.0 — Inno Setup 6 Kurulum & Ekosistem Yöneticisi
; Kurulum Dizini : C:\Program Files\Revs\Revs_Hub
; Merkezi Veri   : C:\ProgramData\Revs\Hub
; Ortak Araçlar  : C:\Program Files\Revs\Shared\bin
; Hub Manifest   : C:\ProgramData\Revs\installed\revs_hub.json
; =============================================================================

#define MyAppName "Revs Hub"
#define MyAppVersion "1.0.0"
#define MyAppPublisher "Revs Studio"
#define MyAppExeName "Revs_Hub.exe"
#define MyAppId "{{7A3E91F0-4C2B-4F81-9E14-6D2C98A0F301}"

[Setup]
AppId={#MyAppId}
AppName={#MyAppName}
AppVersion={#MyAppVersion}
AppVerName={#MyAppName} v{#MyAppVersion}
AppPublisher={#MyAppPublisher}
DefaultDirName={commonpf64}\Revs\Revs_Hub
DisableProgramGroupPage=yes
DefaultGroupName={#MyAppName}
OutputDir=..\release
OutputBaseFilename=Revs_Hub_Setup
SetupIconFile=..\app_icon.ico
UninstallDisplayIcon={app}\{#MyAppExeName}
UninstallDisplayName={#MyAppName} v{#MyAppVersion}
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
PrivilegesRequired=admin
Compression=lzma2/ultra64
SolidCompression=yes
WizardStyle=modern
CloseApplications=yes
RestartApplications=no
LanguageDetectionMethod=uilanguage
ShowLanguageDialog=no

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"
Name: "turkish"; MessagesFile: "compiler:Languages\Turkish.isl"

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"

[Dirs]
Name: "{commonappdata}\Revs"; Permissions: users-modify
Name: "{commonappdata}\Revs\Hub"; Permissions: users-modify
Name: "{commonappdata}\Revs\Hub\WebView2_Data"; Permissions: users-modify
Name: "{commonappdata}\Revs\installed"; Permissions: users-modify
Name: "{commonpf64}\Revs\Shared"; Permissions: users-readexec
Name: "{commonpf64}\Revs\Shared\bin"; Permissions: users-readexec

[Files]
Source: "..\dist\Revs_Hub\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{group}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"
Name: "{group}\{#MyAppName} Kaldır"; Filename: "{uninstallexe}"
Name: "{autodesktop}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"; Tasks: desktopicon

[Run]
Filename: "{app}\{#MyAppExeName}"; Description: "{#MyAppName} uygulamasını başlat"; Flags: nowait postinstall skipifsilent

[UninstallDelete]
Type: files; Name: "{app}\installed_mode.flag"

[Code]
var
  DownloadPage: TDownloadWizardPage;
  NeedWebView2: Boolean;

function EscapeJsonStr(const S: String): String;
var
  Res: String;
begin
  Res := S;
  StringChangeEx(Res, '\', '\\', True);
  StringChangeEx(Res, '"', '\"', True);
  Result := Res;
end;

function GetDataDir(): String;
begin
  Result := ExpandConstant('{commonappdata}\Revs\Hub');
end;

function GetManifestPath(): String;
begin
  Result := ExpandConstant('{commonappdata}\Revs\installed\revs_hub.json');
end;

function IsWebView2Installed(): Boolean;
var
  Version: String;
  ClientKey: String;
begin
  ClientKey := 'SOFTWARE\WOW6432Node\Microsoft\EdgeUpdate\Clients\{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}';
  if RegQueryStringValue(HKLM, ClientKey, 'pv', Version) and (Version <> '') and (Version <> '0.0.0.0') then
  begin
    Result := True;
    Exit;
  end;
  ClientKey := 'SOFTWARE\Microsoft\EdgeUpdate\Clients\{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}';
  if RegQueryStringValue(HKLM, ClientKey, 'pv', Version) and (Version <> '') and (Version <> '0.0.0.0') then
  begin
    Result := True;
    Exit;
  end;
  if RegQueryStringValue(HKCU, 'Software\Microsoft\EdgeUpdate\Clients\{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}', 'pv', Version) and (Version <> '') and (Version <> '0.0.0.0') then
  begin
    Result := True;
    Exit;
  end;
  Result := False;
end;

function OnDownloadProgress(const Url, FileName: String; const Progress, ProgressMax: Int64): Boolean;
begin
  Result := True;
end;

procedure InitializeWizard();
begin
  DownloadPage := CreateDownloadPage(
    'Gerekli Bileşenler İndiriliyor',
    'Microsoft Edge WebView2 Runtime eksik; otomatik olarak indiriliyor...',
    @OnDownloadProgress
  );
end;

function NextButtonClick(CurPageID: Integer): Boolean;
var
  Answer: Integer;
begin
  Result := True;
  if CurPageID = wpReady then
  begin
    NeedWebView2 := not IsWebView2Installed();
    if NeedWebView2 then
    begin
      DownloadPage.Clear;
      DownloadPage.Add('https://go.microsoft.com/fwlink/p/?LinkId=2124703', 'MicrosoftEdgeWebview2Setup.exe', '');
      DownloadPage.Show;
      try
        try
          DownloadPage.Download;
        except
          if DownloadPage.AbortedByUser then
          begin
            Result := False;
            Exit;
          end;
          if not WizardSilent then
          begin
            Answer := MsgBox(
              'Microsoft Edge WebView2 Runtime indirilemedi:' + #13#10 +
              GetExceptionMessage + #13#10#13#10 +
              'Kuruluma WebView2 olmadan devam etmek ister misiniz?',
              mbConfirmation,
              MB_YESNO
            );
            Result := (Answer = IDYES);
          end
          else
          begin
            Result := True;
          end;
        end;
      finally
        DownloadPage.Hide;
      end;
    end;
  end;
end;

procedure InstallDownloadedDependencies();
var
  TmpDir, Wv2Path: String;
  ResultCode: Integer;
begin
  TmpDir := ExpandConstant('{tmp}');
  Wv2Path := AddBackslash(TmpDir) + 'MicrosoftEdgeWebview2Setup.exe';
  if NeedWebView2 and FileExists(Wv2Path) then
  begin
    Exec(Wv2Path, '/silent /install', '', SW_HIDE, ewWaitUntilTerminated, ResultCode);
  end;
end;

function SaveUtf8NoBom(const FilePath, Content: String): Boolean;
begin
  Result := SaveStringToFile(FilePath, Utf8Encode(Content), False);
end;

procedure WriteInitialSettingsAndManifest();
var
  DataDir, SettingsPath, ManifestDir, ManifestPath, FlagPath: String;
  InstallDir, ExePath, UninstPath, SharedBin, TimestampStr: String;
  SettingsJson, ManifestJson: String;
begin
  DataDir := GetDataDir();
  SharedBin := ExpandConstant('{commonpf64}\Revs\Shared\bin');
  InstallDir := RemoveBackslashUnlessRoot(ExpandConstant('{app}'));
  ExePath := AddBackslash(InstallDir) + '{#MyAppExeName}';
  UninstPath := ExpandConstant('{uninstallexe}');
  TimestampStr := GetDateTimeString('yyyy-mm-dd"T"hh:nn:ss', '-', ':');

  ForceDirectories(DataDir);

  FlagPath := AddBackslash(InstallDir) + 'installed_mode.flag';
  SaveUtf8NoBom(FlagPath, 'installed=1' + #13#10 + 'version={#MyAppVersion}' + #13#10);

  SettingsPath := AddBackslash(DataDir) + 'settings.json';
  if not FileExists(SettingsPath) then
  begin
    SettingsJson :=
      '{' + #13#10 +
      '  "theme": "purple",' + #13#10 +
      '  "bg_style": "aurora",' + #13#10 +
      '  "language": "auto",' + #13#10 +
      '  "silent_install_default": true' + #13#10 +
      '}' + #13#10;
    SaveUtf8NoBom(SettingsPath, SettingsJson);
  end;

  ManifestDir := ExpandConstant('{commonappdata}\Revs\installed');
  ForceDirectories(ManifestDir);
  ManifestPath := GetManifestPath();
  ManifestJson :=
    '{' + #13#10 +
    '  "id": "revs_hub",' + #13#10 +
    '  "name": "{#MyAppName}",' + #13#10 +
    '  "version": "{#MyAppVersion}",' + #13#10 +
    '  "install_dir": "' + EscapeJsonStr(InstallDir) + '",' + #13#10 +
    '  "exe_path": "' + EscapeJsonStr(ExePath) + '",' + #13#10 +
    '  "uninstaller_path": "' + EscapeJsonStr(UninstPath) + '",' + #13#10 +
    '  "silent_uninstall_args": "/VERYSILENT /SUPPRESSMSGBOXES /NORESTART",' + #13#10 +
    '  "data_dir": "' + EscapeJsonStr(DataDir) + '",' + #13#10 +
    '  "shared_bin_dir": "' + EscapeJsonStr(SharedBin) + '",' + #13#10 +
    '  "installed_at": "' + TimestampStr + '"' + #13#10 +
    '}' + #13#10;
  SaveUtf8NoBom(ManifestPath, ManifestJson);
end;

procedure CurStepChanged(CurStep: TSetupStep);
begin
  if CurStep = ssPostInstall then
  begin
    InstallDownloadedDependencies();
    WriteInitialSettingsAndManifest();
  end;
end;

procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
var
  ManifestPath, DataDir: String;
  KeepDataAnswer: Integer;
begin
  if CurUninstallStep = usPostUninstall then
  begin
    ManifestPath := GetManifestPath();
    if FileExists(ManifestPath) then
      DeleteFile(ManifestPath);

    DataDir := GetDataDir();
    if not UninstallSilent then
    begin
      KeepDataAnswer := MsgBox(
        'Revs Hub ayarları ve test geçmişi korunsun mu?' + #13#10#13#10 +
        'EVET: Ayarlarınız güvende kalır (Önerilen).' + #13#10 +
        'HAYIR: Hub veri klasörü (C:\ProgramData\Revs\Hub) temizlenir.',
        mbConfirmation,
        MB_YESNO
      );
      if KeepDataAnswer = IDNO then
        DelTree(DataDir, True, True, True);
    end;
  end;
end;

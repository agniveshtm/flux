; Flux - Inno Setup script
;
; Packages the PyInstaller one-file build (dist\flux.exe) together with the
; ffmpeg sidecar (dist\ffmpeg.exe) into the Windows setup executable that
; ships in every GitHub release:
;
;   Copy-Item vendor\ffmpeg.exe dist\ffmpeg.exe
;   ISCC /DMyAppVersion=<x.y.z> installer\flux.iss
;     -> dist\flux-setup-<x.y.z>.exe
;
; There is no fallback version here on purpose. pyproject.toml carries the one
; pin and `uv version --bump` is the only thing that moves it; a literal
; fallback in this file is a second pin that drifts whenever the bump misses
; it, which is exactly how a local build ended up mislabelled. The release
; workflow passes the value from the tag, and a missing value is a build error
; rather than a wrong label.
#ifndef MyAppVersion
  #error MyAppVersion is not defined. Pass /DMyAppVersion=<x.y.z> to ISCC - the version comes from the release tag (see .github/workflows/release.yml), and pyproject.toml's pin is what the tag is checked against.
#endif

#define MyAppName "Flux"
#define MyAppPublisher "agniveshtm"
#define MyAppURL "https://github.com/agniveshtm/flux"
#define MyAppExeName "flux.exe"
#define MyFfmpegExeName "ffmpeg.exe"
#define MyFfmpegLicense "LICENSE-ffmpeg.txt"

[Setup]
; A stable AppId is what makes a new setup recognize and upgrade/replace the
; previous installation - never change this value once published.
AppId={{8E5F4B21-6C0A-4D7E-9B3F-2A1C5D8E7F60}
AppName={#MyAppName}
AppVersion={#MyAppVersion}
AppPublisher={#MyAppPublisher}
AppPublisherURL={#MyAppURL}
AppSupportURL={#MyAppURL}/issues
DefaultDirName={autopf}\Flux
DisableProgramGroupPage=yes
; Flux is MIT; the bundled ffmpeg sidecar is GPLv3 and its own licence text is
; installed beside the binary (MyFfmpegLicense). Showing the project licence
; here means the setup names both instead of installing unlicensed code.
LicenseFile=..\LICENSE
; The build is PyInstaller on x64 Python, so the artifact is x64 only. Without
; these two the setup happily installs on 32-bit Windows and then fails to
; launch; with them the user gets Setup's own "not a valid Win32 application"
; refusal instead of a broken install.
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
; Per-user install, no UAC: the in-app updater runs this setup with
; /SILENT immediately after closing the app, where an elevation prompt
; would strand the user halfway through an upgrade. With
; PrivilegesRequired=lowest, {autopf} resolves to {localappdata}\Programs.
PrivilegesRequired=lowest
; The [Registry] entries below add {app} to the user PATH; this makes Setup
; broadcast WM_SETTINGCHANGE so new terminal windows see it without a sign-out.
ChangesEnvironment=yes
OutputDir=..\dist
OutputBaseFilename=flux-setup-{#MyAppVersion}
SetupIconFile=..\src\flux\assets\favicon.ico
UninstallDisplayIcon={app}\{#MyAppExeName}
UninstallDisplayName={#MyAppName}
Compression=lzma2
SolidCompression=yes
WizardStyle=modern

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"; Flags: unchecked

[InstallDelete]
; An onedir upgrade overwrites files but never removes ones the new build no
; longer ships, so without this the previous payload stays beside the new
; one. That is not just clutter: flux.spec bundles the distribution metadata
; in a version-named flux-<ver>.dist-info directory, and with the old one
; still present importlib.metadata returns the alphabetically first - the
; old version - so a 0.6.0 -> 0.7.0 upgrade kept reporting 0.6.0 even though
; every code file was new. Deleting the whole _internal payload before the
; copy makes the installed tree exactly the new build's tree; nothing
; user-owned lives there (settings sit under %LOCALAPPDATA%\Flux).
; flux.__version__ also reads the bundled pyproject.toml first now, so the
; reported version no longer depends on this cleanup - but orphaned payload
; from removed or renamed dependencies would still accumulate without it.
Type: filesandordirs; Name: "{app}\_internal"

[Files]
; onedir build: flux.exe plus its _internal payload. recursesubdirs is what
; carries the payload; without it the installed copy would launch and fail on
; its first import.
Source: "..\dist\flux\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs
; In a frozen build locate_ffmpeg() looks for ffmpeg.exe beside sys.executable,
; so the sidecar has to land in the same {app} folder as flux.exe. Without this
; row an installed copy silently runs image-only even though the release
; advertises video/audio conversion. release.yml stages the binary in dist\
; before ISCC runs; test.yml writes a placeholder for the compile check.
Source: "..\dist\{#MyFfmpegExeName}"; DestDir: "{app}"; Flags: ignoreversion
; The sidecar is GPLv3 (gyan.dev essentials enables libx264), so its licence
; text must accompany the binary - see vendor/README.md.
Source: "..\vendor\{#MyFfmpegLicense}"; DestDir: "{app}"; Flags: ignoreversion

[Icons]
Name: "{autoprograms}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"
Name: "{autodesktop}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"; Tasks: desktopicon

[Registry]
; Expose {app} on the *user* PATH so `flux --help` and `flux --version` work
; from a new terminal on an installed copy (issue #85). HKCU because the
; install is per-user (PrivilegesRequired=lowest, no UAC); ValueType=expandsz
; keeps the value REG_EXPAND_SZ so any %VAR% entries already in PATH stay
; expandable. Two rows split the fresh-PATH case so an empty value never gets
; a leading ";" (Windows reads an empty PATH element as the current
; directory); the Check functions make reinstalls and silent in-app updates
; idempotent. Removing the entry on uninstall needs path-substring editing, so
; that lives in [Code] - Inno has no declarative way to remove part of a value.
Root: HKCU; Subkey: "Environment"; ValueType: expandsz; ValueName: "Path"; ValueData: "{app}"; Check: PathNeedsSet('{app}')
Root: HKCU; Subkey: "Environment"; ValueType: expandsz; ValueName: "Path"; ValueData: "{olddata};{app}"; Check: PathNeedsAdd('{app}')

[Run]
; Interactive installs: a Finish-page launch checkbox (skipped in silent
; mode, where there is no Finish page to tick a box on).
Filename: "{app}\{#MyAppExeName}"; Description: "Launch {#MyAppName}"; Flags: postinstall nowait skipifsilent
; Silent runs - the in-app updater's upgrade - relaunch automatically so
; the user lands straight on the new version.
Filename: "{app}\{#MyAppExeName}"; Flags: nowait skipifnotsilent

[Code]
function PathNeedsSet(Param: string): Boolean;
var
  OrigPath: string;
begin
  Result := (Trim(Param) <> '')
    and ((not RegQueryStringValue(HKCU, 'Environment', 'Path', OrigPath))
      or (Trim(OrigPath) = ''));
end;

function PathNeedsAdd(Param: string): Boolean;
var
  OrigPath: string;
begin
  if not RegQueryStringValue(HKCU, 'Environment', 'Path', OrigPath) then
  begin
    Result := False;
    exit;
  end;
  if Trim(OrigPath) = '' then
  begin
    Result := False;
    exit;
  end;
  Result := Pos(';' + Uppercase(Param) + ';', ';' + Uppercase(OrigPath) + ';') = 0;
end;

procedure RemoveFromPath(const Entry: string);
var
  OrigPath, NewPath, Part: string;
  I: Integer;
begin
  if not RegQueryStringValue(HKCU, 'Environment', 'Path', OrigPath) then
    exit;
  NewPath := '';
  while OrigPath <> '' do
  begin
    I := Pos(';', OrigPath);
    if I > 0 then
    begin
      Part := Copy(OrigPath, 1, I - 1);
      Delete(OrigPath, 1, I);
    end
    else
    begin
      Part := OrigPath;
      OrigPath := '';
    end;
    if (Part <> '') and (Uppercase(Part) <> Uppercase(Entry)) then
    begin
      if NewPath <> '' then
        NewPath := NewPath + ';';
      NewPath := NewPath + Part;
    end;
  end;
  if NewPath = '' then
    RegDeleteValue(HKCU, 'Environment', 'Path')
  else
    RegWriteExpandStringValue(HKCU, 'Environment', 'Path', NewPath);
end;

procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
begin
  if CurUninstallStep = usUninstall then
    RemoveFromPath(ExpandConstant('{app}'));
end;
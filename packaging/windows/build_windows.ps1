param(
  [string]$Version = "1.0.1"
)
$ErrorActionPreference = "Stop"

$RootDir = (Resolve-Path (Join-Path $PSScriptRoot "..\..")).Path
$OutDir = Join-Path $RootDir "dist"
$RustBin = Join-Path $RootDir "rust_core\target\x86_64-pc-windows-msvc\release\tg-rust-core.exe"
if (-not (Test-Path $RustBin)) {
  $RustBin = Join-Path $RootDir "rust_core\target\release\tg-rust-core.exe"
}
if (-not (Test-Path $RustBin)) {
  throw "Missing tg-rust-core.exe at $RustBin"
}

New-Item -ItemType Directory -Force -Path $OutDir | Out-Null

$IconArg = @()
$IconPath = Join-Path $RootDir "assets\tg-power-suite.ico"
if (Test-Path $IconPath) {
  $IconArg = @("--icon", $IconPath)
}

pyinstaller --noconfirm --onedir --windowed `
  --name "TeleVortex" `
  --distpath (Join-Path $OutDir "pyi-dist") `
  --workpath (Join-Path $OutDir "pyi-build") `
  @IconArg `
  --paths (Join-Path $RootDir "backend") `
  --add-data "$(Join-Path $RootDir 'frontend-reui\dist');frontend-reui\dist" `
  --add-data "$(Join-Path $RootDir 'assets');assets" `
  --add-data "$(Join-Path $RootDir 'alembic.ini');." `
  --add-binary "$RustBin;." `
  --hidden-import "engineio.async_drivers.asgi" `
  --hidden-import "uvicorn" `
  --hidden-import "telethon" `
  --hidden-import "cryptg" `
  --hidden-import "aiosqlite" `
  --hidden-import "sqlalchemy" `
  --hidden-import "alembic" `
  --hidden-import "app.main" `
  (Join-Path $RootDir "backend\run.py")

$BundleDir = Join-Path $OutDir "pyi-dist\TeleVortex"
if (-not (Test-Path (Join-Path $BundleDir "TeleVortex.exe"))) {
  throw "Missing TeleVortex.exe in $BundleDir"
}

# Portable ZIP
$PortableZip = Join-Path $OutDir "TeleVortex-$Version-windows-x86_64-portable.zip"
if (Test-Path $PortableZip) { Remove-Item $PortableZip -Force }
Compress-Archive -Path $BundleDir -DestinationPath $PortableZip

# Inno Setup Installer (if ISCC.exe is installed on runner)
$Iscc = Get-Command "ISCC.exe" -ErrorAction SilentlyContinue
if (-not $Iscc -and (Test-Path "C:\Program Files (x86)\Inno Setup 6\ISCC.exe")) {
  $Iscc = Get-Item "C:\Program Files (x86)\Inno Setup 6\ISCC.exe"
}
if ($Iscc) {
  $IssPath = Join-Path $OutDir "TeleVortex.iss"
  @"
[Setup]
AppName=TeleVortex
AppVersion=$Version
DefaultDirName={autopf}\TeleVortex
DefaultGroupName=TeleVortex
OutputDir=$OutDir
OutputBaseFilename=TeleVortex-$Version-windows-x86_64-setup
Compression=lzma2
SolidCompression=yes
ArchitecturesInstallIn64BitMode=x64compatible

[Files]
Source: "$BundleDir\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{group}\TeleVortex"; Filename: "{app}\TeleVortex.exe"
Name: "{autodesktop}\TeleVortex"; Filename: "{app}\TeleVortex.exe"

[Run]
Filename: "{app}\TeleVortex.exe"; Description: "Launch TeleVortex"; Flags: nowait postinstall skipifsilent
"@ | Set-Content -Encoding UTF8 $IssPath
  & $Iscc.FullName $IssPath
}

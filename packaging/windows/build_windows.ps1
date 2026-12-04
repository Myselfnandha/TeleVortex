param(
  [string]$Version = "1.1.0",
  [string]$Arch = "x86_64",
  [switch]$RequireInstaller
)
$ErrorActionPreference = "Stop"

$RootDir = (Resolve-Path (Join-Path $PSScriptRoot "..\..")).Path
$OutDir = Join-Path $RootDir "dist"
$RustTarget = if ($Arch -eq "arm64") { "aarch64-pc-windows-msvc" } else { "x86_64-pc-windows-msvc" }
$RustBin = Join-Path $RootDir "rust_core\target\$RustTarget\release\tg-rust-core.exe"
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
$PortableZip = Join-Path $OutDir "TeleVortex-$Version-windows-$Arch-portable.zip"
if (Test-Path $PortableZip) { Remove-Item $PortableZip -Force }
Compress-Archive -Path $BundleDir -DestinationPath $PortableZip

# Inno Setup Installer
$IsccPath = $null
$IsccCmd = Get-Command "ISCC.exe" -ErrorAction SilentlyContinue
if ($IsccCmd -and $IsccCmd.Source) {
  $IsccPath = $IsccCmd.Source
}
if (-not $IsccPath -and (Test-Path "C:\Program Files (x86)\Inno Setup 6\ISCC.exe")) {
  $IsccPath = "C:\Program Files (x86)\Inno Setup 6\ISCC.exe"
}
if (-not $IsccPath -and (Test-Path "C:\Program Files\Inno Setup 6\ISCC.exe")) {
  $IsccPath = "C:\Program Files\Inno Setup 6\ISCC.exe"
}
if ($IsccPath) {
  $IssPath = Join-Path $OutDir "TeleVortex.iss"
  $ArchMode = if ($Arch -eq "arm64") { "arm64" } else { "x64compatible" }
  $SetupIconLine = if (Test-Path $IconPath) { "SetupIconFile=$IconPath" } else { "" }
  @"
[Setup]
AppName=TeleVortex
AppVersion=$Version
AppPublisher=TeleVortex Contributors
DefaultDirName={autopf}\TeleVortex
DefaultGroupName=TeleVortex
OutputDir=$OutDir
OutputBaseFilename=TeleVortex-$Version-windows-$Arch-setup
Compression=lzma2
SolidCompression=yes
ArchitecturesInstallIn64BitMode=$ArchMode
$SetupIconLine

[Files]
Source: "$BundleDir\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{group}\TeleVortex"; Filename: "{app}\TeleVortex.exe"
Name: "{autodesktop}\TeleVortex"; Filename: "{app}\TeleVortex.exe"

[Run]
Filename: "{app}\TeleVortex.exe"; Description: "Launch TeleVortex"; Flags: nowait postinstall skipifsilent
"@ | Set-Content -Encoding UTF8 $IssPath
  & $IsccPath $IssPath
  if ($LASTEXITCODE -ne 0) {
    throw "Inno Setup (ISCC.exe) exited with code $LASTEXITCODE"
  }
} elseif ($RequireInstaller) {
  throw "Inno Setup (ISCC.exe) is required to build the Windows installer."
}

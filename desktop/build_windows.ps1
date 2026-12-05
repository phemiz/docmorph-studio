$ErrorActionPreference = "Stop"

$RepoRoot = Split-Path -Parent $PSScriptRoot
$FrontendDir = Join-Path $RepoRoot "frontend"
$BackendDir = Join-Path $RepoRoot "backend"
$DesktopDir = $PSScriptRoot
$ReleaseDir = Join-Path $RepoRoot "release"
$PythonExe = Join-Path $BackendDir ".venv\Scripts\python.exe"
$PyInstallerExe = Join-Path $BackendDir ".venv\Scripts\pyinstaller.exe"

Write-Host "==> 1. Building Frontend (Vite production bundle)..."
Push-Location $FrontendDir
npm.cmd run build
if ($LASTEXITCODE -ne 0) { throw "Frontend build failed" }
Pop-Location

Write-Host "==> 2. Generating application icon..."
& $PythonExe (Join-Path $DesktopDir "generate_icon.py")
if ($LASTEXITCODE -ne 0) { throw "Icon generation failed" }

New-Item -ItemType Directory -Force -Path $ReleaseDir | Out-Null

Write-Host "==> 3. Building PyInstaller onedir bundle (for Installer)..."
Push-Location $DesktopDir
& $PyInstallerExe --noconfirm --clean docmorph_onedir.spec
if ($LASTEXITCODE -ne 0) { throw "PyInstaller onedir build failed" }

Write-Host "==> 4. Building PyInstaller standalone Portable EXE..."
& $PyInstallerExe --noconfirm --clean docmorph_portable.spec
if ($LASTEXITCODE -ne 0) { throw "PyInstaller portable build failed" }

Copy-Item -Force (Join-Path $DesktopDir "dist\DocMorphStudio-Portable.exe") (Join-Path $ReleaseDir "DocMorphStudio-Portable.exe")

Write-Host "==> 5. Compiling Windows Setup Installer with Inno Setup..."
$IsccCandidates = @(
    "C:\Program Files (x86)\Inno Setup 6\ISCC.exe",
    "C:\Program Files\Inno Setup 6\ISCC.exe",
    (Join-Path $env:LOCALAPPDATA "Programs\Inno Setup 6\ISCC.exe")
)
$Iscc = $IsccCandidates | Where-Object { Test-Path $_ } | Select-Object -First 1
if (-not $Iscc) {
    $cmd = Get-Command iscc -ErrorAction SilentlyContinue
    if ($cmd) { $Iscc = $cmd.Source }
}
if (-not $Iscc) {
    throw "Inno Setup ISCC.exe not found. Install JRSoftware.InnoSetup first."
}

& $Iscc "installer.iss"
if ($LASTEXITCODE -ne 0) { throw "Inno Setup compilation failed" }
Pop-Location

Write-Host ""
Write-Host "Build complete! Artifacts in $ReleaseDir :"
Get-ChildItem $ReleaseDir | Select-Object Name, Length, LastWriteTime

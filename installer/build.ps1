# Build the Windows installer, then install it, try it and uninstall it.
# Needs Python 3.12+ and Inno Setup 6. From the repo root:  powershell -ExecutionPolicy Bypass -File installer\build.ps1
$ErrorActionPreference = "Stop"
function Check($what) { if ($LASTEXITCODE -ne 0) { throw "$what failed (exit $LASTEXITCODE)" } }
Set-Location (Split-Path $PSScriptRoot -Parent)
$version = (Select-String -Path auto_mix\__init__.py -Pattern '^__version__\s*=\s*"(.+)"').Matches[0].Groups[1].Value
Write-Host "Building 0.05 AUTO MIX $version"

python -m venv .build-venv; Check "venv"
& .build-venv\Scripts\python.exe -m pip install -q ".[claude,desktop]" "pyinstaller>=6.10"; Check "pip install"
& .build-venv\Scripts\pyinstaller.exe installer\auto-mix.spec --noconfirm --distpath dist --workpath build --log-level WARN; Check "PyInstaller"
$iscc = (Get-Command iscc -ErrorAction SilentlyContinue).Source
if (-not $iscc) { $iscc = "${env:ProgramFiles(x86)}\Inno Setup 6\ISCC.exe" }
& $iscc /Q "/DAppVersion=$version" installer\auto-mix.iss; Check "Inno Setup"
$setup = "dist\0.05-AUTO-MIX-Setup-$version.exe"
Write-Host "Installer: $setup"

if ($env:CI) {
    & $iscc /Q "/DAppVersion=99.0.0" "/Odist\next" installer\auto-mix.iss; Check "Inno Setup (99.0.0)"
    & (Join-Path $PSScriptRoot "try.ps1") -Setup $setup -Newer "dist\next\0.05-AUTO-MIX-Setup-99.0.0.exe"
}

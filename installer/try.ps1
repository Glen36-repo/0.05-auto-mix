# Install the finished setup file for real, open the app on the pretend desk, talk to Claude's tools, uninstall.
# For the build machine only.
param([Parameter(Mandatory)] [string] $Setup, [Parameter(Mandatory)] [string] $Newer)
$ErrorActionPreference = "Stop"
$app = Join-Path $env:ProgramFiles "0.05 AUTO MIX"
$data = Join-Path $env:TEMP "auto-mix-try"
$claude = Join-Path $env:APPDATA "Claude\claude_desktop_config.json"
New-Item -ItemType Directory -Force (Split-Path $claude) | Out-Null
'{"mcpServers": {"dmx-suite": {"command": "keep me"}}}' | Set-Content $claude

$p = Start-Process $Setup -ArgumentList "/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART" -Wait -PassThru
if ($p.ExitCode -ne 0) { throw "install failed ($($p.ExitCode))" }
foreach ($f in "0.05 AUTO MIX.exe", "auto-mix.exe") { if (-not (Test-Path (Join-Path $app $f))) { throw "$f is missing" } }
if (-not (Get-NetFirewallRule -DisplayName "0.05 AUTO MIX" -ErrorAction SilentlyContinue)) { throw "no firewall rule" }
if (@(Get-NetFirewallRule -DisplayName "0.05 AUTO MIX" | Get-NetFirewallPortFilter | Where-Object { $_.Protocol -eq "TCP" -and $_.LocalPort -eq 8766 }).Count -ne 1) { throw "no firewall rule for the tablet" }
$servers = (Get-Content $claude -Raw | ConvertFrom-Json).mcpServers
if (-not $servers.'0.05-auto-mix' -or $servers.'dmx-suite'.command -ne "keep me") { throw "Claude's settings are wrong" }
Write-Host "Installed"

# Claude keeps copies running in the background, which must not get in Setup's way
function ClaudesCopies {
    $i = New-Object Diagnostics.ProcessStartInfo (Join-Path $app "auto-mix.exe"), "mcp"
    $i.UseShellExecute = $false; $i.RedirectStandardInput = $true
    $two = [Diagnostics.Process]::Start($i), [Diagnostics.Process]::Start($i)
    Start-Sleep 6
    if ($two.HasExited -contains $true) { throw "Claude's copies didn't stay open, so this tests nothing" }
    $two
}
function CheckEnded($copies, $what) { foreach ($c in $copies) { if (-not $c.WaitForExit(5000)) { throw "$what left Claude's copies running" } } }
$copies = ClaudesCopies
# without Windows' own closing of programs, so only our step can clear the way
$p = Start-Process $Setup -ArgumentList "/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART", "/NOCLOSEAPPLICATIONS" -Wait -PassThru
if ($p.ExitCode -ne 0) { throw "install over Claude's copies failed ($($p.ExitCode))" }
CheckEnded $copies "install"
Write-Host "Installed over Claude's copies"

$p = Start-Process (Join-Path $app "0.05 AUTO MIX.exe") -Wait -PassThru -ArgumentList "--sim", "--port", "8790", "--data", "`"$data`"", "--smoke-test", "12"
Get-Content (Join-Path $data "auto-mix.log") -ErrorAction SilentlyContinue
if ($p.ExitCode -ne 0) { throw "the app didn't open properly ($($p.ExitCode))" }
Write-Host "Window opened and followed the pretend desk"

$bg = Start-Process (Join-Path $app "auto-mix.exe") -PassThru -WindowStyle Hidden -ArgumentList "--sim", "--no-window", "--port", "8791", "--data", "`"$data`""
Start-Sleep 5
.build-venv\Scripts\python.exe installer\try_mcp.py (Join-Path $app "auto-mix.exe") 8791
$ok = $LASTEXITCODE
Stop-Process $bg
if ($ok -ne 0) { throw "Claude's tools don't answer" }

$copies = ClaudesCopies
.build-venv\Scripts\python.exe installer\try_update.py (Join-Path $app "0.05 AUTO MIX.exe") $Newer
if ($LASTEXITCODE -ne 0) { throw "it didn't update itself" }
CheckEnded $copies "the update"
Get-Process "0.05 AUTO MIX" -ErrorAction SilentlyContinue | Stop-Process -Force
Start-Sleep 2

$copies = ClaudesCopies
$p = Start-Process (Join-Path $app "unins000.exe") -ArgumentList "/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART" -Wait -PassThru
Start-Sleep 3
CheckEnded $copies "uninstall"
if (Test-Path (Join-Path $app "auto-mix.exe")) { throw "uninstall left the app behind" }
if (Get-NetFirewallRule -DisplayName "0.05 AUTO MIX" -ErrorAction SilentlyContinue) { throw "uninstall left the firewall rule" }
if ((Get-Content $claude -Raw | ConvertFrom-Json).mcpServers.'0.05-auto-mix') { throw "uninstall left Claude's entry" }
Write-Host "Uninstalled cleanly"

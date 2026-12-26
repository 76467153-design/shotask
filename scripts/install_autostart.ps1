# Add ShotAsk to the current user's Windows Startup folder.
param(
    [string]$StartupDir = ""
)

$ErrorActionPreference = "Stop"

$projectRoot = Split-Path -Parent $PSScriptRoot
$pythonw = Join-Path $projectRoot ".venv\Scripts\pythonw.exe"
$script = Join-Path $projectRoot "shotask.py"

if (-not (Test-Path -LiteralPath $pythonw)) {
    throw "Cannot find $pythonw. Create .venv and install requirements.txt first."
}
if (-not (Test-Path -LiteralPath $script)) {
    throw "Cannot find $script."
}

if ([string]::IsNullOrWhiteSpace($StartupDir)) {
    $StartupDir = [Environment]::GetFolderPath("Startup")
}
if (-not (Test-Path -LiteralPath $StartupDir)) {
    New-Item -ItemType Directory -Force -Path $StartupDir | Out-Null
}
$startup = (Resolve-Path -LiteralPath $StartupDir).Path
$shortcutPath = Join-Path $startup "ShotAsk.lnk"

$shell = New-Object -ComObject WScript.Shell
$shortcut = $shell.CreateShortcut($shortcutPath)
$shortcut.TargetPath = $pythonw
$shortcut.Arguments = '"' + $script + '"'
$shortcut.WorkingDirectory = $projectRoot
$shortcut.WindowStyle = 7
$shortcut.Description = "ShotAsk - screenshot to AI"
$shortcut.Save()

Write-Host "Installed autostart shortcut: $shortcutPath"
Write-Host "Target: $pythonw `"$script`""

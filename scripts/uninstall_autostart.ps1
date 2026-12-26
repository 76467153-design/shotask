# Remove the ShotAsk shortcut from the current user's Windows Startup folder.
param(
    [string]$StartupDir = ""
)

$ErrorActionPreference = "Stop"

if ([string]::IsNullOrWhiteSpace($StartupDir)) {
    $StartupDir = [Environment]::GetFolderPath("Startup")
}
$shortcutPath = Join-Path $StartupDir "ShotAsk.lnk"

if (Test-Path -LiteralPath $shortcutPath) {
    Remove-Item -LiteralPath $shortcutPath
    Write-Host "Removed: $shortcutPath"
} else {
    Write-Host "No ShotAsk autostart shortcut found at: $shortcutPath"
}

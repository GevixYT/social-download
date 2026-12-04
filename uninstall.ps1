#requires -Version 5.1
[CmdletBinding()]
param()
$ErrorActionPreference = 'Stop'
$registryPath = 'HKCU:\Software\Google\Chrome\NativeMessagingHosts\com.gevix.yt_local'
$expectedManifest = Join-Path $PSScriptRoot 'install\native-host.json'
try {
    if (Test-Path -LiteralPath $registryPath) {
        $registeredManifest = (Get-Item -LiteralPath $registryPath).GetValue('')
        if ($registeredManifest -ne $expectedManifest) {
            throw "The registry points to another installation ($registeredManifest). Run uninstall.cmd from that folder."
        }
        Remove-Item -LiteralPath $registryPath
    }
    Write-Host 'Social Download native host unregistered.' -ForegroundColor Green
    Write-Host 'Remove Social Download from chrome://extensions.'
    Write-Host 'You can delete this folder and its .venv after closing Chrome.'
} catch {
    Write-Host "Uninstallation failed. $($_.Exception.Message)" -ForegroundColor Red
    exit 1
}

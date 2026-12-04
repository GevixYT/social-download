#requires -Version 5.1
[CmdletBinding()]
param([string]$OutputPath)
$ErrorActionPreference = 'Stop'
if (-not $OutputPath) {
    $releaseManifest = Get-Content -LiteralPath (Join-Path $PSScriptRoot 'extension\manifest.json') -Raw | ConvertFrom-Json
    $releaseVersion = [string]$releaseManifest.version
    if ($releaseVersion -notmatch '^\d+\.\d+\.\d+(\.\d+)?$') { throw 'The Chrome manifest has an invalid version.' }
    $OutputPath = Join-Path $PSScriptRoot "dist\Social-Download-$releaseVersion.zip"
}
$OutputPath = [IO.Path]::GetFullPath($OutputPath)
if (Test-Path -LiteralPath $OutputPath) { throw "$OutputPath already exists. Choose another output path or remove the existing archive." }
Add-Type -AssemblyName System.IO.Compression
Add-Type -AssemblyName System.IO.Compression.FileSystem
[void](New-Item -ItemType Directory -Path (Split-Path $OutputPath -Parent) -Force)
$files = New-Object 'System.Collections.Generic.List[System.IO.FileInfo]'
foreach ($folder in @('extension', 'native', 'tests')) {
    Get-ChildItem -LiteralPath (Join-Path $PSScriptRoot $folder) -Recurse -File |
        Where-Object { $_.FullName -notmatch '[\\/]__pycache__[\\/]' -and $_.Extension -ne '.pyc' } |
        ForEach-Object { $files.Add($_) }
}
foreach ($name in @('README.md', 'install.ps1', 'uninstall.ps1', 'Installa.cmd', 'install.cmd', 'Disinstalla.cmd', 'uninstall.cmd', 'make-release.ps1', 'install\extension-key.txt')) {
    $files.Add((Get-Item -LiteralPath (Join-Path $PSScriptRoot $name)))
}
$archive = [IO.Compression.ZipFile]::Open($OutputPath, [IO.Compression.ZipArchiveMode]::Create)
try {
    foreach ($file in $files) {
        $relative = $file.FullName.Substring($PSScriptRoot.Length + 1).Replace('\', '/')
        [void][IO.Compression.ZipFileExtensions]::CreateEntryFromFile($archive, $file.FullName, "Social-Download/$relative", [IO.Compression.CompressionLevel]::Optimal)
    }
} finally { $archive.Dispose() }
Write-Host "Created $OutputPath"

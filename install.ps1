#requires -Version 5.1
[CmdletBinding()]
param(
    [string]$PythonPath,
    [string]$FfmpegPath,
    [string]$NodePath,
    [switch]$SkipDependencies,
    [switch]$Update,
    [switch]$Check
)

$ErrorActionPreference = 'Stop'
Set-StrictMode -Version Latest
$projectRoot = $PSScriptRoot
$installDir = Join-Path $projectRoot 'install'
$venvPython = Join-Path $projectRoot '.venv\Scripts\python.exe'
$hostScript = Join-Path $projectRoot 'native\host.py'
$extensionManifest = Join-Path $projectRoot 'extension\manifest.json'
$hostManifest = Join-Path $installDir 'native-host.json'
$runtimePath = Join-Path $installDir 'runtime.json'
$launcherPath = Join-Path $installDir 'launch-host.cmd'
$registryPath = 'HKCU:\Software\Google\Chrome\NativeMessagingHosts\com.gevix.yt_local'
$dataDir = Join-Path ([Environment]::GetFolderPath('LocalApplicationData')) 'Gevix\YTLocale'
$dependencies = @(
    @{ Package = 'yt-dlp[default,curl-cffi]'; Module = 'yt_dlp'; RequiredModules = @('yt_dlp', 'yt_dlp_ejs', 'curl_cffi') },
    @{ Package = 'gallery-dl'; Module = 'gallery_dl'; RequiredModules = @('gallery_dl') }
)

function Write-Utf8([string]$Path, [string]$Value) {
    [IO.File]::WriteAllText($Path, $Value, (New-Object Text.UTF8Encoding($false)))
}

function Resolve-Tool([string]$Specified, [string]$Name, [string[]]$Fallbacks = @()) {
    if ($Specified) {
        $candidate = $Specified
        if (Test-Path -LiteralPath $candidate -PathType Container) { $candidate = Join-Path $candidate $Name }
        if (-not (Test-Path -LiteralPath $candidate -PathType Leaf)) { throw "Could not find $candidate." }
        return [IO.Path]::GetFullPath($candidate)
    }
    $command = Get-Command $Name -CommandType Application -ErrorAction SilentlyContinue | Select-Object -First 1
    if ($command) { return $command.Source }
    foreach ($candidate in $Fallbacks) {
        if ($candidate -and (Test-Path -LiteralPath $candidate -PathType Leaf)) { return [IO.Path]::GetFullPath($candidate) }
    }
    return $null
}

function Invoke-Required([string]$Executable, [string[]]$Arguments) {
    & $Executable @Arguments
    if ($LASTEXITCODE -ne 0) { throw "$Executable $($Arguments -join ' ') failed with exit code $LASTEXITCODE." }
}

function Assert-PythonVersion([string]$Executable) {
    $supported = Invoke-Required $Executable @('-c', 'import sys; print(sys.version_info >= (3, 11))')
    if ($supported -ne 'True') { throw "Python 3.11 or later is required. Install a supported version, and recreate .venv if it was created with an older Python. Checked $Executable." }
}

function Get-MissingPackages {
    foreach ($dependency in $dependencies) {
        $probe = @('-c', 'from importlib.util import find_spec; import sys; print(all(find_spec(name) is not None for name in sys.argv[1:]))') + $dependency.RequiredModules
        if ((Invoke-Required $venvPython $probe) -ne 'True') { $dependency.Package }
    }
}

function Show-DependencyVersions {
    foreach ($dependency in $dependencies) {
        $version = Invoke-Required $venvPython @('-m', $dependency.Module, '--version')
        Write-Host "$($dependency.Module.Replace('_', '-')) $version"
    }
}

function Get-ExtensionId([string]$PublicKey) {
    $sha = [Security.Cryptography.SHA256]::Create()
    try { $digest = $sha.ComputeHash([Convert]::FromBase64String($PublicKey)) } finally { $sha.Dispose() }
    $result = New-Object Text.StringBuilder
    foreach ($value in $digest[0..15]) {
        [void]$result.Append([char](97 + ($value -shr 4)))
        [void]$result.Append([char](97 + ($value -band 15)))
    }
    return $result.ToString()
}

try {
    if ($env:OS -ne 'Windows_NT') { throw 'This installer requires Windows.' }
    if ($projectRoot -match '[%\r\n]') { throw 'Move the folder to a path without percent signs or line breaks and try again.' }
    if (-not (Test-Path -LiteralPath $extensionManifest)) { throw "Could not find $extensionManifest. Extract the full package before installing." }
    if (-not (Test-Path -LiteralPath $hostScript)) { throw "Could not find $hostScript. Extract the full package before installing." }
    $publicKey = ([IO.File]::ReadAllText((Join-Path $installDir 'extension-key.txt'))).Trim()
    $manifest = [IO.File]::ReadAllText($extensionManifest) | ConvertFrom-Json
    if ($manifest.key -ne $publicKey) { throw 'The Chrome manifest key differs from the package key. Restore extension/manifest.json from the original package.' }
    $extensionId = Get-ExtensionId $publicKey
    $savedFfmpeg = $null
    $savedNode = $null
    if (Test-Path -LiteralPath $runtimePath) {
        try {
            $previousRuntime = [IO.File]::ReadAllText($runtimePath) | ConvertFrom-Json
            $savedFfmpeg = $previousRuntime.ffmpeg
            $savedNode = $previousRuntime.node
        } catch { Write-Verbose 'Unable to read the saved tool paths. Detecting tools automatically.' }
    }
    $ffmpeg = Resolve-Tool $FfmpegPath 'ffmpeg.exe' @($savedFfmpeg, 'C:\ffmpeg\bin\ffmpeg.exe', (Join-Path $env:LOCALAPPDATA 'Microsoft\WinGet\Links\ffmpeg.exe'))
    $node = Resolve-Tool $NodePath 'node.exe' @($savedNode, (Join-Path $env:ProgramFiles 'nodejs\node.exe'))

    if ($node) {
        $nodeVersion = (Invoke-Required $node @('--version')).Trim()
        if ($nodeVersion -notmatch '^v?(\d+)\.') { throw "Could not read the Node.js version from $node." }
        if ([int]$Matches[1] -lt 22) { throw "Node.js 22 or later is required. Found $nodeVersion at $node." }
    }
    $pythonReady = Test-Path -LiteralPath $venvPython -PathType Leaf
    if ($pythonReady) { Assert-PythonVersion $venvPython }
    $missingPackages = @(if ($pythonReady) { Get-MissingPackages } else { $dependencies.Package })

    if ($Check) {
        Write-Host 'Social Download installation check'
        Write-Host "Extension ID: $extensionId"
        Write-Host "Extension folder: $(Join-Path $projectRoot 'extension')"
        Write-Host "User data: $dataDir"
        if (-not $pythonReady) { throw 'The local Python environment is missing. Run install.cmd.' }
        if ($missingPackages.Count -gt 0) { throw "Missing packages in .venv ($($missingPackages -join ', ')). Run install.cmd." }
        Show-DependencyVersions
        if (-not $ffmpeg) { throw 'FFmpeg was not found. Install FFmpeg or pass -FfmpegPath C:\path\ffmpeg.exe.' }
        if (-not $node) { throw 'Node.js was not found. Install Node.js or pass -NodePath C:\path\node.exe.' }
        Write-Host "FFmpeg: $ffmpeg"
        Write-Host "Node.js: $node"
        if (-not (Test-Path -LiteralPath $registryPath)) { throw 'The Native Messaging registration is missing. Run install.cmd.' }
        $registeredPath = (Get-Item -LiteralPath $registryPath).GetValue('')
        if ($registeredPath -ne $hostManifest) { throw "The registry points to another installation at $registeredPath." }
        foreach ($path in @($hostManifest, $runtimePath, $launcherPath)) {
            if (-not (Test-Path -LiteralPath $path)) { throw "Could not find the installation file $path." }
        }
        Write-Host 'Native host registration and dependencies verified.' -ForegroundColor Green
        exit 0
    }

    if (-not $ffmpeg) { throw 'FFmpeg was not found. Add FFmpeg to PATH or run .\install.ps1 -FfmpegPath C:\path\ffmpeg.exe.' }
    if (-not $node) { throw 'Node.js was not found. Add Node.js to PATH or run .\install.ps1 -NodePath C:\path\node.exe.' }
    if (-not $pythonReady) {
        if ($SkipDependencies) { throw '-SkipDependencies requires an existing .venv.' }
        $python = Resolve-Tool $PythonPath 'python.exe'
        if (-not $python) { throw 'Python was not found. Install Python 3.11 or later and enable Add Python to PATH.' }
        Assert-PythonVersion $python
        Write-Host "Creating a local environment with $python..."
        Invoke-Required $python @('-m', 'venv', (Join-Path $projectRoot '.venv'))
    }

    if ($SkipDependencies) {
        if ($missingPackages.Count -gt 0) { throw "Missing packages in .venv ($($missingPackages -join ', ')). Run the installer without -SkipDependencies." }
    } elseif ($Update) {
        Write-Host 'Updating yt-dlp and gallery-dl in the local environment...'
        Invoke-Required $venvPython (@('-m', 'pip', 'install', '--disable-pip-version-check', '--upgrade') + $dependencies.Package)
    } elseif ($missingPackages.Count -gt 0) {
        Write-Host "Installing $($missingPackages -join ', ') in the local environment..."
        Invoke-Required $venvPython (@('-m', 'pip', 'install', '--disable-pip-version-check') + $missingPackages)
    }
    Show-DependencyVersions

    [void](New-Item -ItemType Directory -Path $installDir -Force)
    [void](New-Item -ItemType Directory -Path $dataDir -Force)
    $runtime = [ordered]@{ python = $venvPython; ffmpeg = $ffmpeg; node = $node; data_dir = $dataDir }
    Write-Utf8 $runtimePath ($runtime | ConvertTo-Json)
    $launcher = "@echo off`r`nsetlocal`r`nset `"YT_LOCAL_RUNTIME=$runtimePath`"`r`n`"$venvPython`" -u `"$hostScript`" %*`r`n"
    Write-Utf8 $launcherPath $launcher
    $native = [ordered]@{
        name = 'com.gevix.yt_local'
        description = 'Social Download native host'
        path = $launcherPath
        type = 'stdio'
        allowed_origins = @("chrome-extension://$extensionId/")
    }
    Write-Utf8 $hostManifest ($native | ConvertTo-Json -Depth 4)
    [void](New-Item -Path $registryPath -Force)
    Set-Item -LiteralPath $registryPath -Value $hostManifest
    Write-Host ''
    Write-Host 'Social Download native host installed for this Windows user.' -ForegroundColor Green
    Write-Host 'In Chrome, open chrome://extensions, enable Developer mode and click Load unpacked.'
    Write-Host "Select this folder: $(Join-Path $projectRoot 'extension')"
    Write-Host "Expected extension ID: $extensionId"
    Write-Host 'For an existing installation, click Reload on the extension card.'
    Write-Host 'If you move the installation folder, run install.cmd from its new location.'
} catch {
    Write-Host "Installation failed. $($_.Exception.Message)" -ForegroundColor Red
    exit 1
}

param(
    [string]$Version = "157.0.8103.38",
    [string]$Destination = ""
)

$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
if (-not $Destination) {
    $Destination = Join-Path $Root "vendor\chrome-headless-shell"
}

$DownloadUrl = "https://storage.googleapis.com/chrome-for-testing-public/$Version/win64/chrome-headless-shell-win64.zip"
$TempRoot = Join-Path ([System.IO.Path]::GetTempPath()) ("cxstudy-browser-" + [guid]::NewGuid().ToString("N"))
$ZipPath = Join-Path $TempRoot "chrome-headless-shell-win64.zip"
$ExtractPath = Join-Path $TempRoot "extract"

try {
    New-Item -ItemType Directory -Path $TempRoot, $ExtractPath -Force | Out-Null
    Write-Host "Downloading Chrome for Testing $Version..."
    Invoke-WebRequest -Uri $DownloadUrl -OutFile $ZipPath -UseBasicParsing
    Expand-Archive -LiteralPath $ZipPath -DestinationPath $ExtractPath -Force

    $Source = Join-Path $ExtractPath "chrome-headless-shell-win64"
    $Exe = Join-Path $Source "chrome-headless-shell.exe"
    if (-not (Test-Path -LiteralPath $Exe -PathType Leaf)) {
        throw "Downloaded archive does not contain chrome-headless-shell.exe"
    }
    $ActualVersion = (Get-Item -LiteralPath $Exe).VersionInfo.ProductVersion
    if ($ActualVersion -and -not $ActualVersion.StartsWith($Version)) {
        throw "Version mismatch: expected $Version, got $ActualVersion"
    }

    New-Item -ItemType Directory -Path $Destination -Force | Out-Null
    Copy-Item -Path (Join-Path $Source "*") -Destination $Destination -Recurse -Force
    Write-Host "Installed browser runtime to $Destination"
} finally {
    if (Test-Path -LiteralPath $TempRoot) {
        Remove-Item -LiteralPath $TempRoot -Recurse -Force
    }
}

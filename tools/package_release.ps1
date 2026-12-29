param(
    [string]$OutputDirectory = ""
)

$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
if (-not $OutputDirectory) {
    $OutputDirectory = Join-Path $Root "release"
}

$Exe = Join-Path $Root "dist\CxStudy.exe"
if (-not (Test-Path -LiteralPath $Exe -PathType Leaf)) {
    throw "Build output not found: $Exe"
}

$InitFile = Join-Path $Root "app\__init__.py"
$VersionLine = Select-String -LiteralPath $InitFile -Pattern '__version__\s*=\s*"([^"]+)"'
if (-not $VersionLine) {
    throw "Could not determine application version"
}
$Version = $VersionLine.Matches[0].Groups[1].Value

$TempBase = [System.IO.Path]::GetTempPath()
$Stage = Join-Path $TempBase ("cxstudy-release-" + [guid]::NewGuid().ToString("N"))
if (-not ([System.IO.Path]::GetFullPath($Stage)).StartsWith($TempBase)) {
    throw "Unsafe staging path"
}

try {
    New-Item -ItemType Directory -Path $Stage -Force | Out-Null
    Copy-Item -LiteralPath $Exe -Destination $Stage
    foreach ($Name in @("README.md", "DISCLAIMER.md", "NOTICE", "THIRD_PARTY_NOTICES.md", "LICENSE", "LICENSE.md")) {
        $File = Join-Path $Root $Name
        if (Test-Path -LiteralPath $File) {
            Copy-Item -LiteralPath $File -Destination $Stage
        }
    }

    $Licenses = Join-Path $Root "THIRD_PARTY_LICENSES"
    if (Test-Path -LiteralPath $Licenses -PathType Container) {
        Copy-Item -LiteralPath $Licenses -Destination $Stage -Recurse
    }

    New-Item -ItemType Directory -Path $OutputDirectory -Force | Out-Null
    $Zip = Join-Path $OutputDirectory "CxStudy-$Version-win64.zip"
    if (Test-Path -LiteralPath $Zip) {
        Remove-Item -LiteralPath $Zip -Force
    }
    Compress-Archive -Path (Join-Path $Stage "*") -DestinationPath $Zip -CompressionLevel Optimal
    $ZipName = Split-Path -Leaf $Zip
    $Hash = (Get-FileHash -LiteralPath $Zip -Algorithm SHA256).Hash.ToUpperInvariant()
    $ShaFile = "$Zip.sha256.txt"
    Set-Content -LiteralPath $ShaFile -Value "$Hash  $ZipName" -Encoding ascii
    Write-Host "Release package: $Zip"
    Write-Host "SHA-256: $ShaFile"
} finally {
    if (Test-Path -LiteralPath $Stage) {
        Remove-Item -LiteralPath $Stage -Recurse -Force
    }
}

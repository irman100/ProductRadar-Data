[CmdletBinding()]
param([switch]$CheckOnly)
$ErrorActionPreference = 'Stop'
function Assert-PlainPath([string]$Path) {
    $item = Get-Item -LiteralPath $Path -Force -ErrorAction Stop
    for ($p = $item; $null -ne $p; $p = $(if ($p -is [IO.FileInfo]) { $p.Directory } else { $p.Parent })) {
        if (($p.Attributes -band [IO.FileAttributes]::ReparsePoint) -ne 0) { throw 'Reparse points are not permitted.' }
    }
}
try {
    if (-not $env:ProgramData) { throw 'Windows ProgramData is required.' }
    $root = [IO.Path]::GetFullPath((Join-Path $env:ProgramData 'ProductRadarRunner'))
    $tools = Join-Path $root 'Tools'
    if ([IO.Path]::GetFullPath($PSScriptRoot) -ne $tools) { throw 'Install and audit the tools outside the checkout first.' }
    Assert-PlainPath $PSCommandPath
    foreach ($candidate in @($env:GITHUB_WORKSPACE, $env:RUNNER_TEMP)) {
        if (-not $candidate) { continue }
        $other = [IO.Path]::GetFullPath($candidate).TrimEnd([char[]]'\/')
        if ($root -eq $other -or $root.StartsWith($other + '\',[StringComparison]::OrdinalIgnoreCase) -or $other.StartsWith($root + '\',[StringComparison]::OrdinalIgnoreCase)) { throw 'Runner roots must not overlap.' }
    }
    $runtime = Join-Path $root 'Runtime\python.exe'
    $intake = Join-Path $tools 'radar-inbox.ps1'
    $cli = Join-Path $tools 'radar.py'
    $inbox = Join-Path $root 'Inbox'
    $history = Join-Path $root 'History'
    $logs = Join-Path $root 'Logs'
    $log = Join-Path $logs 'intake.log'
    foreach ($p in @($runtime,$intake,$cli,$inbox,$history,$logs)) { Assert-PlainPath $p }
    foreach ($p in @($log,(Join-Path $history '.radar-inbox.lock'))) {
        if (Test-Path -LiteralPath $p) { Assert-PlainPath $p }
    }
    $files = @(Get-ChildItem -LiteralPath $inbox -Filter '*.json' -File -Force)
    foreach ($file in $files) { Assert-PlainPath $file.FullName }
    if ($CheckOnly) {
        if ($files.Count -eq 0) { throw 'No input fixture to verify.' }
        foreach ($file in $files) {
            & $runtime -I $cli 'validate' $file.FullName *> $null
            if ($LASTEXITCODE -ne 0) { throw 'An inbox fixture failed validation.' }
        }
        Write-Output 'ProductRadar readiness check passed; no data was written.'
    } else {
        & $intake -Python $runtime -Inbox $inbox -History $history -Log $log *> $null
        if ($LASTEXITCODE -ne 0) { throw 'Offline intake failed.' }
        Write-Output 'ProductRadar offline intake passed.'
    }
    exit 0
} catch {
    [Console]::Error.WriteLine('ProductRadar offline controls failed; inspect permissions, setup and local intake log.')
    exit 1
}

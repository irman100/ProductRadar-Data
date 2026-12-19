[CmdletBinding()]
param(
    [Parameter(Mandatory=$true)][string]$Inbox,
    [Parameter(Mandatory=$true)][string]$History,
    [Parameter(Mandatory=$true)][string]$Log,
    [string]$Python = 'python'
)
$ErrorActionPreference = 'Stop'
$lock = $null
$result = 0
function Write-RadarLog([string]$Message) {
    $line = '{0} {1}' -f [DateTimeOffset]::UtcNow.ToString('o'), $Message
    Add-Content -LiteralPath $Log -Value $line -Encoding UTF8
    Write-Host $line
}
try {
    $Inbox = $ExecutionContext.SessionState.Path.GetUnresolvedProviderPathFromPSPath($Inbox)
    $History = $ExecutionContext.SessionState.Path.GetUnresolvedProviderPathFromPSPath($History)
    $Log = $ExecutionContext.SessionState.Path.GetUnresolvedProviderPathFromPSPath($Log)
    if ($Inbox.TrimEnd([char[]]'\/') -eq $History.TrimEnd([char[]]'\/') -or
        (Split-Path -Parent $Log).TrimEnd([char[]]'\/') -eq $Inbox.TrimEnd([char[]]'\/')) {
        throw 'Use separate Inbox, History and Log locations.'
    }
    [void][IO.Directory]::CreateDirectory((Split-Path -Parent $Log))
    if (-not (Test-Path -LiteralPath $Inbox -PathType Container)) { throw 'Inbox does not exist.' }
    [void][IO.Directory]::CreateDirectory($History)
    $runtime = (Get-Command $Python -CommandType Application -ErrorAction Stop | Select-Object -First 1).Source
    $cli = Join-Path $PSScriptRoot 'radar.py'
    $lockPath = Join-Path $History '.radar-inbox.lock'
    $lock = [IO.File]::Open($lockPath,[IO.FileMode]::OpenOrCreate,[IO.FileAccess]::ReadWrite,[IO.FileShare]::None)
    $files = @(Get-ChildItem -LiteralPath $Inbox -File -Filter '*.json' | Sort-Object Name)
    Write-RadarLog "START files=$($files.Count)"
    foreach ($file in $files) {
        try {
            & $runtime $cli 'ingest' $file.FullName '--history' $History
            $code = $LASTEXITCODE
            if ($code -ne 0) { throw "Python returned $code" }
            Write-RadarLog "OK $($file.Name)"
        } catch {
            $result = 1
            Write-RadarLog "FAIL $($file.Name): $($_.Exception.Message)"
        }
    }
    Write-RadarLog "END exit=$result"
} catch {
    $result = 1
    try { Write-RadarLog "FAIL $($_.Exception.Message)" } catch { [Console]::Error.WriteLine($_.Exception.Message) }
} finally {
    if ($null -ne $lock) { $lock.Dispose() }
}
exit $result

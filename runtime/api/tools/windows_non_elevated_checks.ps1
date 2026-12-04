# Runs as a non-elevated temporary account; the proof passes every path in YOKE_CHECK_* variables.
$ErrorActionPreference = 'Continue'
$report = [ordered]@{}
# WindowsIdentity.Groups hides integrity labels and deny-only groups, so read the token through whoami.
$groups = @(whoami /groups /fo csv | ConvertFrom-Csv)
$administrators = @($groups | Where-Object { $_.SID -eq 'S-1-5-32-544' })
$report['account'] = [ordered]@{
    administrators = if ($administrators) { "$($administrators[0].Attributes)" } else { $null }
    medium_integrity = [bool]($groups | Where-Object { $_.SID -eq 'S-1-16-8192' })
}

function Get-Innermost($exception) {
    while ($exception.InnerException) { $exception = $exception.InnerException }
    return "$($exception.GetType().FullName): $($exception.Message)"
}

function Test-Read([string]$label, [string]$path, [switch]$Directory) {
    try {
        if ($Directory) { $null = [IO.Directory]::GetFileSystemEntries($path) }
        else { $null = [IO.File]::ReadAllBytes($path) }
        $report[$label] = [ordered]@{ path = $path; result = 'opened' }
    } catch {
        $report[$label] = [ordered]@{ path = $path; result = 'failed'; error = (Get-Innermost $_.Exception) }
    }
}

function Test-Write([string]$label, [string]$folder) {
    $probe = Join-Path $folder 'write-probe'
    try {
        [IO.File]::WriteAllText($probe, 'probe')
    } catch {
        $report[$label] = [ordered]@{ path = $folder; result = 'failed'; error = (Get-Innermost $_.Exception) }
        return
    }
    $report[$label] = [ordered]@{ path = $folder; result = 'written' }
    Remove-Item -LiteralPath $probe -Force -ErrorAction SilentlyContinue
}

function Invoke-Yoke([string]$label, [string[]]$arguments) {
    $errors = Join-Path $env:TEMP "yoke-check-$([guid]::NewGuid()).err"
    $global:LASTEXITCODE = $null
    try {
        $output = @(& $env:YOKE_CHECK_YOKE @arguments 2> $errors | ForEach-Object { "$_" })
        $stderr = if (Test-Path -LiteralPath $errors) { Get-Content -LiteralPath $errors -Raw } else { '' }
        $report[$label] = [ordered]@{ exit = $LASTEXITCODE; stdout = ($output -join "`n"); stderr = "$stderr" }
    } catch {
        $report[$label] = [ordered]@{ exit = $null; stdout = ''; stderr = (Get-Innermost $_.Exception) }
    }
}

$root = Split-Path -Parent $env:YOKE_CHECK_RELEASES
Test-Read 'control file' $env:YOKE_CHECK_CONTROL
Test-Read 'yoke.cmd shim' $env:YOKE_CHECK_YOKE
Test-Read 'current pointer' (Join-Path $root 'current')
Test-Read 'launcher pointer' (Join-Path $root 'launcher')
Test-Read 'releases folder' $env:YOKE_CHECK_RELEASES -Directory
Test-Read 'release folder' $env:YOKE_CHECK_GENERATION -Directory
Test-Read 'release lease' (Join-Path $env:YOKE_CHECK_GENERATION 'lease')
Test-Write 'release folder write' $env:YOKE_CHECK_GENERATION
Invoke-Yoke 'yoke --version' @('--version')
Invoke-Yoke 'yoke status --json' @('status', '--json')
Invoke-Yoke 'yoke hook resident stop' @('hook', 'resident', 'stop')
$report | ConvertTo-Json -Depth 5 | Set-Content -LiteralPath $env:YOKE_CHECK_REPORT -Encoding UTF8

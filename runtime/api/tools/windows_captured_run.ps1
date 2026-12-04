# Runs one program as a temporary account and saves its combined output for the proof to print.
$ErrorActionPreference = 'Continue'
$program = $args[0]
$rest = @($args | Select-Object -Skip 1)
& $program @rest *>&1 | ForEach-Object { "$_" } | Out-File -LiteralPath $env:YOKE_CAPTURE_LOG -Encoding utf8
if ($null -eq $LASTEXITCODE) { exit 1 }
exit $LASTEXITCODE

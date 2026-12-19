param(
    [Parameter(Mandatory)][string]$Project,
    [Parameter(Mandatory)][string]$Config
)

& (Join-Path $PSScriptRoot 'scripts/Start-Remoter.ps1') -Project $Project -Config $Config
exit $LASTEXITCODE

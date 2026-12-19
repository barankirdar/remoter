param(
    [Parameter(Mandatory)]
    [string]$Project,
    [Parameter(Mandatory)]
    [string]$Config
)

$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [System.Text.UTF8Encoding]::new($false)
$root = Split-Path -Parent $PSScriptRoot
$projectPath = (Resolve-Path -LiteralPath $Project).Path
if (-not (Test-Path -LiteralPath $Config -PathType Container)) {
    throw "Gmail OAuth configuration folder does not exist: $Config. Use the folder containing credentials.json."
}
$configPath = (Resolve-Path -LiteralPath $Config).Path
$credentialsPath = Join-Path $configPath 'credentials.json'
$tokenPath = Join-Path $configPath 'token.json'
if (-not (Test-Path -LiteralPath $credentialsPath -PathType Leaf) -and
    -not (Test-Path -LiteralPath $tokenPath -PathType Leaf)) {
    throw "Gmail OAuth credentials.json is missing from $configPath"
}

if (-not (Get-Command node -CommandType Application -ErrorAction SilentlyContinue)) {
    $nodeFolder = Join-Path $env:USERPROFILE '.cache\codex-runtimes\codex-primary-runtime\dependencies\node\bin'
    if (-not (Test-Path (Join-Path $nodeFolder 'node.exe'))) { throw 'Node.js is required.' }
    $env:Path = "$nodeFolder;$env:Path"
}
if (-not $env:REMOTER_CODEX) {
    $savedCodexPath = Join-Path $configPath 'codex-path.txt'
    if (Test-Path -LiteralPath $savedCodexPath -PathType Leaf) {
        $savedCodex = (Get-Content -LiteralPath $savedCodexPath -Raw).Trim()
        if ($savedCodex -and (Test-Path -LiteralPath $savedCodex -PathType Leaf)) {
            $env:REMOTER_CODEX = $savedCodex
        }
    }
}
if (-not $env:REMOTER_CODEX) {
    $codex = Get-Command codex.exe -CommandType Application -ErrorAction SilentlyContinue |
        Select-Object -First 1
    if ($codex) {
        $env:REMOTER_CODEX = $codex.Source
    } else {
        $package = Get-AppxPackage -Name OpenAI.Codex -ErrorAction SilentlyContinue |
            Sort-Object Version -Descending | Select-Object -First 1
        if ($package) {
            $bundledCodex = Join-Path $package.InstallLocation 'app\resources\codex.exe'
            if (Test-Path -LiteralPath $bundledCodex -PathType Leaf) {
                $env:REMOTER_CODEX = $bundledCodex
            }
        }
    }
}
if (-not $env:REMOTER_CODEX) {
    throw 'Codex CLI not found. Install Codex CLI or set REMOTER_CODEX to the path to codex.exe.'
}
$environment = Join-Path $root '.venv'
$venvPython = Join-Path $environment 'Scripts/python.exe'
if (-not (Test-Path -LiteralPath $venvPython -PathType Leaf)) {
    $python = Get-Command python.exe -CommandType Application -All -ErrorAction SilentlyContinue |
        Where-Object { $_.Source -notlike "$env:LOCALAPPDATA\Microsoft\WindowsApps\*" } |
        Select-Object -First 1
    $pythonPath = if ($python) { $python.Source } else {
        Join-Path $env:USERPROFILE '.cache\codex-runtimes\codex-primary-runtime\dependencies\python\python.exe'
    }
    if (-not (Test-Path -LiteralPath $pythonPath -PathType Leaf)) {
        throw 'Python not found. Install Python and add it to PATH.'
    }
    & $pythonPath -m venv $environment
    if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
}

& $venvPython -m pip install --disable-pip-version-check -r (Join-Path $root 'requirements.txt')
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

& $venvPython (Join-Path $root 'src/gmail_bridge.py') $projectPath $configPath
exit $LASTEXITCODE

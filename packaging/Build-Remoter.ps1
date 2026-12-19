$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
$csc = Join-Path $env:WINDIR 'Microsoft.NET/Framework64/v4.0.30319/csc.exe'
$output = Join-Path $root 'remoterv1_1.exe'
$sources = Get-ChildItem (Join-Path $root 'src/windows') -Filter '*.cs' | Select-Object -ExpandProperty FullName
& $csc /nologo /target:winexe /optimize+ /codepage:65001 "/out:$output" /reference:System.Windows.Forms.dll,System.Drawing.dll,Microsoft.CSharp.dll $sources
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
Get-Item -LiteralPath $output

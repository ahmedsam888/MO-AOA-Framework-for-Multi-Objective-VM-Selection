param([int]$Tasks = 5000, [int]$Vms = 100, [long]$Seed = 42,
      [ValidateSet('MO_AOA','NSGA_II','PSO','ACO','ROUND_ROBIN')][string]$Algorithm = 'ROUND_ROBIN')
$ErrorActionPreference = 'Stop'
if ($Tasks -lt 1 -or $Vms -lt 1 -or $Vms -gt 100) { throw 'Tasks must be positive; Vms must be between 1 and 100.' }
Push-Location $PSScriptRoot
try {
    # Project-local Maven in .tools if present, otherwise mvn on PATH.
    $local = "$PSScriptRoot/.tools/apache-maven-3.9.9/bin/mvn.cmd"
    $mvn = if (Test-Path $local) { $local } else { 'mvn' }
    $repo = if (Test-Path $local) { @("-Dmaven.repo.local=$PSScriptRoot/.tools/m2") } else { @() }
    & $mvn @repo "-Dlogback.configurationFile=$PSScriptRoot/src/main/resources/logback.xml" -q compile exec:java "-Dexec.args=$Tasks $Vms $Seed results $Algorithm"
    if ($LASTEXITCODE -ne 0) { throw "Simulation failed (exit code $LASTEXITCODE)." }
} finally { Pop-Location }

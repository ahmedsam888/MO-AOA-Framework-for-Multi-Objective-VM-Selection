param([int]$Runs = 30, [int[]]$TaskCounts = @(5000,10000,20000), [long]$BaseSeed = 42,
      [ValidateRange(1,8)][int]$Workers = 2)
$ErrorActionPreference = 'Stop'
Push-Location $PSScriptRoot
try {
    # Project-local Maven in .tools if present, otherwise mvn on PATH.
    $local = "$PSScriptRoot/.tools/apache-maven-3.9.9/bin/mvn.cmd"
    $mvn = if (Test-Path $local) { $local } else { 'mvn' }
    $repo = if (Test-Path $local) { @("-Dmaven.repo.local=$PSScriptRoot/.tools/m2") } else { @() }
    & $mvn @repo -q compile dependency:build-classpath "-Dmdep.outputFile=target/classpath.txt" "-Dmdep.includeScope=runtime"
    if ($LASTEXITCODE -ne 0) { throw 'Build failed.' }
    & python "$PSScriptRoot/analysis/benchmark.py" --runs $Runs --tasks $TaskCounts --base-seed $BaseSeed --workers $Workers
    if ($LASTEXITCODE -ne 0) { throw 'Benchmark failed.' }
} finally { Pop-Location }

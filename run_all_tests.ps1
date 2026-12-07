<#
.SYNOPSIS
Runs all Haas VF-2TR Digital Twin simulator test suites from the repository root.
#>

$ErrorActionPreference = 'Stop'

Push-Location $PSScriptRoot
try {
    & python -m simulator.run_all_tests @args
    $exitCode = $LASTEXITCODE
}
finally {
    Pop-Location
}

exit $exitCode

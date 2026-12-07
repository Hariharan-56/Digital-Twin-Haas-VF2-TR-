<#
.SYNOPSIS
One-command demo launcher for the Haas VF-2TR Digital Twin simulator and Web SCADA dashboard.
#>

param(
    [string]$Preset = "healthy",
    [switch]$Offline,
    [switch]$DryRun,
    [switch]$NoDashboard,
    [switch]$ListPresets,
    [Parameter(ValueFromRemainingArguments = $true)]
    [string[]]$RemainingArgs
)

$ErrorActionPreference = 'Stop'

$cliArgs = @("-m", "simulator.launch_demo")
if ($ListPresets) {
    $cliArgs += "--list-presets"
}
else {
    $cliArgs += @("--preset", $Preset)
    if ($Offline) { $cliArgs += "--offline" }
    if ($DryRun) { $cliArgs += "--dry-run" }
    if ($NoDashboard) { $cliArgs += "--no-dashboard" }
    if ($RemainingArgs) { $cliArgs += $RemainingArgs }
}

Push-Location $PSScriptRoot
try {
    & python @cliArgs
    $exitCode = $LASTEXITCODE
}
finally {
    Pop-Location
}

exit $exitCode

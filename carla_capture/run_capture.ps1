# CARLA 0.9.15 capture on the owner's Windows PC.
# Start the simulator first, then run this script from the repo root.
param(
    [string]$CarlaRoot = "C:\Users\omen\CARLA_0.9.15",
    [string]$Out = ".\runs\run_137",
    [string]$Python = "py"
)

$ErrorActionPreference = "Stop"
$Egg = Get-ChildItem -Path "$CarlaRoot\PythonAPI\carla\dist\carla-0.9.15-py3*.egg" | Select-Object -First 1
if (-not $Egg) {
    throw "CARLA egg not found under $CarlaRoot\PythonAPI\carla\dist"
}
$env:PYTHONPATH = $Egg.FullName
Write-Host "Using $($Egg.FullName)"
& $Python -3.11 -m pip install numpy scipy
& $Python -3.11 -m carla_capture.run_capture --out $Out --town Town10HD_Opt --fault drift --fault-start 38 --fault-duration 8 --seconds 50
& $Python -3.11 -m carla_capture.extract $Out
& $Python -3.11 -m carla_capture.to_esmini $Out
Write-Host "Run folder: $Out (map.xodr, poses.json, esmini\replay.xosc 포함)"
Write-Host "Point the demo at it with: `$env:CARLA_RUN_DIR = (Resolve-Path $Out)"

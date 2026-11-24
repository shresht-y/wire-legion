<#
.SYNOPSIS
  Scheduled deploy on a Windows worker (the Task Scheduler twin of scripts/autodeploy.sh). Runs as the worker
  account. Does nothing unless origin/main has moved. Otherwise it pauses the legion, waits for loops to reach an
  iteration boundary, fast-forwards, reinstalls if pyproject.toml changed, checks `legion doctor`, and resumes.
  Unattended: if loops are still running after the wait, it resumes (when it wasn't paused before) and retries at the
  next check.
.NOTES
  Register (as the worker account): see docs/windows-worker.md, "Scheduled deploy".
#>
param([int]$WaitMinutes = 45)
$ErrorActionPreference = "Stop"
$repo = Join-Path $HOME "legion\wire-legion"
$hostName = $env:COMPUTERNAME

function Active-Loops {
    $status = legion status --json | ConvertFrom-Json
    @($status.tasks | Where-Object { $_.state -in "starting", "running", "usage_wait" }).Count
}

$branch = git -C $repo rev-parse --abbrev-ref HEAD
if ($branch -ne "main") { Write-Host "[$hostName] checkout is on $branch (a deliberate branch deploy); skipping"; exit 0 }
git -C $repo fetch -q origin main
if ($LASTEXITCODE -ne 0) { exit 128 }
$here = git -C $repo rev-parse HEAD
$there = git -C $repo rev-parse origin/main
if ($here -eq $there) { exit 0 }
git -C $repo merge-base --is-ancestor $here $there
if ($LASTEXITCODE -ne 0) { Write-Error "[$hostName] local main is not an ancestor of origin/main; not deploying"; exit 2 }
if (git -C $repo status --porcelain) { Write-Error "[$hostName] $repo has local changes; not deploying"; exit 2 }
Write-Host "[$hostName] origin/main moved: $($here.Substring(0,7)) -> $($there.Substring(0,7))"

$wasPaused = (legion status --json | ConvertFrom-Json).paused
legion pause | Out-Null
$waited = 0
while ((Active-Loops) -gt 0) {
    if ($waited -ge $WaitMinutes) {
        if (-not $wasPaused) { legion resume | Out-Null }
        Write-Error "[$hostName] loops still running after $WaitMinutes min; not deployed, will retry"
        exit 3
    }
    Start-Sleep -Seconds 60
    $waited++
}

$depsBefore = (Get-FileHash (Join-Path $repo "pyproject.toml")).Hash
git -C $repo merge -q --ff-only origin/main
if ((Get-FileHash (Join-Path $repo "pyproject.toml")).Hash -ne $depsBefore) {
    Write-Host "[$hostName] pyproject.toml changed: reinstalling"
    uv tool install -q --reinstall --editable $repo
}
legion doctor | Out-Null
if ($LASTEXITCODE -ne 0) { Write-Error "[$hostName] legion doctor failed after deploy; left paused"; exit 4 }
if (-not $wasPaused) { legion resume | Out-Null }
Write-Host "[$hostName] deployed main: $($here.Substring(0,7)) -> $($there.Substring(0,7))"

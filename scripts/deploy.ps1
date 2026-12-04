<#
.SYNOPSIS
  Deploy pushed Wire Legion code to a legion host: pause, wait for running iterations, pull, resume.
.EXAMPLE
  .\scripts\deploy.ps1                       # origin/main to legion-laptop (the distro, through port 2222)
  .\scripts\deploy.ps1 -Ref my-branch        # try a pushed branch on purpose, between tasks
  .\scripts\deploy.ps1 -DesktopDistro        # the desktop's own legion distro (when lent or before a trip)
#>
param(
    [string]$Target = "legion-laptop",
    # The distro's sshd, as Windows' `tailscale serve` forwards it: the tailnet name's port 22 is Windows' own.
    [int]$Port = 2222,
    [string]$Ref = "main",
    [int]$WaitMinutes = 45,
    [switch]$DesktopDistro
)
$ErrorActionPreference = "Stop"
$repo = Split-Path $PSScriptRoot -Parent

# Hosts deploy origin/<ref>, so warn when this checkout hasn't pushed what you think you're deploying.
git -C $repo fetch -q origin
$local = git -C $repo rev-parse $Ref 2>$null
$remote = git -C $repo rev-parse "origin/$Ref"
if ($local -and $local -ne $remote) {
    Write-Warning "Local $Ref ($($local.Substring(0,7))) differs from origin/$Ref ($($remote.Substring(0,7))). The host gets origin/$Ref; push first if that's not what you want."
}

$script = Get-Content -Raw (Join-Path $PSScriptRoot "deploy-remote.sh")
# PowerShell 5.1 pipes to native commands with a UTF-8 BOM and CRLF line ends; strip both on the host.
# Keep this string free of double quotes: 5.1 drops them when passing arguments to ssh/wsl.
$remoteCmd = "sed -e '1s/^\xEF\xBB\xBF//' -e 's/\r`$//' | bash -s -- $Ref $WaitMinutes"

if ($DesktopDistro) {
    $script | wsl -d legion -- bash -c $remoteCmd
} else {
    $script | ssh -p $Port -o BatchMode=yes -o StrictHostKeyChecking=accept-new "legion@$Target" $remoteCmd
}
exit $LASTEXITCODE

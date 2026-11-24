<#
.SYNOPSIS
  Set up a Windows worker's tools, run AS the worker account (`legion`), not as an admin. Re-running is safe.
.DESCRIPTION
  Do the admin steps in docs/windows-worker.md first: the account, Git for Windows, GitHub CLI, Node.js 24 and
  the VS Build Tools (C++).
  This installs, per user: uv, rustup (no default toolchain; projects pin their own), Claude Code (pinned),
  hcom (pinned), zellij, pnpm. It then clones the legion and the config repo and installs `legion`.
  Sign-ins (Claude, gh) are left to you; the script prints them at the end.
.EXAMPLE
  powershell -NoProfile -ExecutionPolicy Bypass -File .\windows-worker-setup.ps1 -LegionRepo you/wire-legion -ConfigRepo you/wire-legion-config
#>
param(
    [Parameter(Mandatory = $true)][string]$ConfigRepo,           # owner/name of your private config repo
    [Parameter(Mandatory = $true)][string]$LegionRepo,           # owner/name of your wire-legion repo
    [string]$ClaudeVersion = "2.1.330",                          # the version the hcom backend was checked on
    [string]$HcomVersion = "0.7.31",
    [string]$PnpmVersion = "11"
)
$ErrorActionPreference = "Stop"

if (([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole(
        [Security.Principal.WindowsBuiltInRole]::Administrator)) {
    throw "Run this as the worker account (a standard user), not as an administrator."
}
foreach ($tool in "git", "gh", "node", "npm") {
    if (-not (Get-Command $tool -ErrorAction SilentlyContinue)) {
        throw "$tool is missing: do the admin steps in docs/windows-worker.md first."
    }
}

$bin = Join-Path $HOME ".local\bin"
New-Item -ItemType Directory -Force $bin | Out-Null

function Add-UserPath([string]$dir) {
    $current = [Environment]::GetEnvironmentVariable("Path", "User")
    if (($current -split ";") -notcontains $dir) {
        [Environment]::SetEnvironmentVariable("Path", (($current.TrimEnd(";"), $dir) -join ";"), "User")
    }
    if (($env:Path -split ";") -notcontains $dir) { $env:Path = "$env:Path;$dir" }
}
Add-UserPath $bin

function Step([string]$text) { Write-Host "== $text" }

Step "uv"
if (-not (Get-Command uv -ErrorAction SilentlyContinue)) {
    powershell -NoProfile -ExecutionPolicy Bypass -Command "irm https://astral.sh/uv/install.ps1 | iex"
}

Step "rustup (toolchains come from each project's rust-toolchain.toml)"
$cargoBin = Join-Path $HOME ".cargo\bin"
if (-not (Test-Path (Join-Path $cargoBin "rustup.exe"))) {
    $init = Join-Path $env:TEMP "rustup-init.exe"
    Invoke-WebRequest https://win.rustup.rs/x86_64 -OutFile $init
    & $init -y --default-toolchain none --profile minimal
    if ($LASTEXITCODE -ne 0) { throw "rustup-init failed" }
}
Add-UserPath $cargoBin

Step "pnpm $PnpmVersion"
npm install -g "pnpm@$PnpmVersion" --silent
if ($LASTEXITCODE -ne 0) { throw "npm install pnpm failed" }

Step "Claude Code $ClaudeVersion"
& ([scriptblock]::Create((Invoke-RestMethod https://claude.ai/install.ps1))) $ClaudeVersion
# Pin it: the hcom backend parses Claude Code's session log, checked only on this version.
$claudeDir = Join-Path $HOME ".claude"
New-Item -ItemType Directory -Force $claudeDir | Out-Null
$settingsPath = Join-Path $claudeDir "settings.json"
$settings = if (Test-Path $settingsPath) { Get-Content -Raw $settingsPath | ConvertFrom-Json } else { [pscustomobject]@{} }
if (-not $settings.PSObject.Properties["env"]) { $settings | Add-Member env ([pscustomobject]@{}) }
$settings.env | Add-Member DISABLE_AUTOUPDATER "1" -Force
$settings | ConvertTo-Json -Depth 10 | Set-Content -Encoding utf8 $settingsPath

Step "hcom $HcomVersion"
uv tool install "hcom==$HcomVersion"
hcom config terminal zellij

Step "zellij (latest release)"
if (-not (Get-Command zellij -ErrorAction SilentlyContinue)) {
    $release = Invoke-RestMethod https://api.github.com/repos/zellij-org/zellij/releases/latest
    $asset = $release.assets | Where-Object { $_.name -match "windows" -and $_.name -match "\.zip$" } | Select-Object -First 1
    if (-not $asset) { throw "no Windows zip in zellij $($release.tag_name); install it by hand into $bin" }
    $zip = Join-Path $env:TEMP $asset.name
    Invoke-WebRequest $asset.browser_download_url -OutFile $zip
    Expand-Archive -Force $zip $bin
}

Step "the legion and the config repo"
$legionDir = Join-Path $HOME "legion"
New-Item -ItemType Directory -Force (Join-Path $legionDir "repos"), (Join-Path $legionDir "worktrees") | Out-Null
$code = Join-Path $legionDir "wire-legion"
$cfg = Join-Path $HOME "wire-legion-config"
$signedIn = $false
gh auth status *> $null
if ($LASTEXITCODE -eq 0) { $signedIn = $true }
if ($signedIn) {
    if (-not (Test-Path $code)) { gh repo clone $LegionRepo $code }
    if (-not (Test-Path $cfg)) { gh repo clone $ConfigRepo $cfg }
    uv tool install --editable $code
    [Environment]::SetEnvironmentVariable("LEGION_CONFIG", $cfg, "User")
}

Step "the agents' git identity"
git config --global user.name "Wire Legion"
if ($signedIn) {
    # Your GitHub no-reply address links commits to your account without exposing your email.
    $user = gh api user | ConvertFrom-Json
    git config --global user.email "$($user.id)+$($user.login)@users.noreply.github.com"
}

Write-Host ""
Write-Host "Done. Still yours to do, as this account:"
if (-not $signedIn) {
    Write-Host "  1. gh auth login   (paste the worker's fine-grained token), then: gh auth setup-git"
    Write-Host "     then re-run this script to clone the repos, install legion and set the git email."
}
Write-Host "  2. claude          (sign in with your claude.ai plan; keep extra usage off)"
Write-Host "  3. legion doctor   (in a new terminal, so PATH changes apply)"

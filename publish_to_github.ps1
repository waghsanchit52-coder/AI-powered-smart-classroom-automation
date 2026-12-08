param(
    [string]$RemoteUrl = "https://github.com/waghsanchit52-coder/AI-powered-smart-classroom-automation.git",
    [string]$Branch = "main"
)

Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"

$ProjectRoot = Split-Path -Parent $PSScriptRoot
Set-Location $ProjectRoot

if (-not (Get-Command git -ErrorAction SilentlyContinue)) {
    Write-Error "Git is not installed or not in PATH. Run: winget install --id Git.Git -e"
}

if (Get-Command gh -ErrorAction SilentlyContinue) {
    gh auth status 2>&1 | Out-Null
    if ($LASTEXITCODE -ne 0) {
        Write-Host "Signing in to GitHub CLI..." -ForegroundColor Yellow
        gh auth login
    }
    gh auth setup-git
}

if (-not (Test-Path ".git")) {
    git init -b $Branch
} else {
    git branch -M $Branch
}

if (-not (git config user.name)) {
    git config --local user.name "waghsanchit52-coder"
}
if (-not (git config user.email)) {
    git config --local user.email "waghsanchit52-coder@users.noreply.github.com"
}

$existingOrigin = git remote get-url origin 2>$null
if (-not $existingOrigin) {
    git remote add origin $RemoteUrl
} elseif ($existingOrigin -ne $RemoteUrl) {
    git remote set-url origin $RemoteUrl
}

git add .
$pending = git status --porcelain
if ($pending) {
    git commit -m "Smart Classroom 2.0 production deployment package"
}

git push -u origin $Branch
Write-Host "Pushed Smart Classroom 2.0 to $RemoteUrl ($Branch)" -ForegroundColor Green

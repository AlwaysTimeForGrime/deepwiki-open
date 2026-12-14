$PSNativeCommandArgumentPassing = 'Standard'
$PSNativeCommandUseErrorActionPreference = $true
$ErrorActionPreference = 'Stop'
$PSApplicationOutputEncoding = [System.Text.Encoding]::UTF8

foreach ($tool in 'git', 'prek', 'uv', 'moon', 'python', 'cz', 'typos', 'deptry', 'myst', 'actionlint', 'pinact') {
    if (-not (Get-Command $tool -ErrorAction SilentlyContinue)) {
        throw "$tool is not on PATH; install it before enabling hooks."
    }
}

$version = (git --version) -replace '^git version ', ''
if ($version -notmatch '^(\d+)\.(\d+)') { throw "Cannot parse git version: $version" }
if ([int]$Matches[1] -lt 2 -or ([int]$Matches[1] -eq 2 -and [int]$Matches[2] -lt 54)) {
    throw "Git >= 2.54 is required for config-based hooks (found $version)."
}

$prek = (prek --version) -replace '^prek ', ''
if ($prek -notmatch '^0\.6\.1(\s|$)') {
    throw "prek 0.6.1 is required (found $prek). Install with: uv tool install prek==0.6.1"
}

# Legacy `prek install` entries would run every hook a second time.
$nativePreference = $PSNativeCommandUseErrorActionPreference
$PSNativeCommandUseErrorActionPreference = $false
$legacy = git config --local --get-regexp '^hook\.prek-managed-' 2>$null
if ($legacy) {
    Write-Warning 'Removing legacy prek install entries (they would double-run hooks).'
    foreach ($name in 'prek-managed-pre-commit', 'prek-managed-commit-msg', 'prek-managed-pre-push') {
        git config --local --remove-section "hook.$name" 2>$null
    }
}
$PSNativeCommandUseErrorActionPreference = $nativePreference

git config --local hook.prek-pre-commit.event pre-commit
git config --local hook.prek-pre-commit.command 'prek hook-impl --hook-type pre-commit --skip-on-missing-config --'
git config --local hook.prek-commit-msg.event commit-msg
git config --local hook.prek-commit-msg.command 'prek hook-impl --hook-type commit-msg --skip-on-missing-config --'
git config --local hook.moon-pre-push.event pre-push
git config --local hook.moon-pre-push.command 'uv run --no-project python scripts/moon_pre_push.py'

git hook list --show-scope pre-commit
git hook list --show-scope commit-msg
git hook list --show-scope pre-push

param([switch]$Check)

$PSNativeCommandArgumentPassing = 'Standard'
$PSNativeCommandUseErrorActionPreference = $true
$ErrorActionPreference = 'Stop'
$PSApplicationOutputEncoding = [System.Text.Encoding]::UTF8

$managed = @(
    [pscustomobject]@{
        Name = 'prek-pre-commit'
        Event = 'pre-commit'
        Command = 'prek hook-impl --hook-type pre-commit --skip-on-missing-config --'
    },
    [pscustomobject]@{
        Name = 'prek-commit-msg'
        Event = 'commit-msg'
        Command = 'prek hook-impl --hook-type commit-msg --skip-on-missing-config --'
    },
    [pscustomobject]@{
        Name = 'moon-pre-push'
        Event = 'pre-push'
        Command = 'uv run --no-project python scripts/moon_pre_push.py'
    }
)

function Get-LocalHookValue {
    param([string]$Name, [string]$Key)
    $previous = $PSNativeCommandUseErrorActionPreference
    $PSNativeCommandUseErrorActionPreference = $false
    $value = git config --local --get "hook.$Name.$Key" 2>$null
    $PSNativeCommandUseErrorActionPreference = $previous
    return $value
}

if ($Check) {
    $rows = foreach ($hook in $managed) {
        $event = Get-LocalHookValue $hook.Name 'event'
        $command = Get-LocalHookValue $hook.Name 'command'
        $enabled = Get-LocalHookValue $hook.Name 'enabled'
        $status = if (-not $event -or -not $command) {
            'MISSING'
        }
        elseif ($event -ne $hook.Event -or $command -ne $hook.Command) {
            'MISCONFIGURED'
        }
        elseif ($enabled -eq 'false') {
            'DISABLED'
        }
        else {
            'OK'
        }
        [pscustomobject]@{ Hook = $hook.Name; Event = $hook.Event; Status = $status }
    }
    $rows | Format-Table -AutoSize
    $problems = @($rows | Where-Object { $_.Status -ne 'OK' })
    if ($problems) {
        Write-Host ''
        Write-Host 'Remedies:'
        foreach ($row in $problems) {
            if ($row.Status -eq 'DISABLED') {
                Write-Host "  git config --local --unset hook.$($row.Hook).enabled"
            }
            else {
                Write-Host '  moon run root:install-hooks'
            }
        }
        exit 1
    }
    exit 0
}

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

foreach ($hook in $managed) {
    git config --local "hook.$($hook.Name).event" $hook.Event
    git config --local "hook.$($hook.Name).command" $hook.Command
}

git hook list --show-scope pre-commit
git hook list --show-scope commit-msg
git hook list --show-scope pre-push

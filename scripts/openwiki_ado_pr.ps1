$ErrorActionPreference = 'Stop'

function Invoke-Git {
    param([Parameter(Mandatory)][string[]]$Arguments)

    & git @Arguments
    if ($LASTEXITCODE -ne 0) {
        throw "git $($Arguments -join ' ') failed with exit code $LASTEXITCODE."
    }
}

$repoRoot = $env:OPENWIKI_REPO_ROOT
if ([string]::IsNullOrWhiteSpace($repoRoot) -or -not (Test-Path -LiteralPath $repoRoot -PathType Container)) {
    throw 'OPENWIKI_REPO_ROOT must name the cloned repository.'
}
if ($env:BUILD_SOURCEBRANCH -ne 'refs/heads/main') {
    throw "OpenWiki PR creation must run from refs/heads/main; got '$env:BUILD_SOURCEBRANCH'."
}
if ([string]::IsNullOrWhiteSpace($env:SYSTEM_ACCESSTOKEN)) {
    throw 'System.AccessToken is unavailable.'
}
if ([string]::IsNullOrWhiteSpace($env:BUILD_REPOSITORY_ID)) {
    throw 'Build.Repository.ID is unavailable.'
}

if ([string]::IsNullOrWhiteSpace($env:SYSTEM_TEAMPROJECT) -or [string]::IsNullOrWhiteSpace($env:BUILD_REPOSITORY_NAME)) {
    throw 'System.TeamProject and Build.Repository.Name are required.'
}

$collection = [Uri]$env:SYSTEM_COLLECTIONURI
if ($collection.Scheme -ne 'https') {
    throw 'Refusing to send System.AccessToken: System.CollectionUri is not HTTPS.'
}
$projectSegment = [Uri]::EscapeDataString($env:SYSTEM_TEAMPROJECT)
$repositorySegment = [Uri]::EscapeDataString($env:BUILD_REPOSITORY_NAME)
$expectedGitUrl = "$($collection.AbsoluteUri.TrimEnd('/'))/$projectSegment/_git/$repositorySegment"
$apiRoot = "$($collection.AbsoluteUri.TrimEnd('/'))/$projectSegment/_apis/git/repositories/$($env:BUILD_REPOSITORY_ID)"
$headers = @{
    Authorization = "Bearer $env:SYSTEM_ACCESSTOKEN"
    Accept = 'application/json'
}

Push-Location $repoRoot
try {
    $originUrl = & git remote get-url origin
    if ($LASTEXITCODE -ne 0 -or $originUrl -ne $expectedGitUrl) {
        throw 'Refusing to push: origin is not the expected HTTPS Azure DevOps repository URL.'
    }
    # OpenWiki writes this transient state file during a run; never include it in the PR.
    $runState = Join-Path $repoRoot 'openwiki/.run.json'
    Remove-Item -LiteralPath $runState -Force -ErrorAction SilentlyContinue

    Invoke-Git @('add', '--', 'openwiki', 'AGENTS.md')
    if (Test-Path -LiteralPath (Join-Path $repoRoot 'CLAUDE.md') -PathType Leaf) {
        Invoke-Git @('add', '--', 'CLAUDE.md')
    }

    & git diff --cached --quiet
    $diffExitCode = $LASTEXITCODE
    if ($diffExitCode -eq 0) {
        Write-Host 'No staged OpenWiki changes; no ADO PR update is needed.'
        Write-Host '##vso[task.setvariable variable=OpenWikiOutcome]no-changes'
        return
    }
    if ($diffExitCode -ne 1) {
        throw "git diff --cached --quiet failed with exit code $diffExitCode."
    }

    Invoke-Git @('config', 'user.name', 'OpenWiki ADO updater')
    Invoke-Git @('config', 'user.email', 'openwiki-updater@users.noreply')
    Invoke-Git @('commit', '-m', 'docs(openwiki): update repository wiki')
    $updateCommitSha = & git rev-parse HEAD
    if ($LASTEXITCODE -ne 0) { throw 'Could not resolve the OpenWiki update commit SHA.' }
    Write-Host "##vso[task.setvariable variable=OpenWikiCommitSha]$updateCommitSha"

    $env:GIT_TERMINAL_PROMPT = '0'
    $env:GIT_CONFIG_COUNT = '2'
    $env:GIT_CONFIG_KEY_0 = 'http.extraheader'
    $env:GIT_CONFIG_VALUE_0 = "AUTHORIZATION: bearer $env:SYSTEM_ACCESSTOKEN"
    $env:GIT_CONFIG_KEY_1 = 'http.sslVerify'
    $env:GIT_CONFIG_VALUE_1 = 'true'
    try {
        Invoke-Git @('push', '--force', 'origin', 'HEAD:refs/heads/openwiki/update')
    }
    finally {
        Remove-Item Env:GIT_CONFIG_COUNT, Env:GIT_CONFIG_KEY_0, Env:GIT_CONFIG_VALUE_0, Env:GIT_CONFIG_KEY_1, Env:GIT_CONFIG_VALUE_1, Env:GIT_TERMINAL_PROMPT -ErrorAction SilentlyContinue
    }

    $pullRequestsUri = "$apiRoot/pullrequests?searchCriteria.sourceRefName=refs%2Fheads%2Fopenwiki%2Fupdate&searchCriteria.targetRefName=refs%2Fheads%2Fmain&searchCriteria.status=active&api-version=7.1"
    $activePullRequests = Invoke-RestMethod -Method Get -Uri $pullRequestsUri -Headers $headers -ErrorAction Stop
    if ($activePullRequests.count -gt 0) {
        $pullRequest = $activePullRequests.value[0]
        Write-Host "Updated existing ADO pull request $($pullRequest.pullRequestId)."
        Write-Host "##vso[task.setvariable variable=OpenWikiPRId]$($pullRequest.pullRequestId)"
        $updateOutcome = if ($env:OPENWIKI_FAILED -eq 'true') { 'updated-partial-failure' } else { 'updated' }
        Write-Host "##vso[task.setvariable variable=OpenWikiOutcome]$updateOutcome"
        return
    }

    $outcome = if ($env:OPENWIKI_FAILED -eq 'true') { 'failed after partial progress' } else { 'completed' }
    $description = @"
Automated OpenWiki documentation update generated from the ADO main branch.

OpenWiki result: $outcome.

Review generated pages and Claims before merging. This pull request is never auto-merged. If generation failed, completed page work is preserved for review and the pipeline will finish as failed.
"@
    $body = @{
        sourceRefName = 'refs/heads/openwiki/update'
        targetRefName = 'refs/heads/main'
        title = 'docs(openwiki): update repository wiki'
        description = $description
    } | ConvertTo-Json -Depth 8
    $createdPullRequest = Invoke-RestMethod -Method Post -Uri "$apiRoot/pullrequests?api-version=7.1" -Headers $headers -ContentType 'application/json' -Body $body -ErrorAction Stop
    Write-Host "Created ADO pull request $($createdPullRequest.pullRequestId)."
    Write-Host "##vso[task.setvariable variable=OpenWikiPRId]$($createdPullRequest.pullRequestId)"
    $creationOutcome = if ($env:OPENWIKI_FAILED -eq 'true') { 'created-partial-failure' } else { 'created' }
    Write-Host "##vso[task.setvariable variable=OpenWikiOutcome]$creationOutcome"
}
finally {
    Pop-Location
}

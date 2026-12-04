[CmdletBinding()]
param(
    [Parameter(Mandatory)]
    [ValidateSet('validation', 'openwiki')]
    [string]$Kind
)

$ErrorActionPreference = 'Stop'

function ConvertTo-NullableInt {
    param([AllowNull()][string]$Value)

    if ($Value -match '^\d+$') {
        return [int]$Value
    }
    return $null
}

function Add-UniqueWorkItemId {
    param(
        [Parameter(Mandatory)][AllowEmptyCollection()][System.Collections.Generic.List[int]]$Ids,
        [Parameter(Mandatory)][int]$Id
    )

    if (-not $Ids.Contains($Id)) {
        $Ids.Add($Id)
    }
}

$buildId = $env:BUILD_BUILDID
$buildSourceVersion = $env:BUILD_SOURCEVERSION
$sourceSha = $buildSourceVersion
$targetSha = $null
$sourceBranch = $env:BUILD_SOURCEBRANCH
$targetBranch = $null
$pullRequestId = $null
$updateCommitSha = $null
$outcome = $null
$workItemIds = [System.Collections.Generic.List[int]]::new()
$workItemLookupStatus = 'not-applicable'
$pullRequestMetadataStatus = 'not-applicable'
$runIdLookupStatus = 'not-attempted'
$headers = $null
$collectionRoot = $null
$projectSegment = $null
$repositorySegment = $null

if ($Kind -eq 'validation') {
    $pullRequestId = ConvertTo-NullableInt $env:SYSTEM_PULLREQUEST_PULLREQUESTID
    if ($null -ne $pullRequestId) {
        $sourceSha = $null
        $targetSha = $null
        $pullRequestMetadataStatus = 'unavailable'
        $workItemLookupStatus = 'unavailable'

        if ([string]::IsNullOrWhiteSpace($env:SYSTEM_ACCESSTOKEN)) {
            $pullRequestMetadataStatus = 'access-token-unavailable'
            $workItemLookupStatus = 'access-token-unavailable'
        }
        else {
            try {
                $collectionUri = $env:ADO_HTTPS_COLLECTION_URI
                if ([string]::IsNullOrWhiteSpace($collectionUri)) {
                    $collectionUri = $env:SYSTEM_COLLECTIONURI
                }
                $collection = [Uri]$collectionUri
                if ($collection.Scheme -ne 'https') {
                    $pullRequestMetadataStatus = 'insecure-url'
                    $workItemLookupStatus = 'insecure-url'
                    throw 'Refusing to send the pipeline token to a non-HTTPS collection.'
                }

                $collectionRoot = $collection.AbsoluteUri.TrimEnd('/')
                $projectSegment = [Uri]::EscapeDataString($env:SYSTEM_TEAMPROJECT)
                $repositorySegment = [Uri]::EscapeDataString($env:BUILD_REPOSITORY_ID)
                $headers = @{
                    Authorization = "Bearer $env:SYSTEM_ACCESSTOKEN"
                    Accept = 'application/json'
                }
                $pullRequestUri = "$collectionRoot/$projectSegment/_apis/git/repositories/$repositorySegment/pullRequests/$pullRequestId`?api-version=7.1"
                $pullRequest = Invoke-RestMethod -Method Get -Uri $pullRequestUri -Headers $headers -ErrorAction Stop
                $sourceSha = $pullRequest.lastMergeSourceCommit.commitId
                $targetSha = $pullRequest.lastMergeTargetCommit.commitId
                $sourceBranch = $pullRequest.sourceRefName
                $targetBranch = $pullRequest.targetRefName
                $pullRequestMetadataStatus = 'available'

                try {
                    $workItemsUri = "$collectionRoot/$projectSegment/_apis/git/repositories/$repositorySegment/pullRequests/$pullRequestId/workitems?api-version=7.1"
                    $linkedWorkItems = Invoke-RestMethod -Method Get -Uri $workItemsUri -Headers $headers -ErrorAction Stop
                    foreach ($workItem in $linkedWorkItems.value) {
                        $id = ConvertTo-NullableInt ([string]$workItem.id)
                        if ($null -ne $id) {
                            Add-UniqueWorkItemId -Ids $workItemIds -Id $id
                        }
                    }
                    $workItemLookupStatus = 'available'
                }
                catch {
                    $workItemLookupStatus = 'unavailable'
                    Write-Warning 'Linked work-item lookup failed; the manifest records that the IDs are unavailable.'
                }
            }
            catch {
                if ($pullRequestMetadataStatus -ne 'insecure-url') {
                    $pullRequestMetadataStatus = 'unavailable'
                }
                Write-Warning 'Pull-request metadata lookup failed; unresolved SHA fields remain null.'
            }
        }
    }
}
else {
    $pullRequestId = ConvertTo-NullableInt $env:OPENWIKI_PR_ID
    $updateCommitSha = $env:OPENWIKI_COMMIT_SHA
    $outcome = $env:OPENWIKI_OUTCOME
    if ($null -ne $pullRequestId) {
        $pullRequestMetadataStatus = 'reported-by-updater'
    }
}

$manualWorkItemId = ConvertTo-NullableInt $env:ADO_WORK_ITEM_ID
if ($null -ne $manualWorkItemId) {
    Add-UniqueWorkItemId -Ids $workItemIds -Id $manualWorkItemId
    if ($workItemLookupStatus -eq 'not-applicable') {
        $workItemLookupStatus = 'queue-variable'
    }
}

$runId = $env:ADO_RUN_ID
$runIdSource = 'queue-variable'
if ([string]::IsNullOrWhiteSpace($runId)) {
    $runId = $null
    if ($Kind -eq 'validation' -and $workItemIds.Count -gt 0 -and $null -ne $headers -and $null -ne $collectionRoot) {
        foreach ($workItemId in $workItemIds) {
            try {
                $fieldsUri = "$collectionRoot/$projectSegment/_apis/wit/workitems/$workItemId`?fields=System.Tags&api-version=7.1"
                $workItem = Invoke-RestMethod -Method Get -Uri $fieldsUri -Headers $headers -ErrorAction Stop
                $tags = [string]$workItem.fields.'System.Tags'
                foreach ($tagValue in ($tags -split ';')) {
                    $tag = $tagValue.Trim()
                    if ($tag -match '^ado-loop-[A-Za-z0-9-]+$') {
                        $runId = $tag
                        $runIdSource = 'work-item-tag'
                        $runIdLookupStatus = 'available'
                        break
                    }
                }
                if ($runId) { break }
            }
            catch {
                $runIdLookupStatus = 'unavailable'
            }
        }
    }

    if ([string]::IsNullOrWhiteSpace($runId)) {
        $prefix = if ($Kind -eq 'openwiki') { 'openwiki-build' } else { 'ado-build' }
        $runId = "$prefix-$buildId"
        $runIdSource = 'build-id'
    }
}

$attempt = ConvertTo-NullableInt $env:ADO_ATTEMPT
if ($null -eq $attempt) {
    $attempt = ConvertTo-NullableInt $env:SYSTEM_JOBATTEMPT
}
if ($null -eq $attempt -or $attempt -lt 1) {
    $attempt = 1
}

$checks = @()
$testCases = @()
if ($Kind -eq 'validation') {
    $docsStatus = if ([string]::IsNullOrWhiteSpace($env:DOCS_CHECK_STATUS)) { 'not-run' } else { $env:DOCS_CHECK_STATUS }
    $unitStatus = if ([string]::IsNullOrWhiteSpace($env:ADO_PR_TEST_STATUS)) { 'not-run' } else { $env:ADO_PR_TEST_STATUS }
    $docsCaseId = ConvertTo-NullableInt $env:ADO_TEST_CASE_DOCS_ID
    $helperCaseId = ConvertTo-NullableInt $env:ADO_TEST_CASE_PR_HELPER_ID
    $checks = @(
        [ordered]@{ name = 'moon run root:docs'; result = $docsStatus },
        [ordered]@{ name = 'tests/test_ado_pr.py'; result = $unitStatus }
    )
    $testCases = @(
        [ordered]@{ id = $docsCaseId; name = 'Documentation hygiene'; result = $docsStatus },
        [ordered]@{ id = $helperCaseId; name = 'ADO PR helper policy checks'; result = $unitStatus }
    )
}
else {
    $openWikiStatus = 'not-run'
    if ($env:OPENWIKI_FAILED -eq 'false') {
        $openWikiStatus = 'passed'
    }
    elseif ($env:OPENWIKI_FAILED -eq 'true') {
        $openWikiStatus = 'failed'
    }
    $openWikiCaseId = ConvertTo-NullableInt $env:ADO_TEST_CASE_OPENWIKI_ID
    $checks = @(
        [ordered]@{ name = 'OpenWiki code update'; result = $openWikiStatus }
    )
    $testCases = @(
        [ordered]@{ id = $openWikiCaseId; name = 'OpenWiki updater'; result = $openWikiStatus }
    )
}

$planId = ConvertTo-NullableInt $env:ADO_TEST_PLAN_ID
$suiteId = ConvertTo-NullableInt $env:ADO_TEST_SUITE_ID
$manifest = [ordered]@{
    schemaVersion = 1
    kind = $Kind
    runId = $runId
    runIdSource = $runIdSource
    runIdLookupStatus = $runIdLookupStatus
    attempt = $attempt
    workItemIds = @($workItemIds.ToArray())
    workItemLookupStatus = $workItemLookupStatus
    repository = $env:BUILD_REPOSITORY_NAME
    sourceBranch = $sourceBranch
    sourceSha = $sourceSha
    buildSourceVersion = $buildSourceVersion
    targetBranch = $targetBranch
    targetSha = $targetSha
    pullRequestId = $pullRequestId
    pullRequestMetadataStatus = $pullRequestMetadataStatus
    updateCommitSha = $updateCommitSha
    outcome = $outcome
    testPlan = [ordered]@{
        planId = $planId
        suiteId = $suiteId
        testCases = $testCases
    }
    checks = $checks
    build = [ordered]@{
        id = $buildId
        uri = $env:BUILD_BUILDURI
        definition = $env:BUILD_DEFINITIONNAME
        jobStatus = $env:AGENT_JOBSTATUS
    }
}

$artifactPath = Join-Path $env:BUILD_ARTIFACTSTAGINGDIRECTORY 'agent-run-evidence'
New-Item -ItemType Directory -Path $artifactPath -Force | Out-Null
$manifestPath = Join-Path $artifactPath 'run-manifest.json'
$json = $manifest | ConvertTo-Json -Depth 10
[System.IO.File]::WriteAllText($manifestPath, $json + [Environment]::NewLine, [System.Text.UTF8Encoding]::new($false))
Write-Host 'Wrote the whitelisted agent run manifest.'

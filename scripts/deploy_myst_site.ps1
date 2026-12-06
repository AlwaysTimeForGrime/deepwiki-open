[CmdletBinding()]
param(
    [Parameter(Mandatory)]
    [ValidateScript({ Test-Path -LiteralPath $_ -PathType Container })]
    [string]$SiteDirectory,

    [Parameter()]
    [System.Management.Automation.PSCredential]$Credential,

    [Parameter()]
    [ValidatePattern('^[A-Za-z0-9-]+$')]
    [string]$DeploymentId = ([guid]::NewGuid().ToString('N'))
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

$computerName = '192.168.1.5'
$deploymentRoot = 'C:\inetpub\deepwiki-docs'
$releaseRoot = Join-Path $deploymentRoot 'releases'
$releasePath = Join-Path $releaseRoot "site-$DeploymentId"
$lockPath = Join-Path $deploymentRoot 'deploy.lock'
$siteName = 'DeepWiki Documentation'
$applicationFilter = "/system.applicationHost/sites/site[@name='$siteName']/application[@path='/docs']/virtualDirectory[@path='/']"
$siteUrl = 'http://localhost:8086/docs/'

$sourceIndex = Join-Path $SiteDirectory 'index.html'
if (-not (Test-Path -LiteralPath $sourceIndex -PathType Leaf)) {
    throw "Static site entrypoint is missing: $sourceIndex"
}

$sourceFiles = @(Get-ChildItem -LiteralPath $SiteDirectory -File -Force -Recurse)
if ($sourceFiles.Count -eq 0) {
    throw "Static site output is empty: $SiteDirectory"
}
$sourceBytes = ($sourceFiles | Measure-Object -Property Length -Sum).Sum

$sessionParameters = @{
    ComputerName = $computerName
    Authentication = 'Negotiate'
    ErrorAction = 'Stop'
}
if ($null -ne $Credential) {
    $sessionParameters.Credential = $Credential
}

$session = $null
$lockHeld = $false
$promoted = $false
$deployed = $false
$previousPath = $null
try {
    $session = New-PSSession @sessionParameters

    $previousPath = [string](Invoke-Command -Session $session -ScriptBlock {
        param($DeploymentRoot, $ReleaseRoot, $ReleasePath, $LockPath, $Filter, $SiteName)

        if (Test-Path -LiteralPath $LockPath) {
            throw "A deployment lock already exists: $LockPath"
        }
        if (Test-Path -LiteralPath $ReleasePath) {
            throw "Release path already exists; refusing to overwrite it: $ReleasePath"
        }
        New-Item -ItemType Directory -Path $DeploymentRoot -Force | Out-Null
        New-Item -ItemType File -Path $LockPath -ErrorAction Stop | Out-Null
        $releaseCreated = $false
        try {
            New-Item -ItemType Directory -Path $ReleaseRoot -Force | Out-Null
            New-Item -ItemType Directory -Path $ReleasePath -ErrorAction Stop | Out-Null
            $releaseCreated = $true
            $site = Get-Website -Name $SiteName -ErrorAction Stop
            if ($site.State -ne 'Started') {
                throw "IIS site '$SiteName' is not started."
            }
            $current = Get-WebConfigurationProperty -PSPath 'MACHINE/WEBROOT/APPHOST' -Filter $Filter -Name physicalPath -ErrorAction Stop
            $path = [string]$current.Value
            if (-not (Test-Path -LiteralPath (Join-Path $path 'index.html') -PathType Leaf)) {
                throw "Current IIS site path has no index.html: $path"
            }
            return $path
        }
        catch {
            if ($releaseCreated) {
                Remove-Item -LiteralPath $ReleasePath -Recurse -Force -ErrorAction SilentlyContinue
            }
            Remove-Item -LiteralPath $LockPath -Force -ErrorAction SilentlyContinue
            throw
        }
    } -ArgumentList $deploymentRoot, $releaseRoot, $releasePath, $lockPath, $applicationFilter, $siteName)
    $lockHeld = $true

    Get-ChildItem -LiteralPath $SiteDirectory -Force |
        Copy-Item -Destination $releasePath -ToSession $session -Recurse -Force -ErrorAction Stop

    Invoke-Command -Session $session -ScriptBlock {
        param($ReleasePath, $Filter)

        if (-not (Test-Path -LiteralPath (Join-Path $ReleasePath 'index.html') -PathType Leaf)) {
            throw 'Uploaded static site is missing index.html.'
        }
        Set-WebConfigurationProperty -PSPath 'MACHINE/WEBROOT/APPHOST' -Filter $Filter -Name physicalPath -Value $ReleasePath -ErrorAction Stop | Out-Null
    } -ArgumentList $releasePath, $applicationFilter
    $promoted = $true

    $response = Invoke-Command -Session $session -ScriptBlock {
        param($SiteUrl)
        $page = Invoke-WebRequest -Uri $SiteUrl -UseBasicParsing -TimeoutSec 20 -ErrorAction Stop
        [pscustomobject]@{
            StatusCode = [int]$page.StatusCode
            Title = [regex]::Match($page.Content, '<title>(.*?)</title>', 'IgnoreCase,Singleline').Groups[1].Value
        }
    } -ArgumentList $siteUrl
    if ($response.StatusCode -ne 200) {
        throw "Post-deployment HTTP check returned $($response.StatusCode)."
    }

    $deployed = $true
    Write-Host "Deployed $($sourceFiles.Count) files ($sourceBytes bytes) to http://192.168.1.5:8086/docs/."
    Write-Host "Verified page title: $($response.Title)"
}
catch {
    if ($null -ne $session -and $lockHeld) {
        try {
            Invoke-Command -Session $session -ScriptBlock {
                param($ReleasePath, $PreviousPath, $LockPath, $Filter)

                $current = Get-WebConfigurationProperty -PSPath 'MACHINE/WEBROOT/APPHOST' -Filter $Filter -Name physicalPath -ErrorAction Stop
                $currentPath = [string]$current.Value
                if ($currentPath -eq $ReleasePath) {
                    Set-WebConfigurationProperty -PSPath 'MACHINE/WEBROOT/APPHOST' -Filter $Filter -Name physicalPath -Value $PreviousPath -ErrorAction Stop | Out-Null
                }
                elseif ($currentPath -ne $PreviousPath) {
                    throw "IIS path changed unexpectedly to '$currentPath'; leaving the lock for manual recovery."
                }
                if (Test-Path -LiteralPath $ReleasePath) {
                    Remove-Item -LiteralPath $ReleasePath -Recurse -Force -ErrorAction Stop
                }
                Remove-Item -LiteralPath $LockPath -Force -ErrorAction Stop
            } -ArgumentList $releasePath, $previousPath, $lockPath, $applicationFilter
        }
        catch {
            Write-Warning "Deployment rollback or cleanup failed; inspect IIS path, $releasePath, and $lockPath on $computerName."
        }
    }
    throw
}
finally {
    if ($null -ne $session) {
        if ($deployed -and $lockHeld) {
            try {
                Invoke-Command -Session $session -ScriptBlock {
                    param($ReleaseRoot, $ReleasePath, $PreviousPath, $LockPath)

                    $previousFullPath = [System.IO.Path]::GetFullPath($PreviousPath).TrimEnd('\')
                    $releaseRootFullPath = [System.IO.Path]::GetFullPath($ReleaseRoot).TrimEnd('\')
                    $isManagedRelease = $previousFullPath.StartsWith(
                        $releaseRootFullPath + '\',
                        [System.StringComparison]::OrdinalIgnoreCase
                    )
                    $isInitialDeploymentPath = $previousFullPath -eq 'C:\inetpub\wwwroot\docs'
                    try {
                        if (($isManagedRelease -or $isInitialDeploymentPath) -and
                            $previousFullPath -ne [System.IO.Path]::GetFullPath($ReleasePath).TrimEnd('\') -and
                            (Test-Path -LiteralPath $PreviousPath)) {
                            Remove-Item -LiteralPath $PreviousPath -Recurse -Force -ErrorAction Stop
                        }
                    }
                    finally {
                        Remove-Item -LiteralPath $LockPath -Force -ErrorAction SilentlyContinue
                    }
                } -ArgumentList $releaseRoot, $releasePath, $previousPath, $lockPath
            }
            catch {
                Write-Warning "Site is live, but deployment cleanup failed; inspect the previous path and $lockPath on $computerName."
            }
        }
        Remove-PSSession -Session $session -ErrorAction SilentlyContinue
    }
}

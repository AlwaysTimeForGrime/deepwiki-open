[CmdletBinding()]
param(
    [switch]$StoreCredential,
    [switch]$PromptForCredential,
    [switch]$DeleteCredential,
    [string]$CredentialTarget = 'DeepwikiOpen/AzureDevOps/DefaultCollection',
    [string]$Domains = 'core,test-plans',
    [string]$ProfileName = 'ado-mcp-profile'
)

$ErrorActionPreference = 'Stop'
$collectionUrl = 'https://192.168.1.5:8445/DefaultCollection'

if ($PromptForCredential -and -not $StoreCredential) {
    throw '-PromptForCredential requires -StoreCredential.'
}
if ($DeleteCredential -and ($StoreCredential -or $PromptForCredential)) {
    throw '-DeleteCredential cannot be combined with credential storage.'
}

$nativeSource = @'
using System;
using System.Runtime.InteropServices;

public static class AdoDevOpsCredentialNative
{
    [StructLayout(LayoutKind.Sequential, CharSet = CharSet.Unicode)]
    public struct CREDENTIAL
    {
        public UInt32 Flags;
        public UInt32 Type;
        [MarshalAs(UnmanagedType.LPWStr)] public String TargetName;
        [MarshalAs(UnmanagedType.LPWStr)] public String Comment;
        public Int64 LastWritten;
        public UInt32 CredentialBlobSize;
        public IntPtr CredentialBlob;
        public UInt32 Persist;
        public UInt32 AttributeCount;
        public IntPtr Attributes;
        [MarshalAs(UnmanagedType.LPWStr)] public String TargetAlias;
        [MarshalAs(UnmanagedType.LPWStr)] public String UserName;
    }

    [DllImport("advapi32.dll", EntryPoint = "CredReadW", CharSet = CharSet.Unicode, SetLastError = true)]
    public static extern bool CredRead(String target, UInt32 type, UInt32 flags, out IntPtr credential);

    [DllImport("advapi32.dll", EntryPoint = "CredWriteW", CharSet = CharSet.Unicode, SetLastError = true)]
    public static extern bool CredWrite(ref CREDENTIAL credential, UInt32 flags);

    [DllImport("advapi32.dll", EntryPoint = "CredDeleteW", CharSet = CharSet.Unicode, SetLastError = true)]
    public static extern bool CredDelete(String target, UInt32 type, UInt32 flags);

    [DllImport("advapi32.dll", EntryPoint = "CredFree", SetLastError = true)]
    public static extern void CredFree(IntPtr credential);
}
'@
Add-Type -TypeDefinition $nativeSource -ErrorAction Stop | Out-Null

if ($DeleteCredential) {
    if (-not [AdoDevOpsCredentialNative]::CredDelete($credentialTarget, 1, 0)) {
        $win32Error = [Runtime.InteropServices.Marshal]::GetLastWin32Error()
        if ($win32Error -ne 1168) {
            throw "Windows Credential Manager delete failed (Win32 $win32Error)."
        }
    }
    Write-Output 'Local Azure DevOps credential removed. Revoke the PAT in Azure DevOps separately.'
    exit 0
}

if ($StoreCredential) {
    if ($PromptForCredential) {
        $securePat = Read-Host -Prompt 'Azure DevOps PAT' -AsSecureString
        $securePointer = [Runtime.InteropServices.Marshal]::SecureStringToBSTR($securePat)
        try {
            $pat = [Runtime.InteropServices.Marshal]::PtrToStringBSTR($securePointer)
        }
        finally {
            [Runtime.InteropServices.Marshal]::ZeroFreeBSTR($securePointer)
        }
    }
    else {
        $pat = [Console]::In.ReadToEnd().TrimEnd([char[]]@([char]13, [char]10))
    }

    if ([string]::IsNullOrWhiteSpace($pat)) {
        throw 'No PAT was supplied.'
    }

    $credentialBytes = [Text.Encoding]::Unicode.GetBytes($pat)
    $credentialBlob = [IntPtr]::Zero
    try {
        $credentialBlob = [Runtime.InteropServices.Marshal]::AllocHGlobal($credentialBytes.Length)
        [Runtime.InteropServices.Marshal]::Copy($credentialBytes, 0, $credentialBlob, $credentialBytes.Length)

        $credential = [AdoDevOpsCredentialNative+CREDENTIAL]::new()
        $credential.Type = 1
        $credential.TargetName = $credentialTarget
        $credential.UserName = 'AZURE_DEVOPS_PAT'
        $credential.CredentialBlobSize = [UInt32]$credentialBytes.Length
        $credential.CredentialBlob = $credentialBlob
        $credential.Persist = 2

        if (-not [AdoDevOpsCredentialNative]::CredWrite([ref]$credential, 0)) {
            $win32Error = [Runtime.InteropServices.Marshal]::GetLastWin32Error()
            throw "Windows Credential Manager write failed (Win32 $win32Error)."
        }
    }
    finally {
        if ($credentialBlob -ne [IntPtr]::Zero) {
            $zeroBytes = [byte[]]::new($credentialBytes.Length)
            [Runtime.InteropServices.Marshal]::Copy($zeroBytes, 0, $credentialBlob, $zeroBytes.Length)
            [Runtime.InteropServices.Marshal]::FreeHGlobal($credentialBlob)
        }
        [Array]::Clear($credentialBytes, 0, $credentialBytes.Length)
        $pat = $null
    }

    Write-Output 'Azure DevOps PAT stored in this Windows account Credential Manager; value withheld.'
    exit 0
}

$credentialPointer = [IntPtr]::Zero
if (-not [AdoDevOpsCredentialNative]::CredRead($credentialTarget, 1, 0, [ref]$credentialPointer)) {
    $win32Error = [Runtime.InteropServices.Marshal]::GetLastWin32Error()
    throw "Credential Manager entry is missing (Win32 $win32Error). Store a PAT with -StoreCredential -PromptForCredential."
}

try {
    $storedCredential = [Runtime.InteropServices.Marshal]::PtrToStructure(
        $credentialPointer,
        [type][AdoDevOpsCredentialNative+CREDENTIAL]
    )
    if ($storedCredential.CredentialBlobSize -lt 2 -or $storedCredential.CredentialBlobSize -gt 4096 -or ($storedCredential.CredentialBlobSize % 2) -ne 0) {
        throw 'Credential Manager PAT blob has an invalid size.'
    }
    $pat = [Runtime.InteropServices.Marshal]::PtrToStringUni(
        $storedCredential.CredentialBlob,
        [int]($storedCredential.CredentialBlobSize / 2)
    )
}
finally {
    [AdoDevOpsCredentialNative]::CredFree($credentialPointer)
}

if ([string]::IsNullOrWhiteSpace($pat)) {
    throw 'Credential Manager returned an empty PAT.'
}

$repositoryRoot = (Resolve-Path (Join-Path $PSScriptRoot '..')).Path
$serverEntry = Join-Path $repositoryRoot 'node_modules\@ninelives\azure-devops-mcp\dist\index.js'
$certificatePath = Join-Path $env:LOCALAPPDATA 'DeepwikiOpen\ado-server-192.168.1.5.pem'
if (-not (Test-Path -LiteralPath $serverEntry -PathType Leaf)) {
    throw 'Pinned MCP package is not installed. Run npm ci from the repository root.'
}
if (-not (Test-Path -LiteralPath $certificatePath -PathType Leaf)) {
    throw "Pinned TLS certificate is missing: $certificatePath"
}

$profilePath = Join-Path $env:LOCALAPPDATA "DeepwikiOpen\$ProfileName"
New-Item -ItemType Directory -Path $profilePath -Force | Out-Null
$env:USERPROFILE = $profilePath
$env:HOME = $profilePath
$cachePath = Join-Path $profilePath '.ado_orgs.cache'
$tenantCache = @{
    DefaultCollection = @{
        tenantId = '00000000-0000-0000-0000-000000000000'
        refreshedOn = [DateTimeOffset]::UtcNow.ToUnixTimeMilliseconds()
    }
} | ConvertTo-Json -Compress
[IO.File]::WriteAllText($cachePath, $tenantCache, [Text.UTF8Encoding]::new($false))

$env:NODE_EXTRA_CA_CERTS = $certificatePath
$env:AZURE_DEVOPS_PAT = $pat
$pat = $null
$nodePath = (Get-Command node -ErrorAction Stop).Source
try {
    $domainArgs = @($Domains -split ',' | ForEach-Object { $_.Trim() } | Where-Object { $_ })
    if ($domainArgs.Count -eq 0) {
        $domainArgs = @('core', 'test-plans')
    }
    $serverArguments = @($serverEntry, $collectionUrl, '-a', 'env', '-d') + $domainArgs
    & $nodePath @serverArguments
    $serverExitCode = $LASTEXITCODE
}
finally {
    Remove-Item Env:AZURE_DEVOPS_PAT -ErrorAction SilentlyContinue
}
exit $serverExitCode

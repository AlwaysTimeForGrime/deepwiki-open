#!/usr/bin/env pwsh
# Devin MCP caller — all calls with your DEVIN_API_KEY
#
# Usage examples:
#   ./scripts/devin-mcp-call.ps1 -Tool list_wiki_repos
#   ./scripts/devin-mcp-call.ps1 -Tool ask_wiki_question -Args "repoName=AlwaysTimeForGrime/deepwiki-open question=What is this repo?"
#   ./scripts/devin-mcp-call.ps1 -Tool read_wiki_structure -Args "repoName=microsoft/vscode"
#   ./scripts/devin-mcp-call.ps1 -Tool read_wiki_contents -Args "repoName=microsoft/vscode"
#   ./scripts/devin-mcp-call.ps1 -Tool generate_wiki -Args "repoName=AlwaysTimeForGrime/deepwiki-open"

param(
  [Parameter(Mandatory=$true)]
  [string]$Tool,

  [Parameter(Mandatory=$false)]
  [string]$Args = ""
)

$key = $env:DEVIN_API_KEY
if (-not $key) {
  Write-Error "DEVIN_API_KEY environment variable not set"
  exit 1
}

$headers = @{
  "Authorization"   = "Bearer $key"
  "X-Org-Id"        = "org-512f9d4410d84d27f9b1b57a0b83726a"
  "Content-Type"    = "application/json"
  "Accept"          = "application/json, text/event-stream"
}

# Build arguments object from simple string: "key1=value1 key2=value2"
# Values with spaces are supported: "question=What is this repo?"
# Split on spaces that precede a key= pattern
$toolArgs = @{}
if ($Args -match '\S') {
  foreach ($pair in $Args -split '\s+(?=\w+=)') {
    $eqIdx = $pair.IndexOf('=')
    if ($eqIdx -gt 0) {
      $key = $pair.Substring(0, $eqIdx)
      $val = $pair.Substring($eqIdx + 1)
      $toolArgs[$key] = $val
    }
  }
}

$body = @{
  jsonrpc = "2.0"
  id      = 1
  method  = "tools/call"
  params  = @{
    name      = $Tool
    arguments = $toolArgs
  }
} | ConvertTo-Json -Depth 3

Invoke-RestMethod -Uri "https://mcp.devin.ai/mcp" -Method POST -Headers $headers -Body $body

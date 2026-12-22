#Requires -Version 7.0
# 本脚本是含中文字符串的无 BOM UTF-8 文件：Windows PowerShell 5.1 按 ANSI 读取会解析失败，请用 PowerShell 7（pwsh）运行。
[CmdletBinding()]
param(
  [Parameter(Mandatory = $true)][string]$BaseUrl,
  [Parameter(Mandatory = $true)][ValidatePattern('^tv2qa-[0-9]{8}-[A-Za-z0-9-]{6,36}$')][string]$QaSession,
  [Parameter(Mandatory = $true)][ValidatePattern('^[A-Za-z0-9_-]{1,128}$')][string]$TripId,
  [Parameter(Mandatory = $true)][ValidatePattern('^[A-Za-z0-9_-]{1,128}$')][string]$WebBuildId,
  [Parameter(Mandatory = $true)][ValidatePattern('^sha256:[a-f0-9]{64}$')][string]$ApiImageDigest,
  [Parameter(Mandatory = $true)][switch]$ConfirmSyntheticData,
  [Parameter(Mandatory = $true)][switch]$ConfirmNoBillingModel
)
$ErrorActionPreference = 'Stop'
$uri = [Uri]::new($BaseUrl)
$loopback = $uri.Host -eq 'localhost' -or $uri.Host -eq '::1' -or $uri.Host -match '^127(?:\.\d{1,3}){3}$'
if ($uri.Scheme -ne 'http' -or -not $loopback -or $uri.UserInfo -or $uri.AbsolutePath -ne '/') {
  throw 'BaseUrl 必须是无凭据的 HTTP loopback origin（127/8、::1 或 localhost）。'
}
if (-not $ConfirmSyntheticData) { throw '未确认隔离合成 owner/Trip；停止。' }
if (-not $ConfirmNoBillingModel) { throw '未确认候选后端使用无账单模型；停止。' }

$frontend = Split-Path -Parent $PSScriptRoot
$playwrightPackage = Join-Path $frontend 'node_modules\playwright'
if (-not (Test-Path -LiteralPath $playwrightPackage)) {
  throw '候选 frontend 没有已安装的本地 playwright 包；按限制不安装依赖，浏览器未启动。'
}
$node = Get-Command node -ErrorAction SilentlyContinue
if (-not $node) { throw '当前 PATH 找不到 node；未启动任何服务。' }

$stamp = Get-Date -Format 'yyyyMMdd-HHmmss'
$outputDir = "D:\tmp\travel-p6-draft-workbench-$QaSession-$stamp"
if (Test-Path -LiteralPath $outputDir) { throw "拒绝覆盖已有证据目录：$outputDir" }
New-Item -ItemType Directory -Path $outputDir | Out-Null

$username = Read-Host '输入本次隔离 QA owner 账号（仅进程内使用）'
if ([string]::IsNullOrWhiteSpace($username)) { throw 'owner 账号为空。' }
$securePassword = Read-Host '输入本次临时 QA 密码（SecureString，不写入文件）' -AsSecureString
$passwordPtr = [IntPtr]::Zero
try {
  $passwordPtr = [Runtime.InteropServices.Marshal]::SecureStringToBSTR($securePassword)
  $plainPassword = [Runtime.InteropServices.Marshal]::PtrToStringBSTR($passwordPtr)
  $env:TRAVEL_QA_BASE_URL = $uri.GetLeftPart([UriPartial]::Authority)
  $env:TRAVEL_QA_SESSION = $QaSession
  $env:TRAVEL_QA_TRIP_ID = $TripId
  $env:TRAVEL_QA_WEB_BUILD_ID = $WebBuildId
  $env:TRAVEL_QA_API_IMAGE_DIGEST = $ApiImageDigest
  $env:TRAVEL_QA_OWNER_USERNAME = $username
  $env:TRAVEL_QA_OWNER_PASSWORD = $plainPassword
  $env:TRAVEL_QA_SYNTHETIC_DATA_ACK = 'YES'
  $env:TRAVEL_QA_NO_BILLING_MODEL_ACK = 'YES'
  $env:TRAVEL_QA_OUTPUT_DIR = $outputDir
  Push-Location $frontend
  try {
    & $node.Source '.\e2e\travel-v2-draft-workbench.mjs'
    $exitCode = $LASTEXITCODE
  } finally {
    Pop-Location
  }
} finally {
  $env:TRAVEL_QA_OWNER_USERNAME = $null
  $env:TRAVEL_QA_OWNER_PASSWORD = $null
  $env:TRAVEL_QA_SYNTHETIC_DATA_ACK = $null
  $env:TRAVEL_QA_NO_BILLING_MODEL_ACK = $null
  $env:TRAVEL_QA_BASE_URL = $null
  $env:TRAVEL_QA_SESSION = $null
  $env:TRAVEL_QA_TRIP_ID = $null
  $env:TRAVEL_QA_WEB_BUILD_ID = $null
  $env:TRAVEL_QA_API_IMAGE_DIGEST = $null
  $env:TRAVEL_QA_OUTPUT_DIR = $null
  if ($passwordPtr -ne [IntPtr]::Zero) {
    [Runtime.InteropServices.Marshal]::ZeroFreeBSTR($passwordPtr)
  }
  $plainPassword = $null
  if ($securePassword) { $securePassword.Dispose() }
}
if ($exitCode -ne 0) { exit $exitCode }
Write-Output "浏览器批次执行完成；整体状态仍须按证据中的数据库/Trace 项判定。证据目录：$outputDir"

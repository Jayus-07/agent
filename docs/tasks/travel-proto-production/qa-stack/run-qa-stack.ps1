#Requires -Version 7.0
# 本脚本是含中文字符串的无 BOM UTF-8 文件：Windows PowerShell 5.1 按 ANSI 读取会解析失败，请用 PowerShell 7（pwsh）运行。
[CmdletBinding()]
param(
  [Parameter(Mandatory = $true)][ValidateSet('up', 'down', 'status', 'start-frontend')][string]$Action,
  # start-frontend 使用：仓库外的候选前端生产构建目录（须含 .next\BUILD_ID）。
  [string]$FrontendDir = ''
)
$ErrorActionPreference = 'Stop'
$qaDir = $PSScriptRoot
$composeFile = Join-Path $qaDir 'docker-compose.yml'

if ($Action -eq 'status') {
  docker compose -p tv2-p6-qa -f $composeFile ps
  exit $LASTEXITCODE
}

if ($Action -eq 'down') {
  docker compose -p tv2-p6-qa -f $composeFile down --remove-orphans
  exit $LASTEXITCODE
}

if ($Action -eq 'start-frontend') {
  if (-not $FrontendDir) { throw 'start-frontend 需要用 -FrontendDir 指定候选前端生产构建目录。' }
  if (-not (Test-Path (Join-Path $FrontendDir '.next\BUILD_ID'))) { throw "缺少前端构建：$FrontendDir\.next\BUILD_ID" }
  $env:API_URL = 'http://127.0.0.1:29080'
  $env:NODE_ENV = 'production'
  Push-Location $FrontendDir
  try {
    node '.\node_modules\next\dist\bin\next' start -H 127.0.0.1 -p 23100
  } finally {
    Pop-Location
  }
  exit 0
}

# up: 仅在 eval-acc-b1 已停、且无其他非基线容器时执行
$evalRunning = docker ps -q --filter 'label=com.docker.compose.project=eval-acc-b1'
if ($evalRunning) {
  throw 'REFUSE: eval-acc-b1 仍在运行，请先获准执行 docker compose -p eval-acc-b1 stop（不删卷）。'
}
$rng = [System.Security.Cryptography.RandomNumberGenerator]::Create()
$bytes = New-Object byte[] 24
$rng.GetBytes($bytes); $env:TV2QA_PGPASSWORD = [Convert]::ToBase64String($bytes)
$rng.GetBytes($bytes); $env:TV2QA_API_KEY = [Convert]::ToBase64String($bytes)
$rng.GetBytes($bytes); $env:TV2QA_JWT_SECRET = [Convert]::ToBase64String($bytes)
$rng.GetBytes($bytes); $env:TV2QA_GATEWAY_TRUST_SECRET = [Convert]::ToBase64String($bytes)
try {
  docker compose -p tv2-p6-qa -f $composeFile up -d
  exit $LASTEXITCODE
} finally {
  $env:TV2QA_PGPASSWORD = $null
  $env:TV2QA_API_KEY = $null
  $env:TV2QA_JWT_SECRET = $null
  $env:TV2QA_GATEWAY_TRUST_SECRET = $null
}

param([string]$BuildId)
$ErrorActionPreference='Stop'
if($BuildId -notmatch '^[\w-]{15,40}$' -or !$env:QA_BROWSER_SEED){throw 'Build ID and synthetic password required'}
$before=@(docker ps --format '{{.ID}} {{.Names}}' | Sort-Object)
if($before.Count -ne 13 -or @(docker ps -a --filter 'name=agent-eval-midcancel-' --format '{{.Names}}').Count -or @(docker network ls --filter 'name=agent-eval-midcancel-' --format '{{.Name}}').Count){throw 'Docker slot not free'}
$done=Join-Path $env:TEMP 'agent-eval-midcancel-browser-done-20261207.flag'
if(Test-Path $done){throw 'Prior done marker'}
$image='sha256:42c96595d47d4bf43275e22b4463ed9df61867bc4d30a30c737b55a8753cbf1e'
if((docker image inspect agent-eval-browser-qa:targets-dec07-v2 --format '{{.Id}}').Trim() -ne $image){throw 'Wrong base image'}
$source=Get-Content -Raw (Join-Path $env:TEMP 'agent-eval-local-browser-fixed-8b8903d.ps1')
$t=Get-Content -Raw (Join-Path $env:TEMP 'agent-eval-ui2-browser-local-20261207.ps1')
$source=$source.Replace('ghcr.io/jayus-07/agent@sha256:d152b09d1c7b21b16ff40b6418cb96c57f2abb973af97744e167d81da4779ed1',$image).Replace('agent-eval-dispatch-','agent-eval-midcancel-')
$t=$t.Replace('DNFKg68TRnVjoRcb1G-s5',$BuildId).Replace('agent-eval-ui2-browser-done-20261207.flag','agent-eval-midcancel-browser-done-20261207.flag')
function Replace-One([string]$text,[string]$pattern,[string]$replacement) {
  if([regex]::Matches($text,$pattern).Count -ne 1){throw "Launcher structure mismatch $pattern"}
  [regex]::Replace($text,$pattern,[System.Text.RegularExpressions.MatchEvaluator]{param($m) $replacement})
}
$t=Replace-One $t '(?m)^\$script=Get-Content -Raw .*agent-eval-local-browser-fixed-8b8903d\.ps1.*$' '$script=$source'
$source=Replace-One $source '(?m)^ \$a=docker run -d @base @envs --name "\$s-celery".*$' ' $a=New-MidOverlay @base @envs --name "$s-celery" -e QA_CASE_WAIT_SECONDS=190 $img python -m midrun_cancel_worker_probe worker'
$appLine='(?m)^ \$a=docker run -d @base @envs --name "\$s-app".*$'
if([regex]::Matches($t,$appLine).Count -ne 1){throw 'Missing approved app launch'}
$t=[regex]::Replace($t,$appLine,[System.Text.RegularExpressions.MatchEvaluator]{param($m) $m.Value.Replace('docker run -d','New-MidOverlay')})
$seedReplacement=@'
 $controller=New-MidOverlay @base @envs -e QA_BROWSER_SEED --name "$s-controller" $img python -m midrun_cancel_worker_probe browser
 docker logs -f $controller
 $result=docker inspect $controller -f '{{.State.ExitCode}}'
 if($LASTEXITCODE -or $result -ne '0'){throw 'Browser fixture verification failed'}
 docker rm $controller | Out-Null
'@
$t=$t.Replace(('(?=^ \$out=@'+[char]39+[char]39+')'),'(?=^ \$controller=)')
$source=Replace-One $source '(?ms)^ \$out=@''.*?(?=^ \$http=curl)' ($seedReplacement+[Environment]::NewLine)
function New-MidOverlay {
  $options=@($args)
  if(($options -join ' ') -match '--name [^ ]+-controller'){$options=@($options | Where-Object {$_ -ne '--rm'})}
  $id=docker create @options
  if($LASTEXITCODE -or $id -notmatch '^[0-9a-f]{64}$'){throw 'candidate overlay create failed'}
  try {
    foreach($p in @('backend/evaluation_v2/repositories/gates.py','backend/evaluation_v2/repositories/runs.py','backend/evaluation_v2/runner.py','backend/evaluation/managed_tasks.py','backend/evaluation/runners/rag.py','backend/app/api/routes/evaluation_subroutes/runs.py')){
      docker cp $p "${id}:/app/$p"; if($LASTEXITCODE){throw "copy $p"}
    }
    docker cp 'docs/tasks/eval-browser-qa/midrun_cancel_worker_probe.py' "${id}:/app/midrun_cancel_worker_probe.py"
    if($LASTEXITCODE){throw 'copy synthetic fixture'}
    docker start $id | Out-Null
    if($LASTEXITCODE){throw 'candidate start failed'}
    $id
  } catch {
    docker rm -f $id | Out-Null
    throw
  }
}
try {
  Write-Output "CANDIDATE frontend=$BuildId api_worker_base=$image midcancel_overlay"
  & ([scriptblock]::Create($t))
} finally {
  foreach($item in @(docker ps -a --filter 'name=agent-eval-midcancel-' --format '{{.ID}} {{.Names}}')){
    if($item -match '^([0-9a-f]{12}) (agent-eval-midcancel-[0-9a-f]{8}-controller)$'){docker rm -f $Matches[1] | Out-Null}
  }
  $after=@(docker ps --format '{{.ID}} {{.Names}}' | Sort-Object)
  if(@(docker ps -a --filter 'name=agent-eval-midcancel-' --format '{{.Names}}').Count -or @(docker network ls --filter 'name=agent-eval-midcancel-' --format '{{.Name}}').Count -or (Compare-Object $before $after)){throw 'Cleanup/baseline not verified'}
  Write-Output 'CLEANUP_VERIFIED owned=0 existing_13_unchanged=true'
}

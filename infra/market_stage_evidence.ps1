# Read-only market stage evidence, US and India servers (SELECTs only). Run in PowerShell on your PC:
#   powershell -ExecutionPolicy Bypass -File .\infra\market_stage_evidence.ps1   (from the repo folder)
# Reads apps/api/scripts/market_stage_evidence.py from the branch and runs it inside the US and the India API containers, prints both.
$ErrorActionPreference = "Stop"
$Instance = "i-077f31760dd0f9a4a"; $Region = "us-east-2"
$Branch = "claude/project-thread-n6ftgn"
cmd /c "git fetch -q origin $Branch 2>nul"  # stderr kept off PowerShell: leftover worktree warnings must not stop the run
if ($LASTEXITCODE -ne 0) { throw "git fetch origin $Branch failed" }
$Py = (git show "FETCH_HEAD:apps/api/scripts/market_stage_evidence.py") -join "`n"
if (-not $Py) { throw "could not read the evidence script from origin/$Branch" }
$b64 = [Convert]::ToBase64String([Text.Encoding]::UTF8.GetBytes($Py))
$shell = @"
echo $b64 | base64 -d > /tmp/mse.py
for M in US IN; do
  # The India API sets MARKET=IN; the US one leaves MARKET unset (US is the default). Workers are skipped by name.
  C=`$(for c in `$(docker ps --format '{{.Names}}' | grep -E -- '-api(-in)?-[0-9]+`$'); do m=`$(docker exec `$c printenv MARKET 2>/dev/null); [ "`$`{m:-US}" = "`$M" ] && echo `$c && break; done)
  echo; echo "########## MARKET `$M (container `$C) ##########"
  if [ -z "`$C" ]; then echo "no API container with MARKET=`$M"; continue; fi
  docker cp /tmp/mse.py `$C:/tmp/mse.py
  docker exec `$C sh -c 'PYTHONPATH=. python /tmp/mse.py; rm -f /tmp/mse.py'
done
rm -f /tmp/mse.py
"@
$shell = $shell -replace "`r", ""  # a Windows checkout has CRLF line ends; bash on the server rejects them
$params = @{ commands = @($shell); executionTimeout = @("600") } | ConvertTo-Json -Compress
$tmp = New-TemporaryFile; Set-Content -Path $tmp -Value $params -Encoding ascii
$id = aws ssm send-command --region $Region --instance-ids $Instance --document-name AWS-RunShellScript --parameters "file://$tmp" --query Command.CommandId --output text
Remove-Item $tmp
do { Start-Sleep -Seconds 10; $status = aws ssm get-command-invocation --region $Region --command-id $id --instance-id $Instance --query Status --output text 2>$null } while ($status -in @("Pending", "InProgress", "Delayed", $null))
"Status: $status"
aws ssm get-command-invocation --region $Region --command-id $id --instance-id $Instance --query StandardOutputContent --output text
aws ssm get-command-invocation --region $Region --command-id $id --instance-id $Instance --query StandardErrorContent --output text

<#
.SYNOPSIS
  Automated Single-VM AWS Mumbai (ap-south-1) Free-Tier UAT / Testing Deployment Script for KaryaHR.
#>
param(
    [string]$Region = "ap-south-1",
    [string]$InstanceType = "t3.small",
    [string]$DomainName = ":80"
)

$ErrorActionPreference = "Stop"

Write-Host "==> [1/6] Verifying AWS CLI credentials in region $Region..." -ForegroundColor Cyan
$callerJson = aws sts get-caller-identity --region $Region --output json
if ($LASTEXITCODE -ne 0) {
    throw "AWS CLI is not configured yet. Run 'aws configure' in PowerShell first."
}
$caller = $callerJson | ConvertFrom-Json
Write-Host "    Connected to AWS Account: $($caller.Account) ($($caller.Arn))" -ForegroundColor Green

$vpcId = (aws ec2 describe-vpcs --region $Region --filters "Name=isDefault,Values=true" --query "Vpcs[0].VpcId" --output text).Trim()
if (-not $vpcId -or $vpcId -eq "None") {
    aws ec2 create-default-vpc --region $Region | Out-Null
    $vpcId = (aws ec2 describe-vpcs --region $Region --filters "Name=isDefault,Values=true" --query "Vpcs[0].VpcId" --output text).Trim()
}

Write-Host "==> [2/6] Configuring Security Group (karyahr-uat-sg)..." -ForegroundColor Cyan
$sgId = (aws ec2 describe-security-groups --region $Region --filters "Name=group-name,Values=karyahr-uat-sg" "Name=vpc-id,Values=$vpcId" --query "SecurityGroups[0].GroupId" --output text).Trim()
if (-not $sgId -or $sgId -eq "None") {
    $sgId = (aws ec2 create-security-group --region $Region --group-name "karyahr-uat-sg" --description "KaryaHR UAT Testing Server (HTTP/HTTPS/SSH)" --vpc-id $vpcId --query "GroupId" --output text).Trim()
    $myIp = (Invoke-RestMethod -Uri "https://checkip.amazonaws.com").Trim()
    aws ec2 authorize-security-group-ingress --region $Region --group-id $sgId --protocol tcp --port 22 --cidr "$myIp/32" | Out-Null
    aws ec2 authorize-security-group-ingress --region $Region --group-id $sgId --protocol tcp --port 80 --cidr "0.0.0.0/0" | Out-Null
    aws ec2 authorize-security-group-ingress --region $Region --group-id $sgId --protocol tcp --port 443 --cidr "0.0.0.0/0" | Out-Null
}
Write-Host "    Security Group Ready: $sgId" -ForegroundColor Green

Write-Host "==> [3/6] Ensuring SSH Key Pair (karyahr-uat-mumbai)..." -ForegroundColor Cyan
$sshDir = Join-Path $HOME ".ssh"
if (-not (Test-Path $sshDir)) { New-Item -ItemType Directory -Path $sshDir | Out-Null }
$keyPath = Join-Path $sshDir "karyahr-uat-mumbai.pem"
$existingKey = (aws ec2 describe-key-pairs --region $Region --filters "Name=key-name,Values=karyahr-uat-mumbai" --query "KeyPairs[0].KeyName" --output text).Trim()
$pemValid = $false
if (Test-Path $keyPath) {
    $prev = $ErrorActionPreference
    $ErrorActionPreference = "Continue"
    $null = ssh-keygen -y -f $keyPath 2>$null
    if ($LASTEXITCODE -eq 0) { $pemValid = $true }
    $ErrorActionPreference = $prev
}
if (-not $existingKey -or $existingKey -eq "None" -or -not $pemValid) {
    if ($existingKey -eq "karyahr-uat-mumbai") {
        aws ec2 delete-key-pair --region $Region --key-name "karyahr-uat-mumbai" | Out-Null
    }
    if (Test-Path $keyPath) {
        icacls $keyPath /grant:r "$($env:USERNAME):F" | Out-Null
        Remove-Item $keyPath -Force
    }
    $kpObj = aws ec2 create-key-pair --region $Region --key-name "karyahr-uat-mumbai" --output json | ConvertFrom-Json
    $pemText = ($kpObj.KeyMaterial -replace "`r`n", "`n").Trim() + "`n"
    [System.IO.File]::WriteAllText($keyPath, $pemText, [System.Text.Encoding]::ASCII)
    icacls $keyPath /inheritance:r /grant:r "$($env:USERNAME):F" | Out-Null
    $null = ssh-keygen -y -f $keyPath
    if ($LASTEXITCODE -ne 0) {
        throw "Generated SSH PEM file failed ssh-keygen format verification."
    }
}

Write-Host "==> [4/6] Resolving Ubuntu 24.04 LTS AMI & Launching Free-Tier EC2 ($InstanceType)..." -ForegroundColor Cyan
$archParam = if ($InstanceType -like "t4g*") { "arm64" } else { "amd64" }
$amiId = (aws ssm get-parameter --region $Region --name "/aws/service/canonical/ubuntu/server/24.04/stable/current/$archParam/hvm/ebs-gp3/ami-id" --query "Parameter.Value" --output text).Trim()

$existingInst = (aws ec2 describe-instances --region $Region --filters "Name=tag:Name,Values=karyahr-uat-server" "Name=instance-state-name,Values=pending,running" --query "Reservations[0].Instances[0].InstanceId" --output text).Trim()
if (-not $existingInst -or $existingInst -eq "None") {
    $blockDevice = "DeviceName=/dev/sda1,Ebs={VolumeSize=25,VolumeType=gp3,Encrypted=true}"
    $prevP = $ErrorActionPreference
    $ErrorActionPreference = "Continue"
    $null = aws iam get-instance-profile --instance-profile-name "karyahr-uat-ec2-ssm-profile" 2>$null
    $hasSsmProfile = ($LASTEXITCODE -eq 0)
    $ErrorActionPreference = $prevP
    $profileArgs = if ($hasSsmProfile) { @("--iam-instance-profile", "Name=karyahr-uat-ec2-ssm-profile") } else { @() }
    $runOut = aws ec2 run-instances `
        --region $Region `
        --image-id $amiId `
        --instance-type $InstanceType `
        --key-name "karyahr-uat-mumbai" `
        --security-group-ids $sgId `
        --block-device-mappings $blockDevice `
        @profileArgs `
        --tag-specifications "ResourceType=instance,Tags=[{Key=Name,Value=karyahr-uat-server},{Key=Environment,Value=uat}]" `
        --query "Instances[0].InstanceId" `
        --output text
    if ($LASTEXITCODE -ne 0 -or -not $runOut) {
        throw "Failed to launch EC2 instance."
    }
    $existingInst = $runOut.Trim()
}
Write-Host "    Waiting for EC2 instance $existingInst to enter running state..." -ForegroundColor Yellow
aws ec2 wait instance-running --region $Region --instance-ids $existingInst
$publicIp = (aws ec2 describe-instances --region $Region --instance-ids $existingInst --query "Reservations[0].Instances[0].PublicIpAddress" --output text).Trim()
Write-Host "    EC2 Instance Running at Public IP: $publicIp" -ForegroundColor Green

Write-Host "==> [5/6] Waiting for SSH readiness & Uploading KaryaHR Workspace..." -ForegroundColor Cyan
$repoRoot = (Resolve-Path (Join-Path $PSScriptRoot "..\..")).Path
$bundleTar = Join-Path $env:TEMP "karyahr_uat_bundle.tar.gz"
if (Test-Path $bundleTar) { Remove-Item $bundleTar -Force }

$prevEap = $ErrorActionPreference
$ErrorActionPreference = "Continue"

tar -czf $bundleTar --exclude=".venv" --exclude="node_modules" --exclude=".next" --exclude=".pytest_cache" --exclude=".mypy_cache" --exclude="__pycache__" -C $repoRoot .
if ($LASTEXITCODE -ne 0) {
    throw "Failed to create deployment tarball."
}

$sshReady = $false
for ($i = 1; $i -le 18; $i++) {
    $null = ssh -i $keyPath -o StrictHostKeyChecking=accept-new -o LogLevel=ERROR -o ConnectTimeout=5 "ubuntu@$publicIp" "echo ready"
    if ($LASTEXITCODE -eq 0) {
        $sshReady = $true
        break
    }
    Start-Sleep -Seconds 5
}
if (-not $sshReady) {
    throw "SSH did not become ready on $publicIp within 90 seconds."
}

scp -i $keyPath -o StrictHostKeyChecking=accept-new -o LogLevel=ERROR $bundleTar "ubuntu@${publicIp}:/tmp/karyahr_uat_bundle.tar.gz"
if ($LASTEXITCODE -ne 0) {
    throw "Failed to upload workspace bundle via SCP."
}

Write-Host "==> [6/6] Configuring 2GB Swap, Docker, Secrets, 89-Table Migration & Demo Seed..." -ForegroundColor Cyan
$cookieSecureVal = if ($DomainName -eq ":80") { "false" } else { "true" }
$remoteBootstrap = @"
set -euo pipefail
if [ ! -f /swapfile ]; then
  sudo fallocate -l 2G /swapfile
  sudo chmod 600 /swapfile
  sudo mkswap /swapfile
  sudo swapon /swapfile
  echo '/swapfile none swap sw 0 0' | sudo tee -a /etc/fstab >/dev/null
fi
if ! command -v docker >/dev/null 2>&1; then
  sudo apt-get update -y
  sudo apt-get install -y ca-certificates curl openssl
  curl -fsSL https://get.docker.com | sudo sh
  sudo usermod -aG docker ubuntu
fi
sudo mkdir -p /opt/karyahr
sudo chown -R ubuntu:ubuntu /opt/karyahr
tar -xzf /tmp/karyahr_uat_bundle.tar.gz -C /opt/karyahr
sed -i 's/\r$//' /opt/karyahr/infra/docker/init-db.sql
sed -i 's/\r$//' /opt/karyahr/infra/docker/Caddyfile.uat
cd /opt/karyahr

if [ ! -f .env.uat ]; then
  echo "Missing /opt/karyahr/.env.uat. Provision required secrets before deploy."
  exit 1
fi
require_secret() {
  key="`$1"
  if ! grep -q "^`${key}=." .env.uat; then
    echo "Missing required secret key `${key} in .env.uat"
    exit 1
  fi
}
require_secret JWT_SECRET_KEY
require_secret ENVELOPE_ENCRYPTION_KEY
require_secret APP_DB_PASSWORD
require_secret MIGRATOR_DB_PASSWORD
require_secret REDIS_PASSWORD
require_secret UAT_DEMO_CREDENTIAL
require_secret UAT_DEMO_MFA_SECRET
grep -q '^COOKIE_SECURE=' .env.uat || echo 'COOKIE_SECURE=true' >> .env.uat

sudo docker compose -f docker-compose.uat.yml --env-file .env.uat up -d --build
for i in `$(seq 1 30); do
  if curl -fsS http://127.0.0.1/health >/dev/null 2>&1; then
    break
  fi
  sleep 2
done
curl -fsS http://127.0.0.1/health >/dev/null
echo "UAT deploy finished. Secret values were not printed."
"@

$lfScriptPath = Join-Path $env:TEMP "karyahr_remote_bootstrap.sh"
$utf8NoBom = New-Object System.Text.UTF8Encoding($false)
[System.IO.File]::WriteAllText($lfScriptPath, ($remoteBootstrap -replace "`r`n", "`n"), $utf8NoBom)
scp -i $keyPath -o StrictHostKeyChecking=accept-new -o LogLevel=ERROR $lfScriptPath "ubuntu@${publicIp}:/tmp/karyahr_remote_bootstrap.sh"
if ($LASTEXITCODE -ne 0) {
    throw "Failed to upload bootstrap script via SCP."
}
$seedOut = ssh -i $keyPath -o StrictHostKeyChecking=accept-new -o LogLevel=ERROR "ubuntu@$publicIp" "bash /tmp/karyahr_remote_bootstrap.sh"
if ($LASTEXITCODE -ne 0) {
    throw "Remote Docker build/deployment failed on $publicIp."
}
$ErrorActionPreference = $prevEap

$urlDisplay = if ($DomainName -eq ":80") { "http://$publicIp" } else { "https://$DomainName" }

Write-Host ""
Write-Host "=================================================================" -ForegroundColor Green
Write-Host " KaryaHR UAT Testing Environment Live in AWS Mumbai (ap-south-1)!" -ForegroundColor Green
Write-Host "=================================================================" -ForegroundColor Green
Write-Host " Web Application URL : $urlDisplay"
Write-Host " OpenAPI Swagger Docs: $urlDisplay/docs"
Write-Host " Workspace Slug      : acme-india"
Write-Host " Demo Accounts       : hr@acmeindia.in | manager@acmeindia.in | employee@acmeindia.in"
Write-Host " MFA-Enforced Roles  : owner@acmeindia.in | admin@acmeindia.in | payroll@acmeindia.in"
Write-Host " Generated Credential: $($seedOut | Select-Object -Last 1)"
Write-Host "=================================================================" -ForegroundColor Green

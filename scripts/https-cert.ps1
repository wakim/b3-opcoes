# ADR-074 — certificado TLS do app (uvicorn --ssl-*).
#
# Emite/renova o certificado de `B3_TLS_DOMAIN` (nome da tailnet) com
# `tailscale cert` e grava em `certs/<domínio>.crt|.key`, que o compose monta
# em /certs (somente leitura). O uvicorn lê o arquivo no start: renovar sem
# reiniciar o container não troca o certificado em memória.
#
# O certificado da tailnet vale 90 dias. Sem renovação o PWA/MCP passam a
# recusar a conexão — por isso este script é a única forma de emitir (nada de
# abrir navegador nem colar certificado à mão).
#
# Uso:
#   pwsh scripts/https-cert.ps1              # emite se faltar < 21 dias
#   pwsh scripts/https-cert.ps1 -Force       # emite sempre
#   pwsh scripts/https-cert.ps1 -NoRestart   # não reinicia o app
#   pwsh scripts/https-cert.ps1 -Status      # só mostra validade e sai
#
# Agendamento (renovação automática, 1x/dia):
#   schtasks /Create /TN "b3o-cert" /SC DAILY /ST 09:00 /F `
#     /TR "pwsh -NoProfile -File <repo>\scripts\https-cert.ps1"

[CmdletBinding()]
param(
    [string] $Domain = $env:B3_TLS_DOMAIN,
    [switch] $Force,
    [switch] $NoRestart,
    [switch] $Status,
    [int]    $RenewDays = 21
)

$ErrorActionPreference = 'Stop'

$repoRoot = Split-Path -Parent $PSScriptRoot
$certDir  = Join-Path $repoRoot 'certs'

function Read-EnvValue {
    param([string] $Name)
    $envFile = Join-Path $repoRoot '.env'
    if (-not (Test-Path $envFile)) { return $null }
    foreach ($line in Get-Content $envFile) {
        if ($line -match "^\s*$([regex]::Escape($Name))\s*=\s*(.+?)\s*$") { return $Matches[1] }
    }
    return $null
}

function Get-CertInfo {
    param([string] $Path)
    if (-not (Test-Path $Path)) { return $null }
    $cert = [System.Security.Cryptography.X509Certificates.X509Certificate2]::new($Path)
    try {
        return [pscustomobject]@{
            Subject   = $cert.Subject
            NotAfter  = $cert.NotAfter.ToUniversalTime()
            DaysLeft  = [math]::Floor(($cert.NotAfter.ToUniversalTime() - [datetime]::UtcNow).TotalDays)
            Thumbprint = $cert.Thumbprint
        }
    } finally {
        $cert.Dispose()
    }
}

function Assert-Ready {
    param([string] $Path)
    foreach ($name in @("$Path.crt", "$Path.key")) {
        if (-not (Test-Path $name)) { throw "certificado incompleto: falta $name" }
        if ((Get-Item $name).Length -eq 0) { throw "certificado vazio: $name" }
    }
    # a chave tem que casar com o certificado, senão o uvicorn só falha no start
    $pubFromCert = [System.Security.Cryptography.X509Certificates.X509Certificate2]::new("$Path.crt").PublicKey.Oid.Value
    $pem = Get-Content "$Path.key" -Raw
    if ($pem -notmatch 'BEGIN (EC |RSA )?PRIVATE KEY') { throw "chave privada não parece PEM: $Path.key" }
    if (-not $pubFromCert) { throw "certificado sem chave pública: $Path.crt" }
}

if (-not $Domain) { $Domain = Read-EnvValue 'B3_TLS_DOMAIN' }
if (-not $Domain) {
    throw "B3_TLS_DOMAIN não definido. Informe no .env (ex.: B3_TLS_DOMAIN=host.tailnet.ts.net) ou com -Domain."
}

$base = Join-Path $certDir $Domain
$crt  = "$base.crt"
$key  = "$base.key"

$info = Get-CertInfo $crt
if ($Status) {
    if (-not $info) {
        Write-Host "sem certificado em $crt"
        exit 3
    }
    Write-Host "domínio   $Domain"
    Write-Host "arquivo   $crt"
    Write-Host "assunto   $($info.Subject)"
    Write-Host "expira    $($info.NotAfter.ToString('yyyy-MM-dd HH:mm:ssZ')) (UTC)"
    Write-Host "restam    $($info.DaysLeft) dias"
    if ($info.DaysLeft -lt 0) { exit 3 }
    if ($info.DaysLeft -lt $RenewDays) { exit 2 }
    exit 0
}

if ($info -and $info.DaysLeft -ge $RenewDays -and -not $Force) {
    Write-Host "certificado válido por mais $($info.DaysLeft) dias (limiar $RenewDays): nada a fazer"
    Write-Host "  $crt"
    Write-Host "  expira $($info.NotAfter.ToString('yyyy-MM-dd HH:mm:ssZ')) (UTC)"
    exit 0
}

if (-not (Get-Command tailscale -ErrorAction SilentlyContinue)) {
    throw "tailscale não está no PATH: o certificado do nome da tailnet só pode ser emitido por ele"
}

New-Item -ItemType Directory -Force -Path $certDir | Out-Null

Write-Host "emitindo certificado para $Domain ..."
# --min-validity é duração Go (h/m/s), não dias: 21 dias = 504h
$minValidity = "$($RenewDays * 24)h"
& tailscale cert --min-validity $minValidity --cert-file $crt --key-file $key $Domain
if ($LASTEXITCODE -ne 0) {
    throw "tailscale cert falhou (exit $LASTEXITCODE): confira 'tailscale status' e se HTTPS está ligado na tailnet."
}

Assert-Ready $base

$new = Get-CertInfo $crt
Write-Host "ok: $($new.Subject)"
Write-Host "    expira $($new.NotAfter.ToString('yyyy-MM-dd HH:mm:ssZ')) (UTC) — $($new.DaysLeft) dias"
Write-Host "    $crt"

if (-not $NoRestart) {
    # o uvicorn carrega o certificado no start; sem reiniciar, o processo segue
    # com o certificado antigo até o próximo restart
    Push-Location $repoRoot
    try {
        & podman compose restart app 2>&1 | Out-Host
        if ($LASTEXITCODE -ne 0) {
            throw "certificado emitido, mas `podman compose restart app` falhou (exit $LASTEXITCODE): reinicie a app à mão"
        }
    } finally {
        Pop-Location
    }
}

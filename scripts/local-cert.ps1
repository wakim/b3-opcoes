# ADR-075 — certificado TLS local para `localhost` (sem Tailscale).
#
# Emite uma CA local (autoassinada) e um certificado de servidor com SAN cobrindo
# `localhost`, `127.0.0.1`, `::1`, `app`, `host.containers.internal` e
# `host.docker.internal` (mais `B3_TLS_DOMAIN`, se definido). A CA é instalada no
# store do usuário (ou `Cert:\LocalMachine\Root` com -Machine) para que curl,
# Edge/Chrome e clientes MCP na interface confiem na URL sem --insecure.
#
# Arquivos gravados em certs/ (bind read-only em /certs dentro dos containers):
#   <CertName>.crt   folha + CA (cadeia completa para o uvicorn)
#   <CertName>.key   chave privada em PKCS#8 PEM
#   <CaName>.crt     CA sozinha (para instalar em outros clientes)
#   ca-bundle.pem    roots do Windows + CA local (SSL_CERT_FILE de clientes Python)
#
# Uso:
#   pwsh scripts/local-cert.ps1                  # emite se faltar < 30 dias
#   pwsh scripts/local-cert.ps1 -Force           # emite sempre
#   pwsh scripts/local-cert.ps1 -Status          # validade, SAN e confiança
#   pwsh scripts/local-cert.ps1 -NoTrust         # não instala a CA no store
#   pwsh scripts/local-cert.ps1 -NoRestart       # não reinicia a app
#
# O uvicorn lê o certificado no start: renovar sem reiniciar não troca o certificado
# em memória. Para voltar ao certificado da tailnet, remova B3_TLS_CERT do .env e
# reinicie a app (o certificado antigo continua em certs/).

[CmdletBinding()]
param(
    [string] $CertName,
    [string] $CaName,
    [string[]] $DnsName = @(),
    [switch] $Force,
    [switch] $Machine,
    [switch] $NoTrust,
    [switch] $NoRestart,
    [switch] $Status,
    [int] $RenewDays = 30,
    [int] $CaYears = 10,
    [int] $LeafYears = 2
)

$ErrorActionPreference = 'Stop'

$repoRoot = Split-Path -Parent $PSScriptRoot
$certDir = Join-Path $repoRoot 'certs'

function Read-EnvValue {
    param([string] $Name)
    $envFile = Join-Path $repoRoot '.env'
    if (-not (Test-Path $envFile)) { return $null }
    foreach ($line in Get-Content $envFile) {
        if ($line -match "^\s*$([regex]::Escape($Name))\s*=\s*(.+?)\s*$") { return $Matches[1] }
    }
    return $null
}

function Get-CertFromFile {
    param([string] $Path)
    if (-not (Test-Path $Path)) { return $null }
    return [System.Security.Cryptography.X509Certificates.X509Certificate2]::new($Path)
}

function Get-SanNames {
    param([System.Security.Cryptography.X509Certificates.X509Certificate2] $Cert)
    $ext = $Cert.Extensions | Where-Object { $_.Oid.Value -eq '2.5.29.17' } |
        Select-Object -First 1
    if (-not $ext) { return @() }
    $san = [System.Security.Cryptography.X509Certificates.X509SubjectAlternativeNameExtension] $ext
    $names = @($san.EnumerateDnsNames())
    foreach ($ip in $san.EnumerateIPAddresses()) { $names += $ip.ToString() }
    return $names
}

function Get-TrustStore {
    if ($Machine) { return 'Cert:\LocalMachine\Root' }
    return 'Cert:\CurrentUser\Root'
}

function Assert-CaTrusted {
    param([System.Security.Cryptography.X509Certificates.X509Certificate2] $Ca)
    $store = Get-TrustStore
    return [bool] (Get-ChildItem $store -ErrorAction SilentlyContinue |
        Where-Object { $_.Thumbprint -eq $Ca.Thumbprint } | Select-Object -First 1)
}

function Assert-Ready {
    param([string] $Base)
    foreach ($name in @("$Base.crt", "$Base.key")) {
        if (-not (Test-Path $name)) { throw "certificado incompleto: falta $name" }
        if ((Get-Item $name).Length -eq 0) { throw "certificado vazio: $name" }
    }
    $leaf = Get-CertFromFile "$Base.crt"
    $pem = Get-Content "$Base.key" -Raw
    if ($pem -notmatch 'BEGIN (RSA )?PRIVATE KEY') { throw "chave privada não parece PEM: $Base.key" }
    if (-not $leaf.PublicKey.Oid.Value) { throw "certificado sem chave pública: $Base.crt" }
}

function Write-Pem {
    param([string] $Path, [string] $Content)
    # PEM é ASCII; Set-Content evita BOM (o uvicorn/openssl não aceitam BOM).
    [System.IO.File]::WriteAllText($Path, $Content, [System.Text.UTF8Encoding]::new($false))
}

function Write-Bundle {
    param([string] $CaPem)
    $roots = @()
    foreach ($store in @('Cert:\CurrentUser\Root', 'Cert:\LocalMachine\Root')) {
        foreach ($cert in (Get-ChildItem $store -ErrorAction SilentlyContinue)) {
            try { $roots += $cert.ExportCertificatePem() } catch { }
        }
    }
    Write-Pem (Join-Path $certDir 'ca-bundle.pem') (($roots + $CaPem) -join '')
}

function New-LocalCertificate {
    param(
        [string] $Base,
        [string] $CaPath,
        [string[]] $Names,
        [string] $CaSubject,
        [string] $LeafSubject
    )

    $dn = [System.Security.Cryptography.X509Certificates.X500DistinguishedName]
    $ku = [System.Security.Cryptography.X509Certificates.X509KeyUsageFlags]
    $sha = [System.Security.Cryptography.HashAlgorithmName]::SHA256
    $pad = [System.Security.Cryptography.RSASignaturePadding]::Pkcs1
    $notBefore = [datetimeoffset]::UtcNow.AddDays(-1)

    $caKey = [System.Security.Cryptography.RSA]::Create(2048)
    $caReq = [System.Security.Cryptography.X509Certificates.CertificateRequest]::new(
        $dn::new($CaSubject), $caKey, $sha, $pad)
    $caReq.CertificateExtensions.Add(
        [System.Security.Cryptography.X509Certificates.X509BasicConstraintsExtension]::new($true, $false, 0, $true))
    $caReq.CertificateExtensions.Add(
        [System.Security.Cryptography.X509Certificates.X509KeyUsageExtension]::new(
            $ku::KeyCertSign -bor $ku::CrlSign, $true))
    $ca = $caReq.CreateSelfSigned($notBefore, [datetimeoffset]::UtcNow.AddYears($CaYears))

    $leafKey = [System.Security.Cryptography.RSA]::Create(2048)
    $leafReq = [System.Security.Cryptography.X509Certificates.CertificateRequest]::new(
        $dn::new($LeafSubject), $leafKey, $sha, $pad)
    $san = [System.Security.Cryptography.X509Certificates.SubjectAlternativeNameBuilder]::new()
    foreach ($name in $Names) { $san.AddDnsName($name) }
    $san.AddIpAddress([System.Net.IPAddress]::Parse('127.0.0.1'))
    $san.AddIpAddress([System.Net.IPAddress]::Parse('::1'))
    $leafReq.CertificateExtensions.Add($san.Build())
    $leafReq.CertificateExtensions.Add(
        [System.Security.Cryptography.X509Certificates.X509BasicConstraintsExtension]::new($false, $false, 0, $true))
    $leafReq.CertificateExtensions.Add(
        [System.Security.Cryptography.X509Certificates.X509KeyUsageExtension]::new(
            $ku::DigitalSignature -bor $ku::KeyEncipherment, $true))
    $eku = [System.Security.Cryptography.OidCollection]::new()
    $eku.Add([System.Security.Cryptography.Oid]::new('1.3.6.1.5.5.7.3.1')) | Out-Null
    $leafReq.CertificateExtensions.Add(
        [System.Security.Cryptography.X509Certificates.X509EnhancedKeyUsageExtension]::new($eku, $false))

    $serial = [byte[]]::new(16)
    [System.Security.Cryptography.RandomNumberGenerator]::Fill($serial)
    $leaf = $leafReq.Create($ca, $notBefore, [datetimeoffset]::UtcNow.AddYears($LeafYears), $serial)

    $caPem = $ca.ExportCertificatePem()
    Write-Pem $CaPath $caPem
    Write-Pem "$Base.crt" ($leaf.ExportCertificatePem() + $caPem)
    Write-Pem "$Base.key" $leafKey.ExportPkcs8PrivateKeyPem()
    return $ca
}

if (-not $CertName) { $CertName = Read-EnvValue 'B3_TLS_CERT' }
if (-not $CertName) { $CertName = 'localhost-local' }
if (-not $CaName) { $CaName = Read-EnvValue 'B3_LOCAL_CA_NAME' }
if (-not $CaName) { $CaName = 'b3o-local-ca' }

$base = Join-Path $certDir $CertName
$crt = "$base.crt"
$key = "$base.key"
$caCrt = Join-Path $certDir "$CaName.crt"
$domain = Read-EnvValue 'B3_TLS_DOMAIN'

$names = @('localhost', 'app', 'host.containers.internal', 'host.docker.internal')
if ($domain) { $names += $domain }
$names += $DnsName
$names = @($names | Where-Object { $_ } | Select-Object -Unique)

$leafInfo = Get-CertFromFile $crt
$caInfo = Get-CertFromFile $caCrt

if ($Status) {
    if (-not $leafInfo) { Write-Host "sem certificado em $crt"; exit 3 }
    $daysLeft = [math]::Floor(($leafInfo.NotAfter.ToUniversalTime() - [datetime]::UtcNow).TotalDays)
    Write-Host "certificado $CertName"
    Write-Host "  assunto  $($leafInfo.Subject)"
    Write-Host "  SAN      $((Get-SanNames $leafInfo) -join ', ')"
    Write-Host "  expira   $($leafInfo.NotAfter.ToString('yyyy-MM-dd HH:mm:ssZ')) (UTC) — $daysLeft dias"
    if ($caInfo) {
        Write-Host "CA        $CaName"
        Write-Host "  assunto  $($caInfo.Subject)"
        Write-Host "  confiável em $(Get-TrustStore): $(Assert-CaTrusted $caInfo)"
    } else {
        Write-Host "CA        ausente: $caCrt"
    }
    if ($daysLeft -lt 0) { exit 3 }
    if ($daysLeft -lt $RenewDays) { exit 2 }
    exit 0
}

$daysLeft = if ($leafInfo) {
    [math]::Floor(($leafInfo.NotAfter.ToUniversalTime() - [datetime]::UtcNow).TotalDays)
} else { -1 }
if ($leafInfo -and $caInfo -and $daysLeft -ge $RenewDays -and -not $Force) {
    Write-Host "certificado válido por mais $daysLeft dias (limiar $RenewDays): nada a fazer"
    Write-Host "  $crt"
    exit 0
}

New-Item -ItemType Directory -Force -Path $certDir | Out-Null
Write-Host "emitindo CA $CaName e certificado $CertName ..."
Write-Host "  SAN: $($names -join ', '), 127.0.0.1, ::1"
$ca = New-LocalCertificate -Base $base -CaPath $caCrt -Names $names `
    -CaSubject "CN=$CaName" -LeafSubject "CN=localhost"
Assert-Ready $base
Write-Pem "$base.dnsnames" (($names + @('127.0.0.1', '::1')) -join "`n")

$leafInfo = Get-CertFromFile $crt
Write-Host "ok: $($leafInfo.Subject)"
Write-Host "    expira $($leafInfo.NotAfter.ToString('yyyy-MM-dd HH:mm:ssZ')) (UTC)"
Write-Host "    $crt"

# O bundle é independente da confiança local: mesmo sem instalar a CA no store,
# clientes Python podem apontar SSL_CERT_FILE para ele.
Write-Bundle (Get-Content $caCrt -Raw)
Write-Host "bundle para clientes Python: $(Join-Path $certDir 'ca-bundle.pem')"

if ($NoTrust) {
    Write-Host "CA não instalada (-NoTrust): $caCrt"
} else {
    $store = Get-TrustStore
    if (-not (Assert-CaTrusted $ca)) {
        # X509Store.Add não abre o prompt de confirmação do Import-Certificate.
        $location = if ($Machine) {
            [System.Security.Cryptography.X509Certificates.StoreLocation]::LocalMachine
        } else {
            [System.Security.Cryptography.X509Certificates.StoreLocation]::CurrentUser
        }
        $x509Store = [System.Security.Cryptography.X509Certificates.X509Store]::new(
            [System.Security.Cryptography.X509Certificates.StoreName]::Root, $location)
        try {
            $x509Store.Open([System.Security.Cryptography.X509Certificates.OpenFlags]::ReadWrite)
            $x509Store.Add($ca)
            Write-Host "CA instalada em $store"
        } catch {
            Write-Warning "não foi possível instalar a CA em ${store}: $($_.Exception.Message)"
            Write-Warning "instale manualmente $caCrt ou use -NoTrust e SSL_CERT_FILE=$caCrt"
        } finally {
            $x509Store.Close()
        }
    } else {
        Write-Host "CA já estava em $store"
    }
}

if (-not $NoRestart) {
    Push-Location $repoRoot
    try {
        # `restart` não reaplica o compose; `up -d` recria o container se a
        # configuração mudou (ADR-075: TLS é opt-in via B3_TLS=1).
        & podman compose up -d app 2>&1 | Out-Host
        if ($LASTEXITCODE -ne 0) {
            throw "certificado emitido, mas 'podman compose up -d app' falhou: suba a app à mão"
        }
    } finally {
        Pop-Location
    }
}

Write-Host "MCP: https://localhost:8443/mcp"
